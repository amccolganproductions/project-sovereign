"""Rider fog of war — who the lord's world map may show on the roads, and
what it may call them.

Every journey on the roads used to leave the backend with its rider's true
name, its whole path and its destination, whoever was looking and wherever
the rider was (tick payload, GET /api/world/journeys). The user's rules
(2026-09-26):

  1. A traveller shows only in the lord's CURRENT county or a county that
     BORDERS it. His own party always shows.
       - current county: the county under the party's position while he is
         on the road (a v2 journey); otherwise the county holding the place
         he is LOCATED_IN.
  2. A traveller whose name the lord knows (KNOWS_NAME) is shown by name;
     anyone else by a stranger's descriptor ('A count', 'A courier', 'A war
     host') — never a name.
  3. A PUBLIC trip's route (a lord's visit is public knowledge; letters and
     armies are not) may be asked for, and only when the rider is shown AND
     known. Nobody else's route, destination or path leaves the backend.
  4. debug (the Settings "Debug mode", ?debug=1) lifts all of it: everyone on
     the road, named, with routes.

`mask` is the one place those decisions are made; tick_engine's
current_journey_positions and the route endpoint both go through it, so the
list the map draws and the route it may ask for can never disagree.

Kuzu law: no correlated EXISTS, no variable-length paths, every LIMIT 1 has
an ORDER BY; the county walk is one hop per query.
"""
import json
import math

# A lord's visit (and his ride home) is public knowledge: the banners are
# seen leaving and the hall that receives him says so, and so is a merchant
# train's (its road is the market's business). The post and armies on the march
# are not.
PUBLIC_KINDS = frozenset({"npc_visit", "npc_return", "merchant_run", "merchant_return", "cog_run", "cog_return"})
COURIER_KINDS = frozenset({"post_run", "post_return"})
WAR_HOST_KIND = "npc_war_host"
MERCHANT_KIND = "merchant_run"
MERCHANT_KINDS = frozenset({"merchant_run", "merchant_return"})
COG_KINDS = frozenset({"cog_run", "cog_return"})

# How far up CONTAINS the lord's place is walked to find its county
# (room -> structure -> fort -> county is three).
_MAX_HOPS = 8


def public_at_mint(kind):
    """The `public` flag a journey row is minted with (noble_travel._build_trip)."""
    return str(kind or "") in PUBLIC_KINDS


def is_public(j):
    """A row's own flag; legacy rows (minted before the flag) by their kind."""
    if "public" in j:
        return bool(j.get("public"))
    return public_at_mint(j.get("kind"))


def is_courier(j):
    return str(j.get("kind") or "") in COURIER_KINDS


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# Counties: which one a map point lies in
# ---------------------------------------------------------------------------

# County polygons never change in play; parsed once per connection.
_POLYS = {"conn": None, "counties": []}


def _counties(conn):
    if _POLYS["conn"] is not conn:
        counties = []
        for cid, poly in _rows(
                conn,
                "MATCH (l:LocationNode) WHERE l.type = 'County' "
                "RETURN l.id, l.polygon"):
            try:
                rings = json.loads(poly) if poly else None
            except (TypeError, ValueError):
                rings = None
            rings = [r for r in (rings or []) if r and len(r) >= 3]
            if not rings:
                continue
            xs = [p[0] for r in rings for p in r]
            ys = [p[1] for r in rings for p in r]
            counties.append((cid, rings, (min(xs), min(ys), max(xs), max(ys))))
        counties.sort(key=lambda c: c[0])
        _POLYS.update(conn=conn, counties=counties)
    return _POLYS["counties"]


def _in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _dist_to_ring(x, y, ring):
    best = float("inf")
    for i in range(len(ring)):
        ax, ay = ring[i - 1][0], ring[i - 1][1]
        bx, by = ring[i][0], ring[i][1]
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy or 1e-12
        t = max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / l2))
        best = min(best, math.hypot(x - (ax + vx * t), y - (ay + vy * t)))
    return best


def county_at(conn, x, y):
    """The county whose polygon holds the map point (the client's
    pointInPolygon: any ring). A point in no county — the high passes and
    the mountain waste between counties, a coast road a hair off the land —
    belongs to the NEAREST county, so a rider in the pass is still somebody's
    neighbour."""
    if x is None or y is None:
        return None
    counties = _counties(conn)
    for cid, rings, (x0, y0, x1, y1) in counties:
        if x0 <= x <= x1 and y0 <= y <= y1 and any(_in_ring(x, y, r) for r in rings):
            return cid
    best, best_d = None, float("inf")
    for cid, rings, _bb in counties:
        d = min(_dist_to_ring(x, y, r) for r in rings)
        if d < best_d:
            best, best_d = cid, d
    return best


