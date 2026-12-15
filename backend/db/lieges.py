"""Whose man is he? The ONE door for anyone's liege (2026-10-18).

A soul's liege is DERIVED from the title chain, never stored: the living holder
of the title his top held title is DE_FACTO_VASSAL_OF. It replaces the 'Liege'
role, which world generation stamped once on the player's liege and nothing
ever moved — the dead duke kept it, his heir never got it, a duke who lost his
duchy by charter was still "the high sovereign ruler", an independent player
still had a liege.

    liege_title_of(conn, cid)  the title above cid's top title, or None
    liege_of(conn, cid)        that title's living holder, or None
    lieges_of(conn, cids=None) {cid: liege cid} for many souls at once
    player_liege(conn)         liege_of(the player)

None means: unlanded (a courtier, a page, a kinsman — whom HE serves is
council_of / serves_cid, not a liege), a crowned head or an independent lord
(no de facto liege), or a liege title whose seat stands empty. A soul is never
his own liege: his top title is the one tested, so a man holding a county and
the duchy above it answers to the duchy's liege.

The realm TOP (the king above a count's duke: the geld, the prisoner's realm)
is a different question: realm_top_title / realm_top_holder below (war_engine's
realm_top and realm_knowledge.Survey.chain_up answer it for their own lanes).

Whether a soul RULES at all is the same kind of question: top_tier_of,
top_tiers_of, rulers_among, is_ruler read HOLDS_TITLE, never the 'Ruler' /
tier roles (see TITLE_ROLE_WORDS).
"""
try:
    from db import pass_memo
except ImportError:
    import pass_memo


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _alive(alias):
    from db import death_engine as de
    return de.alive(alias)


def _tier_rank(tier):
    from db import death_engine as de
    return de.TIER_ORDER.get(tier or "", 0)


# The player's own anchor titles (world generation's fixed ids) win a tie.
_ANCHORS = ("title_player_realm", "title_player")


@pass_memo.snapshot(
    "lieges.top_all",
    r"HOLDS_TITLE|CAPITAL_LOCATION|CONTAINS|TitleNode|home_id|is_dead|\btier\b",
)
def _top_all(conn):
    """({cid: top_title_id}, {cid: top_tier}) for every living landed soul."""
    tops, tiers = {}, {}
    for cid, tid, tier in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  f"WHERE {_alive('c')} RETURN c.id, t.id, t.tier"):
        r = _tier_rank(tier)
        cur = tops.get(cid)
        if cur is None or r > cur[0]:
            tops[cid] = (r, [tid])
            tiers[cid] = tier
        elif r == cur[0]:
            cur[1].append(tid)
    out = {}
    for cid, (_r, tids) in tops.items():
        tids = sorted(tids)
        if len(tids) > 1:
            anchor = [t for t in _ANCHORS if t in tids]
            tids = anchor[:1] or (_at_home(conn, cid, tids) or tids)
        out[cid] = tids[0]
    return out, tiers


def _top_titles(conn, cids=None):
    """{cid: top held title id}. Highest tier; among equals, the player's
    anchor title, then the title whose land holds his home (a count who
    took a second county still answers for the one he lives in), then the
    lowest id."""
    snap = _top_all(conn)
    if snap is not None:
        top_map = snap[0]
        if cids is None:
            return dict(top_map)
        return {c: top_map[c] for c in cids if c in top_map}
    q = ("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
         f"WHERE {_alive('c')} ")
    params = {}
    if cids is not None:
        q += "AND c.id IN $ids "
        params["ids"] = list(cids)
    q += "RETURN c.id, t.id, t.tier"
    tops = {}
    for cid, tid, tier in _rows(conn, q, params):
        r = _tier_rank(tier)
        cur = tops.get(cid)
        if cur is None or r > cur[0]:
            tops[cid] = (r, [tid])
        elif r == cur[0]:
            cur[1].append(tid)
    out = {}
    for cid, (_r, tids) in tops.items():
        tids = sorted(tids)
        if len(tids) > 1:
            anchor = [t for t in _ANCHORS if t in tids]
            tids = anchor[:1] or (_at_home(conn, cid, tids) or tids)
        out[cid] = tids[0]
    return out


def _at_home(conn, cid, tids):
    """Those of `tids` whose capital land contains cid's home_id (1..3 CONTAINS hops)."""
    hrow = _rows(conn, "MATCH (c:Character {id: $c}) WHERE c.home_id IS NOT NULL "
                       "RETURN c.home_id", {"c": cid})
    if not hrow or not hrow[0][0]:
        return []
    anc, frontier = set(), [hrow[0][0]]
    for _ in range(3):
        nxt = [r[0] for r in _rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE l.id IN $ids RETURN DISTINCT p.id", {"ids": frontier})
            if r[0] and r[0] not in anc]
        if not nxt:
            break
        anc.update(nxt)
        frontier = nxt
    if not anc:
        return []
    rows = _rows(conn,
                 "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                 "WHERE t.id IN $ids AND l.id IN $anc "
                 "RETURN DISTINCT t.id ORDER BY t.id",
                 {"ids": list(tids), "anc": sorted(anc)})
    return [r[0] for r in rows]


