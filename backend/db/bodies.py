"""
Bodies and burial (Combat & Injuries Overhaul — Epic B, Phase B4).

A soul who dies in a room in the player's live scope leaves a physical body
there (`(Character)-[:LIES_IN {state, since_min, place}]->(LocationNode)`).
`LOCATED_IN` is still severed by `death_engine.kill` so none of the live-world
`LOCATED_IN` readers see a corpse as a living occupant.

Lifecycle of `LIES_IN.state`:
  * `'fallen'` — where the soul fell; worn garments and satchel items stay
    on `OWNS_ITEM` so `arms.loot_list` / `arms.loot_take` can inspect or take
    them.
  * `'bier'`   — after 60 minutes, `carry_pass` orders 1-2 living servants to
    the body and moves the `LIES_IN` edge to the fort's chapel Sanctuary
    (`chapel_room(conn, fort_id)`, or the keep's chapel room when the grounds
    chapel lot is not materialized). If the fort has no servants (or is off
    the player's live scope), the body moves to the bier at the 60-minute
    mark directly.
  * `'buried'` — when the `funeral_beat` completes (`bury`), `state` becomes
    `'buried'` with `place` set to `'crypt'` (nobles of the ruling house) or
    `'churchyard'` (commoners). Worn garments still owned by the dead are
    deleted (looted ones belong to their looter and survive) and remaining
    satchel items pass to the heir.
"""
import json
import math
import zlib


_COLUMN_ROOM_ID = "loc_travel_column_room"
_CAMP_ROOM_ID = "loc_travel_camp_room"
_DECK_ROOM_ID = "loc_travel_deck_room"
TRANSIENT_STOP_ROOMS = (_CAMP_ROOM_ID, _DECK_ROOM_ID)
_TRANSIENT_ROOMS = frozenset({_CAMP_ROOM_ID, _DECK_ROOM_ID, _COLUMN_ROOM_ID})
_OUTDOOR_TYPES = frozenset({"Settlement", "Village", "Fortification", "Hamlet"})


def _h01(key: str) -> float:
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def _has_lies_in(conn) -> bool:
    """Read-only check for `LIES_IN` existence (never runs DDL; safe on R1 reads)."""
    if conn is None:
        return False
    if conn.__dict__.get("_sov_ddl_bodies") or conn.__dict__.get("_sov_has_lies_in"):
        return True
    try:
        from db import outfit_store
        if outfit_store.has_table(conn, "LIES_IN"):
            conn.__dict__["_sov_has_lies_in"] = True
            return True
    except Exception:
        pass
    return False


def _parse_spot(place: str):
    if not place or not str(place).startswith("spot:"):
        return None
    try:
        xs, zs = str(place)[5:].split(",", 1)
        x, z = float(xs), float(zs)
        if math.isnan(x) or math.isnan(z) or math.isinf(x) or math.isinf(z):
            return None
        return (x, z)
    except Exception:
        return None


def _open_plaza_settlement(conn, node_id: str) -> str | None:
    """Parent Settlement/Village when `node_id` is an open-air town plaza Room
    (e.g. Market Ground, never a Fish Market or keep courtyard/lodge). Reads
    directly from `conn` so offline probes work when `move_engine._conn` is None."""
    if not conn or not node_id:
        return None
    row = _one(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode {id: $id}) "
        "WHERE r.type = 'Room' AND s.type = 'Structure' "
        "AND p.type IN ['Settlement', 'Village'] "
        "RETURN coalesce(r.blob, ''), coalesce(s.name, ''), "
        "coalesce(s.blob, ''), p.id ORDER BY p.id LIMIT 1",
        {"id": str(node_id)},
    )
    if not row:
        return None
    raw_rb, s_name, raw_sb, p_id = row
    try:
        r_blob = json.loads(raw_rb) if raw_rb else {}
    except Exception:
        r_blob = {}
    if not isinstance(r_blob, dict):
        return None
    try:
        import move_engine
        tt = move_engine.grounds_target_types(
            r_blob, struct_blob=raw_sb or None, struct_name=s_name or None)
        if tt and "Settlement" in tt:
            return str(p_id)
    except Exception:
        pass
    return None


def outdoor_scope_nodes(conn, node_id: str) -> list[str]:
    """Outdoor LocationNode ids visible as one live outdoor ground with `node_id`
    (the node itself, its place, any joined castle-town / bailey via castle_link,
    and an estate fort's hamlet via earshot._hamlet_id). Returns [] for an indoor Room."""
    if not conn or not node_id:
        return []
    nid = str(node_id)
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')", {"id": nid})
    if not row:
        return []
    ltype = row[0] or ""
    from db import location_chain
    base = None
    if ltype in _OUTDOOR_TYPES:
        base = location_chain.place_of_location(conn, nid) or nid
    elif ltype == "Room":
        base = _open_plaza_settlement(conn, nid)
    if not base:
        return []
    out: list[str] = []

    def _add(x):
        if x and str(x) not in out:
            out.append(str(x))

    _add(nid)
    _add(base)
    fort_for_hamlet = base if ltype == "Fortification" else None
    try:
        from db import generate_on_demand as _god
        link = _god.castle_link(conn, base)
        if isinstance(link, dict):
            _add(link.get("town_id"))
            _add(link.get("fort_id"))
            if link.get("estate") and link.get("fort_id"):
                fort_for_hamlet = str(link["fort_id"])
    except Exception:
        pass
    if fort_for_hamlet:
        try:
            from db import earshot as _ear
            _add(_ear._hamlet_id(fort_for_hamlet))
        except Exception:
            pass
    return out


