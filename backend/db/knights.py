"""
knights.py — the ONE door for the player's household knights and retinue.

For the player's titles, the household knights (`Character` souls with role
`Household Knight`) ARE the retinue. One store: the souls. The integer fields
`finance_state['military'][title]['retinue']` (and `'patrol'` / `'escort'`)
survive only as a DERIVED CACHE written by `sync(conn, state, title_id)`.
NPC rulers are untouched.
"""
import datetime
import json
import random
import zlib

from db import pass_memo


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _ensure_home_col(conn):
    if conn is None:
        return
    try:
        from db.generate_rulers import _ensure_home_id_column
        _ensure_home_id_column(conn)
    except Exception:
        pass


def player_id(conn):
    if conn is None:
        return None
    from db import word
    return word.player_id(conn)


def is_player_title(conn, title_id):
    if conn is None or not title_id:
        return False
    row = _one(
        conn,
        "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "WHERE 'Player' IN p.roles AND coalesce(p.is_dead, false) = false "
        "RETURN p.id ORDER BY p.id LIMIT 1",
        {"t": title_id},
    )
    return bool(row)


def keep_of_fort(conn, fort_id):
    """The primary keep Structure inside `fort_id`, or None if unmaterialized."""
    if conn is None or not fort_id:
        return None
    row = _one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' AND s.name CONTAINS 'Keep' "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"f": fort_id},
    )
    if row:
        return row[0]
    row = _one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"f": fort_id},
    )
    return row[0] if row else None


def fort_of_node(conn, node_id):
    """Resolve `node_id` (a Fortification, Structure, or Room) to its
    enclosing Fortification id, or None."""
    if conn is None or not node_id:
        return None
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.type",
        {"id": node_id},
    )
    if not row:
        return None
    lid, ltype = row
    if ltype == "Fortification":
        return lid
    for _ in range(3):
        prow = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
            {"id": lid},
        )
        if not prow:
            break
        lid, ltype = prow
        if ltype == "Fortification":
            return lid
    return None


def seat_homes(conn, fort_id):
    """Valid `home_id` values for `fort_id`: the fort itself plus every
    Structure node it contains."""
    if conn is None or not fort_id:
        return []
    out = [fort_id]
    for (sid,) in _rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id",
        {"f": fort_id},
    ):
        if sid and sid not in out:
            out.append(sid)
    return out


def seat_fort_of(conn, title_id, holder_cid=None):
    """Resolve the seat Fortification of `title_id` (county fort for a Count,
    or the holder's primary seat fort for a Duke/King/Emperor)."""
    if conn is None or not title_id:
        return ""
    from db import manpower as _manpower
    m = _manpower.capital_fort_map(conn)
    if m is not None:
        hit = m.get(title_id)
        if hit is not None:
            if hit[0]:
                return hit[0]
            if hit[2] == "County":
                return ""
    return _seat_fort_of_memo(conn, title_id, holder_cid)


@pass_memo.memo(
    "knights.seat_fort",
    r"CAPITAL_LOCATION|CONTAINS|HOLDS_TITLE|DE_JURE_VASSAL_OF|home_id|\btype\b|\btier\b|\broles\b|is_dead",
)
def _seat_fort_of_memo(conn, title_id, holder_cid):
    # 1. Direct CAPITAL_LOCATION -> Fortification
    row = _one(
        conn,
        "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
        {"t": title_id},
    )
    if row and row[0]:
        return row[0]
    # 2. CAPITAL_LOCATION -> County -> Fortification
    row = _one(
        conn,
        "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(cap:LocationNode)"
        "-[:CONTAINS]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
        {"t": title_id},
    )
    if row and row[0]:
        return row[0]
    # 2b. CAPITAL_LOCATION -> Duchy/Kingdom/Empire polygon -> seat county -> Fortification
    cap_row = _one(
        conn,
        "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(cap:LocationNode) "
        "RETURN cap.id, cap.type ORDER BY cap.id LIMIT 1",
        {"t": title_id},
    )
    if cap_row and cap_row[0]:
        if cap_row[1] != "County":
            try:
                from db import manpower as _manpower
                seat_county = _manpower.realm_seat_county(conn, title_id)
                if seat_county:
                    frow = _one(
                        conn,
                        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                        "WHERE f.type = 'Fortification' "
                        "RETURN f.id ORDER BY f.id LIMIT 1",
                        {"c": seat_county},
                    )
                    if frow and frow[0]:
                        return frow[0]
            except Exception:
                pass
            for q_cap in (
                "MATCH (cap:LocationNode {id: $cap})-[:CONTAINS]->(c:LocationNode)"
                "-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                "MATCH (cap:LocationNode {id: $cap})-[:CONTAINS]->(:LocationNode)"
                "-[:CONTAINS]->(c:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
            ):
                frow = _one(conn, q_cap, {"cap": cap_row[0]})
                if frow and frow[0]:
                    return frow[0]
        else:
            return ""
    if holder_cid is None:
        from db import lieges
        holder_cid = lieges.holder_of(conn, title_id)
        if not holder_cid:
            crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": title_id})
            if crow and crow[0]:
                holder_cid = crow[0]
    if holder_cid:
        # 3. Holder's primary seat county fort (titles.primary_seat)
        try:
            from db import titles
            seat_tid, _ = titles.primary_seat(conn, holder_cid)
            if seat_tid:
                cfort = titles.county_fort(conn, seat_tid)
                if cfort:
                    f = fort_of_node(conn, cfort)
                    if f:
                        return f
        except Exception:
            pass
        # 4. Climb from holder's home_id
        _ensure_home_col(conn)
        hrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
            {"c": holder_cid},
        )
        if hrow and hrow[0]:
            f = fort_of_node(conn, hrow[0])
            if f:
                return f
        # 5. Any County title held by holder_cid
        for (ctid,) in _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(ct:TitleNode) "
            "WHERE ct.tier = 'Count' "
            "RETURN ct.id ORDER BY (ct.id = 'title_player') DESC, ct.id",
            {"c": holder_cid},
        ):
            r2 = _one(
                conn,
                "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                "(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' "
                "RETURN f.id ORDER BY f.id LIMIT 1",
                {"t": ctid},
            )
            if r2 and r2[0]:
                return r2[0]
    # 6. Fallback to generate_rulers._seat_for if it resolves to a Fortification
    try:
        from db.generate_rulers import _seat_for
        cand = _seat_for(conn, title_id)
        if cand:
            f = fort_of_node(conn, cand)
            if f:
                return f
    except Exception:
        pass
    return ""


def top_title_of(conn, cid=None):
    """Return the highest-tier TitleNode id held by `cid` (defaulting to the
    player), or None."""
    if conn is None:
        return None
    target = cid or player_id(conn)
    if not target:
        return None
    try:
        from db import lieges
        top = lieges.top_title(conn, target)
        if top:
            return top
    except Exception:
        pass
    tier_order = {"Barony": 0, "Count": 1, "Duke": 2, "King": 3, "Empire": 4}
    best = None
    for tid, tier in _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.tier ORDER BY t.id",
        {"c": target},
    ):
        key = (-tier_order.get(tier or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    return best[1] if best else None


def is_player_fort(conn, fort_id):
    """True if `fort_id` is the seat fort of the player's top title
    (or encloses the player's home_id when no top title seat resolves)."""
    if conn is None or not fort_id:
        return False
    pid = player_id(conn)
    if not pid:
        return False
    top_tid = top_title_of(conn, pid)
    if top_tid:
        top_fort = seat_fort_of(conn, top_tid, holder_cid=pid)
        if top_fort:
            return top_fort == fort_id
    _ensure_home_col(conn)
    hrow = _one(
        conn,
        "MATCH (p:Character {id: $p}) RETURN coalesce(p.home_id, '')",
        {"p": pid},
    )
    if hrow and hrow[0] and fort_of_node(conn, hrow[0]) == fort_id:
        return True
    return False


def is_player_knight(conn, cid):
    """True if `cid` has `Household Knight` in roles and his `home_id` belongs
    to the player's seat fort."""
    if conn is None or not cid:
        return False
    _ensure_home_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.roles, coalesce(c.home_id, '')",
        {"c": cid},
    )
    if not row:
        return False
    roles, home_id = list(row[0] or []), row[1] or ""
    if "Household Knight" not in roles or not home_id:
        return False
    f = fort_of_node(conn, home_id)
    return bool(f and is_player_fort(conn, f))


def _fort_node_tree(conn, fort_id):
    """Return the set of LocationNode ids comprising `fort_id`, its Structures,
    and its Rooms."""
    if conn is None or not fort_id:
        return set()
    nodes = {fort_id}
    for (bid,) in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id",
        {"fid": fort_id},
    ):
        if bid:
            nodes.add(bid)
    for (rid,) in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id ORDER BY r.id",
        {"fid": fort_id},
    ):
        if rid:
            nodes.add(rid)
    return nodes


def backfill_fort_knight_homes(conn, fort_id):
    """Heal any living Household Knight belonging to `fort_id` whose `home_id`
    is still empty (from pre-P1a `_plan_member` mints), including knights who
    are currently riding, on a journey, or held captive elsewhere, while never
    claiming a foreign prisoner held in `fort_id`'s dungeon."""
    if conn is None or not fort_id:
        return 0
    _ensure_home_col(conn)
    prisoners = set()
    try:
        for (pcid,) in _rows(
            conn,
            "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id",
        ):
            prisoners.add(pcid)
    except Exception:
        pass
    dungeon_p = {}
    try:
        from db import dungeon as _dungeon
        dungeon_p = (_dungeon.load_state(conn) or {}).get("p") or {}
    except Exception:
        dungeon_p = {}

    fort_nodes = _fort_node_tree(conn, fort_id)
    target_home = keep_of_fort(conn, fort_id) or fort_id
    cids = set()

    # 1. Resident LOCATED_IN the fort, its structures, or its rooms (excluding
    #    anyone held prisoner at this fort).
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND coalesce(c.home_id, '') = '' "
        "RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND coalesce(c.home_id, '') = '' "
        "RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND coalesce(c.home_id, '') = '' "
        "RETURN c.id",
    ):
        for (cid,) in _rows(conn, q, {"fid": fort_id}):
            if cid not in prisoners:
                cids.add(cid)

    # 2. (a) Living Household Knight with empty home_id whose SLEEPS_AT target
    #    lies inside fort_id (covers knights away in the field, on a journey,
    #    or held captive at another castle). Exclude a foreign prisoner under
    #    house arrest at fort_id whose snapshot home/bed was outside fort_id.
    for q_sleep in (
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "<-[:SLEEPS_AT]-(c:Character) "
        "WHERE b.type = 'Structure' "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND coalesce(c.home_id, '') = '' "
        "RETURN c.id",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND coalesce(c.home_id, '') = '' "
        "RETURN c.id",
    ):
        for (cid,) in _rows(conn, q_sleep, {"fid": fort_id}):
            pinfo = dungeon_p.get(cid) if isinstance(dungeon_p, dict) else None
            if cid in prisoners and isinstance(pinfo, dict):
                snap_home = pinfo.get("home") or ""
                snap_bed = pinfo.get("bed") or ""
                if (
                    pinfo.get("fort") == fort_id
                    and snap_home not in fort_nodes
                    and snap_bed not in fort_nodes
                ):
                    continue
            cids.add(cid)

    # 3. (b) Listed in a room blob's owner_cids under fort_id.
    owner_candidates = set()
    for _rid, rblob_str in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, r.blob ORDER BY r.id",
        {"fid": fort_id},
    ):
        if not rblob_str:
            continue
        try:
            b = json.loads(rblob_str)
        except (TypeError, ValueError):
            continue
        if isinstance(b, dict):
            for ocid in b.get("owner_cids") or []:
                if ocid:
                    owner_candidates.add(ocid)

    # 4. (c) Snapshot home or bed in dungeon.load_state(conn)["p"] inside fort_id.
    if isinstance(dungeon_p, dict):
        for pcid, pinfo in dungeon_p.items():
            if not isinstance(pinfo, dict):
                continue
            if (pinfo.get("home") or "") in fort_nodes or (pinfo.get("bed") or "") in fort_nodes:
                owner_candidates.add(pcid)

    if owner_candidates:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE c.id IN $ids "
            "  AND coalesce(c.is_dead, false) = false "
            "  AND 'Household Knight' IN c.roles "
            "  AND coalesce(c.home_id, '') = '' "
            "RETURN c.id ORDER BY c.id",
            {"ids": sorted(owner_candidates)},
        ):
            cids.add(cid)

    for cid in sorted(cids):
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.home_id = $h",
            {"cid": cid, "h": target_home},
        )
    return len(cids)


