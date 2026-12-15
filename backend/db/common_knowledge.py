"""Common knowledge for a soul just written (Living Towns WP-P5 T1, 2026-11-11).

Almost every townsman is thin (`is_placeholder`): the Word never runs through
thin souls, ON PURPOSE (word_spread excludes them as tellers and hearers, for
the DB's sake - the user, 11-09: keep it so). So a thin patron the lord meets
in a taproom, once written, knew NOTHING of her own town: asked what is being
said, she had nothing to say.

The cure is one-off and cheap: at the moment a thin soul is WRITTEN, she is
given the deeds that are common knowledge among the written souls of her own
place - public, still fresh, held by at least two of them - as if she had
heard them told. No daily cost; the Word itself is unchanged.

`grant_place_knowledge(conn, cid, now_min=None) -> int` (the number learned).
Never raises. Idempotent: the pick is stable and `deeds.learn` never
re-teaches a held deed, so a second call adds nothing. Every soul gets the
place's COMMON_SHARED most-told deeds; the rest of her share is her own draw.
"""

COMMON_KNOWLEDGE_MAX = 6      # deeds given at most
COMMON_HOLDERS_MIN = 2        # "common" = at least this many written souls hold it
COMMON_SHARED = 3             # the most-told few every soul of the place knows

_UNKNOWN_VIAS = ("saw_unknown", "told_unknown", "pieced_unknown")


def grant_place_knowledge(conn, cid, now_min=None):
    try:
        return _grant(conn, cid, now_min)
    except Exception as exc:
        print(f"[common_knowledge] {cid} skipped: {exc}")
        return 0


def _grant(conn, cid, now_min):
    from db import deeds, drama_engine as de, word_spread as ws
    import datetime

    if not cid:
        return 0
    now_min = int(now_min if now_min is not None else de.now_abs(conn))
    day_ord = now_min // 1440

    me = ws._rows(conn, "MATCH (c:Character {id: $c}) "
                        "RETURN c.dob, coalesce(c.is_dead, false), "
                        "'Player' IN c.roles, 'Visiting' IN c.roles", {"c": cid})
    if not me or me[0][1] or me[0][2]:
        return 0
    if me[0][3]:
        # A merchant staying in a town he does not live in (Living Towns WP-M3, merchant_stay)
        # knows the news of WHERE HE CAME FROM (grant_county_knowledge), never the gossip of the
        # town he stands in: asked what is being said, he must not tell the lord his own town's talk.
        return 0
    if ws._age_years(me[0][0], datetime.date.fromordinal(day_ord)) \
            < ws.MIN_TALKING_AGE:
        return 0
    # Idempotent without a guard: the pick below is stable for this soul and
    # day, and deeds.learn never re-teaches a deed she already holds - so a
    # soul who had heard one deed before she was written still learns the rest.

    anchor = ws._rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                            "(l:LocationNode) RETURN l.id ORDER BY l.id",
                      {"c": cid})
    if not anchor:
        return 0
    place, souls = ws._souls_at(conn, anchor[0][0], day_ord,
                                ws._on_the_road())
    souls = sorted(s for s in souls if s != cid)
    if not place or len(souls) < COMMON_HOLDERS_MIN:
        return 0
    return _teach(conn, cid, souls, place, now_min, COMMON_KNOWLEDGE_MAX)


