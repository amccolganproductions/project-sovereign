"""Viewer-anchored BULK reads for hot paths (movement-overhaul W1/W2).

The room roster and the circle panels used to pay 4-25 point queries PER
CHARACTER; on Kuzu every round-trip is real time, and a 92-soul hall paid
44,596 of them in one /api/room call (see db/perf_baseline_w0.json). Each
helper here answers the same question for a WHOLE id-list in a bounded
number of queries, byte-compatible with the point-read it replaces.

Kuzu 0.11.3 house rules honored throughout:
  - no recursive Cypher (`*0..`/ANY unreliable) — callers walk maps in Python;
  - the graph is a MULTIGRAPH (no uniqueness constraints): DISTINCT on
    membership queries, first-wins on scalar maps — matching the point
    reads, which only ever consumed their first row;
  - `on` is a reserved parameter name — never used;
  - empty id-lists short-circuit before touching kuzu.
"""


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def relations_to(conn, ids, target_id):
    """{cid: {opinion,trust,fear,attraction}} of each id TOWARD target_id —
    the bulk twin of main.get_relations, drama drift and clamps included."""
    ids = [i for i in ids if i]
    out = {cid: {"opinion": 0, "trust": 0, "fear": 0, "attraction": 0}
           for cid in ids}
    if not ids:
        return out
    for key, rel in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF"),
                     ("fear", "FEAR_OF"), ("attraction", "ATTRACTION_TO")):
        seen = set()  # first-wins: the point read consumed only its first row
        for cid, score in _rows(
                conn,
                f"MATCH (a:Character)-[r:{rel}]->(b:Character {{id: $t}}) "
                "WHERE a.id IN $ids RETURN a.id, r.score",
                {"t": target_id, "ids": ids}):
            if cid in seen or cid not in out or score is None:
                continue
            seen.add(cid)
            out[cid][key] = score
    return out


def family_set(conn, viewer_id, ids):
    """Which of `ids` are family to the viewer — the union of the five
    point checks the room loop ran per NPC (spouse, parent, child, shared
    parent, shared child)."""
    ids = [i for i in ids if i]
    fam = set()
    if not ids:
        return fam
    p = {"v": viewer_id, "ids": ids}
    for q in (
        "MATCH (a:Character {id: $v})-[:MARRIED_TO]-(b:Character) "
        "WHERE b.id IN $ids RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $v})-[:IS_CHILD_OF]->(b:Character) "
        "WHERE b.id IN $ids RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $v})<-[:IS_CHILD_OF]-(b:Character) "
        "WHERE b.id IN $ids RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $v})-[:IS_CHILD_OF]->(p:Character)"
        "<-[:IS_CHILD_OF]-(b:Character) WHERE b.id IN $ids "
        "RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $v})-[:IS_PARENT_OF]->(c:Character)"
        "<-[:IS_PARENT_OF]-(b:Character) WHERE b.id IN $ids "
        "RETURN DISTINCT b.id",
    ):
        fam.update(r[0] for r in _rows(conn, q, p))
    return fam


def met_set(conn, viewer_id, ids):
    """Which of `ids` the viewer HAS_MET (either direction, like the point
    read)."""
    ids = [i for i in ids if i]
    if not ids:
        return set()
    return {r[0] for r in _rows(
        conn,
        "MATCH (a:Character {id: $v})-[:HAS_MET]-(b:Character) "
        "WHERE b.id IN $ids RETURN DISTINCT b.id",
        {"v": viewer_id, "ids": ids})}