def count_at_fort(conn, fort_id):
    """Count living Household Knights whose `home_id` is `fort_id` or one of
    its keep structures — NEVER by `LOCATED_IN` (captives and travellers
    included, foreign captives excluded)."""
    if conn is None or not fort_id:
        return 0
    _ensure_home_col(conn)
    homes = seat_homes(conn, fort_id)
    if not homes:
        return 0
    row = _one(
        conn,
        "MATCH (c:Character) "
        "WHERE c.home_id IN $homes "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND NOT 'Player' IN c.roles "
        "RETURN count(c)",
        {"homes": homes},
    )
    return int(row[0] or 0) if row else 0


def _load_finance_state(conn):
    if conn is None:
        return {}
    try:
        from db import finance_engine
        return finance_engine._load_state(conn)
    except Exception:
        try:
            row = _one(conn, "MATCH (g:GameState) RETURN g.finance_state")
            if row and row[0]:
                st = json.loads(row[0])
                if isinstance(st, dict):
                    return st
        except Exception:
            pass
    return {}


def _save_finance_state(conn, state):
    if conn is None or not isinstance(state, dict):
        return
    try:
        from db import finance_engine
        finance_engine._save_state(conn, state)
    except Exception:
        try:
            conn.execute(
                "MATCH (g:GameState) SET g.finance_state = $s",
                {"s": json.dumps(state, separators=(",", ":"), sort_keys=True)},
            )
        except Exception:
            pass


def _captive_cids(conn, cids):
    if not cids:
        return set()
    try:
        return {
            r[0]
            for r in _rows(
                conn,
                "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                "WHERE c.id IN $ids RETURN DISTINCT c.id",
                {"ids": list(cids)},
            )
        }
    except Exception:
        return set()


def _riding_cids(conn):
    out = set()
    try:
        for (raw,) in _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' RETURN h.knights",
        ):
            if raw:
                try:
                    out.update(json.loads(raw))
                except (TypeError, ValueError):
                    pass
    except Exception:
        pass
    return out


def _with_lord_cids(conn):
    out = set()
    pid = player_id(conn)
    try:
        from db.journey_runtime import player_travelling_cids
        jrow = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        journeys = json.loads(jrow[0]) if jrow and jrow[0] else []
        out.update(player_travelling_cids(journeys, player_cid=pid))
        # (review 2026-11-10) A knight the lord left in a town rides home
        # alone (db/ride_home, kind 'home_ride'): he is OUT until he lands,
        # not standing in hall to be sent on patrol or mustered. He is counted
        # here (the roster's word for him is then "with the lord", which is
        # a day out of date; a state of his own is an open item).
        for _j in journeys if isinstance(journeys, list) else []:
            if isinstance(_j, dict) and _j.get("kind") == "home_ride" and _j.get("char_id"):
                out.add(_j["char_id"])
    except Exception:
        pass
    try:
        import tick_engine
        from db.journey_runtime import player_travelling_cids
        if getattr(tick_engine, "_conn", None) is conn:
            out.update(player_travelling_cids(tick_engine._load_journeys(), player_cid=pid))
    except Exception:
        pass
    return out


def roster(conn, title_id, state=None):
    """Living knights whose roles hold `Household Knight` and whose `home_id`
    is the title's seat fort or its keep structure — NEVER by `LOCATED_IN`.

    Bound to the holder's TOP title: a Duke's keep knights count on the Duchy
    only, never also on his demesne County.

    Each entry carries `duty` in:
      `captive`   — held PRISONER_OF
      `riding`    — in a live HostNode's `knights`
      `with_lord` — on the player's own v2 journey (`player_travelling_cids`)
      `patrol`    — in the book's `patrol_cids` (or riding home on recall)
      `escort`    — in the book's `escort_cids`
      `hall`      — at home in the hall
    Plus `out` (True while riding a `knight_patrol` circuit, False when at
    home between rounds) and `recalled` (True while riding home from recall).
    """
    if conn is None:
        return []
    if not title_id:
        title_id = top_title_of(conn)
    if not title_id:
        return []
    _ensure_home_col(conn)
    from db import lieges
    holder = lieges.holder_of(conn, title_id)
    if holder:
        top = lieges.top_title(conn, holder)
        if top and top != title_id:
            return []
    fort_id = seat_fort_of(conn, title_id, holder_cid=holder)
    if not fort_id:
        return []
    homes = seat_homes(conn, fort_id)
    if not homes:
        return []

    try:
        from db import war_engine as _we
        _we.ensure_schema(conn)
    except Exception:
        _we = None

    rows = _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE c.home_id IN $homes "
        "  AND coalesce(c.is_dead, false) = false "
        "  AND 'Household Knight' IN c.roles "
        "  AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.name, c.roles, c.home_id, "
        "       coalesce(c.is_noble, false), coalesce(c.martial, -1), "
        "       coalesce(c.gender, 'Male') "
        "ORDER BY c.id",
        {"homes": homes},
    )
    if not rows:
        return []

    cids = [r[0] for r in rows]
    captives = _captive_cids(conn, cids)
    riding = _riding_cids(conn)
    with_lord = _with_lord_cids(conn)
    patrol_out = patrol_out_map(conn)

    st = state if isinstance(state, dict) else _load_finance_state(conn)
    mil_book = ((st.get("military") or {}).get(title_id) or {}) if isinstance(st, dict) else {}
    patrol_set = set(mil_book.get("patrol_cids") or [])
    escort_set = set(mil_book.get("escort_cids") or [])
    recalled_raw = set(mil_book.get("recalled_cids") or [])

    out = []
    for cid, name, roles, home_id, is_noble, martial, gender in rows:
        m_val = int(martial) if martial is not None else -1
        if m_val < 0:
            if _we is not None:
                try:
                    m_val = int(_we.martial_of(conn, cid))
                except Exception:
                    m_val = 8
            else:
                m_val = 8
        pj = patrol_out.get(cid)
        is_patrol_out = pj is not None
        is_recalled = bool(
            is_patrol_out and (bool(pj.get("recalled")) or cid in recalled_raw)
        )
        # A knight who was recalled and is no longer out on the road has arrived
        # home and stands in the hall.
        in_patrol_duty = is_patrol_out or (cid in patrol_set and cid not in recalled_raw)
        if cid in captives:
            duty = "captive"
        elif cid in riding:
            duty = "riding"
        elif cid in with_lord:
            duty = "with_lord"
        elif in_patrol_duty:
            duty = "patrol"
        elif cid in escort_set:
            duty = "escort"
        else:
            duty = "hall"
        is_out = bool(is_patrol_out or duty in ("riding", "with_lord"))
        k_state = (
            "recalled" if is_recalled
            else ("out" if is_out else "home")
        )
        out.append({
            "cid": cid,
            "id": cid,
            "name": name or "",
            "gender": gender or "Male",
            "duty": duty,
            "out": bool(is_patrol_out),
            "recalled": bool(is_recalled),
            "state": k_state,
            "home_id": home_id or "",
            "roles": list(roles or []),
            "is_noble": bool(is_noble),
            "martial": int(m_val),
        })
    return out


def _sync_multi_title_books(conn, pid, top_tid, mil_map, top_book):
    """For a player holding multiple titles (`top_tid` plus lower titles):
      - Never create a military book with `retinue=0` on a lower title.
      - If the player holds a higher `top_tid` (Duchy/Kingdom/Empire) and also
        holds the seat County (`seat_fort_of(conn, ltid) == seat_fort_of(conn, top_tid)`),
        mirror the derived `retinue`/`patrol`/`escort`/`hall`/`patrol_cids`/`escort_cids`
        onto that seat County's military entry so county-keyed readers
        (`war_engine`, `finance_roads.week_step`) see the seat's knights.
      - For any non-seat lower title, strip stale `retinue`/`patrol`/`escort`
        fields (or remove an empty default book) so no `retinue=0` book shadows
        the player's knights.
    """
    if conn is None or not pid or not top_tid or not isinstance(mil_map, dict):
        return
    top_fort = seat_fort_of(conn, top_tid, holder_cid=pid)
    held_tids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id",
            {"p": pid},
        )
    ]
    for ltid in held_tids:
        if ltid == top_tid:
            continue
        l_fort = seat_fort_of(conn, ltid, holder_cid=pid)
        if top_fort and l_fort == top_fort and isinstance(top_book, dict):
            lm = mil_map.get(ltid)
            if not isinstance(lm, dict):
                lm = {
                    "drill": top_book.get("drill", "none"),
                    "walls": int(top_book.get("walls", 0) or 0),
                }
                mil_map[ltid] = lm
            else:
                lm.setdefault("drill", top_book.get("drill", "none"))
                lm.setdefault("walls", int(top_book.get("walls", 0) or 0))
            lm["patrol_cids"] = list(top_book.get("patrol_cids") or [])
            lm["escort_cids"] = list(top_book.get("escort_cids") or [])
            if top_book.get("recalled_cids"):
                lm["recalled_cids"] = list(top_book.get("recalled_cids") or [])
            else:
                lm.pop("recalled_cids", None)
            lm["retinue"] = int(top_book.get("retinue", 0) or 0)
            lm["patrol"] = int(top_book.get("patrol", 0) or 0)
            lm["escort"] = int(top_book.get("escort", 0) or 0)
            lm["hall"] = int(top_book.get("hall", 0) or 0)
        elif ltid in mil_map:
            lm = mil_map.get(ltid)
            if isinstance(lm, dict):
                for k in ("retinue", "patrol", "escort", "hall", "patrol_cids", "escort_cids", "recalled_cids"):
                    lm.pop(k, None)
                if not lm.get("walls") and not lm.get("companies") and lm.get("drill", "none") == "none":
                    mil_map.pop(ltid, None)


def sync(conn, state=None, title_id=None):
    """Write the derived cache into `state['military'][title_id]` for a player
    title:
      - `retinue` = len(roster minus captives)
      - `patrol_cids` / `escort_cids` pruned to active (non-captive) roster cids
      - `patrol` / `escort` = len(`patrol_cids`) / len(`escort_cids`)
    NPC rulers are never given a military book. Lower titles held by the player
    never get a `retinue=0` book; a seat County under a higher `top_tid` mirrors
    `top_tid`'s derived knight counts.
    """
    if title_id is None and isinstance(state, str):
        title_id = state
        state = None
    if conn is None:
        return None
    pid = player_id(conn)
    if not title_id:
        title_id = top_title_of(conn, pid)
    if not title_id:
        return None
    from db import lieges
    holder = lieges.holder_of(conn, title_id)
    if not holder:
        top_for_char = lieges.top_title(conn, title_id)
        if top_for_char:
            holder = title_id
            title_id = top_for_char
    if holder and pid and holder != pid:
        # NPC ruler: never touch or create a military book.
        return None
    if not holder and not is_player_title(conn, title_id):
        return None

    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if not isinstance(st, dict):
        return None

    top_tid = (lieges.top_title(conn, pid) if pid else None) or title_id
    mil_map = st.setdefault("military", {})

    if title_id != top_tid:
        # Never create a retinue=0 book on a lower title; sync top_tid and
        # mirror onto the seat County if applicable.
        top_book = sync(conn, st, top_tid)
        if own_state:
            _save_finance_state(conn, st)
        return mil_map.get(title_id) or top_book

    m = mil_map.get(top_tid)
    if not isinstance(m, dict):
        m = {"retinue": 0, "drill": "none", "walls": 0, "patrol": 0, "escort": 0}
        mil_map[top_tid] = m
    else:
        m.setdefault("drill", "none")
        m.setdefault("walls", 0)

    ros = roster(conn, top_tid, state=st)
    active = {k["cid"] for k in ros if k["duty"] != "captive"}
    active_order = [k["cid"] for k in ros if k["duty"] != "captive"]
    patrol_out = patrol_out_map(conn)

    raw_recalled = list(m.get("recalled_cids") or [])
    for c_out, j_out in patrol_out.items():
        if j_out.get("recalled") and c_out not in raw_recalled:
            raw_recalled.append(c_out)
    recalled_out = [c for c in raw_recalled if c in active and c in patrol_out]
    recalled_home = {c for c in raw_recalled if c not in patrol_out}

    raw_patrol = [c for c in (m.get("patrol_cids") or []) if c not in recalled_home]
    for c in recalled_out:
        if c not in raw_patrol:
            raw_patrol.append(c)
    raw_escort = list(m.get("escort_cids") or [])
    seen = set()
    p_cids = []
    for c in raw_patrol:
        if c in active and c not in seen:
            seen.add(c)
            p_cids.append(c)
    e_cids = []
    for c in raw_escort:
        if c in active and c not in seen:
            seen.add(c)
            e_cids.append(c)

    _ = active_order
    p_set = set(p_cids)
    e_set = set(e_cids)
    hall_count = sum(
        1 for k in ros
        if k["duty"] not in ("captive", "riding", "with_lord")
        and k["cid"] not in p_set
        and k["cid"] not in e_set
    )
    m["patrol_cids"] = p_cids
    m["escort_cids"] = e_cids
    if recalled_out:
        m["recalled_cids"] = recalled_out
    else:
        m.pop("recalled_cids", None)
    m["retinue"] = len(active)
    m["patrol"] = len(p_cids)
    m["escort"] = len(e_cids)
    m["hall"] = hall_count

    if pid:
        _sync_multi_title_books(conn, pid, top_tid, mil_map, m)

    if own_state:
        _save_finance_state(conn, st)
    return m


