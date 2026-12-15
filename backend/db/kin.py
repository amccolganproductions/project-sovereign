"""Close kin of a soul — the one reading wave 3 (realm statecraft) shares.

A ruler's CLOSE KIN are the souls a marriage alliance can run through and a
match can be made for: himself, his parents, his children, his siblings and
his grandchildren (CK3's close family). Living only.

Children and parents are read by BOTH edge conventions (some generators write
IS_PARENT_OF, some IS_CHILD_OF, most both — generate_rulers._children_ids asks
the same pair). Siblings are joined through a shared parent: there is no
sibling edge.

The four older `_kin_of` helpers (death_narrative, council_session,
noble_travel, generate_rulers) each serve their own caller and are left alone.
"""

from db import pass_memo


class KinGraph:
    """Every parent / child / marriage edge and the dead, read once (pass memo, perf plan phase 2).

    pc[a][b] = how many IS_PARENT_OF edges a->b; pp is the same map reversed (pp[b][a]);
    cc[a][b] = IS_CHILD_OF edges a->b ("a is a child of b"); cp reversed; mar[a] = the souls a is
    MARRIED_TO in either direction; dead = ids with is_dead true. (The edge counts are kept for
    a reader that needs multiplicity; none does yet.)"""
    __slots__ = ("pc", "pp", "cc", "cp", "mar", "dead")