class CircleReadCtx:
    """Request-scoped read maps for the circle panels (W2).

    Built once per /api/player/circle call by build_circle_ctx; threaded as
    an optional `ctx=` through player_api's row builders and
    schedule_model.resolve_schedule. Every method answers EXACTLY what the
    point read it replaces answered — ctx=None keeps the original queries,
    which is both the fail-open path and the equivalence oracle
    (db/circle_probe.py diffs the two).
    """

    def __init__(self, conn, viewer):
        self.conn = conn
        self.viewer = viewer
        self.loc = {}       # loc_id -> (id, name, type, x, y)
        self.parent = {}    # child loc_id -> parent loc_id (first-wins)
        self.located = {}   # cid -> loc_id (first-wins)
        self.home_ids = {}  # cid -> home_id string
        self.council_of = {}  # cid -> council_of string
        self.flags = {}     # cid -> (deceased, is_noble, dob, gender, roles)
        self.met = set()    # viewer HAS_MET
        self.named = None   # KNOWS_NAME set; None = fail-open
        self.sleeps = {}    # cid -> bed loc_id
        self.works_at = {}  # cid -> workplace Structure loc_id (WORKS_AT)
        self.titled = set() # cids holding any title
        self.faith = {}     # cid -> open-faith religion id (first-wins; day of rest)
        self._confined = None   # the held among self.flags, read once on first ask (day of rest)
        self.journeys = []  # parsed GameState.journeys
        self.clock = (None, 480)
        self.tiers = {}     # familiarity.tiers_for output
        self._now_abs = None

    # -- node & containment ---------------------------------------------
    def node(self, loc_id):
        """(id, name, type, x, y) or None — the _node/_located_node shape."""
        return self.loc.get(loc_id)

    def node_dict(self, loc_id):
        row = self.loc.get(loc_id)
        if not row:
            return None
        return {"id": row[0], "name": row[1], "type": row[2],
                "x": row[3], "y": row[4]}

    def parent_row(self, loc_id):
        p = self.parent.get(loc_id)
        return self.loc.get(p) if p else None

    def ancestor_ids(self, loc_id, max_hops=8):
        """The node itself + its containment ancestry (chain semantics)."""
        out, seen = set(), set()
        cur = loc_id
        while cur and cur not in seen and len(out) < max_hops:
            if cur not in self.loc:
                break
            seen.add(cur)
            out.add(cur)
            cur = self.parent.get(cur)
        return out

    def walk_to_types(self, loc_id, types, max_hops):
        """First node (self included) of one of `types`, walking CONTAINS up."""
        cur = loc_id
        for _hop in range(max_hops):
            if cur is None:
                return None
            row = self.loc.get(cur)
            if row is None:
                return None
            if row[2] in types:
                return self.node_dict(cur)
            cur = self.parent.get(cur)
        return None

    # -- the exact shapes schedule_model consumes -------------------------
    def journey_of(self, cid):
        for j in self.journeys:
            if j.get("char_id") == cid:
                return j
            party = j.get("party") or {}
            if cid in (party.get("companions") or []) \
                    or cid in (party.get("guards") or []):
                return j
        return None

    def roles_of(self, cid):
        f = self.flags.get(cid)
        return list(f[4] or []) if f else []

    def is_noble(self, cid):
        f = self.flags.get(cid)
        return bool(f[1]) if f else False

    def faith_of(self, cid):
        """The open faith id of `cid` (religion.religion_of(...)[0]). A soul the ctx
        preloaded answers from the map, with NO point-read fallback for one that has no
        FOLLOWS_RELIGION edge (the point read would find none either); a soul it never
        loaded is read from the graph."""
        if cid in self.flags:
            return self.faith.get(cid)
        from db import religion
        return religion.religion_of(self.conn, cid)[0]

    def confined_of(self, cid):
        """Is `cid` held by the law (gaoled, in the stocks, a prisoner)? ONE read for every soul
        the ctx loaded, made the first time anyone asks (an ordinary day never asks); a soul it
        never loaded is asked on its own. holy_day.confined_among is the one test."""
        from db import holy_day
        if cid not in self.flags:
            return cid in holy_day.confined_among(self.conn, [cid])
        if self._confined is None:
            self._confined = holy_day.confined_among(self.conn, list(self.flags))
        return cid in self._confined

    def home_of(self, cid):
        return self.node_dict(self.located.get(cid))

    def bed_of(self, cid):
        return self.node_dict(self.sleeps.get(cid))

    def workplace_of(self, cid):
        return self.node_dict(self.works_at.get(cid))

    def settlement_of(self, node):
        if not node:
            return None
        return self.walk_to_types(
            node["id"], ("Settlement", "Village", "Fortification", "Hamlet", "County"), 6)   # (MIRROR schedule_model)

    def fort_of(self, node):
        if not node:
            return None
        return self.walk_to_types(node["id"], ("Fortification",), 4)

    def now_abs(self):
        if self._now_abs is None:
            from db import drama_engine
            self._now_abs = drama_engine.now_abs(self.conn)
        return self._now_abs