def lay_target(conn, cand_node, player_node, needs_live, is_player_death, locations):
    """Decide which LocationNode id (if any) receives a dead soul's `LIES_IN` body
    (on-foot P2.1a, R9, G#6):
      - `COLUMN_ROOM_ID` NEVER lays (left on the road).
      - A Room keeps today's rule (needs_live, player's own death, or player's room);
        CAMP and DECK rooms follow the Room rule.
      - An OUTDOOR node (Settlement, Village, Fortification, Hamlet) lays ONLY for
        the lord's own death, or when inside the lord's LIVE outdoor scope (his node,
        or the same place's street / drawn bailey / hamlet). `needs_live` alone
        never lays outdoors."""
    if not conn or not cand_node:
        return None
    cand = str(cand_node)
    if cand == _COLUMN_ROOM_ID:
        return None
    lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')", {"id": cand})
    if not lrow:
        return None
    ltype = lrow[0] or ""
    pnode = str(player_node) if player_node else ""
    if ltype == "Room":
        plaza_town = _open_plaza_settlement(conn, cand)
        if plaza_town:
            cand = plaza_town
            ltype = "Settlement"
    if ltype == "Room":
        if needs_live or is_player_death or (pnode and cand == pnode):
            return cand
        return None
    if ltype in _OUTDOOR_TYPES:
        if is_player_death:
            return cand
        if not pnode:
            return None
        if cand == pnode:
            return cand
        scope = outdoor_scope_nodes(conn, pnode)
        if not scope:
            return None
        if cand in scope:
            return cand
        from db import location_chain
        cplace = location_chain.place_of_location(conn, cand)
        if cplace and (cplace in scope or any(location_chain.one_ground(cplace, s) for s in scope)):
            return cand
        return None
    return None


def _finite_xz(x, z) -> bool:
    for v in (x, z):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            return False
    return True


def _pose_xz(conn, target_cid: str, scope_nodes: list[str]):
    if not conn or not target_cid:
        return None
    try:
        from db import pose_store as _ps
        pose = _ps.get_pose(conn, target_cid) or {}
    except Exception:
        return None
    x, z = pose.get("x"), pose.get("z")
    # (w2+3 review carbon-N01) a bool is an int to isinstance, and a NaN/inf spot lays a body nowhere
    if not _finite_xz(x, z):
        return None
    ref = pose.get("ref")
    if scope_nodes and (not ref or str(ref) not in scope_nodes):
        return None
    return (round(float(x), 2), round(float(z), 2))


def _lord_outdoor_xz(conn, player_cid: str, scope_nodes: list[str]):
    return _pose_xz(conn, player_cid, scope_nodes)


def _room_ring(conn, room_id: str) -> list[tuple[float, float]]:
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.polygon, '')",
        {"id": str(room_id)},
    )
    if not row or not row[0]:
        return []
    try:
        poly = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    except Exception:
        return []
    if not isinstance(poly, list) or not poly:
        return []
    # Rooms store either [[x, z], ...] or [[[x, z], ...], ...].
    ring = poly[0] if isinstance(poly[0], list) and poly[0] and isinstance(poly[0][0], (list, tuple)) else poly
    pts: list[tuple[float, float]] = []
    for p in ring:
        if isinstance(p, (list, tuple)) and len(p) >= 2 and _finite_xz(p[0], p[1]):
            pts.append((float(p[0]), float(p[1])))
    return pts if len(pts) >= 3 else []


