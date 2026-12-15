"""
religion.py — conn-touching religion helpers.

religion_catalog.py owns every doctrine (pure data); this module owns every
graph read/write that touches faith. Anything that needs a `conn` and a
religion belongs here — generators, engines and endpoints import THIS module
so the edge idioms (delete-then-create, id-keyed nodes, alias tolerance)
live in exactly one place.

All functions are deterministic and restart-safe. ensure_religions /
ensure_state_religions are lazy world doctors in the death_engine
ensure_schema tradition: idempotent, cheap, called on world open.
"""
import zlib

from db import pass_memo
from db import religion_catalog as catalog


# ---------------------------------------------------------------------------
# small local helpers (same idiom as death_engine)
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


# ---------------------------------------------------------------------------
# world doctors — called on world open (idempotent)
# ---------------------------------------------------------------------------

def ensure_religions(conn):
    """CREATE any catalog ReligionNode this world is missing. Old worlds keep
    their existing rows (and edges) byte-for-byte; they just gain the new
    faiths so minorities/conversion can target them. Returns ids added."""
    existing = {r[0] for r in _rows(conn, "MATCH (r:ReligionNode) RETURN r.id")}
    added = []
    for row in catalog.world_religions():
        if row["id"] in existing:
            continue
        try:
            conn.execute(
                "CREATE (r:ReligionNode {id: $id, name: $name, "
                "clergy_gender_restriction: $rest, chaplain_title: $chap, "
                "fervor: $fervor})",
                {"id": row["id"], "name": row["name"],
                 "rest": row["clergy_gender_restriction"],
                 "chap": row["chaplain_title"], "fervor": row["fervor"]})
            added.append(row["id"])
        except Exception:
            pass  # racing another opener; the row exists either way
    return added


def ensure_state_religions(conn):
    """Every TitleNode gets a STATE_RELIGION edge: existing edge > holder's
    faith > de-jure liege's (up to 3 rungs) > Catholicism. Deterministic —
    reads only edges that already exist. Returns count of edges created."""
    assigned = {r[0]: r[1] for r in _rows(
        conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
              "RETURN t.id, r.id")}
    all_titles = [r[0] for r in _rows(conn, "MATCH (t:TitleNode) RETURN t.id")]
    holder_faith = {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
              "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN t.id, r.id")}
    liege_of = {r[0]: r[1] for r in _rows(
        conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->(b:TitleNode) "
              "RETURN a.id, b.id")}

    pending = {}
    for tid in sorted(all_titles):
        if tid in assigned:
            continue
        pending[tid] = holder_faith.get(tid)
    # climb the de-jure ladder for the still-unfaithed (3 rungs is the map's
    # full depth: county -> duchy -> kingdom)
    for _ in range(3):
        for tid, rel in list(pending.items()):
            if rel:
                continue
            liege = liege_of.get(tid)
            if liege:
                pending[tid] = assigned.get(liege) or pending.get(liege)
    created = 0
    for tid in sorted(pending):
        rel = pending[tid] or "rel_catholic"
        try:
            conn.execute(
                "MATCH (t:TitleNode {id: $tid}), (r:ReligionNode {id: $rid}) "
                "CREATE (t)-[:STATE_RELIGION]->(r)",
                {"tid": tid, "rid": rel})
            assigned[tid] = rel
            created += 1
        except Exception:
            pass
    return created


def ensure_character_faiths(conn):
    """Every living soul without a FOLLOWS_RELIGION edge gets one — the
    commoner roll against their county's state religion (deterministic per
    character id). Heals old worlds whose on-demand commoners were generated
    faithless. Returns count of edges created."""
    bare = _rows(conn,
                 "MATCH (c:Character) WHERE NOT EXISTS "
                 "{ MATCH (c)-[:FOLLOWS_RELIGION]->(:ReligionNode) } "
                 "AND coalesce(c.is_dead, false) = false "
                 "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
                 "RETURN c.id, l.id")
    if not bare:
        return 0
    county_cache = {}
    created = 0
    for cid, loc in sorted(bare, key=lambda r: r[0]):
        if loc not in county_cache:
            county_cache[loc] = county_faith(conn, loc) if loc else "rel_catholic"
        try:
            follow(conn, cid, roll_faith(county_cache[loc], f"backfill|{cid}"))
            created += 1
        except Exception:
            pass
    return created


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