def _edge_maps(conn, rel):
    fwd, back = {}, {}
    res = conn.execute(f"MATCH (a:Character)-[:{rel}]->(b:Character) RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        if not a or not b:
            continue
        f = fwd.setdefault(a, {})
        f[b] = f.get(b, 0) + 1
        k = back.setdefault(b, {})
        k[a] = k.get(a, 0) + 1
    return fwd, back


def _mar_read(conn):
    mar = {}
    res = conn.execute("MATCH (a:Character)-[:MARRIED_TO]->(b:Character) RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        if a and b:
            mar.setdefault(a, set()).add(b)
            mar.setdefault(b, set()).add(a)
    return mar


def _dead_read(conn):
    dead = set()
    res = conn.execute("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true RETURN c.id")
    while res.has_next():
        dead.add(res.get_next()[0])
    return dead


@pass_memo.snapshot("kin.pc", r"IS_PARENT_OF")
def _pc_snap(conn):
    return _edge_maps(conn, "IS_PARENT_OF")


@pass_memo.snapshot("kin.cc", r"IS_CHILD_OF")
def _cc_snap(conn):
    return _edge_maps(conn, "IS_CHILD_OF")


@pass_memo.snapshot("kin.mar", r"MARRIED_TO")
def _mar_snap(conn):
    return _mar_read(conn)


@pass_memo.snapshot("kin.dead", r"is_dead|Character\s*\{")
def _dead_snap(conn):
    return _dead_read(conn)


# The index is dropped by any write that names a parent / child / marriage edge or is_dead, and
# built again by the next read: a birth, a marriage and a death are the only writers in a pass.
# Each component rides its own narrower snapshot so a MARRIED_TO write does not re-scan IS_PARENT_OF/IS_CHILD_OF/dead.
@pass_memo.snapshot("kin.graph", r"IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|is_dead")
def graph(conn):
    g = KinGraph()
    pc = _pc_snap(conn)
    g.pc, g.pp = pc if pc is not None else _edge_maps(conn, "IS_PARENT_OF")
    cc = _cc_snap(conn)
    g.cc, g.cp = cc if cc is not None else _edge_maps(conn, "IS_CHILD_OF")
    mar = _mar_snap(conn)
    g.mar = mar if mar is not None else _mar_read(conn)
    dead = _dead_snap(conn)
    g.dead = dead if dead is not None else _dead_read(conn)
    return g


_NONE = {}


def g_children(g, cid):
    out = set(g.pc.get(cid, _NONE)) | set(g.cp.get(cid, _NONE))
    out -= g.dead
    out.discard(cid)
    return out


def g_parents(g, cid):
    out = set(g.pp.get(cid, _NONE)) | set(g.cc.get(cid, _NONE))
    out -= g.dead
    out.discard(cid)
    return out


def g_siblings(g, cid):
    """Living souls sharing a parent (any parent, living or dead) by the same edge convention."""
    out = set()
    for p in g.pp.get(cid, _NONE):
        out.update(g.pc.get(p, _NONE))
    for p in g.cc.get(cid, _NONE):
        out.update(g.cp.get(p, _NONE))
    out -= g.dead
    out.discard(cid)
    return out


def g_spouses(g, cid):
    out = set(g.mar.get(cid, ())) - g.dead
    out.discard(cid)
    return out


def g_close_kin_set(g, a):
    """household_generator.close_kin_set's three patterns, dead or alive."""
    out = set(g.pc.get(a, _NONE)) | set(g.pp.get(a, _NONE)) | set(g.cc.get(a, _NONE)) \
        | set(g.cp.get(a, _NONE))
    # (verified against the per-query path: Kuzu DOES bind the same edge twice across the comma-free
    # two-hop pattern, so `a` itself is in the answer whenever a has a parent)
    for x in g.pp.get(a, _NONE):
        out.update(g.pc.get(x, _NONE))
    for x in g.cc.get(a, _NONE):
        out.update(g.cp.get(x, _NONE))
    return out


def g_family(g, v):
    """deed_record._family_of: parents, children, spouses (either edge) and siblings (a shared
    IS_PARENT_OF parent), dead or alive, self out."""
    out = (set(g.pc.get(v, _NONE)) | set(g.pp.get(v, _NONE)) | set(g.cc.get(v, _NONE))
           | set(g.cp.get(v, _NONE)) | set(g.mar.get(v, ())))
    for x in g.pp.get(v, _NONE):
        out.update(g.pc.get(x, _NONE))
    out.discard(v)
    return out


class SocialGraph:
    """IS_FRIEND and IS_RIVAL as undirected neighbour sets (a pass memo, like KinGraph)."""
    __slots__ = ("friend", "rival")


@pass_memo.snapshot("kin.social", r"IS_FRIEND|IS_RIVAL")
def social(conn):
    g = SocialGraph()
    out = []
    for rel in ("IS_FRIEND", "IS_RIVAL"):
        m = {}
        res = conn.execute(f"MATCH (a:Character)-[:{rel}]->(b:Character) RETURN a.id, b.id")
        while res.has_next():
            a, b = res.get_next()
            if a and b:
                m.setdefault(a, set()).add(b)
                m.setdefault(b, set()).add(a)
        out.append(m)
    g.friend, g.rival = out
    return g


def answer_social(conn, label, cid, fast, slow):
    """answer(), for the friend / rival sets."""
    g = social(conn)
    if g is None:
        return slow(conn, cid)
    got = fast(g, cid)
    if pass_memo.verify_on():
        want = slow(conn, cid)
        if got != want:
            pass_memo.mismatch(label, got, want)
        return want
    return got


def answer(conn, label, cid, fast, slow):
    """fast(graph, cid) inside a pass, slow(conn, cid) (the per-query path) everywhere else.
    With SOVEREIGN_PASS_MEMO_VERIFY both run and the SLOW answer is returned, so a wrong index
    could never change a run being checked."""
    g = graph(conn)
    if g is None:
        return slow(conn, cid)
    got = fast(g, cid)
    if pass_memo.verify_on():
        want = slow(conn, cid)
        if got != want:
            pass_memo.mismatch(label, got, want)
        return want
    return got


def _ids(conn, query, params):
    res = conn.execute(query, params)
    out = set()
    while res.has_next():
        v = res.get_next()[0]
        if v:
            out.add(v)
    return out


_CHILDREN_Q = (
    "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
    "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id",
    "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $id}) "
    "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id",
)
_PARENTS_Q = (
    "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
    "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
    "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) "
    "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
)
# Siblings need the parent whether or not the parent still lives.
_SIBLINGS_Q = (
    "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
    "(p)-[:IS_PARENT_OF]->(s:Character) "
    "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
    "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)"
    "<-[:IS_CHILD_OF]-(s:Character) "
    "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
)


def _children_q(conn, cid):
    out = set()
    for q in _CHILDREN_Q:
        out |= _ids(conn, q, {"id": cid})
    out.discard(cid)
    return out


def children_of(conn, cid):
    return answer(conn, "kin.children_of", cid, g_children, _children_q)


def _parents_q(conn, cid):
    out = set()
    for q in _PARENTS_Q:
        out |= _ids(conn, q, {"id": cid})
    out.discard(cid)
    return out


def parents_of(conn, cid):
    return answer(conn, "kin.parents_of", cid, g_parents, _parents_q)


def _siblings_q(conn, cid):
    out = set()
    for q in _SIBLINGS_Q:
        out |= _ids(conn, q, {"id": cid})
    out.discard(cid)
    return out


def siblings_of(conn, cid):
    return answer(conn, "kin.siblings_of", cid, g_siblings, _siblings_q)


def close_kin(conn, cid, include_self=True):
    """Living close kin of `cid`: self (when asked), parents, children,
    siblings, grandchildren. A set of character ids."""
    if not cid:
        return set()
    kids = children_of(conn, cid)
    grand = set()
    for k in sorted(kids):
        grand |= children_of(conn, k)
    out = kids | grand | parents_of(conn, cid) | siblings_of(conn, cid)
    if include_self:
        out.add(cid)
    else:
        out.discard(cid)
    return out