def _county_of_place(conn, loc_id):
    """Walk CONTAINS up from a place to its County, one hop per query (never
    a variable-length path). A place under no county falls back to its own
    map point."""
    cur = _rows(conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.type, l.x, l.y",
                {"id": loc_id})
    cur = cur[0] if cur else None
    first = cur
    seen = set()
    while cur and cur[0] not in seen and len(seen) < _MAX_HOPS:
        if cur[1] == "County":
            return cur[0]
        seen.add(cur[0])
        up = _rows(conn,
                   "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                   "RETURN p.id, p.type, p.x, p.y ORDER BY p.id LIMIT 1",
                   {"id": cur[0]})
        cur = up[0] if up else None
    if first and first[2] is not None and first[3] is not None:
        return county_at(conn, float(first[2]), float(first[3]))
    return None


def player_id(conn):
    row = _rows(conn,
                "MATCH (c:Character) WHERE 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0][0] if row else None


def viewer_county(conn, viewer_id, rows):
    """Rule 1's 'current county'. `rows` are the positioned journey rows
    (each with its source journey under "_j"). On the road means a v2 party
    journey: the legacy player row (no `v`) can be left stale on the blob
    (a known, separate bug), and while it exists the lord is still
    LOCATED_IN the place he set out from, so his place answers for him."""
    for r in rows:
        j = r["_j"]
        if j.get("is_player") and j.get("v") == 2:
            return county_at(conn, r["x"], r["y"])
    if not viewer_id:
        return None
    here = _rows(conn,
                 "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                 "RETURN l.id ORDER BY l.id LIMIT 1", {"id": viewer_id})
    return _county_of_place(conn, here[0][0]) if here else None


def neighbours(conn, county_id):
    """The counties sharing a border with this one (BORDERS both ways)."""
    if not county_id:
        return set()
    return {r[0] for r in _rows(
        conn,
        "MATCH (a:LocationNode {id: $county})-[:BORDERS]-(b:LocationNode) "
        "WHERE b.type = 'County' RETURN DISTINCT b.id",
        {"county": county_id})}


# ---------------------------------------------------------------------------
# The mask
# ---------------------------------------------------------------------------

def _who(j):
    """The soul a row is credited to for the cargo/route owner test. A merchant
    train's cargo owner is the lord who sponsored it, else the Warden whose
    counter sent it, else the merchant himself."""
    if str(j.get("kind") or "") in (MERCHANT_KINDS | COG_KINDS):
        c = j.get("cargo") or {}
        return str(c.get("sponsor_cid") or c.get("warden_cid") or j.get("char_id") or "")
    return str(j.get("char_id") or "")


def _cargo_view(cargo):
    """The part of a train's cargo the map may show its owner or a friend of the owner."""
    return {"good": cargo.get("good"), "lots": cargo.get("lots"),
            "value_d": cargo.get("value_d"), "escort": cargo.get("escort") or 0,
            "origin_county": cargo.get("origin_county"),
            "dest_county": cargo.get("dest_county"),
            "sponsored": bool(cargo.get("sponsor_cid"))}


def _descriptor(j, sheet, titles):
    """What a stranger on the road looks like from a distance."""
    kind = str(j.get("kind") or "")
    if kind == WAR_HOST_KIND:
        return "A war host"
    if kind in MERCHANT_KINDS:
        return "A merchant train"
    if kind in COG_KINDS:
        return "A cog under sail"
    if kind in COURIER_KINDS:
        return "A courier"
    if not sheet:
        return "A traveller"
    from db.name_knowledge import stranger_descriptor
    roles, gender, is_noble = sheet
    return stranger_descriptor(roles, gender, None, is_noble=bool(is_noble),
                               titles=titles)


def path_ahead(path, t):
    """The road still to ride: the point at arc-length fraction t, then every
    vertex past it."""
    pts = [[float(p[0]), float(p[1])] for p in (path or [])]
    if len(pts) < 2:
        return pts
    t = max(0.0, min(1.0, float(t)))
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0],
                                        pts[i][1] - pts[i - 1][1]))
    target = t * cum[-1]
    for i in range(1, len(pts)):
        if cum[i] >= target:
            seg = cum[i] - cum[i - 1]
            f = 0.0 if seg == 0 else (target - cum[i - 1]) / seg
            here = [pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * f,
                    pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * f]
            return [here] + pts[i:]
    return [pts[-1]]