@pass_memo.snapshot("religion.open_faith", r"FOLLOWS_RELIGION|ReligionNode|\.name\b")
def _open_faith_all(conn):
    out = {}
    for cid, rid, rname in _rows(
            conn,
            "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
            "RETURN c.id, r.id, r.name ORDER BY c.id, r.id"):
        if cid and cid not in out:
            out[cid] = (rid, rname)
    return out


@pass_memo.memo("rel.religion_of", r"FOLLOWS_RELIGION|\.name\b|ReligionNode\s*\{[^}]*\bname\b")
def religion_of(conn, cid):
    """(religion_id, name) of a character's open faith, or (None, None).
    The id may be a legacy id (rel_pagan) — doctrine reads resolve aliases."""
    if not cid:
        return (None, None)
    snap = _open_faith_all(conn)
    if snap is not None:
        return snap.get(cid, (None, None))
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
               "RETURN r.id, r.name ORDER BY r.id LIMIT 1", {"id": cid})
    return (row[0], row[1]) if row else (None, None)


def secret_religion_of(conn, cid):
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:SECRETLY_FOLLOWS]->(r:ReligionNode) "
               "RETURN r.id LIMIT 1", {"id": cid})
    return row[0] if row else None


def doctrine_of(conn, cid, key, default=None):
    rid, _ = religion_of(conn, cid)
    if rid is None:
        return default
    return catalog.doctrine(rid, key, default)


def state_religion_of_title(conn, title_id):
    row = _one(conn,
               "MATCH (t:TitleNode {id: $id})-[:STATE_RELIGION]->(r:ReligionNode) "
               "RETURN r.id LIMIT 1", {"id": title_id})
    return row[0] if row else None


class _FaithIndex:
    """Every title capital with a state religion, and the CONTAINS tree, read once for a daily
    pass (pass memo): caps[location] = [(tier, religion id)], parents[child] = [parent ids]."""
    __slots__ = ("caps", "parents")


@pass_memo.snapshot("rel.faith_index",
                    r"CAPITAL_LOCATION|STATE_RELIGION|CONTAINS|\btier\b")
def _faith_index(conn):
    idx = _FaithIndex()
    idx.caps = {}
    for lid, tier, rid in _rows(
            conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode), "
                  "(t)-[:STATE_RELIGION]->(r:ReligionNode) RETURN l.id, t.tier, r.id"):
        idx.caps.setdefault(lid, []).append((tier, rid))
    idx.parents = {}
    for pid, cid in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                                "RETURN p.id, c.id"):
        idx.parents.setdefault(cid, []).append(pid)
    return idx


def _faith_rows_from(idx, location_id):
    """county_faith's two queries over the index: the location's own capital titles, else the
    titles whose capital CONTAINS it within 1..3 hops."""
    rows = list(idx.caps.get(location_id, ()))
    if not rows:
        level = [location_id]
        for _ in range(3):
            nxt = []
            for x in level:
                nxt.extend(idx.parents.get(x, ()))
            level = nxt
            for anc in level:
                rows.extend(idx.caps.get(anc, ()))
    return rows


def county_faith(conn, location_id):
    """The state religion governing a location: the lowest-tier title whose
    capital county IS this location or CONTAINS it (1..3 hops). Falls back
    to Catholicism so callers never branch on None."""
    idx = _faith_index(conn)
    if idx is None:
        return _county_faith_q(conn, location_id)
    rows = _faith_rows_from(idx, location_id)
    if rows:
        tier_rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
        rows.sort(key=lambda r: (tier_rank.get(r[0], 9), r[1]))
        got = rows[0][1]
    else:
        got = "rel_catholic"
    if pass_memo.verify_on():
        want = _county_faith_q(conn, location_id)
        if got != want:
            pass_memo.mismatch("rel.county_faith", got, want)
        return want
    return got


def _county_faith_q(conn, location_id):
    rows = _rows(conn,
                 "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $id}), "
                 "(t)-[:STATE_RELIGION]->(r:ReligionNode) RETURN t.tier, r.id",
                 {"id": location_id})
    if not rows:
        rows = _rows(conn,
                     "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode)"
                     "-[:CONTAINS*1..3]->(l:LocationNode {id: $id}), "
                     "(t)-[:STATE_RELIGION]->(r:ReligionNode) RETURN t.tier, r.id",
                     {"id": location_id})
    if not rows:
        return "rel_catholic"
    tier_rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
    rows.sort(key=lambda r: (tier_rank.get(r[0], 9), r[1]))
    return rows[0][1]