def _point_in_ring(x: float, z: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, zi = ring[i]
        xj, zj = ring[j]
        if ((zi > z) != (zj > z)) and (x < (xj - xi) * (z - zi) / ((zj - zi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _in_lord_fight(conn, cid: str, player_cid: str, room_id: str | None = None) -> bool:
    try:
        from db import fight as _fight
        st = _fight.current(conn)
        if not st or st.get("ended"):
            return False
        if room_id and st.get("room_id") and str(st.get("room_id")) != str(room_id):
            return False
        fighters = st.get("fighters") or {}
        sides = set(st.get("a") or ()) | set(st.get("b") or ()) | set(fighters.keys())
        lord_in = (str(player_cid) in sides
                   or any(isinstance(f, dict) and f.get("is_player")
                          for f in fighters.values()))
        return bool(lord_in and str(cid) in sides)
    except Exception:
        return False


def _room_fight_spot(conn, room_id: str, cid: str, lxz: tuple[float, float]) -> tuple[float, float]:
    """Offset a room-fight corpse beside the lord while staying inside the room polygon."""
    ang = _h01(f"body_spot|{cid}") * 2.0 * math.pi
    ring = _room_ring(conn, room_id)
    for delta in (0.0, math.pi, 0.5 * math.pi, -0.5 * math.pi):
        cx = round(lxz[0] + 0.75 * math.cos(ang + delta), 2)
        cz = round(lxz[1] + 0.75 * math.sin(ang + delta), 2)
        if not ring or _point_in_ring(cx, cz, ring):
            return (cx, cz)
    if ring:
        mx = sum(p[0] for p in ring) / len(ring)
        mz = sum(p[1] for p in ring) / len(ring)
        dx, dz = mx - lxz[0], mz - lxz[1]
        d = math.hypot(dx, dz)
        if d > 1e-3:
            step = min(0.75, d * 0.5)
            cx, cz = round(lxz[0] + dx / d * step, 2), round(lxz[1] + dz / d * step, 2)
            if _point_in_ring(cx, cz, ring):
                return (cx, cz)
    return (round(lxz[0], 2), round(lxz[1], 2))


def _room_book_spot(conn, cid: str, room_id: str, now_min=None):
    """Resolve `(x, z)` from the soul's booked furnishing in `pose_book` (read-only peek)."""
    try:
        from db import pose_book as _pb
        if now_min is None:
            from db import drama_engine as _de
            now_min = _de.now_abs(conn)
        rec = _pb.peek(conn, str(cid), int(now_min or 0))
        if not rec or str(rec.get("room") or "") != str(room_id):
            return None
        base_id, _slot = _pb.split_slot(rec.get("station"))
        if not base_id:
            return None
        arow = _one(
            conn,
            "MATCH (a:LocationNode {id: $aid}) WHERE a.type = 'AssetPoint' "
            "RETURN a.local_x, a.local_y, coalesce(a.name, '') ORDER BY a.id LIMIT 1",
            {"aid": str(base_id)},
        )
        if not arow or not _finite_xz(arow[0], arow[1]):
            return None
        ax, az, aname = float(arow[0]), float(arow[1]), str(arow[2] or "").lower()
        if any(w in aname for w in ("hearth", "fireplace", "firepit", "forge")):
            ring = _room_ring(conn, room_id)
            if ring:
                mx = sum(p[0] for p in ring) / len(ring)
                mz = sum(p[1] for p in ring) / len(ring)
                dx, dz = mx - ax, mz - az
                d = math.hypot(dx, dz)
                if d > 1e-3:
                    step = min(0.6, d * 0.4)
                    ax, az = ax + dx / d * step, az + dz / d * step
        return (round(ax, 2), round(az, 2))
    except Exception:
        return None


def lay_spot(conn, cid: str, body_node: str, player_cid, player_node, is_player_death, now_min=None):
    """Resolve `(x, z)` for a body laid on `body_node` (outdoor ground or indoor
    Room), or `None` when no live spot is known (`OI-2134`, R-W2 #9).
      Outdoor order:
        (i)   live fight with the lord -> beside lord's pose_store (+1.0 m);
        (ii)  earshot last drawn street spot;
        (iii) lord's own pose_store for his own death.
      Room order (never `_COLUMN_ROOM_ID`):
        (i)   live fight with the lord in this room -> beside lord's pose_store
              (clamped inside the room polygon);
        (ii)  the dying soul's own pose_store `(x, z)` for this room;
        (iii) the dying soul's booked furnishing in `pose_book` (read-only peek);
        (iv)  earshot last drawn spot for this room."""
    if not conn or not body_node or str(body_node) == _COLUMN_ROOM_ID:
        return None
    nid = str(body_node)
    lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')",
                {"id": nid})
    if not lrow:
        return None
    ltype = lrow[0] or ""
    if ltype == "Room":
        if not is_player_death and player_cid and _in_lord_fight(conn, str(cid), str(player_cid), room_id=nid):
            lxz = _pose_xz(conn, str(player_cid), [nid])
            if lxz is not None:
                return _room_fight_spot(conn, nid, str(cid), lxz)
        own = _pose_xz(conn, str(player_cid or cid) if is_player_death else str(cid), [nid])
        if own is not None:
            return own
        bsp = _room_book_spot(conn, str(cid), nid, now_min=now_min)
        if bsp is not None:
            return bsp
        try:
            from db import earshot as _ear
            sp = _ear.last_spot(nid, str(cid))
            if sp is not None and _finite_xz(sp[0], sp[1]):
                return (round(float(sp[0]), 2), round(float(sp[1]), 2))
        except Exception:
            pass
        return None

    if ltype not in _OUTDOOR_TYPES:
        return None
    scope_nodes: list[str] = []
    for n in (player_node, body_node):
        if not n:
            continue
        for s in ([str(n)] + outdoor_scope_nodes(conn, str(n))):
            if s not in scope_nodes:
                scope_nodes.append(s)

    if not is_player_death and player_cid and _in_lord_fight(conn, str(cid), str(player_cid)):
        lxz = _lord_outdoor_xz(conn, str(player_cid), scope_nodes)
        if lxz is not None:
            ang = _h01(f"body_spot|{cid}") * 2.0 * math.pi
            return (round(lxz[0] + math.cos(ang), 2), round(lxz[1] + math.sin(ang), 2))

    try:
        from db import earshot as _ear
        for n in scope_nodes:
            sp = _ear.last_spot(n, str(cid))
            if sp is not None:
                return sp
    except Exception:
        pass

    if is_player_death:
        lxz = _lord_outdoor_xz(conn, str(player_cid or cid), scope_nodes)
        if lxz is not None:
            return lxz
    return None


_CREATE_LIES_IN = (
    "CREATE REL TABLE LIES_IN ("
    "FROM Character TO LocationNode, "
    "state STRING DEFAULT 'fallen', "
    "since_min INT64 DEFAULT 0, "
    "place STRING DEFAULT '')"
)
_LIES_IN_COLS = (
    ("state", "ALTER TABLE LIES_IN ADD state STRING DEFAULT 'fallen'"),
    ("since_min", "ALTER TABLE LIES_IN ADD since_min INT64 DEFAULT 0"),
    ("place", "ALTER TABLE LIES_IN ADD place STRING DEFAULT ''"),
)

# Servant role keys eligible to carry a fallen body to the chapel bier.
_SERVANT_ROLES = frozenset({
    "steward", "chamberlain", "cook", "scullion", "cellarer",
    "laundress", "serving_woman", "porter", "groom", "stable_hand",
    "gardener", "falconer", "huntsman", "kennel_master", "almoner",
    "clerk", "scribe", "page", "lady_in_waiting", "nursemaid",
    "midwife", "wet_nurse", "herbalist", "chaplain",
})

# Tracks bodies for which a servant carry order has been dispatched so the
# next pass moves the body to the bier even if the walk was interrupted.
_CARRY_ORDERED: dict[str, int] = {}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def configure(conn) -> None:
    """Idempotently create the `LIES_IN` relationship table at boot or before
    a transaction. NEVER call inside an open transaction (DDL auto-commits in
    Kuzu)."""
    if conn is None or conn.__dict__.get("_sov_ddl_bodies"):
        return
    exists = False
    try:
        res = conn.execute("CALL show_tables() RETURN *")
        while res.has_next():
            row = res.get_next()
            if len(row) > 1 and str(row[1]) == "LIES_IN":
                exists = True
                break
    except Exception:
        pass
    ok = True
    if not exists:
        try:
            conn.execute(_CREATE_LIES_IN)
        except Exception as exc:
            msg = str(exc).lower()
            if "already exists" not in msg and "already has property" not in msg:
                ok = False
    else:
        have = set()
        try:
            res = conn.execute("CALL table_info('LIES_IN') RETURN *")
            while res.has_next():
                row = res.get_next()
                if len(row) > 1:
                    have.add(str(row[1]))
        except Exception:
            ok = False
        for col, stmt in _LIES_IN_COLS:
            if col not in have:
                try:
                    conn.execute(stmt)
                except Exception as exc:
                    msg = str(exc).lower()
                    if "already exists" not in msg and "already has property" not in msg:
                        ok = False
    if ok:
        conn.__dict__["_sov_ddl_bodies"] = True


ensure_schema = configure


def lay(conn, cid: str, room_id: str, now_min: int, spot=None, *, place_tag: str = "") -> None:
    """Create `(c)-[:LIES_IN {state: 'fallen', since_min: now_min, place}]->(room)`.

    Called inside `death_engine.kill`'s transaction (or directly after it).
    Contains NO `try/except` around Kuzu queries and writes every STRING
    column non-NULL (Kuzu Laws 6 and 10)."""
    if not cid or not room_id:
        return
    place = str(place_tag or "")
    if isinstance(spot, (tuple, list)) and len(spot) >= 2 and _finite_xz(spot[0], spot[1]):
        place = f"spot:{float(spot[0]):.2f},{float(spot[1]):.2f}"
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) DELETE r",
        {"c": str(cid)},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (loc:LocationNode {id: $loc}) "
        "CREATE (c)-[:LIES_IN {state: 'fallen', since_min: $m, place: $p}]->(loc)",
        {"c": str(cid), "loc": str(room_id), "m": int(now_min or 0), "p": place},
    )
    _CARRY_ORDERED.pop(str(cid), None)
    print(f"[body] {cid} laid fallen in {room_id} at {int(now_min or 0)}")


def bodies_in(conn, room_id) -> list[dict]:
    """Return `[{cid, name, state, since_min, x?, z?}]` for every unburied body
    in `room_id` (one node id or an iterable of node ids; `state != 'buried'`).
    Read-only: never runs DDL."""
    if not room_id or not _has_lies_in(conn):
        return []
    rids = ([str(room_id)] if isinstance(room_id, str)
            else [str(r) for r in room_id if r])
    if not rids:
        return []
    rows = _rows(
        conn,
        "MATCH (c:Character)-[r:LIES_IN]->(loc:LocationNode) "
        "WHERE loc.id IN $rids AND coalesce(r.state, '') <> 'buried' "
        "RETURN c.id, coalesce(c.name, ''), coalesce(r.state, 'fallen'), "
        "coalesce(r.since_min, 0), coalesce(r.place, '') "
        "ORDER BY r.since_min, c.id",
        {"rids": rids},
    )
    out, seen = [], set()
    for r in rows:
        cid = r[0]
        if not cid or cid in seen:
            continue
        seen.add(cid)
        item = {
            "cid": cid,
            "name": r[1] or "Someone",
            "state": r[2] or "fallen",
            "since_min": int(r[3] or 0),
        }
        sp = _parse_spot(r[4])
        if sp is not None:
            item["x"], item["z"] = sp[0], sp[1]
        out.append(item)
    return out


def chapel_room(conn, fort_id: str) -> str | None:
    """Find the ground-floor `'Sanctuary'` room of the fort's grounds Chapel
    structure (role `'grounds_chapel'`), or `None` when that lot is not
    materialized.

    Never calls `generate_on_demand.materialize_single_lot` (which writes
    files and mints staff)."""
    if not fort_id:
        return None
    configure(conn)
    rows = _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id, coalesce(rm.name, ''), coalesce(rm.z_level, 0), "
        "coalesce(rm.blob, ''), coalesce(b.name, ''), coalesce(b.blob, '') "
        "ORDER BY rm.id",
        {"fid": str(fort_id)},
    )
    # 1. Explicit grounds_chapel or neutral sanctuary role on the room blob.
    sanctuary_id = None
    for rm_id, rm_name, z_level, rm_blob_s, b_name, b_blob_s in rows:
        if rm_blob_s:
            try:
                rb = json.loads(rm_blob_s)
            except Exception:
                rb = {}
            roles_r = (rb.get("room_role"), rb.get("work_role"), rb.get("plan_key"))
            if "grounds_chapel" in roles_r:
                return rm_id
            if sanctuary_id is None and "sanctuary" in roles_r:
                sanctuary_id = rm_id
    if sanctuary_id is not None:
        return sanctuary_id

    # 2. Ground-floor Sanctuary inside a materialized Chapel/Church structure
    #    on the castle grounds (excluding the Keep's private chapel).
    fallback_id = None
    for rm_id, rm_name, z_level, rm_blob_s, b_name, b_blob_s in rows:
        if int(z_level or 0) != 0:
            continue
        rb = {}
        if rm_blob_s:
            try:
                rb = json.loads(rm_blob_s)
            except Exception:
                rb = {}
        if rb.get("room_role") == "chapel":
            continue
        bb = {}
        if b_blob_s:
            try:
                bb = json.loads(b_blob_s)
            except Exception:
                bb = {}
        sub = str(bb.get("charter_subcategory") or bb.get("subcategory") or "").lower()
        b_lower = (b_name or "").lower()
        is_grounds_chapel = (
            sub in ("chapel", "church")
            or (("chapel" in b_lower or "church" in b_lower)
                and "keep" not in b_lower)
        )
        if not is_grounds_chapel:
            continue
        if (rm_name or "").strip().lower() == "sanctuary":
            return rm_id
        if fallback_id is None:
            fallback_id = rm_id
    return fallback_id