def sync_player_titles(conn, state=None):
    """Sync the player's top title military book (and mirror onto the seat
    County when the player holds a higher title, without creating `retinue=0`
    books on lower titles)."""
    if conn is None:
        return
    pid = player_id(conn)
    if not pid:
        return
    top_tid = top_title_of(conn, pid)
    if not top_tid:
        return
    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if not isinstance(st, dict):
        return
    sync(conn, st, top_tid)
    if own_state:
        _save_finance_state(conn, st)


_FORBIDDEN_KNIGHT_ROOM_ROLES = frozenset({
    "solar",
    "family_chamber",
    "officer_chamber",
    "guest_chamber",
})


def _is_forbidden_knight_room(rname, b):
    """True if a keep room must never be assigned to a household knight (the
    lord's solar, a family chamber, an officer's chamber, a guest chamber, a
    nursery or children's chamber, or any reserved room)."""
    if isinstance(b, dict):
        role = b.get("room_role") or ""
        pkey = b.get("plan_key") or ""
        if role in _FORBIDDEN_KNIGHT_ROOM_ROLES or pkey in _FORBIDDEN_KNIGHT_ROOM_ROLES:
            return True
        if bool(b.get("reserved")):
            return True
    low = (rname or "").lower()
    if (
        "children" in low
        or "nursery" in low
        or "lord's solar" in low
        or "family chamber" in low
    ):
        return True
    return False


def _is_lodging_room(b):
    """True if `b` is a knight/retainer lodging chamber (`room_role` or
    `plan_key` in `('lodging', 'lodging_chamber')`)."""
    if not isinstance(b, dict):
        return False
    return (
        b.get("room_role") in ("lodging", "lodging_chamber")
        or b.get("plan_key") in ("lodging", "lodging_chamber")
    )


def _is_garrison_or_servant_room(rname, b):
    if isinstance(b, dict):
        role = b.get("room_role") or ""
        pkey = b.get("plan_key") or ""
        if role in ("guard_room", "garrison", "barracks", "servant_dorm", "servants_quarters"):
            return True
        if pkey in ("guard_room", "garrison", "barracks", "servant_dorm", "servants_quarters"):
            return True
    low = (rname or "").lower()
    return any(w in low for w in ("garrison", "guard", "barracks", "servant", "dorm"))


def assign_bed_for(conn, cid, fort_or_keep_id=None):
    """Assign a `SLEEPS_AT` bed in the keep for `cid` via `noble_lodging.lodge`.

    `lodge` returns None for a servant or a guard, and for anyone it can find
    no private room or bedfellow for. The callers that move a whole soul into
    a household (contracts' household move, take_into_service for a Squire,
    Page or Handmaid, castellans, dungeon.release, the knights' migration)
    relied on this door giving ANYONE a bed, as it did before noble_lodging,
    so whoever lodge leaves unbedded falls back to a common bed in the keep: a
    guard room, barracks or servant dorm first, never a solar, family chamber,
    guest chamber, nursery or reserved room (castle-beds merge, 11-05)."""
    from db import noble_lodging
    rid = noble_lodging.lodge(conn, cid, fort_or_keep_id)
    if rid or conn is None or not cid:
        return rid
    try:
        info = noble_lodging._char_info(conn, cid)
        if not info or info.get("dead"):
            return rid
        _fort, keep_id = noble_lodging._resolve_fort_and_keep(conn, fort_or_keep_id, cid)
        if not keep_id:
            return rid
        from db import sleep_assign
        sleep_assign.ensure_schema(conn)
        common = [
            r for r in dict.fromkeys(sleep_assign._bedrooms(conn, keep_id, common_only=True))
        ]
        rooms = {
            r_id: (r_name or "", r_blob)
            for r_id, r_name, r_blob in _rows(
                conn,
                "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
                {"b": keep_id},
            )
        }

        def _blob(r_id):
            try:
                b = json.loads(rooms[r_id][1]) if rooms[r_id][1] else {}
            except (TypeError, ValueError):
                b = {}
            return b if isinstance(b, dict) else {}

        common = [r for r in common if r in rooms
                  and not _is_forbidden_knight_room(rooms[r][0], _blob(r))]
        if not common:
            return rid
        garrison = [r for r in common if _is_garrison_or_servant_room(rooms[r][0], _blob(r))]
        pool = garrison or common
        cur = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                         "RETURN r.id ORDER BY r.id LIMIT 1", {"c": cid})
        if cur and cur[0] in pool:
            return cur[0]
        chosen = pool[(zlib.crc32(cid.encode("utf-8")) & 0xFFFFFFFF) % len(pool)]
        conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                     {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": chosen})
        return chosen
    except Exception as exc:
        print(f"[knights] common bed for {cid} skipped: {exc}")
        return rid


def walk_home(conn, cid):
    """Walk a released knight home: `LOCATED_IN` to his keep structure (or
    fort if unmaterialized), `assign_bed_for`, and sync his lord's book."""
    if conn is None or not cid:
        return None
    _ensure_home_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')",
        {"c": cid},
    )
    if not row:
        return None
    roles, home_id = list(row[0] or []), row[1] or ""
    if "Household Knight" not in roles:
        return None
    fort_id = fort_of_node(conn, home_id) if home_id else None
    keep_id = keep_of_fort(conn, fort_id) if fort_id else None
    dest = keep_id or fort_id or home_id
    if not dest:
        return None
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": dest},
    )
    if keep_id and home_id != keep_id:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": keep_id},
        )
    assign_bed_for(conn, cid, keep_id or fort_id)
    sync_player_titles(conn)
    return dest


def _fallback_settlement_outside_fort(conn, fort_id):
    if conn is None:
        return ""
    if fort_id:
        rows = _rows(
            conn,
            "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}), "
            "(county)-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id",
            {"f": fort_id},
        )
        if rows:
            return rows[0][0]
    rows = _rows(
        conn,
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1",
    )
    return rows[0][0] if rows else ""


def squire_of(conn, knight_cid):
    """Return the character id of the living squire bound to `knight_cid`
    (`serves_cid = knight_cid` or `LOYAL_TO {reason: 'squire'}`), or None."""
    if conn is None or not knight_cid:
        return None
    try:
        from db.household_generator import _ensure_serves_column
        _ensure_serves_column(conn)
    except Exception:
        pass
    try:
        row = _one(
            conn,
            "MATCH (s:Character) "
            "WHERE coalesce(s.is_dead, false) = false "
            "  AND 'Squire' IN s.roles "
            "  AND coalesce(s.serves_cid, '') = $k "
            "RETURN s.id ORDER BY s.id LIMIT 1",
            {"k": knight_cid},
        )
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    return None


def release_squire_of(conn, knight_cid):
    """Release any living squire bound to `knight_cid` (`serves_cid = ''`)."""
    if conn is None or not knight_cid:
        return 0
    try:
        from db.household_generator import _ensure_serves_column
        _ensure_serves_column(conn)
    except Exception:
        return 0
    squires = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:Character) "
            "WHERE s.serves_cid = $k AND coalesce(s.is_dead, false) = false "
            "  AND 'Squire' IN s.roles "
            "RETURN s.id ORDER BY s.id",
            {"k": knight_cid},
        )
    ]
    for scid in squires:
        conn.execute(
            "MATCH (s:Character {id: $id}) SET s.serves_cid = ''",
            {"id": scid},
        )
    return len(squires)


# ---------------------------------------------------------------------------
# K3-core — The lance: a knight never rides alone
# ---------------------------------------------------------------------------

LANCE_MEN_MIN = 0
LANCE_MEN_MAX = 6
LANCE_KNIGHT_BASE = 3.0
# Martial band factors aligned to skills._BANDS = (4, 8, 12, 16):
# hopeless (<=4) 0.6, green (<=8) 0.8, seasoned (<=12) 1.0,
# veteran (<=16) 1.2, master (>16) 1.4.
LANCE_MARTIAL_FACTORS = (0.6, 0.8, 1.0, 1.2, 1.4)


def _ensure_lance_col(conn):
    if conn is None or conn.__dict__.get("_sov_ddl_lance_col"):
        return
    try:
        from db.outfit_store import has_column
        if not has_column(conn, "Character", "lance_men"):
            conn.execute("ALTER TABLE Character ADD lance_men INT64 DEFAULT -1")
        conn.__dict__["_sov_ddl_lance_col"] = True
    except Exception:
        pass


def _initial_lance_men(cid):
    """Keyed roll on `cid`: 2, 3 or 4 men-at-arms for a freshly settled lance."""
    h = zlib.crc32(f"lance_men|{cid}".encode("utf-8")) & 0xFFFFFFFF
    return 2 + (h % 3)


def lance_men(conn, cid):
    """Return the stored `Character.lance_men` for `cid`; if `-1` (never set),
    settle it once (keyed roll on `cid`: 2, 3 or 4 men) and write it back.
    Never re-rolls a set value (including `0`, a lance that lost all its men)."""
    if conn is None or not cid:
        return 0
    _ensure_lance_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.lance_men, -1)",
        {"c": cid},
    )
    if not row:
        return 0
    val = int(row[0] if row[0] is not None else -1)
    if val >= 0:
        return val
    settled = _initial_lance_men(cid)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.lance_men = $n",
        {"c": cid, "n": settled},
    )
    return settled


def set_lance_men(conn, cid, n, why=""):
    """Clamp `n` to 0..6 and write `Character.lance_men` for `cid`."""
    clamped = max(LANCE_MEN_MIN, min(LANCE_MEN_MAX, int(n)))
    if conn is None or not cid:
        return clamped
    _ensure_lance_col(conn)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.lance_men = $n",
        {"c": cid, "n": clamped},
    )
    return clamped


def has_squire(conn, cid):
    """Whether a living squire serves `cid` today (`'Squire' IN s.roles` and
    `s.serves_cid = cid`, the link `household_roles.squire_charge_for` uses)."""
    return bool(squire_of(conn, cid))


def _martial_lance_factor(martial_val):
    from db import skills as _skills
    v = int(martial_val if martial_val is not None else 0)
    for i, edge in enumerate(_skills._BANDS):
        if v <= edge:
            return LANCE_MARTIAL_FACTORS[i]
    return LANCE_MARTIAL_FACTORS[-1]


def _ensure_martial_col(conn):
    if conn is None or conn.__dict__.get("_sov_ddl_war_engine"):
        return
    try:
        from db.outfit_store import has_column
        if not has_column(conn, "Character", "martial"):
            from db import war_engine as _we
            _we.ensure_schema(conn)
    except Exception:
        pass


def lance_strength(conn, cid):
    """Fighting weight of `cid`'s lance in men:
      3 * martial_factor (hopeless 0.6, green 0.8, seasoned 1.0, veteran 1.2,
      master 1.4 — band edges from `skills._BANDS`, read through
      `skills.skill_of` / `war_engine.martial_of`) + `lance_men` + (1 if a
      squire serves him else 0).
    A seasoned knight with 3 men and a squire = 7.0."""
    if conn is None or not cid:
        return 0.0
    from db import skills as _skills
    _ensure_martial_col(conn)
    m_val = _skills.skill_of(conn, cid, "martial")
    factor = _martial_lance_factor(m_val)
    men = lance_men(conn, cid)
    sq = 1 if has_squire(conn, cid) else 0
    return round(LANCE_KNIGHT_BASE * factor + men + sq, 4)