def fort_faith(conn, fort_id):
    """A fort's faith: its titled lord's religion, else the county's state
    religion. (Absorbs household_generator._fort_religion, but returns an id;
    use fort_faith_name for the legacy name-shaped call sites.)"""
    row = _one(conn,
               "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}), "
               "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
               "RETURN r.id ORDER BY r.id LIMIT 1", {"id": fort_id})
    if row:
        return row[0]
    row = _one(conn,
               "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
               "<-[:CONTAINS]-(f:LocationNode {id: $id}), "
               "(c)-[:HOLDS_TITLE]->(:TitleNode), (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
               "RETURN r.id ORDER BY r.id LIMIT 1", {"id": fort_id})
    if row:
        return row[0]
    return county_faith(conn, fort_id)


def name_of(conn, rel_id):
    row = _one(conn, "MATCH (r:ReligionNode {id: $id}) RETURN r.name",
               {"id": rel_id})
    return row[0] if row else catalog.get(rel_id)["name"]


# faith cache for hot read paths (baseline_relation runs per uncached pair);
# follow() invalidates, so conversions bite immediately
_FAITH_CACHE = {}
_FERVOR_CACHE = {"at": None, "by_id": {}}


def cached_faith(conn, cid):
    if cid not in _FAITH_CACHE:
        _FAITH_CACHE[cid] = religion_of(conn, cid)[0]
    return _FAITH_CACHE[cid]


def _fervor_of(conn, rel_id):
    import time as _time
    now = _time.monotonic()
    if _FERVOR_CACHE["at"] is None or now - _FERVOR_CACHE["at"] > 60:
        _FERVOR_CACHE["by_id"] = {r[0]: int(r[1] or 50) for r in _rows(
            conn, "MATCH (r:ReligionNode) RETURN r.id, r.fervor")}
        _FERVOR_CACHE["at"] = now
    return _FERVOR_CACHE["by_id"].get(rel_id, 50)


_TOL_OPINION = {4: 0, 3: -5, 2: -10, 1: -15, 0: -25}


def faith_term(conn, a_rid, b_rid):
    """The pure faith term (0 .. -25): how faith a_rid regards faith b_rid,
    scaled by a's fervor. interfaith_opinion is this plus the excommunicate
    surcharge; reprice_faith takes the difference of two of these."""
    if not a_rid or not b_rid:
        return 0
    term = _TOL_OPINION.get(catalog.tolerance(a_rid, b_rid), 0)
    if term:
        term = int(term * _fervor_of(conn, catalog.resolve_id(a_rid)) / 50.0)
    return term


def interfaith_opinion(conn, a_cid, b_cid):
    """How a's faith regards b's, as an opinion term (0 .. -25), scaled by
    the fervor of a's faith — hot lands hate harder. Excommunicates take a
    flat extra -20 from their own former co-religionists (M13)."""
    a_rid = cached_faith(conn, a_cid)
    b_rid = cached_faith(conn, b_cid)
    if not a_rid or not b_rid:
        return 0
    term = faith_term(conn, a_rid, b_rid)
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.excommunicated, false)",
                   {"id": b_cid})
        if row and row[0] and catalog.resolve_id(a_rid) == catalog.resolve_id(b_rid):
            term -= 20
    except Exception:
        pass  # column appears with religion_mechanics.ensure_schema
    return term


REPRICE_MAX_KNOWERS = 300    # per kind of acquaintance (met / has an opinion), ordered by id
REPRICE_LEDGER_MAX = 30       # entries kept in religion_state["faith_priced"]