def _plain_title(name):
    name = str(name or "")
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _player_host_trips(conn, viewer_id):
    """Live war hosts owned by titles held by the viewer -> {journey_key: label}.

    Fail closed: if lookup throws (e.g. unbooted world where HostNode table
    does not exist yet), return {} so war hosts behave exactly as before.
    Cache nothing across calls.
    """
    if not viewer_id or conn is None:
        return {}
    try:
        t_rows = _rows(
            conn,
            "MATCH (p:Character {id: $v})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id",
            {"v": viewer_id},
        )
        viewer_titles = {r[0] for r in t_rows if r and r[0]}
        if not viewer_titles:
            return {}

        host_rows = _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
            "RETURN h.id, h.owner_title, h.commander_cid, h.state, h.target_loc, "
            "h.journey_trip, h.contributions",
        )

        def _sent(raw):
            # Realm Statecraft 3.2 (Argon F8): a host whose contributions hold
            # the viewer's titles carries HIS banners (an ally's call) though
            # another lord owns it.
            try:
                return set(json.loads(raw or "{}"))
            except Exception:
                return set()

        matching = [tuple(r[:6]) for r in host_rows
                    if r[3] != "disbanded"
                    and (r[1] in viewer_titles or viewer_titles & _sent(r[6]))]
        if not matching:
            return {}
        leader_names = {}
        lead_ids = sorted({r[1] for r in matching if r[1] not in viewer_titles})
        if lead_ids:
            for tid, tname in _rows(
                conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name",
                {"ids": lead_ids},
            ):
                leader_names[tid] = tname or tid

        cmd_ids = sorted({r[2] for r in matching if r[2]})
        cmd_names = {}
        if cmd_ids:
            for cid, cname in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
                {"ids": cmd_ids},
            ):
                if cname:
                    cmd_names[cid] = cname

        target_ids = sorted({r[4] for r in matching if r[3] == "marching" and r[4]})
        target_names = {}
        if target_ids:
            for lid, lname in _rows(
                conn,
                "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
                {"ids": target_ids},
            ):
                if lname:
                    target_names[lid] = lname

        out = {}
        for hid, owner, cmd_cid, state, target_loc, trip in matching:
            cname = cmd_names.get(cmd_cid)
            if owner in viewer_titles:
                base = f"Your host under {cname}" if cname else "Your host"
            else:
                lead = _plain_title(leader_names.get(owner) or owner)
                base = (f"The host of {lead} — your banners under {cname}"
                        if cname else f"The host of {lead} — your banners")
            tname = target_names.get(target_loc) if state == "marching" else None
            label = f"{base} — marching on {tname}" if tname else base
            if hid:
                out[f"war_host_{hid}"] = label
            if trip:
                out[trip] = label
        return out
    except Exception:
        # Fail closed: behave exactly as today if HostNode or lookups throw
        return {}