def _free(conn, tids):
    """Those of `tids` that won their independence (titles.set_independent):
    no liege, even if a de facto edge lingers until the next boot."""
    if not tids:
        return set()
    return {r[0] for r in _rows(
        conn, "MATCH (t:TitleNode) WHERE t.id IN $ids "
              "AND coalesce(t.independent_since, 0) > 0 RETURN t.id",
        {"ids": list(tids)})}


def top_title(conn, cid):
    """cid's highest held title (by tier, then id), or None if unlanded."""
    return _top_titles(conn, [cid]).get(cid)


def liege_title_of(conn, cid):
    """The DE_FACTO liege title above cid's top title, or None."""
    return title_liege(conn, top_title(conn, cid))


def title_liege(conn, tid, de_jure_fallback=False):
    """The liege TITLE above a given title (DE_FACTO; else DE_JURE when
    asked, as the duchy charter does), or None — always None for a title
    that won its independence."""
    if not tid or _free(conn, [tid]):
        return None
    for rel in ("DE_FACTO_VASSAL_OF",) + (("DE_JURE_VASSAL_OF",) if de_jure_fallback else ()):
        rows = _rows(conn, f"MATCH (t:TitleNode {{id: $t}})-[:{rel}]->(l:TitleNode) "
                           "RETURN l.id ORDER BY l.id", {"t": tid})
        if rows:
            return rows[0][0]
    return None


def holder_of(conn, tid):
    """The living holder of a title (lowest id if ever two), or None."""
    if not tid:
        return None
    rows = _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       f"WHERE {_alive('h')} RETURN h.id ORDER BY h.id",
                 {"t": tid})
    return rows[0][0] if rows else None


def liege_of(conn, cid):
    """cid's liege: the living holder of liege_title_of(cid), or None."""
    h = holder_of(conn, liege_title_of(conn, cid))
    return h if h and h != cid else None


def lieges_of(conn, cids=None):
    """{cid: liege cid} for every landed living soul (or just `cids`), in
    three queries. Souls with no liege are left out of the dict."""
    tops = _top_titles(conn, cids)
    if not tops:
        return {}
    free = _free(conn, set(tops.values()))
    up = {}
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                            "WHERE a.id IN $ids RETURN a.id, b.id ORDER BY a.id, b.id",
                      {"ids": sorted(set(tops.values()) - free)}):
        up.setdefault(a, b)
    holders = {}
    if up:
        for tid, h in _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                  f"WHERE t.id IN $ids AND {_alive('h')} "
                                  "RETURN t.id, h.id ORDER BY t.id, h.id",
                            {"ids": sorted(set(up.values()))}):
            holders.setdefault(tid, h)
    out = {}
    for cid, top in tops.items():
        h = holders.get(up.get(top))
        if h and h != cid:
            out[cid] = h
    return out


# ---------------------------------------------------------------------------
# Station follows the title (2026-10-19, plans/station-follows-title.md)
# ---------------------------------------------------------------------------
# 'Ruler' and the holder tiers are stamped on a soul's roles when he takes a
# title and never taken off when he loses it: a deposed duke kept ruler's
# dress, held court of a morning and could never sit on a council. Whether a
# soul RULES is now read from HOLDS_TITLE. These role words mean nothing on
# their own any more; readers strip them (strip_title_roles) and ask here.
# The female styles (Queen, Empress, Duchess, Countess) are NOT in the set:
# they are also a consort's style, who holds no title, and keep their role
# meaning. Consort, Heir, Prince, Princess are untouched for the same reason.
TITLE_ROLE_WORDS = frozenset({"ruler", "liege", "emperor", "king", "duke", "count"})


def strip_title_roles(roles):
    """roles without the words a title, not a role, now answers."""
    return [r for r in (roles or []) if str(r).strip().lower() not in TITLE_ROLE_WORDS]


def top_tiers_of(conn, cids=None):
    """{cid: tier of his top held title} for living landed souls (or just
    `cids`) in one query. Unlanded souls are left out."""
    snap = _top_all(conn)
    if snap is not None:
        tier_map = snap[1]
        if cids is None:
            return dict(tier_map)
        return {c: tier_map[c] for c in cids if c in tier_map}
    q = ("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
         f"WHERE {_alive('c')} ")
    params = {}
    if cids is not None:
        q += "AND c.id IN $ids "
        params["ids"] = sorted(set(cids))
    q += "RETURN c.id, t.tier ORDER BY c.id"
    out = {}
    for cid, tier in _rows(conn, q, params):
        if _tier_rank(tier) > _tier_rank(out.get(cid)) or cid not in out:
            out[cid] = tier
    return out


def top_tier_of(conn, cid):
    """The tier of cid's top held title ('Count'..'Emperor'), or None."""
    return top_tiers_of(conn, [cid]).get(cid) if cid else None