def reprice_faith(conn, cid, old_rid, new_rid):
    """THE FAITH IRE RE-PRICED (marriage under strain P6, user 11-02). interfaith_opinion is
    applied only when an opinion is first seeded; this is the other half. When a soul's faith
    becomes PUBLIC or changes publicly (religion_mechanics.declare_faith, the rite of reception,
    a secret revealed by the monthly pass or exposed at a church-court trial), every soul who
    KNOWS him - has an OPINION_OF edge toward him or HAS_MET him, living, at most
    REPRICE_MAX_KNOWERS of each by id - has their faith term toward him moved by the DELTA
    between what their faith thought of his old faith and thinks of his new, through
    religion_mechanics._bump_edge (the clamped OPINION_OF writer). A stranger does not move.

    IDEMPOTENT per (cid, change): GameState.religion_state["faith_priced"][cid] = [public faith
    when last priced, faith the world last priced him as]. The same change twice, or an exposure
    followed by the declaration of the same faith, prices once; a ledger entry whose public
    faith is no longer `old_rid` (he changed some other way since) is ignored.
    -> number of souls moved (0 when nothing to do)."""
    old, new = catalog.resolve_id(old_rid or ""), catalog.resolve_id(new_rid or "")
    if not cid or not new or old == new:
        return 0
    import json as _json
    row = _one(conn, "MATCH (g:GameState) RETURN g.religion_state")
    try:
        state = _json.loads(row[0]) if row and row[0] else {}
    except Exception:
        state = {}
    ledger = state.get("faith_priced") or {}
    ent = ledger.get(cid)
    if ent and ent[0] == old:
        old_priced = ent[1]
    else:
        old_priced = old
    if old_priced == new:
        return 0
    moved = _move_knowers(conn, cid, old_priced, new)
    ledger.pop(cid, None)
    ledger[cid] = [old, new]
    _trim_ledger(conn, ledger)
    state["faith_priced"] = ledger
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s",
                 {"s": _json.dumps(state)})
    return moved


def _trim_ledger(conn, ledger):
    """Keep faith_priced to REPRICE_LEDGER_MAX (the column is a JSON string - Kuzu big-string law). A
    SETTLED entry (the soul's open faith IS what he was priced as) is never needed again, so the monthly
    commoner drift cannot evict an EXPOSED one (priced as his hidden faith while his open faith is still
    the old): settled entries go first, oldest first; only then the oldest of all."""
    if len(ledger) <= REPRICE_LEDGER_MAX:
        return
    for cid in list(ledger):
        if len(ledger) <= REPRICE_LEDGER_MAX:
            return
        pub = religion_of(conn, cid)[0]
        if pub and catalog.resolve_id(pub) == ledger[cid][1]:
            ledger.pop(cid)
    while len(ledger) > REPRICE_LEDGER_MAX:
        ledger.pop(next(iter(ledger)))


def recant_faith(conn, cid):
    """An exposed soul who then ABJURES the hidden faith (the monthly pass's recant, a trial's recant):
    the world priced him by the faith he hid (reprice_faith's ledger), so the knowers are moved back to
    pricing him by his open faith. No entry, or one already settled, moves nobody.
    -> number of souls moved."""
    import json as _json
    row = _one(conn, "MATCH (g:GameState) RETURN g.religion_state")
    try:
        state = _json.loads(row[0]) if row and row[0] else {}
    except Exception:
        state = {}
    ledger = state.get("faith_priced") or {}
    ent = ledger.get(cid)
    pub = religion_of(conn, cid)[0]
    if not ent or not pub:
        return 0
    pub = catalog.resolve_id(pub)
    ledger.pop(cid, None)
    state["faith_priced"] = ledger
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": _json.dumps(state)})
    if ent[1] == pub:
        return 0
    return _move_knowers(conn, cid, ent[1], pub)


def _move_knowers(conn, cid, from_rid, to_rid):
    """Move every knower's faith term toward `cid` by the delta between pricing him as `from_rid` and as
    `to_rid`. -> souls moved."""
    new, old_priced = to_rid, from_rid
    knowers = {}
    for q in ("MATCH (k:Character)-[:OPINION_OF]->(c:Character {id: $c}), "
              "(k)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "WHERE k.id <> $c AND coalesce(k.is_dead, false) = false "
              "RETURN k.id, r.id ORDER BY k.id LIMIT " + str(REPRICE_MAX_KNOWERS),
              "MATCH (k:Character)-[:HAS_MET]->(c:Character {id: $c}), "
              "(k)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "WHERE k.id <> $c AND coalesce(k.is_dead, false) = false "
              "RETURN k.id, r.id ORDER BY k.id LIMIT " + str(REPRICE_MAX_KNOWERS)):
        for kid, krid in _rows(conn, q, {"c": cid}):
            knowers.setdefault(kid, krid)
    from db import religion_mechanics as _rm
    moved = 0
    for kid in sorted(knowers):
        delta = (faith_term(conn, knowers[kid], new)
                 - faith_term(conn, knowers[kid], old_priced))
        if delta:
            _rm._bump_edge(conn, kid, cid, "OPINION_OF", delta)
            moved += 1
    return moved