def mask(conn, viewer_id, rows, debug=False):
    """Filter and mask positioned journey rows for the viewer.

    `rows`: dicts with character_id, x, y, eta_minutes, is_player, kind,
    position and the source journey under "_j" (tick_engine builds them).
    Returns the payload rows the client may see, `_j` stripped, each with
    `name`, `known`, `kind`, `courier`, `public` and `route` (may the client
    ask for the route), plus `to_name` only when it may. A row whose route
    is not allowed carries no path, origin or destination at all — its
    `position` is cut to {kind, t}. The lord's own row is always present,
    under his own name, whatever else fails."""
    if viewer_id is None:
        viewer_id = player_id(conn)

    player_hosts = _player_host_trips(conn, viewer_id)
    viewer_titles = set()
    if viewer_id and conn is not None:
        try:
            viewer_titles = {
                r[0] for r in _rows(
                    conn,
                    "MATCH (p:Character {id: $v})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id",
                    {"v": viewer_id},
                )
                if r and r[0]
            }
        except Exception:
            viewer_titles = set()

    def _is_owned(j):
        kind = str(j.get("kind") or "")
        if kind not in MERCHANT_KINDS and kind not in COG_KINDS:
            return False
        if not viewer_id:
            return False
        cargo = j.get("cargo") if isinstance(j.get("cargo"), dict) else {}
        leader_cid = str((j.get("party") or {}).get("leader") or j.get("char_id") or "")
        char_cid = str(j.get("char_id") or "")
        who_cid = _who(j)
        owner_cid = str(cargo.get("owner_cid") or cargo.get("owner") or cargo.get("sponsor_cid") or "")
        owner_title = str(cargo.get("owner_title") or j.get("owner_title") or "")
        return (
            who_cid == viewer_id
            or leader_cid == viewer_id
            or char_cid == viewer_id
            or owner_cid == viewer_id
            or (bool(owner_title) and owner_title in viewer_titles)
        )

    visible = None   # None = everyone (debug)
    if not debug:
        try:
            here = viewer_county(conn, viewer_id, rows)
            visible = ({here} | neighbours(conn, here)) if here else set()
        except Exception as exc:
            print(f"[rider-fog] county lookup failed ({exc}) — only the party shows")
            visible = set()

    shown = []
    for r in rows:
        j = r["_j"]
        is_own_host = bool(
            player_hosts and (
                j.get("char_id") in player_hosts
                or r.get("character_id") in player_hosts
                or (j.get("trip_id") and j.get("trip_id") in player_hosts)
            )
        )
        owned = _is_owned(j)
        if j.get("is_player") or debug or is_own_host or owned:
            shown.append(r)
            continue
        try:
            if county_at(conn, r["x"], r["y"]) in visible:
                shown.append(r)
        except Exception:
            pass   # fail closed: a rider we cannot place is not shown

    npc_ids = sorted(
        ({_who(r["_j"]) for r in shown if not r["_j"].get("is_player")}
         | {str(r["_j"].get("char_id") or "") for r in shown if not r["_j"].get("is_player")})
        - {""}
    )
    known_ids = set()
    if debug:
        known_ids = set(npc_ids)
    elif npc_ids and viewer_id:
        try:
            from db.name_knowledge import named_set
            # named_set signals a failed lookup with None; here that fails
            # CLOSED (strangers all), never open — no name leaves unmasked.
            known_ids = set(named_set(conn, viewer_id) or ())
        except Exception:
            known_ids = set()

    sheets, titles = {}, {}
    if npc_ids and not debug:
        try:
            for cid, roles, gender, noble in _rows(
                    conn,
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "RETURN c.id, c.roles, c.gender, c.is_noble",
                    {"ids": npc_ids}):
                sheets[cid] = (roles, gender, noble)
            for cid, tname in _rows(
                    conn,
                    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                    "WHERE c.id IN $ids RETURN c.id, t.name",
                    {"ids": npc_ids}):
                titles.setdefault(cid, []).append(tname)
        except Exception as exc:
            print(f"[rider-fog] descriptor lookup failed: {exc}")

    out = []
    for r in shown:
        j = r["_j"]
        row = {k: v for k, v in r.items() if k != "_j"}
        mine = bool(j.get("is_player"))
        kind = str(j.get("kind") or "")
        is_merch = kind in MERCHANT_KINDS or kind in COG_KINDS
        cid = _who(j)
        leader_cid = str(j.get("char_id") or "")
        owned = _is_owned(j)
        host_label = (
            player_hosts.get(j.get("char_id"))
            or player_hosts.get(r.get("character_id"))
            or (player_hosts.get(j.get("trip_id")) if j.get("trip_id") else None)
        ) if player_hosts else None
        leader_known = bool(leader_cid) and (leader_cid == viewer_id or leader_cid in known_ids)
        known = mine or owned or bool(host_label) or cid in known_ids or (is_merch and leader_known)
        name_known = leader_known if is_merch else known
        public = is_public(j)
        route = (not mine) and (debug or bool(host_label) or (known and public))
        row["known"] = known
        row["name"] = host_label if host_label else (
            (j.get("char_name") or _descriptor(j, sheets.get(cid), titles.get(cid))) if name_known else
            _descriptor(j, sheets.get(cid), titles.get(cid))
        )
        row["courier"] = is_courier(j)
        row["public"] = public
        row["route"] = route
        if is_merch and j.get("cargo") and (debug or known):
            # What a train carries is its owner's business: the lord's own, or a
            # friend's; everyone else's rows carry no `cargo` key at all.
            row["cargo"] = _cargo_view(j["cargo"])
        if not mine and not route:
            # No path, no origin, no destination: the rider's road is not
            # the lord's to read.
            row["position"] = {"kind": "road",
                               "t": (r.get("position") or {}).get("t", 0.0)}
        row["_to"] = j.get("to") if route else None
        out.append(row)

    to_ids = sorted({r["_to"] for r in out if r["_to"]})
    names = {}
    if to_ids:
        try:
            names = {i: n for i, n in _rows(
                conn,
                "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
                {"ids": to_ids})}
        except Exception:
            names = {}
    for row in out:
        to = row.pop("_to")
        if row["route"]:
            row["to_name"] = names.get(to) or "the road ahead"
    return out