def _fort_of_room(conn, room_id: str) -> str:
    """Resolve the `Fortification` containing `room_id` via `CONTAINS`
    (room -> structure -> fortification), or the fort node itself (the one
    location-chain resolver, db/location_chain - the same at-or-above climb
    this copy made)."""
    if not room_id:
        return ""
    from db import location_chain
    return location_chain.fort_of_location(conn, str(room_id)) or ""


def _county_fort_of_room(conn, room_id: str) -> str:
    """When `room_id` is outside a fort (e.g. a town or county structure),
    climb `CONTAINS` to the enclosing county and return its `Fortification`."""
    if not room_id:
        return ""
    cur = str(room_id)
    for _ in range(6):
        r = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')",
            {"id": cur},
        )
        if not r:
            break
        if r[0] == "Fortification":
            return cur
        if r[0] == "County":
            f = _one(
                conn,
                "MATCH (:LocationNode {id: $cid})-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                {"cid": cur},
            )
            if f and f[0]:
                return str(f[0])
            break
        up = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        cur = str(up[0]) if up and up[0] else ""
        if not cur:
            break
    return ""


def _chapel_only_for_fort(conn, fort_id: str) -> str | None:
    """Return `chapel_room(conn, fort_id)` or the keep's `'chapel'` room
    (never falling back to `'great_hall'` or an arbitrary room)."""
    if not fort_id:
        return None
    rid = chapel_room(conn, fort_id)
    if not rid:
        try:
            from db.schedule_model import build_castle_pools
            by_role, _ = build_castle_pools(conn, fort_id)
            pool = by_role.get("grounds_chapel") or by_role.get("sanctuary") or by_role.get("chapel") or []
            if pool:
                rid = pool[0]
        except Exception:
            rid = None
    return rid