def lance_strength_many(conn, cids):
    """Batch helper for hosts: `{cid: lance_strength}` for `cids`."""
    ids = [c for c in dict.fromkeys(cids or []) if c]
    if conn is None or not ids:
        return {}
    from db import skills as _skills
    _ensure_lance_col(conn)
    _ensure_martial_col(conn)
    try:
        from db.household_generator import _ensure_serves_column
        _ensure_serves_column(conn)
    except Exception:
        pass
    men_map = {}
    for cid, raw_men in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, coalesce(c.lance_men, -1)",
        {"ids": ids},
    ):
        v = int(raw_men if raw_men is not None else -1)
        if v < 0:
            v = _initial_lance_men(cid)
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.lance_men = $n",
                {"c": cid, "n": v},
            )
        men_map[cid] = v
    squire_kset = {
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:Character) "
            "WHERE coalesce(s.is_dead, false) = false "
            "  AND 'Squire' IN s.roles "
            "  AND s.serves_cid IN $ids "
            "RETURN DISTINCT s.serves_cid",
            {"ids": ids},
        )
        if r and r[0]
    }
    out = {}
    for cid in ids:
        if cid not in men_map:
            out[cid] = 0.0
            continue
        m_val = _skills.skill_of(conn, cid, "martial")
        factor = _martial_lance_factor(m_val)
        sq = 1 if cid in squire_kset else 0
        out[cid] = round(LANCE_KNIGHT_BASE * factor + men_map[cid] + sq, 4)
    return out


def lance_wage(conn, cid):
    """Monthly pence for `cid`'s lance: the knight's wage
    (`fm.WAGE_BY_ROLE['household_knight']`, the same constant
    `finance_military.RETINUE_WAGE` reads) plus `lance_men` x the wage of a
    man-at-arms (`fm.WAGE_BY_ROLE['guard']`)."""
    if conn is None or not cid:
        return 0
    from db import finance_model as fm
    knight_wage = int(fm.WAGE_BY_ROLE["household_knight"])
    man_at_arms_wage = int(fm.WAGE_BY_ROLE["guard"])
    men = lance_men(conn, cid)
    return int(knight_wage + men * man_at_arms_wage)


def _strip_from_room_owners(conn, fort_id, cid):
    if conn is None or not fort_id or not cid:
        return
    for rid, blob_str in _rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, r.blob ORDER BY r.id",
        {"f": fort_id},
    ):
        if not blob_str:
            continue
        try:
            blob = json.loads(blob_str)
        except (TypeError, ValueError):
            continue
        if not isinstance(blob, dict):
            continue
        owners = list(blob.get("owner_cids") or [])
        if cid in owners:
            blob["owner_cids"] = [x for x in owners if x != cid]
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                {"r": rid, "b": json.dumps(blob)},
            )


def on_leave(conn, cid, new_home=None, strip_roles=True, fort_id=None, state=None, was_knight=False):
    """Clear a departing knight from the knight roster for real:
      - strip `Household` and `Household Knight` from `c.roles`
      - update `c.home_id` (never leaving it on the old fort/keep)
      - drop `cid` from `patrol_cids` / `escort_cids` and `sync`
      - release his squire (`serves_cid = ''`)
    If `cid` was not a knight (`not was_knight` and `'Household Knight'` not in
    `c.roles`), returns early without stripping `'Household'` or mutating
    non-knight servant state.
    """
    if conn is None or not cid:
        return
    _ensure_home_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.home_id, '')",
        {"c": cid},
    )
    if not row:
        return
    roles = list(row[0] or [])
    old_home = row[1] or ""
    was_knight = bool(was_knight or ("Household Knight" in roles))
    if not was_knight:
        return

    old_fort = (
        (fort_of_node(conn, fort_id) or fort_id) if fort_id else None
    ) or (fort_of_node(conn, old_home) if old_home else None)

    gone_seats = []
    if strip_roles:
        try:
            from db import council_engine as _ce
            gone_seats = _ce.leave_court(conn, cid) or []
        except Exception as exc:
            print(f"[knights] on_leave leave_court skipped ({cid}): {exc}")
        rrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN c.roles",
            {"c": cid},
        )
        cur_roles = list(rrow[0] or []) if rrow else list(roles)
        new_roles = [
            r for r in cur_roles
            if r not in ("Household", "Household Knight", "Captain of the Guard")
        ]
        if new_roles != cur_roles:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.roles = $r",
                {"c": cid, "r": new_roles},
            )

    old_homes = set(seat_homes(conn, old_fort)) if old_fort else set()
    target_home = new_home if new_home else None
    if not target_home or (old_homes and target_home in old_homes):
        target_home = _fallback_settlement_outside_fort(conn, old_fort)
    if target_home is not None and target_home != old_home:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": target_home},
        )

    if old_fort and (target_home not in old_homes):
        _strip_from_room_owners(conn, old_fort, cid)

    release_squire_of(conn, cid)

    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if isinstance(st, dict):
        if gone_seats and not own_state:
            try:
                from db import council_engine as _ce
                for _r, _seat in gone_seats:
                    _ce._drop_finance_snaps(st, _seat, {cid})
            except Exception:
                pass
        mil_map = st.get("military") or {}
        for _tid, m in list(mil_map.items()):
            if not isinstance(m, dict):
                continue
            for key in ("patrol_cids", "escort_cids", "recalled_cids", "muster_ids"):
                lst = m.get(key)
                if isinstance(lst, list) and cid in lst:
                    m[key] = [x for x in lst if x != cid]
            for dkey in ("patrol_rest_until", "patrol_rounds", "patrol_counties"):
                mp = m.get(dkey)
                if isinstance(mp, dict):
                    mp.pop(cid, None)
        sync_player_titles(conn, state=st)
        if own_state:
            _save_finance_state(conn, st)


def on_death(conn, cid, state=None):
    """Post-commit hook when a knight dies: scrub him from his home fort's room
    `owner_cids`, release his squire, drop him from military duty lists/maps,
    and sync the player's military cache."""
    if conn is None or not cid:
        return
    _ensure_home_col(conn)
    hrow = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
        {"c": cid},
    )
    home_id = (hrow[0] if hrow and hrow[0] else "") or ""
    home_fort = fort_of_node(conn, home_id) if home_id else None
    if home_fort:
        _strip_from_room_owners(conn, home_fort, cid)
    release_squire_of(conn, cid)

    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if not isinstance(st, dict):
        return
    mil_map = st.get("military") or {}
    for _tid, m in list(mil_map.items()):
        if not isinstance(m, dict):
            continue
        for key in ("patrol_cids", "escort_cids", "recalled_cids", "muster_ids"):
            lst = m.get(key)
            if isinstance(lst, list) and cid in lst:
                m[key] = [x for x in lst if x != cid]
        for dkey in ("patrol_rest_until", "patrol_rounds", "patrol_counties"):
            mp = m.get(dkey)
            if isinstance(mp, dict):
                mp.pop(cid, None)
    sync_player_titles(conn, state=st)
    if own_state:
        _save_finance_state(conn, st)


def least_regarded_knight(conn, title_id, state=None, hall_only=False):
    """Return the roster entry (`{cid, name, duty, ...}`) of the eligible
    knight who thinks least of the title's holder (`OPINION_OF` score lowest,
    tie-broken by `cid` ascending).
      - When `hall_only=True` (used by `set_retinue` downward), only a knight
        whose `duty == 'hall'` is eligible.
      - Otherwise (arrears desertion, steward's wage-cap trim), any knight
        whose `duty` is NOT in `('riding', 'captive', 'with_lord')` is eligible.
    """
    if conn is None or not title_id:
        return None
    ros = roster(conn, title_id, state=state)
    if hall_only:
        elig = [k for k in ros if k["duty"] == "hall"]
    else:
        elig = [k for k in ros if k["duty"] not in ("riding", "captive", "with_lord")]
    if not elig:
        return None
    from db import lieges
    holder = lieges.holder_of(conn, title_id) or player_id(conn)
    scores = {}
    if holder:
        for cid, sc in _rows(
            conn,
            "MATCH (a:Character)-[r:OPINION_OF]->(b:Character {id: $b}) "
            "WHERE a.id IN $ids "
            "RETURN a.id, coalesce(r.score, 0) ORDER BY a.id",
            {"b": holder, "ids": [k["cid"] for k in elig]},
        ):
            scores[cid] = int(sc or 0)
    return min(elig, key=lambda k: (scores.get(k["cid"], 0), k["cid"]))


def desert_one(conn, title_id, cid=None, state=None):
    """A knight leaves the roster: strip `Household`/`Household Knight`, move him
    and his `home_id` to a settlement, drop him from patrol/escort, release his
    squire, and sync. Never removes a knight whose duty is `riding`, `captive`,
    or `with_lord`. Kept as the low-level roster departure helper and thin alias."""
    if conn is None or not title_id:
        return None
    ros = roster(conn, title_id, state=state)
    by_cid = {k["cid"]: k for k in ros}
    if not cid:
        picked = least_regarded_knight(conn, title_id, state=state, hall_only=False)
        if not picked:
            return None
        cid = picked["cid"]
    elif cid in by_cid and by_cid[cid]["duty"] in ("riding", "captive", "with_lord"):
        return None
    fort_id = seat_fort_of(conn, title_id)
    dest = _fallback_settlement_outside_fort(conn, fort_id)
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
        {"c": cid},
    )
    if dest:
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"c": cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": cid, "l": dest},
        )
    on_leave(
        conn,
        cid,
        new_home=dest,
        strip_roles=True,
        fort_id=fort_id,
        state=state,
        was_knight=True,
    )
    return cid


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def leave_chance(conn, lord_cid, cid, arrears_months=2, op_score=None, traits=None):
    """Deterministic probability (0.0..1.0) that `cid` leaves `lord_cid` when
    wages stand at `arrears_months` (>= 2). Rises with bad opinion of the lord,
    greed traits/temperament, and additional unpaid months."""
    if int(arrears_months or 0) < 2:
        return 0.0
    greed_val = 50
    if conn is not None and cid:
        if op_score is None and lord_cid:
            orow = _one(
                conn,
                "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                "RETURN coalesce(r.score, 0)",
                {"a": cid, "b": lord_cid},
            )
            op_score = int(orow[0] or 0) if orow else 0
        if traits is None:
            # Traits are the soul's visible + hidden lists; greed is the
            # temperament AXIS (temperament.values_of, -100..100), never a
            # column - there is no c.greed (phantom caught in the K1b audit).
            trow = _one(
                conn,
                "MATCH (c:Character {id: $c}) "
                "RETURN c.visible_traits, c.hidden_traits",
                {"c": cid},
            )
            if trow:
                traits = list(trow[0] or []) + list(trow[1] or [])
            try:
                from db import temperament as _temp
                greed_val = 50 + int(_temp.values_of(conn, cid).get("greed", 0)) // 2
            except Exception:
                greed_val = 50
    op = int(op_score or 0)
    tset = set(traits or ())
    arr_term = 0.15 + 0.12 * max(0, int(arrears_months) - 2)
    op_term = max(-0.20, -op / 35.0)
    trait_term = 0.0
    if "Greedy" in tset:
        trait_term += 0.30
    if "Fickle" in tset or "Deceitful" in tset or "Ambitious" in tset:
        trait_term += 0.10
    if "Loyal" in tset:
        trait_term -= 0.25
    if "Generous" in tset or "Content" in tset:
        trait_term -= 0.15
    trait_term += (int(greed_val) - 50) / 250.0
    return round(max(0.0, min(1.0, arr_term + op_term + trait_term)), 4)


def should_leave_unpaid(conn, lord_cid, cid, arrears_months=2, month_key="", op_score=None, traits=None):
    """Keyed, deterministic roll for whether an unpaid knight leaves this month."""
    chance = leave_chance(
        conn, lord_cid, cid,
        arrears_months=arrears_months,
        op_score=op_score,
        traits=traits,
    )
    if chance <= 0.0:
        return False
    if chance >= 1.0:
        return True
    u = _h01(f"leave_unpaid|{lord_cid}|{cid}|{int(arrears_months)}|{month_key}")
    return bool(u < chance)