def _teach(conn, cid, souls, place, now_min, max_deeds):
    """Give `cid` up to `max_deeds` of the deeds that are common knowledge among `souls` (public,
    fresh, held by at least COMMON_HOLDERS_MIN of them). Returns the number learned."""
    from db import deeds, word_spread as ws

    lo = int(now_min - ws._news_days() * 2.5 * 1440)
    wc = deeds.has_word_cols(conn)
    extra = ", r.hops, r.belief, r.hushed_by" if wc else ""
    rows = ws._rows(
        conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
              "WHERE c.id IN $s AND d.minute >= $lo AND d.minute <= $hi "
              "AND coalesce(d.part_of, '') = '' "
              "RETURN c.id, d.id, d.kind, d.minute, d.severity, d.facts, "
              f"d.victim_id, d.crime_key, d.origin, r.via{extra} "
              "ORDER BY d.id, c.id",
        {"s": souls, "lo": lo, "hi": now_min})

    holders, deed_of, hops_of = {}, {}, {}
    for row in rows:
        holder, did, kind, minute_, sev, facts, victim, crime, origin, via = \
            row[:10]
        if (via or "") in _UNKNOWN_VIAS:
            continue            # saw it, could not tell who: telling unmasks
        hops, belief, hushed = (row[10], row[11], row[12]) if wc else (0, "", "")
        if hushed or deeds.belief_of(via or "", belief or "") == "disbelieved":
            continue
        if did not in deed_of:
            d = ws._deed_from_row(did, kind, minute_, sev, facts, victim,
                                  crime, origin)
            if ws._publicity(d) != "public" or ws._fresh_mult(d, now_min) <= 0:
                deed_of[did] = None
                continue
            deed_of[did] = d
        if deed_of[did] is None:
            continue
        holders.setdefault(did, []).append(holder)
        hops_of[(did, holder)] = int(hops or 0)

    common = [did for did, hs in holders.items()
              if len(set(hs)) >= COMMON_HOLDERS_MIN]
    if not common:
        return 0
    # Never a deed she is party to (she would hold it by 'did' already).
    inv = deeds.cast_bulk(conn, common)
    common = [did for did in common
              if not any(c == cid for c, _r in inv.get(did, ()))]
    common.sort(key=lambda did: (-len(set(holders[did])),
                                 -int(deed_of[did].get("severity") or 0),
                                 -ws._fresh_mult(deed_of[did], now_min), did))
    # NOT A CHORUS: every soul knows the town's most-told few, and the rest of
    # what she knows is her own draw (a stable hash of soul and deed), so
    # asking patron after patron does not return the same six things.
    head = common[:COMMON_SHARED]
    rest = sorted(common[COMMON_SHARED:],
                  key=lambda did: (ws._h01(f"common|{cid}|{did}"), did))
    given = (head + rest)[:max_deeds]

    cast_ids = sorted({c for did in given for c, _r in inv.get(did, ()) if c})
    knows_name = set()
    if cast_ids:
        for a, b in ws._rows(conn,
                             "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->"
                             "(b:Character) WHERE b.id IN $b RETURN a.id, b.id",
                             {"a": cid, "b": cast_ids}):
            if a and b:
                knows_name.add((a, b))
    name_todo, n = [], 0
    for did in given:
        src = sorted(set(holders[did]))[0]
        if deeds.learn(conn, cid, did, "told", now_min,
                       feel=ws._feel_for(deed_of[did]), queue=False, sctx={},
                       source=src, hops=hops_of.get((did, src), 0) + 1):
            n += 1
            ws._queue_cast_names(cid, inv.get(did, ()), knows_name, name_todo)
    ws._flush_names(conn, name_todo, now_min)
    if n:
        print(f"[common_knowledge] {cid} written in {place}: "
              f"{n} deeds of the place known")
    return n


# THE NEWS A VISITING MERCHANT BRINGS (Living Towns WP-M3). A merchant who stays in a town is a
# carrier of the place he came from, but his own county has almost no written souls (a town has them
# only once the lord has walked in), so a grant from his home TOWN alone gives nothing. The talk of a
# county is held by the written souls of ALL its places - its seat's keep too, where they live - so
# this reads across every place of the county. Bounded on purpose (the DB law for thin souls): the
# caller grants only on an arrival the lord can hear of, at most MERCHANT_NEWS_MAX deeds, and the
# merchant's own store of deeds is pruned to COMMON_KNOWLEDGE_MAX so a trade route is not a growing
# pile of edges on a placeholder.
MERCHANT_NEWS_MAX = 4
COUNTY_PLACES_MAX = 12        # places of one county read for the news


def grant_county_knowledge(conn, cid, county_id, now_min=None, max_deeds=MERCHANT_NEWS_MAX):
    """-> deeds learned. Never raises. Idempotent (deeds.learn never re-teaches a held deed)."""
    try:
        return _grant_county(conn, cid, county_id, now_min, int(max_deeds))
    except Exception as exc:
        print(f"[common_knowledge] {cid} county news skipped: {exc}")
        return 0


def _grant_county(conn, cid, county_id, now_min, max_deeds):
    from db import drama_engine as de, word_spread as ws
    import datetime

    if not cid or not county_id or max_deeds <= 0:
        return 0
    now_min = int(now_min if now_min is not None else de.now_abs(conn))
    day_ord = now_min // 1440
    me = ws._rows(conn, "MATCH (c:Character {id: $c}) "
                        "RETURN c.dob, coalesce(c.is_dead, false), 'Player' IN c.roles", {"c": cid})
    if not me or me[0][1] or me[0][2]:
        return 0
    if ws._age_years(me[0][0], datetime.date.fromordinal(day_ord)) < ws.MIN_TALKING_AGE:
        return 0
    places = [r[0] for r in ws._rows(
        conn, "MATCH (c:LocationNode {id: $k})-[:CONTAINS]->(p:LocationNode) "
              "WHERE p.type IN ['Fortification', 'Settlement', 'Village'] "
              "RETURN p.id ORDER BY p.id", {"k": county_id})][:COUNTY_PLACES_MAX]
    souls = set()
    away = ws._on_the_road()
    for place_id in places:
        _place, here = ws._souls_at(conn, place_id, day_ord, away)
        souls.update(here)
    souls.discard(cid)
    souls = sorted(souls)
    if len(souls) < COMMON_HOLDERS_MIN:
        return 0
    _prune_deeds(conn, cid)
    return _teach(conn, cid, souls, county_id, now_min, max_deeds)


def _prune_deeds(conn, cid):
    """Keep a placeholder carrier's KNOWS_DEED edges to the COMMON_KNOWLEDGE_MAX newest deeds, so
    the news of an old trip makes room for the new (directed deletes; Kuzu law)."""
    from db import word_spread as ws
    held = ws._rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                          "RETURN d.id, d.minute ORDER BY d.minute DESC, d.id", {"c": cid})
    for did, _m in held[COMMON_KNOWLEDGE_MAX:]:
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
                     {"c": cid, "d": did})