def build_circle_ctx(conn, viewer, cids, fam_ids=None):
    """~15 flat queries whatever the member count (plus tiers_for's seven).

    The two full-table scans (LocationNode attrs + the CONTAINS parent map)
    are each ONE query returning a few thousand rows — cheaper than the
    hundreds of per-hop point reads the chain walks used to pay."""
    ctx = CircleReadCtx(conn, viewer)
    ids = [i for i in dict.fromkeys(cids) if i]
    for r in _rows(conn,
                   "MATCH (l:LocationNode) RETURN l.id, l.name, l.type, l.x, l.y"):
        ctx.loc.setdefault(r[0], (r[0], r[1], r[2], r[3], r[4]))
    for child, parent in _rows(
            conn, "MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                  "RETURN b.id, a.id"):
        ctx.parent.setdefault(child, parent)
    if ids:
        p = {"ids": ids}
        for cid, lid in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                      "WHERE c.id IN $ids RETURN c.id, l.id", p):
            ctx.located.setdefault(cid, lid)
        try:
            _char_rows = _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids "
                      "RETURN c.id, coalesce(c.is_dead, false), c.is_noble, "
                      "c.dob, c.gender, c.roles, coalesce(c.home_id, ''), "
                      "coalesce(c.council_of, '')", p)
            for cid, dead, noble, dob, gender, roles, hid, cof in _char_rows:
                ctx.flags.setdefault(cid, (bool(dead), noble, dob, gender,
                                           roles or []))
                if hid:
                    ctx.home_ids.setdefault(cid, str(hid))
                if cof:
                    ctx.council_of.setdefault(cid, str(cof))
        except Exception:
            for cid, dead, noble, dob, gender, roles in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "RETURN c.id, coalesce(c.is_dead, false), c.is_noble, "
                          "c.dob, c.gender, c.roles", p):
                ctx.flags.setdefault(cid, (bool(dead), noble, dob, gender,
                                           roles or []))
        for cid, bed in _rows(
                conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                      "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id", p):
            ctx.sleeps.setdefault(cid, bed)
        for cid, rid in _rows(
                conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                      "WHERE c.id IN $ids RETURN c.id, r.id", p):
            ctx.faith.setdefault(cid, rid)
        ctx.titled = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                  "WHERE c.id IN $ids RETURN DISTINCT c.id", p)}
        try:
            from db import workplace as _wp
        except ImportError:
            _wp = None
        if _wp is not None:
            ctx.works_at = _wp.bulk_workplaces(conn, ids) or {}
    ctx.met = met_set(conn, viewer, ids)
    from db import name_knowledge as _nk
    ctx.named = _nk.named_set(conn, viewer)
    row = _rows(conn,
                "MATCH (g:GameState) RETURN g.current_date, g.current_time, "
                "g.journeys")
    if row:
        d, t, j = row[0]
        ctx.clock = (d, t if t is not None else 480)
        try:
            import json as _json
            ctx.journeys = _json.loads(j) if j else []
        except (TypeError, ValueError):
            ctx.journeys = []
    from db import familiarity as _fam
    ctx.tiers = _fam.tiers_for(conn, viewer, ids, fam_ids=fam_ids)
    return ctx


def enrichment_maps(conn, ids):
    """(titles, heirs, religion, spouse) maps for fetch_characters' in-scene
    enrichment — 4 queries total instead of 4 per character.

    titles:   cid -> [title_name, ...]
    heirs:    cid -> [(title_name, line_of_succession), ...]
    religion: cid -> religion name        (first-wins)
    spouse:   cid -> [spouse name, ...]   (EVERY wife, sorted by name)
    """
    ids = [i for i in ids if i]
    titles, heirs, religion, spouse = {}, {}, {}, {}
    if not ids:
        return titles, heirs, religion, spouse
    p = {"ids": ids}
    for cid, name in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE c.id IN $ids RETURN c.id, t.name", p):
        titles.setdefault(cid, []).append(name)
    for cid, name, rank in _rows(
            conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode) "
                  "WHERE c.id IN $ids "
                  "RETURN c.id, t.name, r.line_of_succession", p):
        heirs.setdefault(cid, []).append((name, rank))
    for cid, name in _rows(
            conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "WHERE c.id IN $ids RETURN c.id, r.name", p):
        religion.setdefault(cid, name)
    # EVERY WIFE (2026-09-03). This kept the FIRST name and dropped the rest,
    # so a lord with several wives was "Married to: <one of them>" in every
    # fact line the reader builds. Marriage is written BOTH ways, so the
    # undirected match returns each pair twice — dedupe on the spouse's ID,
    # never on the name (two wives may share one).
    _seen_pairs = set()
    for cid, sid, name in _rows(
            conn, "MATCH (c:Character)-[:MARRIED_TO]-(s:Character) "
                  "WHERE c.id IN $ids RETURN c.id, s.id, s.name", p):
        if (cid, sid) in _seen_pairs:
            continue
        _seen_pairs.add((cid, sid))
        spouse.setdefault(cid, []).append(name)
    for _names in spouse.values():
        _names.sort()   # deterministic order for the prompt's fact line
    return titles, heirs, religion, spouse