def _paymaster_store(conn, state, mutate):
    """ONE store for the clean-months count: the finance state's
    `paymaster_clean_months`. A caller holding the month's state passes it
    (and saves it); otherwise it is loaded, changed and saved here. (K1b had a
    second copy on the connection; paymaster_name read the larger of the two,
    so a stain recorded without the state kept the old clean count and
    vanished - the knights_probe let_go/paymaster checks.)"""
    if isinstance(state, dict):
        mutate(state.setdefault("paymaster_clean_months", {}))
        return
    if conn is None:
        return
    st = _load_finance_state(conn)
    if not isinstance(st, dict):
        return
    mutate(st.setdefault("paymaster_clean_months", {}))
    _save_finance_state(conn, st)


def note_paymaster_unpaid(conn, lord_cid, state=None):
    """Reset the clean-months counter when a knight leaves unpaid."""
    if not lord_cid:
        return

    def _reset(book):
        book[lord_cid] = 0
    _paymaster_store(conn, state, _reset)


def note_paymaster_month_paid(conn, lord_cid, state=None):
    """Record a month in which the lord's knights were paid in full."""
    if not lord_cid:
        return

    def _bump(book):
        book[lord_cid] = int(book.get(lord_cid, 0) or 0) + 1
    _paymaster_store(conn, state, _bump)


def leave_unpaid(conn, title_id, cid=None, state=None, day_ord=None):
    """The arrears parting: `cid` leaves the hall with his lance for want of his
    wages, records deed kind `'left_unpaid'`, moves esteem through
    `virtues.judge()`, and lowers sitting knights' opinion of the lord."""
    if conn is None or not title_id:
        return None
    ros = roster(conn, title_id, state=state)
    by_cid = {k["cid"]: k for k in ros}
    if not cid:
        picked = least_regarded_knight(conn, title_id, state=state, hall_only=False)
        if not picked:
            return None
        cid = picked["cid"]
    elif cid in by_cid and by_cid[cid]["duty"] in ("riding", "captive", "with_lord"):
        return None

    from db import lieges
    lord_cid = lieges.holder_of(conn, title_id) or player_id(conn) or ""
    fort_id = seat_fort_of(conn, title_id, holder_cid=lord_cid) or ""
    other_knights = [
        k["cid"] for k in ros
        if k["cid"] != cid and k.get("duty") != "captive"
    ]

    left_cid = desert_one(conn, title_id, cid=cid, state=state)
    if not left_cid:
        return None

    note_paymaster_unpaid(conn, lord_cid, state=state)

    deed_id = None
    if lord_cid:
        try:
            from db import deeds
            from db import finance_engine as fe
            from db import life_deeds
            from db import virtues
            if day_ord is not None and int(day_ord or 0) > 0:
                minute = int(day_ord) * 1440
            else:
                minute = int(deeds._now(conn) or 0)
            existing_n = len(_rows(
                conn,
                "MATCH (c:Character {id: $l})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
                "WHERE d.kind = 'left_unpaid' RETURN d.id ORDER BY d.id",
                {"l": lord_cid},
            ))
            did_arg = f"deed_left_unpaid_{lord_cid}_{left_cid}_{minute}_{existing_n + 1}"
            deed_id = deeds.record(
                conn,
                "left_unpaid",
                lord_cid,
                victim_id=left_cid,
                place_id=fort_id,
                fort_id=fort_id,
                minute=minute,
                facts=["household_knight"],
                text="left a household knight unpaid",
                origin="play",
                ref_id=left_cid,
                crime_key="",
                deed_id=did_arg,
            )
            virtues.judge(
                conn, left_cid, lord_cid,
                (), ("Generous", "Loyal"),
                virtues.W_FIRSTHAND, why="left_unpaid", deed_id=deed_id or "",
            )
            if deed_id:
                deeds.learn(conn, left_cid, deed_id, "saw", minute=minute, feel=False, queue=False)
                knowers = list(other_knights)
                if fort_id:
                    for hcid in life_deeds.household(conn, fort_id):
                        if hcid not in knowers and hcid != left_cid:
                            knowers.append(hcid)
                life_deeds.know(
                    conn, deed_id, knowers, minute,
                    kind="left_unpaid", feel="esteem",
                )
            fe._bump_opinion(conn, left_cid, lord_cid, -15)
            for ok_cid in other_knights:
                fe._bump_opinion(conn, ok_cid, lord_cid, -5)
        except Exception as exc:
            print(f"[knights] leave_unpaid deed skipped: {exc}")

    cdict = getattr(conn, "__dict__", None)
    if isinstance(cdict, dict):
        cdict["_sov_last_left_unpaid_deed"] = deed_id
    return left_cid


def pay_off(conn, title_id, cid=None, state=None, day_ord=None):
    """The steward's wage-cap trim: paid what he is owed from the title chest
    (partial if the chest is short), NO deed, no stain."""
    if conn is None or not title_id:
        return None
    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    left_cid = desert_one(conn, title_id, cid=cid, state=st)
    if left_cid and isinstance(st, dict):
        warr = st.get("wage_arrears")
        if isinstance(warr, dict) and left_cid in warr:
            entry = warr.get(left_cid)
            if isinstance(entry, dict):
                owed = int(entry.get("owed", 0) or 0)
            else:
                owed = int(entry or 0)
            moved = 0
            if owed > 0:
                from db import purse
                moved = int(purse.transfer(
                    conn,
                    (purse.TITLE, title_id),
                    (purse.CHAR, left_cid),
                    owed,
                    "Back wages paid on standing down",
                    partial=True,
                    day_ord=day_ord,
                ) or 0)
            rem = max(0, owed - moved)
            if rem <= 0:
                warr.pop(left_cid, None)
            elif isinstance(entry, dict):
                entry["owed"] = rem
            else:
                warr[left_cid] = rem
        if own_state:
            _save_finance_state(conn, st)
    return left_cid


def paymaster_name(conn, lord_cid):
    """A small int (0 = good name) read from `lord_cid`'s `'left_unpaid'` deeds.
    Recent deeds weigh more, fading over about a year (360 days) and with each
    month paid in full."""
    if conn is None or not lord_cid:
        return 0
    try:
        from db import deeds
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $l})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
            "WHERE d.kind = 'left_unpaid' "
            "RETURN d.id, coalesce(d.minute, 0) ORDER BY d.minute DESC, d.id",
            {"l": lord_cid},
        )
        if not rows:
            return 0
        now_min = int(deeds._now(conn) or 0)
        latest_min = max(int(r[1] or 0) for r in rows)
        if now_min < latest_min:
            now_min = latest_min
        raw = 0
        for _did, d_min in rows:
            age_days = max(0, (now_min - int(d_min or 0)) // 1440)
            if age_days >= 360:
                continue
            if age_days < 120:
                raw += 3
            elif age_days < 240:
                raw += 2
            else:
                raw += 1
        if raw <= 0:
            return 0
        clean = 0
        st = _load_finance_state(conn)
        if isinstance(st, dict):
            clean = int((st.get("paymaster_clean_months") or {}).get(lord_cid, 0) or 0)
        return max(0, int(raw - clean))
    except Exception as exc:
        print(f"[knights] paymaster_name skipped ({lord_cid}): {exc!r}")
        return 0


def paymaster_fee_mult(conn, lord_cid):
    """Fee multiplier (>= 1.0) hedge knights demand from `lord_cid`."""
    bad = paymaster_name(conn, lord_cid)
    return round(1.0 + 0.25 * bad, 4)


def paymaster_refuses(conn, lord_cid, cid_or_seed):
    """Deterministic check for whether a hedge knight or raised man refuses
    service because of `lord_cid`'s bad paymaster name."""
    bad = paymaster_name(conn, lord_cid)
    if bad <= 0:
        return False
    chance = min(0.85, 0.20 * bad)
    return bool(_h01(f"paymaster_refuses|{lord_cid}|{cid_or_seed}") < chance)


def _mint_knights_for_fort(conn, fort_id, count, start_slot=0):
    """Mint `count` Household Knights at `fort_id` through the worldgen mint
    (`_MintBatch` / `_plan_member`), set `home_id` to the keep/fort, and assign
    beds."""
    if conn is None or not fort_id or count <= 0:
        return []
    from db import household_generator as hg
    _ensure_home_col(conn)
    spec = hg.ROLE_CATALOG["household_knight"]
    current_date = hg._game_date(conn)
    religion = hg._fort_religion(conn, fort_id)
    frow = _one(
        conn,
        "MATCH (f:LocationNode {id: $id}) RETURN f.name",
        {"id": fort_id},
    )
    place = hg._place_name(frow[0] if frow and frow[0] else "the Keep")
    batch = hg._MintBatch(conn, fort_id, current_date, religion)
    new_cids = []
    for i in range(int(count)):
        slot = int(start_slot) + i
        rng = random.Random(f"knights_migrate|{fort_id}|{slot}")
        gender = "Male"
        age = rng.randint(*spec["age"])
        name = hg._member_name(rng, "household_knight", spec, gender, place)
        mock = hg._seeded_roll(
            f"{fort_id}|household_knight|mig|{slot}",
            name, age, gender, True, current_date,
        )
        cid = hg._plan_member(
            batch, name, age, gender,
            ["Resident", "Household", spec["title"]],
            True, mock, current_date,
            dynasty=hg._member_house("household_knight", spec, name),
        )
        new_cids.append(cid)
    batch.flush()

    keep_id = keep_of_fort(conn, fort_id)
    target_home = keep_id or fort_id
    for cid in new_cids:
        if keep_id:
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                {"c": cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                "CREATE (c)-[:LOCATED_IN]->(b)",
                {"c": cid, "b": keep_id},
            )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": target_home},
        )
        assign_bed_for(conn, cid, keep_id or fort_id)
    try:
        hg.ensure_station_relations(conn, fort_id, only_cids=new_cids)
    except Exception:
        pass
    try:
        if new_cids and is_player_fort(conn, fort_id):
            pid = player_id(conn)
            if pid:
                for cid in new_cids:
                    hg._mark_acquainted(conn, cid, pid)
    except Exception as exc:
        print(f"[knights] acquaint migrated knights skipped: {exc}")
    return new_cids


def migrate_player(conn, state=None, title_id=None, force=False):
    """Player-only first-load migration between the cached integer `retinue`
    and the knight soul roster:
      - cache `retinue` > total_roster -> mint the difference through the
        worldgen mint (`home_id` set, beds assigned).
      - cache `retinue` < total_roster -> the roster wins and the account says so.
    """
    if conn is None:
        return None
    pid = player_id(conn)
    if not pid:
        return None
    if title_id and not is_player_title(conn, title_id):
        return None
    from db import lieges
    top_tid = lieges.top_title(conn, pid) or title_id
    if not top_tid or not is_player_title(conn, top_tid):
        return None

    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if not isinstance(st, dict):
        return None

    migrated_map = st.get("knights_migrated")
    if not isinstance(migrated_map, dict):
        migrated_map = {}
        st["knights_migrated"] = migrated_map
    if not force and migrated_map.get(top_tid):
        mil_map_existing = st.get("military") or {}
        if title_id and title_id in mil_map_existing:
            return mil_map_existing.get(title_id)
        return mil_map_existing.get(top_tid)

    fort_id = seat_fort_of(conn, top_tid, holder_cid=pid)
    if fort_id:
        backfill_fort_knight_homes(conn, fort_id)

    ros = roster(conn, top_tid, state=st)
    total_roster = len(ros)
    active = [k for k in ros if k["duty"] != "captive"]

    mil_map = st.setdefault("military", {})
    m = mil_map.get(top_tid)
    trow = _one(
        conn,
        "MATCH (t:TitleNode {id: $t}) RETURN t.tier",
        {"t": top_tid},
    )
    tier = (trow[0] if trow and trow[0] else None) or "Count"
    try:
        from db import finance_military as _fmil
        default_ret = _fmil.base_retinue_cap(tier)
    except Exception:
        default_ret = total_roster
    if not isinstance(m, dict):
        m = {
            "retinue": default_ret,
            "drill": "none",
            "walls": 0,
            "patrol": 0,
            "escort": 0,
        }
        mil_map[top_tid] = m

    cached_ret = int(m.get("retinue", default_ret) if m.get("retinue") is not None else default_ret)
    if cached_ret > total_roster and fort_id:
        diff = cached_ret - total_roster
        _mint_knights_for_fort(conn, fort_id, diff, start_slot=total_roster)
        ros = roster(conn, top_tid, state=st)
        total_roster = len(ros)
        active = [k for k in ros if k["duty"] != "captive"]
    elif cached_ret < total_roster:
        m["audit_note"] = (
            f"The roll reckons {total_roster} household "
            f"knight{'s' if total_roster != 1 else ''} in the hall "
            f"(the old roll counted {cached_ret})"
        )
        try:
            from db import finance_sweep
            finance_sweep.push_tiding(
                st,
                f"The steward's book now reckons all {total_roster} "
                f"household knight{'s' if total_roster != 1 else ''} of the hall "
                f"(the old roll counted {cached_ret}).",
            )
        except Exception:
            pass

    # If an existing save had integer patrol/escort counts without cid lists,
    # seed patrol_cids / escort_cids from the available hall knights.
    active_ids = [k["cid"] for k in active]
    if "patrol_cids" not in m and int(m.get("patrol") or 0) > 0:
        want_p = max(0, int(m.get("patrol") or 0))
        m["patrol_cids"] = active_ids[:want_p]
    if "escort_cids" not in m and int(m.get("escort") or 0) > 0:
        want_e = max(0, int(m.get("escort") or 0))
        taken = set(m.get("patrol_cids") or [])
        avail = [c for c in active_ids if c not in taken]
        m["escort_cids"] = avail[:want_e]

    res = sync(conn, st, top_tid)

    migrated_map[top_tid] = True
    if own_state:
        _save_finance_state(conn, st)
    if title_id and title_id != top_tid and title_id in mil_map:
        return mil_map.get(title_id)
    return res