def bier_for(conn, body_node: str) -> tuple[str, str]:
    """Resolve `(room_id, name)` for carrying a body from `body_node`:
      1. the fort's chapel via `location_chain.fort_of_location` (grounds chapel
         or keep chapel, never great_hall);
      2. else the enclosing place's materialised church (`chapel_room(conn, place_id)`);
      3. else the enclosing county fort's chapel (`_county_fort_of_room`);
      4. else `('', '')`."""
    if not conn or not body_node:
        return "", ""
    from db import location_chain

    def _named(rid: str) -> tuple[str, str]:
        nrow = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')",
            {"id": rid},
        )
        return rid, (nrow[0] if nrow and nrow[0] else "the chapel")

    body_fort = _fort_of_room(conn, body_node)
    if body_fort:
        rid = _chapel_only_for_fort(conn, body_fort)
        if rid:
            return _named(rid)

    place_id = location_chain.place_of_location(conn, str(body_node))
    if place_id and place_id != body_fort:
        rid = chapel_room(conn, place_id)
        if rid:
            return _named(rid)

    county_fort = _county_fort_of_room(conn, body_node)
    if county_fort and county_fort != body_fort:
        rid = _chapel_only_for_fort(conn, county_fort)
        if rid:
            return _named(rid)

    return "", ""


def chapel_bier_for_room(conn, room_id: str) -> tuple[str, str]:
    """Resolve `(chapel_room_id, chapel_room_name)` for carrying a body from
    `room_id` via `bier_for`. Returns `('', '')` if no chapel can be found."""
    return bier_for(conn, room_id)


def _bier_room_for_fort(conn, fort_id: str, fallback_room: str = "") -> tuple[str, str]:
    """Return `(room_id, room_name)` for a fort's bier: `chapel_room(conn, fort_id)`
    if materialized, else the keep's private `'chapel'` room, else `'great_hall'`,
    else `fallback_room`."""
    rid = chapel_room(conn, fort_id) if fort_id else None
    if not rid and fort_id:
        try:
            from db.schedule_model import build_castle_pools
            by_role, _ = build_castle_pools(conn, fort_id)
            pool = (by_role.get("grounds_chapel")
                    or by_role.get("sanctuary")
                    or by_role.get("chapel")
                    or by_role.get("great_hall")
                    or [])
            if pool:
                rid = pool[0]
        except Exception:
            rid = None
    if not rid:
        rid = fallback_room or ""
    if not rid:
        return "", ""
    nrow = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')",
        {"id": rid},
    )
    return rid, (nrow[0] if nrow and nrow[0] else "the chapel")


def _fort_rooms(conn, fort_id: str) -> set[str]:
    if not fort_id:
        return set()
    out = {str(fort_id)}
    for r in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
        "RETURN s.id ORDER BY s.id",
        {"fid": str(fort_id)},
    ):
        out.add(r[0])
    for r in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) RETURN rm.id ORDER BY rm.id",
        {"fid": str(fort_id)},
    ):
        out.add(r[0])
    return out


