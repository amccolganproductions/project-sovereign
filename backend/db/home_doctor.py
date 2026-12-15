"""The home doctor: no room in the realm may hold the census.

A standing boot guardrail (and the repair pass for old saves) against
mis-anchoring floods — the class of bug where a fallback quietly homes
thousands of souls into one fort and the player's solar fills with the
whole world. Idempotent and cheap on a healthy world:

  1. STRICT AUDIT of the player's own fort, every boot, regardless of
     count: only souls with a real claim on the roof stay (the player,
     title holders and their kin closure, their council, bound servants
     of the kept, catalog household roles, placeholder staff). Covert
     souls (Shadow/Contact) NEVER hold a castle post — they are the
     realm's shadows, and they go live among the county's families where
     a covert contact belongs.
  2. FLOOD AUDIT everywhere else — any node past FORT_ANCHOR_CAP is a
     flood; the same whitelist keeps the household, the rest re-home.

Evictees fold into EXISTING family houses in the fort's county (a
materialized cottage with beds to spare), else the deterministic census
draw. Run AFTER ensure_home_anchors so a healed world stays healed.
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)

from db.generate_rulers import (
    _assign_home,
    _flush_anchors,
    _player_kin_ids,
    home_context,
)
from db.household_generator import role_key_of
from db.roster import fort_tree_ids

FORT_ANCHOR_CAP = 250
# Covert world-gen souls ("operates outside the public court") — they blend
# into crowds, not castles.
COVERT_ROLES = {"Shadow", "Contact"}
# A family home is full at the social-fabric full-mesh bound.
HOUSE_CAP = 12
_RESIDENTIAL_NAMES = ("Small House", "Big House", "Cottage", "Longhouse",
                      "Farmhouse", "Farmstead")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _owning_fort(conn, node_id, node_type):
    """Walk a flooded Structure/Room up to its Fortification (≤2 hops).
    Returns None for a non-fort flood (e.g. a settlement house)."""
    if node_type == "Fortification":
        return node_id
    cur = node_id
    for _ in range(2):
        row = _rows(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id, p.type LIMIT 1", {"id": cur})
        if not row:
            return None
        cur, ptype = row[0][0], row[0][1]
        if ptype == "Fortification":
            return cur
    return None


def _county_of(conn, node_id):
    cur = node_id
    for _ in range(3):
        row = _rows(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id, p.type LIMIT 1", {"id": cur})
        if not row:
            return None
        cur, ptype = row[0][0], row[0][1]
        if ptype == "County":
            return cur
    return None


def _family_home_pool(conn, county_id):
    """Materialized homes with families and room to spare in the county's
    towns and villages: [(structure_id, free_places)], sorted by id so the
    same world folds the same evictees into the same cottages."""
    if not county_id:
        return []
    pool = []
    for bid, bname, n in _rows(
        conn,
        "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(b:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village', 'Hamlet'] AND b.type = 'Structure' "
        "OPTIONAL MATCH (c:Character)-[:LOCATED_IN]->(b) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN b.id, b.name, count(c)", {"co": county_id}):
        if not any((bname or "").startswith(p) for p in _RESIDENTIAL_NAMES):
            continue
        if 0 < n < HOUSE_CAP:  # a FAMILY lives here, with room to spare
            pool.append((bid, HOUSE_CAP - n))
    return sorted(pool)


def _flooded_nodes(conn):
    return [
        (lid, ltype, n) for lid, ltype, n in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.type IN ['Fortification', 'Structure', 'Room'] "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN l.id, l.type, count(c)")
        if n > FORT_ANCHOR_CAP
    ]


def _whitelist(conn, anchored):
    """Who has a real claim on this roof. anchored: list of dicts with
    id/name/roles/is_placeholder/serves_cid/council_of/has_title.
    Covert souls (Shadow/Contact) never qualify — not even as kin."""
    kept = set()
    holder_ids = set()
    covert = {a["id"] for a in anchored if COVERT_ROLES & set(a["roles"])}
    for a in anchored:
        if a["id"] in covert:
            continue
        if "Player" in a["roles"] or a["is_placeholder"] or a["has_title"]:
            kept.add(a["id"])
        if a["has_title"]:
            holder_ids.add(a["id"])
        if role_key_of(a["roles"]):
            kept.add(a["id"])  # catalog household staff belong to the fort
    for hid in holder_ids:
        kept |= _player_kin_ids(conn, hid)  # kin closure, any holder
    court = set()
    for a in anchored:
        if a["council_of"] and a["council_of"] in holder_ids:
            kept.add(a["id"])
            court.add(a["id"])
    # A courtier's own household — the spouse and children the forge gives
    # every hired seat — belongs where the courtier does. Without this the
    # doctor read them as squatters on the next boot and evicted the
    # steward's wife to a village (one hop; they hold no council_of).
    for cid in sorted(court):
        try:
            for (kid,) in _rows(
                    conn,
                    "MATCH (c:Character {id: $id})-[:MARRIED_TO|IS_CHILD_OF]-"
                    "(k:Character) WHERE coalesce(k.is_dead, false) = false "
                    "RETURN k.id", {"id": cid}):
                kept.add(kid)
        except Exception:
            pass  # a table missing on a pre-marriage world costs nothing
    # A SPOUSE belongs beside the soul they married, one hop, whoever that
    # soul is — and so do that couple's children. The noble matches (PHASE 2
    # D) bring a brother's wife into the lord's fort: she is THREE hops from
    # the lord through his brother, so the two-hop kin closure above does not
    # reach her, she holds no council seat and serves nobody — the doctor read
    # her as a squatter and evicted her to a village the boot after the
    # wedding. Her children are a fourth hop and went with her. Same shape as
    # the courtier-kin loop above, applied to the whole household.
    for cid in sorted(kept):
        try:
            for (sid,) in _rows(
                    conn,
                    "MATCH (c:Character {id: $id})-[:MARRIED_TO|IS_CHILD_OF]-"
                    "(s:Character) WHERE coalesce(s.is_dead, false) = false "
                    "RETURN s.id", {"id": cid}):
                kept.add(sid)
        except Exception:
            pass  # a table missing on a pre-marriage world costs nothing
    # Bound servants of the kept (one fixpoint round is enough: chains are
    # servant -> master, and masters were resolved above).
    for a in anchored:
        if a["serves_cid"] and a["serves_cid"] in kept:
            kept.add(a["id"])
    return kept - covert


def _anchored_in(conn, tree):
    return [
        {"id": r[0], "name": r[1], "roles": r[2] or [],
         "is_placeholder": bool(r[3]), "is_noble": bool(r[4]),
         "serves_cid": r[5] or "", "council_of": r[6] or "",
         "has_title": bool(r[7])}
        for r in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles, "
            "coalesce(c.is_placeholder, false), "
            "coalesce(c.is_noble, false), coalesce(c.serves_cid, ''), "
            "coalesce(c.council_of, ''), "
            "EXISTS { MATCH (c)-[:HOLDS_TITLE]->(:TitleNode) }",
            {"ids": tree})
    ]


def _evict(conn, root_id, tree, squatters, ctx, family_pool):
    """Re-home squatters: fold into county family houses first (join an
    existing household, take a bed), else the deterministic census draw."""
    pending = {}
    touched_homes = set()
    pool = [list(p) for p in family_pool]  # [structure_id, free]
    pi = 0
    for a in sorted(squatters, key=lambda x: x["id"]):
        home = None
        while pi < len(pool):
            bid, free = pool[pi]
            if free > 0:
                home = bid
                pool[pi][1] -= 1
                touched_homes.add(bid)
                break
            pi += 1
        if not home:
            home = _assign_home(
                a["id"], a["name"], a["is_noble"],
                house_seats=ctx["house_seats"],
                seat_county=ctx["seat_county"], by_county=ctx["by_county"],
                global_pool=ctx["global_pool"], player_kin=ctx["player_kin"],
                player_seat=ctx["player_seat"])
        # Whatever happens, a squatter does NOT stay: even a world with no
        # settlements re-homes to the county, never back to the fort.
        if not home or home in tree:
            row = _rows(conn,
                        "MATCH (co:LocationNode {type: 'County'}) "
                        "RETURN co.id ORDER BY co.id LIMIT 1")
            home = row[0][0] if row else None
        if home:
            pending[a["id"]] = home

    ids = list(pending.keys())
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        conn.execute(
            "MATCH (c:Character)-[r:LOCATED_IN]->(l:LocationNode) "
            "WHERE c.id IN $ids AND l.id IN $tree DELETE r",
            {"ids": chunk, "tree": tree})
        conn.execute(
            "MATCH (c:Character)-[r:SLEEPS_AT]->(l:LocationNode) "
            "WHERE c.id IN $ids AND l.id IN $tree DELETE r",
            {"ids": chunk, "tree": tree})
    _flush_anchors(conn, pending)
    # The newcomers take real beds in their new family homes.
    if touched_homes:
        try:
            from db.sleep_assign import ensure_sleep_assignments
            for bid in sorted(touched_homes):
                ensure_sleep_assignments(conn, bid)
        except Exception:
            pass
    return len(pending)


def audit_and_repair(conn):
    """Returns the number of souls evicted (0 on a healthy world)."""
    ctx = None
    evicted_total = 0

    # ---- 1. Strict audit of the player's own fort, every boot ----
    prow = _rows(conn,
                 "MATCH (p:Character) WHERE 'Player' IN p.roles "
                 "RETURN p.id LIMIT 1")
    player_fort = None
    if prow:
        loc = _rows(conn,
                    "MATCH (p:Character {id: $id})-[:LOCATED_IN]->"
                    "(l:LocationNode) RETURN l.id, l.type", {"id": prow[0][0]})
        if loc:
            player_fort = _owning_fort(conn, loc[0][0], loc[0][1])
    if player_fort:
        tree = list(fort_tree_ids(conn, player_fort))
        anchored = _anchored_in(conn, tree)
        kept = _whitelist(conn, anchored)
        squatters = [a for a in anchored if a["id"] not in kept]
        if squatters:
            ctx = ctx or home_context(conn)
            family_pool = _family_home_pool(conn, _county_of(conn, player_fort))
            n = _evict(conn, player_fort, tree, squatters, ctx, family_pool)
            evicted_total += n
            print(f"[home-doctor] the lord's roof: {n} squatters "
                  f"({sum(1 for a in squatters if COVERT_ROLES & set(a['roles']))} covert) "
                  f"folded into county families; the household stands at {len(kept)}")

    # ---- 2. Flood audit everywhere else ----
    flooded = _flooded_nodes(conn)
    fort_ids = set()
    for lid, ltype, n in flooded:
        fort = _owning_fort(conn, lid, ltype)
        scope_root = fort or lid
        if scope_root == player_fort:
            continue  # already strictly audited above
        fort_ids.add((scope_root, bool(fort)))
        print(f"[home-doctor] {ltype} {lid} anchors {n} living souls "
              f"(cap {FORT_ANCHOR_CAP})")

    for root_id, is_fort in sorted(fort_ids):
        tree = list(fort_tree_ids(conn, root_id)) if is_fort else [root_id]
        anchored = _anchored_in(conn, tree)
        kept = _whitelist(conn, anchored)
        squatters = [a for a in anchored if a["id"] not in kept]
        if not squatters:
            continue
        ctx = ctx or home_context(conn)
        family_pool = _family_home_pool(conn, _county_of(conn, root_id))
        n = _evict(conn, root_id, tree, squatters, ctx, family_pool)
        evicted_total += n
        print(f"[home-doctor] evicted {n} squatters from {root_id}; "
              f"the household stands at {len(kept)}")

    return evicted_total