def rulers_among(conn, cids):
    """The subset of `cids` who hold any title and live."""
    return set(top_tiers_of(conn, cids))


def is_ruler(conn, cid):
    return bool(cid) and top_tier_of(conn, cid) is not None


def realm_top_title(conn, tid):
    """The top of the realm a title sits in: walk title_liege (de facto,
    independence honoured) up to six hops. A crowned or free title is its
    own top. None for no title."""
    if not tid:
        return None
    cur, seen = tid, {tid}
    for _ in range(6):
        up = title_liege(conn, cur)
        if not up or up in seen:
            break
        seen.add(up)
        cur = up
    return cur


def realm_top_holder(conn, tid):
    """The living holder of realm_top_title(tid), or None (an empty seat)."""
    return holder_of(conn, realm_top_title(conn, tid))


def player_id(conn):
    from db import word
    return word.player_id(conn)


def player_liege(conn):
    """The player's liege (see liege_of), or None."""
    pid = player_id(conn)
    return liege_of(conn, pid) if pid else None


# ---------------------------------------------------------------------------
# Whose word binds an unlanded soul (deed reactions P3, 2026-10-21)
# ---------------------------------------------------------------------------
# liege_of is None for every unlanded soul - the lord's daughter, a courtier,
# a page. A match made for one of them is APPEALED to the soul's own ruler
# (plans/deed-reactions.md section 7: "only a partner's RULER may refuse or
# break a match"), so the contracts need an answer for them too.

def _rules_here(conn, cid, pid):
    """cid rules (holds a title) or is the player."""
    if not cid:
        return False
    if cid == pid:
        return True
    return is_ruler(conn, cid)


def _house_ruler(conn, cid, pid):
    """The ruling head of cid's own house: a living spouse who rules (or the
    player) - a married soul belongs to the house they married into, so the
    other house's wife answers to her husband, never to her natal father -
    else a parent, a sibling, a grandparent, a grown child: the first circle
    that holds one (the highest title among equals, then the lowest id)."""
    from db import kin
    parents = kin.parents_of(conn, cid)
    spouses = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(s:Character) "
              f"WHERE {_alive('s')} RETURN DISTINCT s.id", {"c": cid})}
    grand = set()
    every_parent = parents | {r[0] for r in _rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
              "RETURN DISTINCT p.id", {"c": cid})}
    for p in sorted(every_parent):
        grand |= kin.parents_of(conn, p)
    for circle in (spouses, parents, kin.siblings_of(conn, cid), grand,
                   kin.children_of(conn, cid)):
        circle = {c for c in circle if c and c != cid}
        if not circle:
            continue
        if pid and pid in circle:
            return pid
        ranked = top_tiers_of(conn, circle)
        if ranked:
            return sorted(ranked, key=lambda c: (-_tier_rank(ranked[c]), c))[0]
    return None


def _home_fort_of(conn, cid):
    """The Fortification cid stands under (LOCATED_IN one node, CONTAINS
    climbed in Python - law 3), else None."""
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                       "RETURN l.id, l.type ORDER BY l.id", {"c": cid})
    if not rows:
        return None
    loc, typ = rows[0]
    for _hop in range(7):
        if typ == "Fortification":
            return loc
        up = _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
                         "RETURN p.id, p.type ORDER BY p.id", {"l": loc})
        if not up:
            return None
        loc, typ = up[0]
    return None


def ruler_of_subject(conn, cid):
    """The ruler whose word binds `cid` in a match - whom they APPEAL to.
    A titled soul (or the player) answers to his liege (liege_of; None for a
    crowned head or an independent lord, who is his own master). An unlanded
    soul answers to the ruler of the household they belong to, in order: the
    noble they serve (serves_cid - a page, a handmaid), the ruler whose
    council they sit on (council_of), the ruling head of their own house
    (_house_ruler), the holder of the fort they live in
    (household_roles.lord_of_keep). A served noble or councillor who does not
    rule hands the question on to HIS house's ruler (one hop). None when
    nobody is found - the soul answers only to themselves. Never cid."""
    if not cid:
        return None
    pid = player_id(conn)
    if cid == pid or top_title(conn, cid):
        return liege_of(conn, cid)
    row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN "
                      "coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
                {"c": cid})
    serves, council = (row[0] if row else ("", ""))
    for lord in (serves, council):
        if not lord or lord == cid:
            continue
        if not _rows(conn, f"MATCH (c:Character {{id: $c}}) WHERE {_alive('c')} "
                           "RETURN c.id", {"c": lord}):
            continue
        if _rules_here(conn, lord, pid):
            return lord
        up = _house_ruler(conn, lord, pid)
        if up and up != cid:
            return up
    head = _house_ruler(conn, cid, pid)
    if head and head != cid:
        return head
    fort = _home_fort_of(conn, cid)
    if fort:
        try:
            from db import household_roles
            lord = household_roles.lord_of_keep(conn, fort)
        except Exception as exc:
            print(f"[lieges] ruler of {cid}'s fort unread: {exc}")
            lord = None
        if lord and lord != cid:
            return lord
    return None