# ---------------------------------------------------------------------------
# Phase K7 — Monthly growth (drill) and age decline for knights at home
# ---------------------------------------------------------------------------

DRILL_GROWTH_P = {
    "none": 0.0,
    "some": 1.0 / 24.0,
    "hard": 1.0 / 12.0,
}
DRILL_CAP = {"knight": 20, "guard": 16, "squire": 16, "company": 14, "player": 18}
AGE_DECLINE_45_54_P = 1.0 / 36.0
AGE_DECLINE_55_PLUS_P = 1.0 / 24.0
PATROL_FIGHT_GROWTH_P = 1.0 / 4.0


def on_patrol_fight_survived(conn, cid, fight_key=""):
    """Hook for K4 patrol fights: when a knight on patrol fights and survives,
    he rolls +1 martial at 1 in 4 (`PATROL_FIGHT_GROWTH_P`), keyed on
    `(cid, fight_key, 'patrol')` and routed through `skills.add_skill`."""
    if conn is None or not cid:
        return None
    from db import skills as _skills
    u = _h01(f"knight_patrol|{cid}|{fight_key}|patrol")
    if u < PATROL_FIGHT_GROWTH_P:
        return _skills.add_skill(conn, cid, "martial", 1, "patrol")
    return _skills.skill_of(conn, cid, "martial")


def _resolve_month_date_and_key(conn, day_ord):
    grow = _one(conn, "MATCH (g:GameState) RETURN g.current_date ORDER BY g.id LIMIT 1")
    game_date = (
        grow[0]
        if (grow and isinstance(grow[0], datetime.date))
        else datetime.date(1066, 9, 15)
    )
    if isinstance(day_ord, datetime.date):
        ref_date = day_ord
        month_key = f"{day_ord.year:04d}-{day_ord.month:02d}-{day_ord.day:02d}"
    elif isinstance(day_ord, int) and not isinstance(day_ord, bool):
        if day_ord >= 300_000:
            try:
                ref_date = datetime.date.fromordinal(int(day_ord))
            except Exception:
                ref_date = game_date
        else:
            ref_date = game_date
        month_key = str(int(day_ord))
    elif day_ord is not None and str(day_ord).strip():
        s_ord = str(day_ord).strip()
        month_key = s_ord
        ref_date = game_date
        try:
            if len(s_ord) == 10 and s_ord[4] == "-" and s_ord[7] == "-":
                ref_date = datetime.date.fromisoformat(s_ord)
        except Exception:
            pass
    else:
        ref_date = game_date
        month_key = f"{ref_date.year:04d}-{ref_date.month:02d}"
    return ref_date, month_key


def knights_growth_month(conn, title_id=None, state=None, day_ord=None):
    """Monthly drill growth and age decline for the player's knights at home
    (`duty == 'hall'`), routed through `skills.add_skill`:
      - DRILL: the military book's drill setting gives +1 martial at 1 in 24
        (`'some'`) or 1 in 12 (`'hard'`), none at `'none'`.
      - AGE: none before 45; from 45 to 54 -1 martial at 1 in 36 a month;
        from 55 -1 martial at 1 in 24 a month.
    Rolls are keyed deterministically on `(cid, month_key, kind)`.
    """
    if conn is None:
        return {"drill": [], "age": []}
    if not title_id:
        title_id = top_title_of(conn)
    if not title_id or not is_player_title(conn, title_id):
        return {"drill": [], "age": []}

    st = state if isinstance(state, dict) else _load_finance_state(conn)
    ros = roster(conn, title_id, state=st)
    hall_knights = [k for k in ros if k.get("duty") == "hall"]

    mil_map = (st.get("military") or {}) if isinstance(st, dict) else {}
    m = mil_map.get(title_id)
    if not isinstance(m, dict):
        top_tid = top_title_of(conn)
        m = mil_map.get(top_tid or "") if top_tid else {}
    drill_mode = str((m or {}).get("drill") or "none").lower()
    drill_p = float(DRILL_GROWTH_P.get(drill_mode, 0.0))

    ref_date, month_key = _resolve_month_date_and_key(conn, day_ord)
    dob_map = {
        r[0]: r[1]
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob ORDER BY c.id",
            {"ids": [k["cid"] for k in hall_knights]},
        )
    } if hall_knights else {}

    from db import skills as _skills
    drilled, aged = [], []
    by_group = {"knights": [], "guards": [], "squires": [], "companies": [], "player": []}
    seen = set()
    for k in hall_knights:
        cid = k["cid"]
        seen.add(cid)
        if drill_p > 0.0:
            u_drill = _h01(f"knight_month|{cid}|{month_key}|drill")
            if u_drill < drill_p:
                new_m = _skills.add_skill(conn, cid, "martial", 1, "drill")
                drilled.append((cid, new_m))
                by_group["knights"].append((cid, new_m))

        dob = dob_map.get(cid)
        age = None
        if isinstance(dob, datetime.date):
            age = (
                ref_date.year
                - dob.year
                - ((ref_date.month, ref_date.day) < (dob.month, dob.day))
            )
        age_p = 0.0
        if age is not None:
            if age >= 55:
                age_p = AGE_DECLINE_55_PLUS_P
            elif age >= 45:
                age_p = AGE_DECLINE_45_54_P
        if age_p > 0.0:
            u_age = _h01(f"knight_month|{cid}|{month_key}|age")
            if u_age < age_p:
                new_m = _skills.add_skill(conn, cid, "martial", -1, "age")
                aged.append((cid, new_m))

    if drill_p > 0.0:
        from db import captain as _cap, war_engine as _we
        pid = player_id(conn)
        fort_id = seat_fort_of(conn, title_id, holder_cid=pid) if pid else None
        at_min = ref_date.toordinal() * 1440 + 720
        captives = _cap._all_captives(conn)
        away_excl = _cap.rank_excluded(_we.away_cids(conn), _cap._with_lord_cids(conn)) | set(patrol_out_map(conn)) | captives
        prow = (_one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                           "WHERE coalesce(c.is_dead, false) = false RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
                if (pid and fort_id and pid not in away_excl) else None)
        p_home = bool(prow and (prow[0] == fort_id or fort_of_node(conn, prow[0]) == fort_id))
        if p_home:
            for cid, _ in by_group["knights"]:
                _skills.learn_skill(conn, pid, cid, "martial", "drill", at_min)

        def _drill_other(cid, grp, cap, learn=False, check_alive=False):
            if not cid or cid in seen or _h01(f"drill_month|{cid}|{month_key}|{grp}") >= drill_p:
                if cid: seen.add(cid)
                return
            seen.add(cid)
            if check_alive:
                ar = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
                if not ar or bool(ar[0]) or cid in captives: return
            if int(_skills.skill_of(conn, cid, "martial")) < cap:
                nm = _skills.add_skill(conn, cid, "martial", 1, "drill")
                drilled.append((cid, nm)); by_group[grp].append((cid, nm))
            if learn and p_home and pid and cid != pid:
                _skills.learn_skill(conn, pid, cid, "martial", "drill", at_min)

        if fort_id:
            homes = list(seat_homes(conn, fort_id))
            for q, p in (("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.home_id IN $n RETURN c.id, c.roles", {"n": homes}),
                         ("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type IN ['Structure', 'Room'] AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles", {"f": fort_id}),
                         ("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND r.type = 'Room' AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles", {"f": fort_id})):
                for rcid, rroles in _rows(conn, q, p):
                    if rcid in seen or rcid in away_excl: continue
                    rl = {str(r).strip().lower() for r in (rroles or ()) if r}
                    if "player" in rl: continue
                    if rl & _cap._GUARD_ROLES: _drill_other(rcid, "guards", DRILL_CAP["guard"], learn=True)
                    elif "squire" in rl: _drill_other(rcid, "squires", DRILL_CAP["squire"], learn=True)
        for comp in (m or {}).get("companies") or ():
            for mcid in (comp.get("member_cids") or ()) if isinstance(comp, dict) else ():
                _drill_other(str(mcid), "companies", DRILL_CAP["company"], check_alive=True)
        if p_home:
            _drill_other(pid, "player", DRILL_CAP["player"])

    return {"drill": drilled, "age": aged, "by_group": by_group}


# ---------------------------------------------------------------------------
# K4 — Patrols ride the county (kind="knight_patrol")
# ---------------------------------------------------------------------------

PATROL_OUT_DAYS = 10
PATROL_REST_DAYS = 4
_PATROL_DAY_MIN = 480


def _current_day_ord_and_min(conn):
    if conn is None:
        return 730000, 480
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if row:
            gd, gt = row[0], int(row[1] or 480)
            if isinstance(gd, datetime.date):
                return gd.toordinal(), gt
            if gd:
                s = str(gd).strip()[:10]
                return datetime.date.fromisoformat(s).toordinal(), gt
    except Exception:
        pass
    return 730000, 480


def _load_journeys_any(conn):
    if conn is None:
        return []
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            js = tick_engine._load_journeys()
            if isinstance(js, list):
                return list(js)
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        if row and row[0]:
            js = json.loads(row[0])
            if isinstance(js, list):
                return js
    except Exception:
        pass
    return []


def _save_journeys_any(conn, journeys):
    if conn is None or not isinstance(journeys, list):
        return
    saved_via_te = False
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            tick_engine._save_journeys(journeys)
            saved_via_te = True
    except Exception:
        saved_via_te = False
    if not saved_via_te:
        try:
            conn.execute(
                "MATCH (g:GameState) SET g.journeys = $j",
                {"j": json.dumps(journeys)},
            )
        except Exception:
            pass
        try:
            import tick_engine
            if getattr(tick_engine, "_journeys_cache", None) is not None and getattr(tick_engine, "_conn", None) is conn:
                tick_engine._journeys_cache = list(journeys)
        except Exception:
            pass


def patrol_out_map(conn):
    """Return `{cid: journey_dict}` for every knight currently out on an active
    `kind == 'knight_patrol'` v2 journey."""
    out = {}
    if conn is None:
        return out
    for j in _load_journeys_any(conn):
        if not isinstance(j, dict) or j.get("v") != 2 or j.get("dissolved"):
            continue
        if j.get("kind") != "knight_patrol":
            continue
        leader = j.get("char_id") or (j.get("party") or {}).get("leader")
        if leader:
            out[str(leader)] = j
        for kcid in (j.get("party") or {}).get("knights") or ():
            if kcid:
                out[str(kcid)] = j
    return out


def county_of_location(conn, loc_id):
    """Walk `CONTAINS` upward (up to 6 hops, never `*0..`) to find the owning
    County `LocationNode` id, or `''`."""
    if conn is None or not loc_id:
        return ""
    cur = str(loc_id)
    for _ in range(6):
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN l.type",
            {"id": cur},
        )
        if not row:
            break
        if row[0] == "County":
            return cur
        prow = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        if not prow or not prow[0] or prow[0] == cur:
            break
        cur = prow[0]
    return ""