def _move_to_bier(conn, cid: str, bier_id: str, bier_name: str, since_min: int,
                  now_min: int, events_out=None) -> None:
    if not bier_id:
        return
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) DELETE r",
        {"c": str(cid)},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (loc:LocationNode {id: $loc}) "
        "CREATE (c)-[:LIES_IN {state: 'bier', since_min: $m, place: ''}]->(loc)",
        {"c": str(cid), "loc": str(bier_id), "m": int(since_min or now_min or 0)},
    )
    _CARRY_ORDERED.pop(str(cid), None)
    # Keep any scheduled funeral_beat for this soul aligned with the bier room.
    try:
        conn.execute(
            "MATCH (e:EventNode) "
            "WHERE e.type = 'drama_beat' AND e.template_key = 'funeral_beat' "
            "AND e.subject_id = $c AND e.state = 'scheduled' "
            "SET e.room_id = $r, e.room_name = $rn",
            {"c": str(cid), "r": str(bier_id), "rn": str(bier_name or "the chapel")},
        )
    except Exception:
        pass
    if isinstance(events_out, list):
        events_out.append({
            "type": "body_bier",
            "cid": str(cid),
            "room_id": str(bier_id),
            "room_name": str(bier_name or "the chapel"),
            "minute": int(now_min or 0),
        })
    print(f"[body] {cid} moved to bier in {bier_id} ({bier_name}) at {int(now_min or 0)}")


def carry_pass(conn, fort_id: str, now_min: int, locations=None,
               events_out=None) -> None:
    """Move `'fallen'` bodies with `now_min - since_min >= 60` to `'bier'` in
    their fort's `chapel_room(conn, body_fort)` (or the keep's chapel room).

    Resolves each body's fort from its room via `CONTAINS`. When the body's
    fort is not the live `fort_id` passed in, or there are no servants, moves
    it to the bier at 60 minutes at once. When servants exist in the live
    fort, orders 1-2 to the body's room and records `_CARRY_ORDERED[cid] =
    now_min` without moving it; on a later pass, once a servant stands in the
    body's room (or after 60 more minutes as a fallback), moves the body to
    the bier and orders those servants to the bier room."""
    configure(conn)
    now_min = int(now_min or 0)
    fallen_rows = _rows(
        conn,
        "MATCH (c:Character)-[r:LIES_IN]->(loc:LocationNode) "
        "WHERE coalesce(r.state, '') = 'fallen' "
        "RETURN c.id, coalesce(c.name, ''), loc.id, coalesce(loc.name, ''), "
        "coalesce(r.since_min, 0), coalesce(r.place, '') "
        "ORDER BY r.since_min, c.id",
    )
    if not fallen_rows:
        return

    # Living servants of the live fort not in fight_pins.
    servants = []
    if fort_id:
        try:
            from db import drama_engine as _de
            from db import fight as _fight
            pins = _fight.fight_pins(conn)
            for m in _de._load_roster(conn, fort_id):
                scid = m.get("cid")
                if not scid or scid in pins:
                    continue
                if "Player" in (m.get("roles") or []):
                    continue
                rk = m.get("role_key")
                rank = m.get("rank")
                if rk not in _SERVANT_ROLES and rank not in ("low", "skilled"):
                    continue
                servants.append(scid)
        except Exception:
            servants = []

    live_locs = locations if isinstance(locations, dict) else {}

    for cid, cname, body_room, body_room_name, since_min, place in fallen_rows:
        since_min = int(since_min or 0)
        if now_min - since_min < 60:
            continue
        if body_room in _TRANSIENT_ROOMS or place == "wreck":
            continue

        bier_id, bier_name = bier_for(conn, body_room)
        if not bier_id:
            bury(conn, cid, now_min)
            continue
        target_bier_id = bier_id
        target_bier_name = bier_name or "the chapel"

        body_fort = _fort_of_room(conn, body_room)
        in_live_fort = bool(fort_id and body_fort == fort_id)
        if not in_live_fort or not servants:
            _move_to_bier(
                conn, cid, target_bier_id, target_bier_name,
                since_min, now_min, events_out=events_out,
            )
            continue

        if cid not in _CARRY_ORDERED:
            chosen = []
            try:
                from db import order_engine as _oe
                in_room = [s for s in servants if live_locs.get(s) == body_room]
                others = [s for s in servants if live_locs.get(s) != body_room]
                for scid in in_room + others:
                    cur_ord = _oe.active_order(conn, scid, now_min)
                    if cur_ord and cur_ord.get("room") not in (body_room, target_bier_id):
                        continue
                    chosen.append(scid)
                    if len(chosen) >= 2:
                        break
                for scid in chosen:
                    _oe.give_order(
                        conn, scid, "goto", body_room,
                        body_room_name or "the room", 30, now_min,
                        by_cid="", origin="carry_body",
                    )
            except Exception as exc:
                print(f"[body] servant order skipped for {cid}: {exc}")

            if not chosen:
                _move_to_bier(
                    conn, cid, target_bier_id, target_bier_name,
                    since_min, now_min, events_out=events_out,
                )
            else:
                _CARRY_ORDERED[cid] = now_min
                print(f"[body] ordered {len(chosen)} servant(s) to carry {cid} from {body_room} at {now_min}")
            continue

        ordered_at = int(_CARRY_ORDERED.get(cid) or 0)
        in_room_now = [s for s in servants if live_locs.get(s) == body_room]
        if in_room_now or (now_min - ordered_at >= 60):
            _move_to_bier(
                conn, cid, target_bier_id, target_bier_name,
                since_min, now_min, events_out=events_out,
            )
            try:
                from db import order_engine as _oe
                bearers = list(in_room_now[:2])
                if not bearers:
                    for scid in servants:
                        cur_ord = _oe.active_order(conn, scid, now_min)
                        if cur_ord and cur_ord.get("room") == body_room:
                            bearers.append(scid)
                            if len(bearers) >= 2:
                                break
                if not bearers:
                    bearers = list(servants[:2])
                for scid in bearers:
                    _oe.give_order(
                        conn, scid, "goto", target_bier_id,
                        target_bier_name or "the chapel", 30, now_min,
                        by_cid="", origin="carry_body",
                    )
            except Exception as exc:
                print(f"[body] servant bier order skipped for {cid}: {exc}")