def set_state_faith(conn, title_id, rel_id):
    """Replace a title's STATE_RELIGION edge. A secret_only faith (atheism) may be a realm's
    official faith ONLY when the title's holder publicly follows it (P6, user 11-02) - the
    ruler's own profession makes it so. Returns True when written."""
    rid = catalog.resolve_id(rel_id)
    ent = catalog.CATALOG.get(rid)
    if not ent or not _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id", {"t": title_id}):
        return False
    if ent.get("secret_only"):
        row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}), "
                         "(c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                         "WHERE coalesce(c.is_dead, false) = false "
                         "RETURN r.id ORDER BY c.id LIMIT 1", {"t": title_id})
        if not row or catalog.resolve_id(row[0]) != rid:
            return False
    conn.execute("MATCH (t:TitleNode {id: $t})-[e:STATE_RELIGION]->(:ReligionNode) DELETE e",
                 {"t": title_id})
    conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) "
                 "CREATE (t)-[:STATE_RELIGION]->(r)", {"t": title_id, "r": rid})
    return True


# ---------------------------------------------------------------------------
# writes
# ---------------------------------------------------------------------------

def grant_piety(conn, cid, delta, reason=""):
    """The one gate every mechanical piety change passes through (the LLM
    referee writes piety separately; both clamp to 0..100). Returns the new
    value, or None if the character is unknown."""
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.piety, 50)", {"id": cid})
    if not row:
        return None
    new = max(0, min(100, int(row[0]) + int(delta)))
    conn.execute("MATCH (c:Character {id: $id}) SET c.piety = $p",
                 {"id": cid, "p": new})
    return new

def follow(conn, cid, rel_id):
    """Point a character's FOLLOWS_RELIGION at rel_id (delete-then-create;
    a soul has exactly one open faith). The node must exist — ensure_religions
    runs at world open, and world-gen seeds the full set."""
    conn.execute(
        "MATCH (c:Character {id: $id})-[e:FOLLOWS_RELIGION]->(:ReligionNode) "
        "DELETE e", {"id": cid})
    conn.execute(
        "MATCH (c:Character {id: $id}), (r:ReligionNode {id: $rid}) "
        "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
        {"id": cid, "rid": catalog.resolve_id(rel_id)})
    _FAITH_CACHE.pop(cid, None)
    # The figure's key reads the faith (a hair style a faith owns, adapter._hair_who; wardrobe
    # variety 2026-12-10): drop the cached key so the next body_for recomputes it. Never raises.
    try:
        from db import body_bake as _bb
        _bb.invalidate(cid)
    except Exception:
        pass


RELIGIOUS_SUBCATS = {"Shrine", "Chapel", "Church", "Monastery", "Cathedral"}


def roll_faith(state_rel, seed_key, urban=False):
    """Pure, deterministic commoner faith roll: 88% the local state religion,
    12% a minority — Jewish weight concentrates in towns, Bogomils bloom
    inside Christendom, the remainder is the state faith's nearest kin."""
    state = catalog.resolve_id(state_rel or "rel_catholic")
    if h01(f"faith|{seed_key}") < 0.88:
        return state
    state_entry = catalog.get(state)
    pool = [("rel_jewish", 0.25 if urban else 0.05)]
    if state_entry["group"] == "christian" and state != "rel_cathar":
        pool.append(("rel_cathar", 0.25))
    kin = [rid for rid, e in catalog.CATALOG.items()
           if e["group"] == state_entry["group"] and rid != state
           and not e["legacy"] and rid != "rel_cathar"]
    for rid in sorted(kin):
        pool.append((rid, 0.35 / max(1, len(kin))))
    total = sum(w for _, w in pool) or 1.0
    pick = h01(f"faithpick|{seed_key}") * total
    acc = 0.0
    for rid, w in pool:
        acc += w
        if pick < acc:
            return rid
    return state


def assign_faith(conn, cid, location_id, seed_key, loc_type=None,
                 state_rel=None):
    """roll_faith + edge write. Pass state_rel when the caller already knows
    the local state religion (one county_faith query per structure, not per
    soul). Returns the id."""
    state = state_rel or county_faith(conn, location_id)
    urban = (loc_type or "").lower() in ("city", "town", "settlement")
    chosen = roll_faith(state, seed_key, urban=urban)
    follow(conn, cid, chosen)
    return chosen