def patrol_county_of(conn, cid, title_id=None, county_id=None, state=None, fort_id=None):
    """Resolve the County `LocationNode` id that `cid` patrols."""
    if conn is None:
        return str(county_id or "")
    if county_id:
        co = county_of_location(conn, county_id)
        if co:
            return co
        trow = _one(
            conn,
            "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"t": str(county_id)},
        )
        if trow and trow[0]:
            co = county_of_location(conn, trow[0])
            if co:
                return co
    st = state if isinstance(state, dict) else _load_finance_state(conn)
    if isinstance(st, dict):
        top_tid = title_id or top_title_of(conn)
        mil = ((st.get("military") or {}).get(top_tid or "") or {})
        pc_map = mil.get("patrol_counties") if isinstance(mil, dict) else None
        if isinstance(pc_map, dict) and pc_map.get(cid):
            co = county_of_location(conn, pc_map[cid])
            if co:
                return co
    if title_id:
        trow = _one(
            conn,
            "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN t.tier, l.id ORDER BY l.id LIMIT 1",
            {"t": str(title_id)},
        )
        if trow and trow[1]:
            co = county_of_location(conn, trow[1])
            if co:
                return co
    if not fort_id and cid:
        hrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
            {"c": cid},
        )
        if hrow and hrow[0]:
            fort_id = fort_of_node(conn, hrow[0]) or hrow[0]
    if fort_id:
        co = county_of_location(conn, fort_id)
        if co:
            return co
    return ""


def _county_waypoints(conn, county_id, fort_id):
    """Return ordered list of `{'id', 'name', 'x', 'y'}` settlements/villages in
    `county_id` (excluding `fort_id`). Falls back to nearest settlements if a
    county has none."""
    wps = []
    if conn is not None and county_id:
        for sid, sname, sx, sy in _rows(
            conn,
            "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village', 'Town', 'City'] "
            "  AND s.id <> $fort "
            "RETURN s.id, coalesce(s.name, s.id), coalesce(s.x, 0.0), coalesce(s.y, 0.0) "
            "ORDER BY s.id",
            {"co": county_id, "fort": str(fort_id or "")},
        ):
            wps.append({
                "id": sid,
                "name": sname or sid,
                "x": float(sx or 0.0),
                "y": float(sy or 0.0),
            })
    if not wps and conn is not None:
        for sid, sname, sx, sy in _rows(
            conn,
            "MATCH (s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village', 'Town', 'City'] "
            "  AND s.id <> $fort "
            "RETURN s.id, coalesce(s.name, s.id), coalesce(s.x, 0.0), coalesce(s.y, 0.0) "
            "ORDER BY s.id LIMIT 5",
            {"fort": str(fort_id or "")},
        ):
            wps.append({
                "id": sid,
                "name": sname or sid,
                "x": float(sx or 0.0),
                "y": float(sy or 0.0),
            })
    return wps


def _patrol_route_engine(conn):
    if conn is None:
        return None
    try:
        from db import noble_travel
        if getattr(noble_travel, "_engine", None) is not None and getattr(noble_travel, "_conn", None) is conn:
            return noble_travel._engine
    except Exception:
        pass
    cached = conn.__dict__.get("_sov_patrol_route_engine")
    if cached is not None:
        return cached
    try:
        from db.travel_routing import RouteEngine
        eng = RouteEngine(conn)
        conn.__dict__["_sov_patrol_route_engine"] = eng
        return eng
    except Exception:
        return None


def _node_xy(conn, loc_id):
    if conn is None or not loc_id:
        return [0.0, 0.0]
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.x, 0.0), coalesce(l.y, 0.0)",
        {"id": loc_id},
    )
    if row:
        return [float(row[0] or 0.0), float(row[1] or 0.0)]
    return [0.0, 0.0]


def _build_patrol_itinerary(conn, fort_id, county_id, waypoints, round_no=0, g_time=480):
    """Build a ~10-day (`PATROL_OUT_DAYS`) loop itinerary starting at `fort_id`,
    cycling through `waypoints` (the county's settlements/villages), and
    returning to `fort_id`."""
    import math
    wps = list(waypoints or [])
    if wps and round_no > 0:
        shift = int(round_no) % len(wps)
        wps = wps[shift:] + wps[:shift]

    fort_xy = _node_xy(conn, fort_id)
    path = []
    eng = _patrol_route_engine(conn)
    if eng is not None and wps:
        try:
            from db.travel_model import merge_via_routes
            seq = [fort_id]
            for i in range(max(len(wps), PATROL_OUT_DAYS)):
                seq.append(wps[i % len(wps)]["id"])
                if len(seq) >= len(wps) + 1 and i >= 2:
                    break
            seq.append(fort_id)
            acc = None
            for a, b in zip(seq[:-1], seq[1:]):
                if a == b:
                    continue
                seg = eng.get_route_between(a, b, mode="mounted")
                if not seg or not seg.get("success"):
                    continue
                acc = seg if acc is None else (merge_via_routes(acc, seg) or acc)
            if acc is not None:
                ow = next(
                    (s for s in acc.get("segments", [])
                     if str(s.get("type", "")).startswith("overworld")),
                    None,
                )
                if ow and len(ow.get("path_points") or []) >= 2:
                    path = [[float(p[0]), float(p[1])] for p in ow["path_points"]]
        except Exception:
            path = []

    if len(path) < 2:
        pts = [fort_xy]
        for i in range(max(1, len(wps))):
            if wps:
                w = wps[i % len(wps)]
                wx, wy = float(w["x"]), float(w["y"])
                if math.hypot(wx - pts[-1][0], wy - pts[-1][1]) < 1e-3:
                    wx += 12.0 * (i + 1)
                    wy += 8.0 * (i + 1)
                pts.append([wx, wy])
            else:
                pts.append([fort_xy[0] + 25.0, fort_xy[1] + 15.0])
        pts.append(list(fort_xy))
        path = pts

    if path[-1][0] != path[0][0] or path[-1][1] != path[0][1]:
        path.append(list(path[0]))

    n_legs = PATROL_OUT_DAYS
    total_min = n_legs * _PATROL_DAY_MIN
    legs = []
    for idx in range(n_legs):
        m0 = float(idx * _PATROL_DAY_MIN)
        m1 = float((idx + 1) * _PATROL_DAY_MIN)
        f0 = round(idx / float(n_legs), 5)
        f1 = round((idx + 1) / float(n_legs), 5)
        wp = wps[idx % len(wps)] if wps else {"id": fort_id, "name": "the county road"}
        wp_next = wps[(idx + 1) % len(wps)] if wps else wp
        if idx == n_legs - 1:
            stop = {"type": "arrive"}
            edge_pair = [wp["id"], fort_id]
        else:
            stop = {
                "type": "settlement",
                "id": wp["id"],
                "name": wp["name"],
                "detour_min": 0,
            }
            edge_pair = [fort_id if idx == 0 else wp["id"], wp_next["id"]]
        legs.append({
            "leg": idx + 1,
            "m0": m0,
            "m1": m1,
            "f0": f0,
            "f1": f1,
            "road_kind": "road",
            "county_id": str(county_id or ""),
            "edges": [edge_pair],
            "stop": stop,
            "alternatives": [],
        })
    return {
        "path": path,
        "legs": legs,
        "riding_minutes": total_min,
    }


def _drop_live_location(cid):
    if not cid:
        return
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict):
            locs.pop(cid, None)
    except Exception:
        pass


def _set_live_location(cid, loc_id):
    if not cid or not loc_id:
        return
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict):
            locs[cid] = loc_id
    except Exception:
        pass


def start_patrol(conn, cid, title_id=None, county_id=None, state=None, day_ord=None):
    """Launch a `kind='knight_patrol'` circuit for `cid` over the settlements /
    villages of the county he patrols (~10 days out, with his lance and squire).
    Severs `LOCATED_IN` while he is on the road without touching `SLEEPS_AT`."""
    if conn is None or not cid:
        return None
    _ensure_home_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.name, c.roles, coalesce(c.home_id, ''), coalesce(c.is_dead, false)",
        {"c": cid},
    )
    if not row or bool(row[3]):
        return None
    name, roles, home_id = row[0] or "Sir Knight", list(row[1] or []), row[2] or ""
    if "Household Knight" not in roles:
        return None
    if _captive_cids(conn, [cid]) or cid in _riding_cids(conn) or cid in _with_lord_cids(conn):
        return None

    existing_map = patrol_out_map(conn)
    if cid in existing_map:
        ej = existing_map[cid]
        if ej.get("recalled"):
            ej["recalled"] = False
            ej["patrol_state"] = "out"
            js = _load_journeys_any(conn)
            for j in js:
                if j.get("trip_id") == ej.get("trip_id"):
                    j["recalled"] = False
                    j["patrol_state"] = "out"
            _save_journeys_any(conn, js)
        return ej

    pid = player_id(conn)
    if not title_id:
        title_id = top_title_of(conn, pid)
    fort_id = (fort_of_node(conn, home_id) if home_id else None) or seat_fort_of(conn, title_id, holder_cid=pid)
    if not fort_id:
        return None
    keep_id = keep_of_fort(conn, fort_id) or fort_id
    patrol_co = patrol_county_of(
        conn, cid, title_id=title_id, county_id=county_id, state=state, fort_id=fort_id
    )


    cur_day, g_time = _current_day_ord_and_min(conn)
    if day_ord is not None:
        try:
            cur_day = int(day_ord)
        except (TypeError, ValueError):
            pass

    st = state if isinstance(state, dict) else _load_finance_state(conn)
    round_no = 0
    if isinstance(st, dict) and title_id:
        mil = (st.get("military") or {}).get(title_id) or {}
        if isinstance(mil, dict):
            round_no = int((mil.get("patrol_rounds") or {}).get(cid, 0) or 0)

    wps = _county_waypoints(conn, patrol_co, fort_id)
    itin = _build_patrol_itinerary(
        conn, fort_id, patrol_co, wps, round_no=round_no, g_time=g_time
    )

    squire_cid = squire_of(conn, cid)
    l_men = lance_men(conn, cid)
    party = {
        "leader": cid,
        "companions": [squire_cid] if squire_cid else [],
        "knights": [cid],
        "guards": [],
        "wounded": [],
        "carriage": False,
        "lance_men": int(l_men),
    }
    size = 1 + (1 if squire_cid else 0)
    legs = itin["legs"]
    trip_id = f"trip_patrol_{cid[:10]}_{cur_day}_{round_no}"
    j = {
        "char_id": cid,
        "char_name": name,
        "from": fort_id,
        "to": fort_id,
        "home_keep": keep_id,
        "home_fort": fort_id,
        "county_id": patrol_co or "",
        "waypoints": [w["id"] for w in wps],
        "waypoint_names": [w["name"] for w in wps],
        "path": itin["path"],
        "minutes_total": int(itin["riding_minutes"]),
        "minutes_done": 0,
        "is_player": False,
        "v": 2,
        "kind": "knight_patrol",
        "public": True,
        "trip_id": trip_id,
        "mode": "horse",
        "tier": 2,
        "party": party,
        "provisions": size * max(12, len(legs) + 2),
        "provision_cap": size * max(12, len(legs) + 2),
        "itinerary": legs,
        "borders": [],
        "tolls": [],
        "leg_index": 0,
        "state": "riding",
        "patrol_state": "out",
        "recalled": False,
        "returning_early": False,
        "bandit_fights": [],
        "auto": True,
        "pending_event": None,
        "delay_min": 0,
        "resolved": [],
        "visit": None,
        "spawn_day": int(cur_day),
    }

    for member_cid in ([cid] + ([squire_cid] if squire_cid else [])):
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": member_cid},
        )
        _drop_live_location(member_cid)

    js = _load_journeys_any(conn)
    js = [
        x for x in js
        if not (x.get("kind") == "knight_patrol" and x.get("char_id") == cid)
    ]
    js.append(j)
    _save_journeys_any(conn, js)
    return j