def _is_noble_of_house(conn, cid: str) -> bool:
    """True when `cid` is a noble or member of the ruling house (buried in the
    crypt rather than the churchyard)."""
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_noble, false), c.roles, coalesce(c.name, '')",
        {"id": str(cid)},
    )
    if not row:
        return False
    is_noble_col, roles, name = bool(row[0]), list(row[1] or []), str(row[2] or "")
    if is_noble_col:
        return True
    noble_words = (
        "Player", "Lord", "Lady", "King", "Queen", "Duke", "Duchess",
        "Count", "Countess", "Baron", "Baroness", "Prince", "Princess",
        "Heir", "Noble", "Dowager", "Consort", "Earl",
    )
    for r in roles:
        if any(w in str(r) for w in noble_words):
            return True
    try:
        from db.household_generator import ROLE_CATALOG, role_key_of
        rk = role_key_of(roles)
        if rk:
            rank = ROLE_CATALOG.get(rk, {}).get("rank")
            if rank == "family":
                return True
            if rank in ("low", "skilled"):
                return False
    except Exception:
        pass
    if any(r in ("Servant", "Commoner", "Peasant", "Guard", "Soldier") for r in roles):
        return False
    # Held a title or is close family of a title holder (including the dead
    # player whose title just passed in kill's transaction).
    if _one(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"id": str(cid)},
    ):
        return True
    if _one(
        conn,
        "MATCH (c:Character {id: $id})"
        "-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|WIDOW_OF]-(k:Character)"
        "-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"id": str(cid)},
    ):
        return True
    if _one(
        conn,
        "MATCH (e:EventNode) WHERE e.subject_id = $id "
        "AND e.template_key STARTS WITH 'death_' "
        "AND coalesce(e.target_id, '') <> '' "
        "RETURN e.id ORDER BY e.id LIMIT 1",
        {"id": str(cid)},
    ):
        return True
    return False


def _is_alive(conn, cand_cid: str | None) -> bool:
    if not cand_cid:
        return False
    r = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"id": str(cand_cid)},
    )
    return bool(r and r[0])


def _resolve_burial_heir(conn, cid: str) -> str | None:
    """Find the living heir who receives remaining satchel/wardrobe items at
    burial: the death event's title successor or legal widow record
    (`detail.titles` / `detail.widow_id`), else a living `MARRIED_TO` spouse,
    else living children in law order, else `justice_engine.eldest_kin`."""
    # 1. Death EventNode's title successor and legal widow_id (death_engine.py:976, 1459).
    ev = _one(
        conn,
        "MATCH (e:EventNode) WHERE e.subject_id = $id "
        "AND e.template_key STARTS WITH 'death_' "
        "RETURN coalesce(e.target_id, ''), coalesce(e.detail, '') "
        "ORDER BY e.id LIMIT 1",
        {"id": str(cid)},
    )
    if ev:
        target_id, detail_s = str(ev[0] or ""), str(ev[1] or "")
        if target_id and _is_alive(conn, target_id):
            return target_id
        if detail_s:
            try:
                det = json.loads(detail_s)
            except Exception:
                det = {}
            if isinstance(det, dict):
                for t in det.get("titles") or ():
                    if isinstance(t, dict):
                        succ = str(t.get("successor_id") or "")
                        if succ and _is_alive(conn, succ):
                            return succ
                widow_id = str(det.get("widow_id") or "")
                if widow_id and _is_alive(conn, widow_id):
                    return widow_id
    # 2. Living spouse if MARRIED_TO edge still stands.
    s = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(sp:Character) "
        "WHERE coalesce(sp.is_dead, false) = false "
        "RETURN sp.id ORDER BY sp.id LIMIT 1",
        {"id": str(cid)},
    )
    if s and s[0]:
        return s[0]
    # 3. Eldest living child via death_engine._law_order(_kids_of(conn, cid), "")
    #    (death_engine.py:1161, 1313), else justice_engine.eldest_kin (justice_engine.py:917).
    from db import death_engine as _de
    kids = [
        k for k in _de._law_order(_de._kids_of(conn, str(cid)), "")
        if not k["dead"] and _is_alive(conn, k.get("cid"))
    ]
    if kids:
        return kids[0]["cid"]
    from db import justice_engine as _je
    kin = _je.eldest_kin(conn, str(cid))
    return kin if _is_alive(conn, kin) else None


def bury(conn, cid: str, now_min: int) -> None:
    """Mark `cid`'s `LIES_IN` edge `'buried'` (moving nobles to the keep crypt
    and town/village commoners to the churchyard), delete unlooted worn
    garments, and pass remaining satchel items to the heir."""
    if not cid:
        return
    configure(conn)
    is_noble = _is_noble_of_house(conn, cid)
    place = "crypt" if is_noble else "churchyard"
    cur = _one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(loc:LocationNode) "
                     "RETURN loc.id, coalesce(r.since_min, 0) ORDER BY loc.id LIMIT 1", {"c": str(cid)})
    if cur:
        cur_loc, since_min = str(cur[0] or ""), int(cur[1] or now_min or 0)
        try:
            from db import graves as _graves
            target_loc, place = _graves.burial_target(conn, str(cid), cur_loc, is_noble)
        except Exception:
            target_loc = cur_loc
        if target_loc and target_loc != cur_loc:
            conn.execute("MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) DELETE r", {"c": str(cid)})
            conn.execute("MATCH (c:Character {id: $c}), (loc:LocationNode {id: $loc}) "
                         "CREATE (c)-[:LIES_IN {state: 'buried', since_min: $m, place: $place}]->(loc)",
                         {"c": str(cid), "loc": str(target_loc), "m": since_min, "place": str(place)})
        else:
            conn.execute("MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) "
                         "SET r.state = 'buried', r.place = $place", {"c": str(cid), "place": str(place)})

    from db import outfit_store as _os
    from db import wardrobe as _wardrobe
    from db import stables as _stables

    worn_ids = set(_wardrobe.worn_item_ids(conn, cid))
    owned_rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
        "RETURN i.id, coalesce(i.blob, '') ORDER BY i.id",
        {"c": str(cid)},
    )
    to_delete = []
    bequest = []
    for iid, blob_s in owned_rows:
        blob = _wardrobe._blob_of(conn, iid) or {}
        if iid in worn_ids or (_os.is_garment(blob) and blob.get("kept") in (_os.WORN, "", None)):
            to_delete.append(iid)
        elif _stables.in_livery_of_other(blob_s, cid):
            continue    # another man's horse in a stablemaster's keeping is no part of his estate
        else:
            bequest.append(iid)

    if to_delete:
        conn.execute(
            "MATCH (i:ItemNode) WHERE i.id IN $ids DETACH DELETE i",
            {"ids": to_delete},
        )

    if bequest:
        heir_cid = _resolve_burial_heir(conn, cid)
        if heir_cid:
            conn.execute(
                "MATCH (c:Character {id: $id})-[r:OWNS_ITEM]->(i:ItemNode) "
                "WHERE i.id IN $ids DELETE r",
                {"id": str(cid), "ids": bequest},
            )
            conn.execute(
                "MATCH (h:Character {id: $h}), (i:ItemNode) "
                "WHERE i.id IN $ids CREATE (h)-[:OWNS_ITEM]->(i)",
                {"h": str(heir_cid), "ids": bequest},
            )

    _CARRY_ORDERED.pop(str(cid), None)
    print(f"[body] {cid} buried in {place} at {int(now_min or 0)} "
          f"(deleted={len(to_delete)}, bequest={len(bequest)})")


def _has_live_funeral(conn, cid: str, day_ord: int, now_min: int) -> bool:
    """True when `cid` has a planned town funeral (`day >= day_ord`) or live `funeral_beat`."""
    try:
        from db import town_rites as _tr
        fn = getattr(_tr, "active_funeral_for", None)
        ev = fn(conn, str(cid)) if callable(fn) else next(
            (e for e in (_tr.load(conn).get("rites") or {}).values()
             if isinstance(e, dict) and e.get("kind") == "funeral"
             and e.get("state") == "planned" and str(e.get("deceased") or "") == str(cid)), None)
        if isinstance(ev, dict) and int(ev.get("day") or day_ord) >= int(day_ord):
            return True
    except Exception:
        pass
    try:
        return bool(_one(
            conn, "MATCH (e:EventNode) WHERE e.type = 'drama_beat' AND e.template_key = 'funeral_beat' "
                  "AND e.subject_id = $c AND e.state IN ['scheduled', 'occurring'] "
                  "AND coalesce(e.abs_minute, 0) >= $now RETURN e.id ORDER BY e.id LIMIT 1",
            {"c": str(cid), "now": int(now_min)}))
    except Exception:
        return False


def bury_overdue(conn, day_ord: int) -> int:
    """Bury every unburied `LIES_IN` body older than 2 days (4 days when an
    active town funeral or live `funeral_beat` is pending). Returns count buried."""
    if conn is None:
        return 0
    configure(conn)
    day_ord = int(day_ord or 0)
    now_min = day_ord * 1440
    cutoff_2d, cutoff_4d = now_min - 2 * 1440, now_min - 4 * 1440
    rows = _rows(conn, "MATCH (c:Character)-[r:LIES_IN]->(:LocationNode) "
                       "WHERE coalesce(r.state, '') <> 'buried' AND coalesce(r.since_min, 0) < $cutoff "
                       "RETURN c.id, coalesce(r.since_min, 0) ORDER BY r.since_min, c.id", {"cutoff": int(cutoff_2d)})
    count = 0
    for cid, since_min in rows:
        if not cid or (int(since_min or 0) >= cutoff_4d and _has_live_funeral(conn, str(cid), day_ord, now_min)):
            continue
        bury(conn, str(cid), now_min)
        count += 1
    return count


def clear_transient(conn, room_ids, now_min: int) -> int:
    """Bury every unburied body lying in any of `room_ids` (CAMP_ROOM_ID /
    DECK_ROOM_ID) when the party leaves a transient travel stop or arrives."""
    if conn is None or not room_ids:
        return 0
    rids = [str(r) for r in room_ids if r]
    if not rids or not _has_lies_in(conn):
        return 0
    configure(conn)
    rows = _rows(
        conn,
        "MATCH (c:Character)-[r:LIES_IN]->(loc:LocationNode) "
        "WHERE loc.id IN $rids AND coalesce(r.state, '') <> 'buried' "
        "RETURN c.id ORDER BY r.since_min, c.id",
        {"rids": rids},
    )
    count = 0
    for (cid,) in rows:
        if not cid:
            continue
        bury(conn, str(cid), int(now_min or 0))
        count += 1
    return count