def turn_patrol_home(conn, j, reason="recalled"):
    """Turn an active `knight_patrol` journey back toward its home keep over days
    (never teleporting). Mutates `j` in place and persists if `conn` is given."""
    if not isinstance(j, dict) or j.get("kind") != "knight_patrol":
        return j
    from db.travel_model import _cum_distances, _point_at_fraction
    from db.journey_runtime import party_frac

    md = float(j.get("minutes_done", 0) or 0.0)
    legs = list(j.get("itinerary") or [])
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0))) if legs else 0
    ridden_days = int(md // _PATROL_DAY_MIN)
    return_days = max(2, min(4, ridden_days if ridden_days >= 2 else 2))

    cur_frac = party_frac(j)
    old_path = [[float(p[0]), float(p[1])] for p in (j.get("path") or [])]
    if len(old_path) >= 2:
        cum = _cum_distances(old_path)
        cur_pt = list(_point_at_fraction(old_path, cum, cur_frac))
        home_pt = list(old_path[0])
        if abs(cur_pt[0] - home_pt[0]) < 1e-4 and abs(cur_pt[1] - home_pt[1]) < 1e-4:
            mid_pt = list(old_path[min(1, len(old_path) - 1)])
            new_path = [home_pt, mid_pt, home_pt]
        else:
            new_path = [home_pt, cur_pt, home_pt]
        cur_f = 0.5
    else:
        new_path = old_path
        cur_f = cur_frac

    kept = []
    if legs:
        for k_i in range(idx):
            kept.append(dict(legs[k_i]))
        cur_leg = dict(legs[idx])
        cur_leg["m1"] = round(md, 1)
        cur_leg["f1"] = round(cur_f, 5)
        cur_leg["stop"] = {
            "type": "camp",
            "name": "the county road",
            "detour_min": 0,
        }
        kept.append(cur_leg)

    base_leg_no = len(kept)
    fort_id = j.get("home_fort") or j.get("to") or ""
    county_id = j.get("county_id") or ""
    ahead = []
    for r_i in range(return_days):
        m0 = round(md + r_i * _PATROL_DAY_MIN, 1)
        m1 = round(md + (r_i + 1) * _PATROL_DAY_MIN, 1)
        f0 = round(cur_f + (1.0 - cur_f) * (r_i / float(return_days)), 5)
        f1 = round(cur_f + (1.0 - cur_f) * ((r_i + 1) / float(return_days)), 5)
        stop = (
            {"type": "arrive"}
            if r_i == return_days - 1
            else {"type": "camp", "name": "the homeward road", "detour_min": 0}
        )
        ahead.append({
            "leg": base_leg_no + r_i + 1,
            "m0": m0,
            "m1": m1,
            "f0": f0,
            "f1": f1,
            "road_kind": "road",
            "county_id": county_id,
            "edges": [[fort_id, fort_id]] if fort_id else [],
            "stop": stop,
            "alternatives": [],
        })

    if kept:
        # Advance leg_index onto the first homebound leg so the party rides
        # homeward immediately without stopping for an extra camp at `md`.
        j["itinerary"] = kept + ahead
        j["leg_index"] = len(kept)
    else:
        j["itinerary"] = ahead
        j["leg_index"] = 0

    j["path"] = new_path
    j["minutes_done"] = round(md, 1)
    j["minutes_total"] = int(round(ahead[-1]["m1"]))
    j["returning_early"] = True
    j["return_reason"] = str(reason or "recalled")
    if reason == "recalled":
        j["recalled"] = True
        j["patrol_state"] = "recalled"

    if conn is not None:
        js = _load_journeys_any(conn)
        updated = False
        for idx_j, item in enumerate(js):
            if item.get("trip_id") == j.get("trip_id") or (
                item.get("kind") == "knight_patrol" and item.get("char_id") == j.get("char_id")
            ):
                js[idx_j] = j
                updated = True
        if updated:
            _save_journeys_any(conn, js)
    return j


def recall_patrol(conn, cid, state=None, title_id=None):
    """Mark an out-on-patrol knight as recalled: he does NOT teleport home; he
    gets a `'recalled'` state, turns homeward over days, and becomes `'hall'`
    when he arrives."""
    if conn is None or not cid:
        return False
    p_map = patrol_out_map(conn)
    j = p_map.get(cid)
    if j is None:
        return False
    turn_patrol_home(conn, j, reason="recalled")
    own_state = state is None
    st = _load_finance_state(conn) if own_state else state
    if isinstance(st, dict):
        top_tid = title_id or top_title_of(conn)
        if top_tid:
            mil = (st.setdefault("military", {})).setdefault(top_tid, {})
            rec = list(mil.get("recalled_cids") or [])
            if cid not in rec:
                rec.append(cid)
            mil["recalled_cids"] = rec
            pat = list(mil.get("patrol_cids") or [])
            if cid not in pat:
                pat.append(cid)
            mil["patrol_cids"] = pat
            if own_state:
                _save_finance_state(conn, st)
    return True


def cancel_unstarted_patrol(conn, cid):
    """Cancel a `knight_patrol` journey that has not moved yet (`minutes_done == 0`),
    restoring `LOCATED_IN` to the knight's keep immediately."""
    if conn is None or not cid:
        return False
    js = _load_journeys_any(conn)
    target = None
    keep = []
    for j in js:
        if j.get("kind") == "knight_patrol" and j.get("char_id") == cid:
            target = j
        else:
            keep.append(j)
    if target is None:
        return False
    _save_journeys_any(conn, keep)
    fort_id = target.get("home_fort") or target.get("to") or ""
    dest = target.get("home_keep") or (keep_of_fort(conn, fort_id) if fort_id else "") or fort_id
    if dest:
        from db.journey_runtime import party_cids
        for mcid in party_cids(target):
            conn.execute(
                "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                {"id": mcid},
            )
            conn.execute(
                "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"id": mcid, "lid": dest},
            )
            _set_live_location(mcid, dest)
    return True


def on_patrol_arrival(conn, j, events=None, day_ord=None, set_room=None):
    """Arrival handler for `kind='knight_patrol'`: returns the knight (and his
    squire, if any) to his own keep (`LOCATED_IN` his home keep structure)
    WITHOUT `noble_visits` and WITHOUT `_rebed` — his bed (`SLEEPS_AT`) is
    untouched while he is away and on his return."""
    if conn is None or not isinstance(j, dict):
        return
    if j.get("_patrol_arrived"):
        return
    j["_patrol_arrived"] = True

    cid = str(j.get("char_id") or (j.get("party") or {}).get("leader") or "")
    fort_id = str(j.get("home_fort") or j.get("to") or "")
    if not fort_id and cid:
        hrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
            {"c": cid},
        )
        if hrow and hrow[0]:
            fort_id = fort_of_node(conn, hrow[0]) or hrow[0]
    keep_id = (
        str(j.get("home_keep") or "")
        or (keep_of_fort(conn, fort_id) if fort_id else "")
        or fort_id
    )

    from db.journey_runtime import party_cids
    for mcid in party_cids(j):
        if not mcid or not keep_id:
            continue
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": mcid},
        )
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": mcid, "lid": keep_id},
        )
        if set_room is not None:
            try:
                set_room(mcid, keep_id)
            except Exception:
                pass
        _set_live_location(mcid, keep_id)

    for wcid in (j.get("party") or {}).get("wounded", []) or []:
        try:
            conn.execute(
                "MATCH (c:Character {id: $id}) "
                "SET c.health = CASE WHEN c.health - 25 < 15 THEN 15 ELSE c.health - 25 END",
                {"id": wcid},
            )
            from db import conditions
            _cur_day = day_ord
            if _cur_day is None:
                _cur_day, _gt = _current_day_ord_and_min(conn)
            else:
                _, _gt = _current_day_ord_and_min(conn)
            now_min = int(_cur_day) * 1440 + int(_gt)
            conditions.add(conn, wcid, "wound", 3, now_min, source="fight",
                           detail="patrol clash wound", hp_cost=0)
        except Exception:
            pass

    js = _load_journeys_any(conn)
    rem = [
        x for x in js
        if x.get("trip_id") != j.get("trip_id")
        and not (x.get("kind") == "knight_patrol" and x.get("char_id") == cid)
    ]
    if len(rem) != len(js):
        _save_journeys_any(conn, rem)

    cur_day = day_ord
    if cur_day is None:
        cur_day, _ = _current_day_ord_and_min(conn)
    cur_day = int(cur_day)

    st = _load_finance_state(conn)
    top_tid = top_title_of(conn)
    try:
        from db import council_inspections as _ci_pat
        _ci_pat.record_patrol_debrief(conn, j, cur_day, st=st if (isinstance(st, dict) and top_tid) else None)
    except Exception as exc: print(f"[knights] patrol debrief skipped: {exc}")
    if isinstance(st, dict) and top_tid:
        mil = (st.setdefault("military", {})).setdefault(top_tid, {})
        rec_list = list(mil.get("recalled_cids") or [])
        pat_list = list(mil.get("patrol_cids") or [])
        was_recalled = bool(j.get("recalled")) or (cid in rec_list) or (cid not in pat_list)
        if cid in rec_list:
            rec_list = [x for x in rec_list if x != cid]
        if rec_list:
            mil["recalled_cids"] = rec_list
        else:
            mil.pop("recalled_cids", None)

        if was_recalled:
            mil["patrol_cids"] = [x for x in pat_list if x != cid]
            rest_map = mil.get("patrol_rest_until")
            if isinstance(rest_map, dict):
                rest_map.pop(cid, None)
        else:
            rest_map = mil.setdefault("patrol_rest_until", {})
            rest_map[cid] = int(cur_day) + PATROL_REST_DAYS
            rounds_map = mil.setdefault("patrol_rounds", {})
            rounds_map[cid] = int(rounds_map.get(cid, 0) or 0) + 1

        sync(conn, st, top_tid)
        _save_finance_state(conn, st)

    # (no "rides back into the keep" toast: a patrol's return is not the
    # lord's perception - 2026-10-27)


def advance_patrols(conn, minutes=1440, events=None, day_ord=None):
    """Step all active `knight_patrol` journeys by `minutes` of wall time using
    `journey_runtime.advance_party`, running `on_patrol_arrival` when a circuit
    completes."""
    if conn is None:
        return []
    from db import journey_runtime
    evs = events if isinstance(events, list) else []
    cur_day, g_time = _current_day_ord_and_min(conn)
    if day_ord is not None:
        cur_day = int(day_ord)
    clock_end = (int(g_time) + int(minutes)) % 1440
    js = _load_journeys_any(conn)
    keep = []
    arrived = []
    changed = False
    for j in js:
        if j.get("v") == 2 and j.get("kind") == "knight_patrol" and not j.get("dissolved"):
            changed = True
            status = journey_runtime.advance_party(
                j, minutes, evs, clock_end, conn=conn
            )
            if status == "dissolved" or j.get("dissolved"):
                continue
            if status == "arrived":
                arrived.append(j)
                continue
        keep.append(j)
    if changed:
        _save_journeys_any(conn, keep)
    for aj in arrived:
        on_patrol_arrival(conn, aj, events=evs, day_ord=cur_day)
    return arrived


def patrol_daily_pass(conn, day_ord=None, events=None):
    """Daily pass for knight patrols: after a knight's 4-day rest at home
    (`PATROL_REST_DAYS`), send him out on his next circuit while the patrol
    assignment stands."""
    if conn is None:
        return []
    st = _load_finance_state(conn)
    if not isinstance(st, dict):
        return []
    mil_all = st.get("military") or {}
    if not isinstance(mil_all, dict) or not any(
            isinstance(v, dict) and v.get("patrol_cids") for v in mil_all.values()):
        return []
    top_tid = top_title_of(conn)
    if not top_tid:
        return []
    mil = mil_all.get(top_tid) or {}
    if not isinstance(mil, dict):
        return []

    pat_cids = list(mil.get("patrol_cids") or [])
    if not pat_cids:
        return []
    if day_ord is not None:
        try:
            cur_day = int(day_ord)
        except (TypeError, ValueError):
            cur_day, _ = _current_day_ord_and_min(conn)
    else:
        cur_day, _ = _current_day_ord_and_min(conn)
    rec_cids = set(mil.get("recalled_cids") or [])
    rest_map = mil.get("patrol_rest_until") or {}
    co_map = mil.get("patrol_counties") or {}
    out_map = patrol_out_map(conn)

    launched = []
    for cid in pat_cids:
        if not cid or cid in rec_cids or cid in out_map:
            continue
        rest_until = int(rest_map.get(cid, 0) or 0)
        if cur_day < rest_until:
            continue
        j = start_patrol(
            conn,
            cid,
            title_id=top_tid,
            county_id=co_map.get(cid),
            state=st,
            day_ord=cur_day,
        )
        if j is not None:
            launched.append(j)
    return launched


