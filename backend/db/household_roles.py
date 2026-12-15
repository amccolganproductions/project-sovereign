"""
household_roles.py — the council's families and the lady's chamber (spec v1, 2026-10-14).

All household service roles use the existing `Character.serves_cid` (STRING)
column plus `Character.roles` (STRING[]). No new database columns or tables.
Every tie-break is keyed with crc32(world_seed + cid) — never random or hash().
Never mints HAS_MET; never alters `is_noble` (officers and their kin stay
commoner `is_noble = false` unless already noble from the liege's own family).
"""

import datetime
import zlib

from db import pass_memo


SERVICE_TITLES = (
    "Lady-in-waiting",
    "Keeper of the linen",
    "Squire",
    "Companion",
    "Page",
    "Handmaid",
)

OFFICER_ROLE_KEYS = frozenset({
    "steward",
    "chamberlain",
    "marshal",
    "chaplain",
    "chancellor",
    "spymaster",
    "seneschal",
    "guard_sergeant",
})

HOUSEHOLD_ROLE_TITLES = ("Captain of the Guard",) + SERVICE_TITLES

# C6b Part 7: the castle-wide court staff 'Offer a post' can fill (title -> (role_key, skill)).
# "Master of Hounds" is the huntsman's display name; Character.roles carries the catalog title.
# They serve the castle, never one master (serves_cid ''), exactly as household_generator mints them.
COURT_STAFF_POSTS = {
    "Physician": ("physician", "learning"),
    "Jester": ("jester", "diplomacy"),
    "Master of Hounds": ("huntsman", "martial"),
    "Huntsman": ("huntsman", "martial"),
    "Falconer": ("falconer", "martial"),
    "Tutor": ("tutor", "learning"),
    "Court Musician": ("musician", "diplomacy"),
    "Advisor": ("advisor", "stewardship"),
    # townlay P6 (R8): the player's one foreman; a master of a county's works may be named to it
    "Master of Works": ("foreman", "stewardship"),
}
# The staff keys that go through the Offer-a-post door. A servant role (the musician) auto-refills
# for the player and never goes through it (user 10-31 / ruling c6b.1).
# "foreman" stays LAST: offer_post_basic_probe takes the FIRST vacant staff post, and that must stay the physician.
OFFER_STAFF_KEYS = ("physician", "jester", "huntsman", "falconer", "tutor", "advisor", "foreman")
# P2 Academy Scholar gating: an Academy scholar is offered only learned court posts, and leaves his
# town trade role behind when entering household service.
SCHOLAR_ROLES = ("Scholar", "Master Scholar")
LEARNED_STAFF_KEYS = ("tutor", "advisor", "physician")

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _game_date(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date ORDER BY g.current_date LIMIT 1")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if isinstance(d, datetime.datetime):
        return d.date()
    return d


def _world_seed(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.world_name, '') ORDER BY g.world_name LIMIT 1")
        if row and row[0]:
            return str(row[0])
    except Exception as exc:
        print(f"[household] world_seed lookup skipped: {exc}")
    return "sovereign"


def _keyed_u32(seed_str, *parts):
    raw = "|".join([str(seed_str)] + [str(p) for p in parts])
    return zlib.crc32(raw.encode("utf-8")) & 0xFFFFFFFF


def _age_on(dob, today):
    if dob is None or today is None:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if isinstance(today, datetime.datetime):
        today = today.date()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


# The location tree changes only by a write that names CONTAINS or a location's type, so its
# two lookups (a location's row, its container) are memoised alone for a pass (db/pass_memo.py).
@pass_memo.memo("hr.loc_row", r"CONTAINS|\btype\b|LocationNode")
def _loc_row(conn, loc_id):
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.type", {"id": loc_id})
    return tuple(r) if r else None


@pass_memo.memo("hr.loc_up", r"CONTAINS|\btype\b|LocationNode")
def _loc_up(conn, loc_id):
    from db import word as _word
    tree = _word.loc_tree(conn)
    if tree is not None:
        ps = tree[0].get(loc_id)
        if not ps:
            return None
        pid = ps[0]
        return (pid, tree[2].get(pid, ""))
    r = _one(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
        "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
        {"id": loc_id},
    )
    return tuple(r) if r else None


# Pass memo (db/pass_memo.py): fort_of reads LOCATED_IN / SLEEPS_AT / home_id, the CONTAINS tree
# and a location's type; a write naming any of those drops the entries.
@pass_memo.memo("hr.fort_of", r"LOCATED_IN|SLEEPS_AT|home_id|CONTAINS|\btype\b")
def fort_of(conn, cid):
    """Climb from `cid`'s LOCATED_IN, SLEEPS_AT, or home_id to its enclosing Fortification."""
    if not cid:
        return None
    from db import word as _word
    tree = _word.loc_tree(conn)

    def _climb(nid, ntype):
        if tree is not None:
            parents_of, _, type_of = tree
            cur_id = nid
            cur_type = type_of.get(cur_id, ntype)
            for _ in range(4):
                if cur_type in ("Fortification", "Fort"):
                    return cur_id
                ps = parents_of.get(cur_id)
                if not ps:
                    return None
                cur_id = ps[0]
                cur_type = type_of.get(cur_id, "")
            return None
        cur_id, cur_type = nid, ntype
        for _ in range(4):
            if cur_type in ("Fortification", "Fort"):
                return cur_id
            up = _loc_up(conn, cur_id)
            if not up:
                return None
            cur_id, cur_type = up[0], up[1]
        return None

    if tree is not None:
        from db import life_deeds as _ld_hr
        _loc_id = _ld_hr.location_of(conn, cid)
        if _loc_id:
            hit = _climb(_loc_id, tree[2].get(_loc_id, ""))
            if hit:
                return hit
        row = _one(
            conn,
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(l:LocationNode) "
            "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
            {"id": cid},
        )
        if row:
            hit = _climb(row[0], row[1])
            if hit:
                return hit
    else:
        for q in (
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(l:LocationNode) "
            "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        ):
            row = _one(conn, q, {"id": cid})
            if row:
                hit = _climb(row[0], row[1])
                if hit:
                    return hit
    hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')", {"id": cid})
    if hrow and hrow[0]:
        if tree is not None:
            if hrow[0] in tree[2]:
                hit = _climb(hrow[0], tree[2][hrow[0]])
                if hit:
                    return hit
        else:
            lrow = _loc_row(conn, hrow[0])
            if lrow:
                hit = _climb(lrow[0], lrow[1])
                if hit:
                    return hit
    return None


@pass_memo.memo("hr.fort_resident", r"LOCATED_IN|SLEEPS_AT|home_id|CONTAINS|is_dead")
def _fort_resident_ids(conn, fort_id):
    """Set of living Character ids residing in `fort_id` (bare fort, structure, room, bed, or home_id)."""
    if not fort_id:
        return set()
    from db import captain
    # menus-perf round 2: once per offers request (captain.request_scope), afresh for every other caller.
    return set(captain.rq_memo(conn, ("fres", fort_id), lambda: _fort_resident_ids_read(conn, fort_id)))


def _fort_resident_ids_read(conn, fort_id):
    ids = set()
    from db import word as _word
    tree = _word.loc_tree(conn)
    if tree is not None:
        _, children_of, _ = tree
        tree_nodes = {fort_id}
        for sid in children_of.get(fort_id, ()):
            tree_nodes.add(sid)
            tree_nodes.update(children_of.get(sid, ()))
    else:
        tree_nodes = {fort_id}
        for (sid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode) RETURN b.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(sid)
        for (rid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
            "RETURN r.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(rid)
    tree_list = sorted(tree_nodes)
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": tree_list},
    ):
        ids.add(cid)
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) "
        "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": tree_list},
    ):
        ids.add(cid)
    homed = []
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE c.home_id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": tree_list},
    ):
        homed.append(cid)
    if homed:
        # Verify they haven't relocated their LOCATED_IN to another fort. ONE query for all of
        # them (it was one per soul): each one's first LOCATED_IN by id, as the per-soul query
        # (ORDER BY l.id LIMIT 1) took it.
        first_loc = {}
        for chunk_at in range(0, len(homed), 400):
            for cid, lid in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids "
                "RETURN c.id, l.id",
                {"ids": homed[chunk_at:chunk_at + 400]},
            ):
                if cid not in first_loc or lid < first_loc[cid]:
                    first_loc[cid] = lid
        for cid in homed:
            loc = first_loc.get(cid)
            if loc is None or loc in tree_nodes:
                ids.add(cid)
    return ids


def _char_map(conn, cids):
    """Return {cid: dict} for the given Character ids."""
    out = {}
    ordered = sorted(set(cids))
    for i in range(0, len(ordered), 400):
        chunk = ordered[i:i + 400]
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.is_dead, false), "
            "coalesce(c.is_noble, false), c.roles, coalesce(c.serves_cid, ''), "
            "coalesce(c.council_of, '') ORDER BY c.id",
            {"ids": chunk},
        ):
            out[r[0]] = {
                "cid": r[0],
                "name": r[1] or "",
                "gender": r[2] or "",
                "dob": r[3],
                "dead": bool(r[4]),
                "is_noble": bool(r[5]),
                "roles": list(r[6] or []),
                "serves_cid": r[7] or "",
                "council_of": r[8] or "",
            }
    return out


def _spouses_of(conn, cid):
    from db import kin as _kin
    return _kin.answer(conn, "hr.spouses_of", cid, lambda g, c: sorted(_kin.g_spouses(g, c)),
                       _spouses_of_q)


def _spouses_of_q(conn, cid):
    out = set()
    for (sid,) in _rows(
        conn,
        "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
        "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id",
        {"id": cid},
    ):
        if sid != cid:
            out.add(sid)
    return sorted(out)


def _parents_of(conn, cid):
    from db import kin as _kin
    return _kin.answer(conn, "hr.parents_of", cid, lambda g, c: sorted(_kin.g_parents(g, c)),
                       _parents_of_q)


def _parents_of_q(conn, cid):
    out = set()
    for q in (
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
        "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) "
        "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
    ):
        for (pid,) in _rows(conn, q, {"id": cid}):
            if pid != cid:
                out.add(pid)
    return sorted(out)


def _all_parents_of(conn, cid):
    """Living or dead parents (for sibling join and gentle-born check)."""
    from db import kin as _kin
    return _kin.answer(conn, "hr.all_parents_of", cid,
                       lambda g, c: sorted((set(g.pp.get(c, ())) | set(g.cc.get(c, ()))) - {c}),
                       _all_parents_of_q)


def _all_parents_of_q(conn, cid):
    out = set()
    for q in (
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) RETURN DISTINCT p.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) RETURN DISTINCT p.id",
    ):
        for (pid,) in _rows(conn, q, {"id": cid}):
            if pid != cid:
                out.add(pid)
    return sorted(out)


def _children_of(conn, cid):
    from db import kin as _kin
    return _kin.answer(conn, "hr.children_of", cid, lambda g, c: sorted(_kin.g_children(g, c)),
                       _children_of_q)


def _children_of_q(conn, cid):
    out = set()
    for q in (
        "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id",
        "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $id}) "
        "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id",
    ):
        for (kid,) in _rows(conn, q, {"id": cid}):
            if kid != cid:
                out.add(kid)
    return sorted(out)


def _siblings_of(conn, cid):
    from db import kin as _kin
    return _kin.answer(conn, "hr.siblings_of", cid, lambda g, c: sorted(_kin.g_siblings(g, c)),
                       _siblings_of_q)


def _siblings_of_q(conn, cid):
    """Living siblings through a shared parent (both IS_PARENT_OF and IS_CHILD_OF)."""
    out = set()
    for q in (
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(s:Character) "
        "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)"
        "<-[:IS_CHILD_OF]-(s:Character) "
        "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
    ):
        for (sid,) in _rows(conn, q, {"id": cid}):
            if sid != cid:
                out.add(sid)
    return sorted(out)


@pass_memo.snapshot("hr.lords_by_fort", r"HOLDS_TITLE|CAPITAL_LOCATION|CONTAINS|\btier\b|is_dead|LocationNode|\btype\b")
def _lords_by_fort(conn):
    from db import word as _word
    tree = _word.loc_tree(conn)
    if tree is None:
        return None
    _, children_of, type_of = tree
    tier_rank = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
    rows = _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, t.tier, cap.id ORDER BY c.id",
    )
    best = {}  # fort_id -> (rank, cid)
    for cid, tier, cap_id in rows:
        if not cid or not cap_id:
            continue
        rk = tier_rank.get(tier, 1)
        for fid in children_of.get(cap_id, ()):
            if type_of.get(fid) == "Fortification":
                prev = best.get(fid)
                if prev is None or rk > prev[0]:
                    best[fid] = (rk, cid)
    for cid, tier, cap_id in rows:
        if not cid or not cap_id:
            continue
        if type_of.get(cap_id) == "Fortification":
            rk = tier_rank.get(tier, 1)
            prev = best.get(cap_id)
            if prev is None or rk > prev[0]:
                best[cap_id] = (rk, cid)
    return {fid: cid for fid, (_rk, cid) in best.items()}


def lord_of_keep(conn, fort_id):
    """Return the living ruler cid of `fort_id`, or None."""
    if not fort_id:
        return None
    snap = _lords_by_fort(conn)
    if snap is not None:
        best_id = snap.get(fort_id)
    else:
        tier_rank = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
        best_id, best_rank = None, -1
        for q in (
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
            "(t)-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, t.tier ORDER BY c.id",
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, t.tier ORDER BY c.id",
        ):
            for cid, tier in _rows(conn, q, {"fid": fort_id}):
                rk = tier_rank.get(tier, 1)
                if rk > best_rank:
                    best_id, best_rank = cid, rk
    if best_id:
        return best_id
    res_ids = _fort_resident_ids(conn, fort_id)
    if not res_ids:
        return None
    cmap = _char_map(conn, res_ids)
    # Rulership is HOLDS_TITLE (lieges.rulers_among), not the stamped
    # 'Ruler' / tier roles a deposed lord keeps; the player is always lord.
    from db import lieges
    rulers = lieges.rulers_among(conn, res_ids)
    for cid in sorted(res_ids):
        ch = cmap.get(cid)
        if ch and not ch["dead"] and (cid in rulers or "Player" in (ch["roles"] or [])):
            return cid
    # Fallback: council_of of a resident councillor
    for cid in sorted(res_ids):
        ch = cmap.get(cid)
        if ch and ch["council_of"]:
            lrow = _one(
                conn,
                "MATCH (l:Character {id: $id}) WHERE coalesce(l.is_dead, false) = false RETURN l.id",
                {"id": ch["council_of"]},
            )
            if lrow:
                return lrow[0]
    return None


def _eldest_key(ch):
    dob = ch.get("dob")
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if not isinstance(dob, datetime.date):
        dob = datetime.date(9999, 12, 31)
    return (dob, ch["cid"])


def lady_chain_candidates(conn, fort_id, *, allow_noble_fallback=False, exclude_cids=None):
    """Ordered list of candidate cids for 'the lady' of `fort_id`.

    The lady's chain:
      the lord's wife -> his mother -> his eldest daughter aged 12+
      -> his eldest sister at court -> none.
    If `allow_noble_fallback=True` and the chain is empty, appends the eldest
    noble woman resident in the keep (who is not herself a Lady-in-waiting).
    """
    if not fort_id:
        return []
    excl = set(exclude_cids or ())
    today = _game_date(conn)
    res_ids = _fort_resident_ids(conn, fort_id)
    lord_id = lord_of_keep(conn, fort_id)
    chain = []

    def _add(cid):
        if cid and cid not in excl and cid not in chain:
            chain.append(cid)

    if lord_id:
        # 1. The lord's wife (living Female spouse at the keep, or not relocated to another fort)
        spouses = _spouses_of(conn, lord_id)
        smap = _char_map(conn, spouses + [lord_id])
        wives = []
        for sid in spouses:
            sch = smap.get(sid)
            if not sch or sch["dead"] or sch["gender"] != "Female" or sid in excl:
                continue
            if sid in res_ids or fort_of(conn, sid) in (None, fort_id):
                wives.append(sch)
        wives.sort(key=_eldest_key)
        for w in wives:
            _add(w["cid"])

        # Ruling lady: if the ruler of the keep is herself Female, she is the lady of the keep
        lch = smap.get(lord_id)
        if lch and not lch["dead"] and lch["gender"] == "Female" and lord_id not in excl:
            if lord_id in res_ids or fort_of(conn, lord_id) in (None, fort_id):
                _add(lord_id)

        # 2. His mother (at the keep)
        parents = _parents_of(conn, lord_id)
        pmap = _char_map(conn, parents)
        mothers = [
            pmap[pid] for pid in parents
            if pid in pmap and not pmap[pid]["dead"]
            and pmap[pid]["gender"] == "Female"
            and pid not in excl and pid in res_ids
        ]
        mothers.sort(key=_eldest_key)
        for m in mothers:
            _add(m["cid"])

        # 3. His eldest daughter aged 12+ (at the keep)
        kids = _children_of(conn, lord_id)
        kmap = _char_map(conn, kids)
        daughters = []
        for kid in kids:
            kch = kmap.get(kid)
            if not kch or kch["dead"] or kch["gender"] != "Female" or kid in excl or kid not in res_ids:
                continue
            age = _age_on(kch["dob"], today)
            if age is not None and age >= 12:
                daughters.append(kch)
        daughters.sort(key=_eldest_key)
        for d in daughters:
            _add(d["cid"])

        # 4. His eldest sister at court (at the keep)
        sibs = _siblings_of(conn, lord_id)
        sibmap = _char_map(conn, sibs)
        sisters = [
            sibmap[sid] for sid in sibs
            if sid in sibmap and not sibmap[sid]["dead"]
            and sibmap[sid]["gender"] == "Female"
            and sid not in excl and sid in res_ids
        ]
        sisters.sort(key=_eldest_key)
        for s in sisters:
            _add(s["cid"])

    if not chain and allow_noble_fallback and res_ids:
        rmap = _char_map(conn, res_ids)
        nobles = []
        for rid in sorted(res_ids):
            rch = rmap.get(rid)
            if not rch or rch["dead"] or not rch["is_noble"] or rch["gender"] != "Female":
                continue
            if rid in excl or "Lady-in-waiting" in rch["roles"]:
                continue
            nobles.append(rch)
        # Prefer aged 12+ if any, else any eldest noble female
        grown_nobles = [n for n in nobles if (_age_on(n["dob"], today) or 0) >= 12]
        pool = grown_nobles if grown_nobles else nobles
        pool.sort(key=_eldest_key)
        for n in pool:
            _add(n["cid"])

    return chain


def lady_of_keep(conn, fort_id, *, allow_noble_fallback=False, exclude_cids=None):
    """Return the first living mistress cid for `fort_id`, or None."""
    cands = lady_chain_candidates(
        conn, fort_id, allow_noble_fallback=allow_noble_fallback, exclude_cids=exclude_cids
    )
    return cands[0] if cands else None


def _lord_daughters(conn, fort_id, exclude_cids=None):
    """Living daughters of the keep's lord residing in `fort_id`."""
    lord_id = lord_of_keep(conn, fort_id)
    if not lord_id:
        return []
    excl = set(exclude_cids or ())
    res_ids = _fort_resident_ids(conn, fort_id)
    kids = _children_of(conn, lord_id)
    kmap = _char_map(conn, kids)
    out = []
    for kid in kids:
        kch = kmap.get(kid)
        if not kch or kch["dead"] or kch["gender"] != "Female" or kid in excl:
            continue
        if kid in res_ids:
            out.append(kch)
    out.sort(key=_eldest_key)
    return out


def companion_charge_for(conn, fort_id, girl_cid, girl_dob=None, *, exclude_cids=None):
    """Companion's charge chain:
      the lord's daughter nearest her age -> the lady of the chain -> none.
    Keyed tie-break on crc32(seed + girl_cid + candidate_cid).
    """
    if not fort_id or not girl_cid:
        return None
    excl = set(exclude_cids or ())
    excl.add(girl_cid)
    today = _game_date(conn)
    if girl_dob is None:
        grow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": girl_cid})
        girl_dob = grow[0] if grow else None
    girl_age = _age_on(girl_dob, today)
    if girl_age is None:
        girl_age = 12
    daughters = _lord_daughters(conn, fort_id, exclude_cids=excl)
    if daughters:
        seed = _world_seed(conn)

        def _d_key(d):
            d_age = _age_on(d["dob"], today)
            gap = abs((d_age if d_age is not None else 12) - girl_age)
            return (gap, _keyed_u32(seed, girl_cid, d["cid"]), d["cid"])

        daughters.sort(key=_d_key)
        return daughters[0]["cid"]
    return lady_of_keep(conn, fort_id, allow_noble_fallback=False, exclude_cids=excl)


def squire_charge_for(conn, fort_id, boy_cid, *, exclude_cids=None, squire_counts=None):
    """Squire's charge:
      household knight at `fort_id` with the fewest squires (keyed tie-break)
      -> the marshal -> none.
    """
    if not fort_id or not boy_cid:
        return None
    from db.household_generator import role_key_of
    excl = set(exclude_cids or ())
    excl.add(boy_cid)
    res_ids = _fort_resident_ids(conn, fort_id)
    rmap = _char_map(conn, res_ids)
    knights = []
    marshals = []
    for rid in sorted(res_ids):
        if rid in excl:
            continue
        rch = rmap.get(rid)
        if not rch or rch["dead"]:
            continue
        rk = role_key_of(rch["roles"])
        if rk == "household_knight" or "Household Knight" in rch["roles"]:
            knights.append(rid)
        elif rk == "marshal" or "Marshal" in rch["roles"] or "Castellan" in rch["roles"]:
            marshals.append(rid)

    if squire_counts is None:
        squire_counts = {}
        for rid, rch in rmap.items():
            if not rch["dead"] and "Squire" in rch["roles"] and rch["serves_cid"]:
                squire_counts[rch["serves_cid"]] = squire_counts.get(rch["serves_cid"], 0) + 1

    seed = _world_seed(conn)
    if knights:
        knights.sort(key=lambda kid: (
            squire_counts.get(kid, 0),
            _keyed_u32(seed, boy_cid, kid),
            kid,
        ))
        return knights[0]
    if marshals:
        marshals.sort(key=lambda mid: (_keyed_u32(seed, boy_cid, mid), mid))
        return marshals[0]
    # Also check council marshal of the keep's lord even if temporarily outside res_ids
    lord_id = lord_of_keep(conn, fort_id)
    if lord_id:
        for cid, roles in _rows(
            conn,
            "MATCH (o:Character) WHERE o.council_of = $lid "
            "AND coalesce(o.is_dead, false) = false RETURN o.id, o.roles ORDER BY o.id",
            {"lid": lord_id},
        ):
            if cid not in excl and role_key_of(roles or []) == "marshal":
                return cid
    return None


def _is_chaplain(roles):
    from db.household_generator import role_key_of
    from db.outfit_store import faith_clergy_titles
    rset = {str(r).strip() for r in (roles or [])}
    if rset & {"Ruler", "Count", "Duke", "King", "Emperor"}:
        return False
    if role_key_of(roles or []) == "chaplain":
        return True
    clergy_titles = faith_clergy_titles()
    for r in (roles or []):
        rl = str(r).strip().lower()
        if "chaplain" in rl or rl in clergy_titles:
            return True
    return False


def _is_scholar(roles):
    """True for an Academy scholar (town trade 'Scholar' / 'Master Scholar', never a ruler or apprentice)."""
    rset = {str(r).strip() for r in (roles or [])}
    if rset & {"Ruler", "Count", "Duke", "King", "Emperor"}:
        return False
    return bool(rset & set(SCHOLAR_ROLES))


def _is_officer_char(ch):
    """True if `ch` is a non-chaplain household/council officer."""
    if not ch or ch["dead"]:
        return False
    if _is_chaplain(ch["roles"]):
        return False
    from db.household_generator import role_key_of
    rk = role_key_of(ch["roles"])
    if rk in OFFICER_ROLE_KEYS and rk != "chaplain":
        return True
    if ch.get("council_of"):
        return True
    return False


def _lord_family_ids(conn, lord_id):
    """Lord, his spouses, parents, children, and siblings (liege's own family)."""
    if not lord_id:
        return set()
    fam = {lord_id}
    fam.update(_spouses_of(conn, lord_id))
    fam.update(_all_parents_of(conn, lord_id))
    fam.update(_children_of(conn, lord_id))
    fam.update(_siblings_of(conn, lord_id))
    return fam


def fort_commoner_officers(conn, fort_id):
    """Return sorted list of living commoner officer cids at `fort_id` (excluding chaplains and lord's kin)."""
    if not fort_id:
        return []
    lord_id = lord_of_keep(conn, fort_id)
    lord_fam = _lord_family_ids(conn, lord_id)
    res_ids = _fort_resident_ids(conn, fort_id)
    if lord_id:
        for (ocid,) in _rows(
            conn,
            "MATCH (o:Character) WHERE o.council_of = $lid "
            "AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id",
            {"lid": lord_id},
        ):
            if fort_of(conn, ocid) in (None, fort_id):
                res_ids.add(ocid)
    cmap = _char_map(conn, res_ids)
    out = []
    for cid in sorted(res_ids):
        ch = cmap.get(cid)
        if not ch or ch["dead"] or ch["is_noble"] or cid in lord_fam:
            continue
        if _is_officer_char(ch):
            out.append(cid)
    return out


def fort_household_roles(conn, fort_id):
    """Return the living household role holders at `fort_id` (Captain of the Guard,
    household officers, and household service roles). Never includes council seat
    cards — the Captain of the Guard is listed with the household roles."""
    if not fort_id:
        return []
    from db.household_generator import role_key_of
    lord_id = lord_of_keep(conn, fort_id)
    res_ids = _fort_resident_ids(conn, fort_id)
    if lord_id:
        for (ocid,) in _rows(
            conn,
            "MATCH (o:Character) WHERE o.council_of = $lid "
            "AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id",
            {"lid": lord_id},
        ):
            if fort_of(conn, ocid) in (None, fort_id):
                res_ids.add(ocid)
    cmap = _char_map(conn, res_ids)
    service_set = set(HOUSEHOLD_ROLE_TITLES)
    out = []
    for cid in sorted(res_ids):
        ch = cmap.get(cid)
        if not ch or ch["dead"]:
            continue
        rk = role_key_of(ch["roles"])
        has_household_title = any(r in service_set for r in (ch["roles"] or []))
        if rk == "guard_sergeant" or rk in OFFICER_ROLE_KEYS or has_household_title:
            out.append({
                "cid": cid,
                "name": ch["name"],
                "roles": list(ch["roles"] or []),
                "role_key": rk,
                "serves_cid": ch["serves_cid"],
            })
    return out


def fort_officer_kin(conn, fort_id):
    """Discover commoner officer wives, sons, and daughters at `fort_id`.

    Returns dict:
      {
        "officers": [cid, ...],
        "wives": [char_dict, ...],
        "sons": [char_dict, ...],
        "daughters": [char_dict, ...],
      }
    """
    officers = fort_commoner_officers(conn, fort_id)
    if not officers:
        return {"officers": [], "wives": [], "sons": [], "daughters": []}
    lord_id = lord_of_keep(conn, fort_id)
    lord_fam = _lord_family_ids(conn, lord_id)
    res_ids = _fort_resident_ids(conn, fort_id)
    officer_set = set(officers)

    wife_ids = set()
    child_ids = set()
    for ocid in officers:
        for sid in _spouses_of(conn, ocid):
            if sid not in officer_set and sid not in lord_fam:
                wife_ids.add(sid)
        for kid in _children_of(conn, ocid):
            if kid not in officer_set and kid not in lord_fam:
                child_ids.add(kid)

    all_kin_ids = (wife_ids | child_ids) & res_ids
    kmap = _char_map(conn, all_kin_ids)

    wives, sons, daughters = [], [], []
    for wid in sorted(wife_ids & res_ids):
        ch = kmap.get(wid)
        if not ch or ch["dead"] or ch["is_noble"] or ch["gender"] != "Female":
            continue
        if _is_officer_char(ch):
            continue
        wives.append(ch)

    for cid in sorted(child_ids & res_ids):
        ch = kmap.get(cid)
        if not ch or ch["dead"] or ch["is_noble"]:
            continue
        if _is_officer_char(ch):
            continue
        if ch["gender"] == "Male":
            sons.append(ch)
        elif ch["gender"] == "Female":
            daughters.append(ch)

    return {
        "officers": officers,
        "wives": wives,
        "sons": sons,
        "daughters": daughters,
    }


def _set_role_and_serves(conn, cid, current_roles, title, serves_cid):
    """Update `cid`'s roles (replacing any SERVICE_TITLES with `title` if given) and `serves_cid`."""
    base = [r for r in (current_roles or []) if r not in SERVICE_TITLES]
    if "Resident" not in base:
        base.insert(0, "Resident")
    if title:
        if "Household" not in base:
            idx = 1 if base and base[0] == "Resident" else 0
            base.insert(idx, "Household")
        if title not in base:
            base.append(title)
    new_serves = str(serves_cid or "")
    if base == list(current_roles or []) and new_serves == _current_serves(conn, cid):
        return False
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = $r, c.serves_cid = $s",
        {"id": cid, "r": base, "s": new_serves},
    )
    return True


def _current_serves(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.serves_cid, '')", {"id": cid})
    return row[0] if row else ""


def release_role(conn, cid):
    """Strip `cid`'s household service and attendant role titles (SERVICE_TITLES
    and the non-council household staff titles) and clear
    `serves_cid = ''`, queuing NO replacement (R6)."""
    if not cid:
        return False
    from db.household_generator import ROLE_CATALOG, ROLE_SYNONYMS, _ensure_serves_column
    _ensure_serves_column(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.roles, coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
        {"id": str(cid)},
    )
    if not row:
        return False
    cur_roles = [str(r) for r in (row[0] or [])]
    cur_serves = str(row[1] or "")
    council_of = str(row[2] or "")
    strip_lower = {t.lower() for t in SERVICE_TITLES}
    if not council_of:
        strip_lower.add("household")
        for key, spec in ROLE_CATALOG.items():
            if key == "household_knight":
                continue
            title = str(spec.get("title") or "").strip().lower()
            if title:
                strip_lower.add(title)
        for syn, key in ROLE_SYNONYMS.items():
            if key != "household_knight":
                strip_lower.add(str(syn).strip().lower())
    new_roles = [r for r in cur_roles if r.strip().lower() not in strip_lower]
    if new_roles == cur_roles and cur_serves == "":
        return False
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = $r, c.serves_cid = ''",
        {"id": str(cid), "r": new_roles},
    )
    return True


def assign_officer_wives_before_quota(conn, fort_id):
    """Assign commoner officer wives (and 17+ unmarried officer daughters) their
    Lady-in-waiting or Keeper of the linen role BEFORE `ensure_castle_household`
    counts `have`, so the quota counts them before minting strangers.
    """
    if not fort_id:
        return 0
    kin = fort_officer_kin(conn, fort_id)
    if not kin["wives"] and not kin["daughters"]:
        return 0
    today = _game_date(conn)
    mistress = lady_of_keep(conn, fort_id, allow_noble_fallback=True)
    changed = 0
    for w in kin["wives"]:
        if mistress and mistress != w["cid"]:
            if _set_role_and_serves(conn, w["cid"], w["roles"], "Lady-in-waiting", mistress):
                changed += 1
        else:
            if _set_role_and_serves(conn, w["cid"], w["roles"], "Keeper of the linen", ""):
                changed += 1

    for d in kin["daughters"]:
        age = _age_on(d["dob"], today)
        if age is None or age < 17:
            continue
        if _spouses_of(conn, d["cid"]):
            continue
        # Only assign if she doesn't already hold a non-service trade
        from db.household_generator import role_key_of
        rk = role_key_of(d["roles"])
        if rk not in (None, "lady_in_waiting", "companion", "keeper_of_linen"):
            continue
        if mistress and mistress != d["cid"]:
            if _set_role_and_serves(conn, d["cid"], d["roles"], "Lady-in-waiting", mistress):
                changed += 1
        else:
            if _set_role_and_serves(conn, d["cid"], d["roles"], None, ""):
                changed += 1
    return changed


def officer_attendant_candidates(conn, fort_id, current_date=None):
    """Return officer children aged 11-16 at `fort_id` eligible to be picked
    FIRST by the noble attendant law as a Page (boys) or Handmaid (girls).
    """
    if not fort_id:
        return []
    today = current_date or _game_date(conn)
    kin = fort_officer_kin(conn, fort_id)
    from db.household_generator import role_key_of
    seed = _world_seed(conn)
    out = []
    for ch in kin["sons"] + kin["daughters"]:
        age = _age_on(ch["dob"], today)
        if age is None or not (11 <= age <= 16):
            continue
        rk = role_key_of(ch["roles"])
        # Already a bound page/handmaid or holds another adult trade
        if rk in ("page", "handmaid") and ch["serves_cid"]:
            continue
        if rk not in (None, "companion", "squire", "page", "handmaid"):
            continue
        if _spouses_of(conn, ch["cid"]):
            continue
        # household_generator._hire_local reads `has_traits` (it pre-rolls a
        # sheet for a soul who has none) — the same fact the county pool reads.
        tr = _one(conn, "MATCH (c:Character {id: $c}) "
                        "RETURN size(coalesce(c.visible_traits, []))",
                  {"c": ch["cid"]})
        out.append({
            "cid": ch["cid"],
            "name": ch["name"],
            "gender": ch["gender"],
            "age": age,
            "roles": list(ch["roles"]),
            "has_traits": bool(tr and tr[0]),
            "officer_kin": True,
        })
    out.sort(key=lambda m: (_keyed_u32(seed, fort_id, m["cid"]), m["cid"]))
    return out


def ensure_fort_household_roles(conn, fort_id, *, is_doctor=False):
    """Assign mistresses to ladies-in-waiting and household roles to officer kin at `fort_id`.

    Idempotent: running twice produces the exact same graph.
    Never mints or deletes a Character, never removes an existing handmaid,
    and never mints HAS_MET.
    """
    if not fort_id:
        return 0
    from db.household_generator import (
        _bound_page_id,
        _ensure_serves_column,
        _fort_nobles,
        doctor_fort_captain,
        role_key_of,
    )
    _ensure_serves_column(conn)
    from db import ruler_ai as _ruler_ai
    if _ruler_ai.fort_paused(conn, fort_id):
        return 0      # a retrenched lord under his reserve re-seats no attendant (macro-economy M1, R6)
    today = _game_date(conn)
    changed = doctor_fort_captain(conn, fort_id)
    from db.household_generator import is_player_staffed_fort
    if is_player_staffed_fort(conn, fort_id):
        return changed

    # 1. Officer wives
    kin = fort_officer_kin(conn, fort_id)
    for w in kin["wives"]:
        rk = role_key_of(w["roles"])
        if rk not in (None, "lady_in_waiting", "keeper_of_linen"):
            continue
        chain_mistress = lady_of_keep(
            conn, fort_id, allow_noble_fallback=True, exclude_cids={w["cid"]}
        )
        if chain_mistress:
            if _set_role_and_serves(conn, w["cid"], w["roles"], "Lady-in-waiting", chain_mistress):
                changed += 1
        else:
            if _set_role_and_serves(conn, w["cid"], w["roles"], "Keeper of the linen", ""):
                changed += 1

    # 2. All Ladies-in-waiting at the fort (noble or commoner) get their mistress
    res_ids = _fort_resident_ids(conn, fort_id)
    rmap = _char_map(conn, res_ids)
    for rid in sorted(res_ids):
        rch = rmap.get(rid)
        if not rch or rch["dead"]:
            continue
        if "Lady-in-waiting" not in rch["roles"]:
            continue
        # Noble ladies-in-waiting can fall back to the eldest noble woman in the keep
        target = lady_of_keep(
            conn,
            fort_id,
            allow_noble_fallback=True,
            exclude_cids={rid},
        )
        new_serves = target or ""
        if rch["serves_cid"] != new_serves:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
                {"id": rid, "s": new_serves},
            )
            rch["serves_cid"] = new_serves
            changed += 1

    # 3. Officer sons:
    #    - Under 11: no role
    #    - 11-16: Page to an unserved male noble at the fort (no service role if none free)
    #    - 17-21: Squire to a household knight (fewest squires, keyed tie-break), else Marshal
    squire_counts = {}
    for rid, rch in rmap.items():
        if not rch["dead"] and "Squire" in rch["roles"] and rch["serves_cid"]:
            squire_counts[rch["serves_cid"]] = squire_counts.get(rch["serves_cid"], 0) + 1

    # Find unserved male nobles at the fort for 11-16 officer sons
    nobles = sorted(_fort_nobles(conn, fort_id, include_ladies_in_waiting=False))
    nmap = _char_map(conn, nobles)
    unserved_male_nobles = [
        nid for nid in nobles
        if nid in nmap and nmap[nid]["gender"] == "Male" and not _bound_page_id(conn, nid)
    ]

    for s in kin["sons"]:
        age = _age_on(s["dob"], today)
        rk = role_key_of(s["roles"])
        if age is None or age < 11:
            if rk in ("page", "squire"):
                if _set_role_and_serves(conn, s["cid"], s["roles"], None, ""):
                    changed += 1
            continue
        if 11 <= age <= 16:
            # Already bound as a Page to a living noble
            if "Page" in s["roles"] and s["serves_cid"]:
                srv = _one(
                    conn,
                    "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
                    {"id": s["serves_cid"]},
                )
                if srv:
                    continue
            if rk not in (None, "page", "squire"):
                continue
            target_noble = unserved_male_nobles.pop(0) if unserved_male_nobles else None
            if target_noble:
                if _set_role_and_serves(conn, s["cid"], s["roles"], "Page", target_noble):
                    changed += 1
            elif "Page" not in s["roles"]:
                if _set_role_and_serves(conn, s["cid"], s["roles"], None, ""):
                    changed += 1
        elif 17 <= age <= 21:
            if rk not in (None, "page", "squire"):
                continue
            # If he was previously a page, subtract or reassign; he is now a squire
            if "Squire" in s["roles"] and s["serves_cid"]:
                squire_counts[s["serves_cid"]] = max(0, squire_counts.get(s["serves_cid"], 1) - 1)
            target_knight = squire_charge_for(
                conn, fort_id, s["cid"], squire_counts=squire_counts
            )
            if target_knight:
                squire_counts[target_knight] = squire_counts.get(target_knight, 0) + 1
                if _set_role_and_serves(conn, s["cid"], s["roles"], "Squire", target_knight):
                    changed += 1
            else:
                if _set_role_and_serves(conn, s["cid"], s["roles"], None, ""):
                    changed += 1

    # 4. Officer daughters:
    #    - Under 7: no role
    #    - 11-16: offered first as Handmaid when a noble lady needs one;
    #             otherwise 7-16 -> Companion (nearest-age lord's daughter -> lady of chain -> none)
    #    - 17-21: Squire to a household knight if _woman_may_be_squire passes;
    #             otherwise 17+ unmarried: Lady-in-waiting if lady of chain exists, else no role
    unserved_female_nobles = [
        nid for nid in nobles
        if nid in nmap and nmap[nid]["gender"] == "Female" and not _bound_page_id(conn, nid)
    ]
    for d in kin["daughters"]:
        age = _age_on(d["dob"], today)
        rk = role_key_of(d["roles"])
        if age is None or age < 7:
            if rk in ("handmaid", "companion", "lady_in_waiting", "squire"):
                if _set_role_and_serves(conn, d["cid"], d["roles"], None, ""):
                    changed += 1
            continue
        if 11 <= age <= 16:
            if "Handmaid" in d["roles"] and d["serves_cid"]:
                srv = _one(
                    conn,
                    "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
                    {"id": d["serves_cid"]},
                )
                if srv:
                    continue
            if rk not in (None, "handmaid", "companion", "lady_in_waiting", "squire"):
                continue
            if unserved_female_nobles:
                target_lady = unserved_female_nobles.pop(0)
                if _set_role_and_serves(conn, d["cid"], d["roles"], "Handmaid", target_lady):
                    changed += 1
                continue
            # Otherwise fall through to 7-16 Companion rule
        if 7 <= age <= 16:
            if rk not in (None, "companion", "lady_in_waiting", "handmaid", "squire"):
                continue
            if "Handmaid" in d["roles"]:
                continue
            charge = companion_charge_for(conn, fort_id, d["cid"], d["dob"])
            if charge:
                if _set_role_and_serves(conn, d["cid"], d["roles"], "Companion", charge):
                    changed += 1
            else:
                if _set_role_and_serves(conn, d["cid"], d["roles"], None, ""):
                    changed += 1
        elif age >= 17:
            if _spouses_of(conn, d["cid"]):
                continue
            if rk not in (None, "companion", "lady_in_waiting", "keeper_of_linen", "squire", "handmaid"):
                continue
            if "Squire" in d["roles"] and d["serves_cid"]:
                squire_counts[d["serves_cid"]] = max(0, squire_counts.get(d["serves_cid"], 1) - 1)
            if 17 <= age <= 21 and _woman_may_be_squire(conn, fort_id, d["cid"]):
                target_knight = squire_charge_for(
                    conn, fort_id, d["cid"], squire_counts=squire_counts
                )
                if target_knight:
                    squire_counts[target_knight] = squire_counts.get(target_knight, 0) + 1
                    if _set_role_and_serves(conn, d["cid"], d["roles"], "Squire", target_knight):
                        changed += 1
                    continue
            chain_mistress = lady_of_keep(
                conn, fort_id, allow_noble_fallback=True, exclude_cids={d["cid"]}
            )
            if chain_mistress:
                if _set_role_and_serves(conn, d["cid"], d["roles"], "Lady-in-waiting", chain_mistress):
                    changed += 1
            else:
                if _set_role_and_serves(conn, d["cid"], d["roles"], None, ""):
                    changed += 1

    return changed


def _woman_may_be_squire(conn, fort_id, cid):
    """True when a woman `cid` at `fort_id` passes the per-soul faith roll
    for squireship / spurs (`h01(f"knight_sex|{faith_id}|{cid}") < female_officer_share(faith_id)`)."""
    from db import religion_catalog as _rc
    from db.household_generator import _fort_religion_id
    from db.religion import h01 as _rel_h01
    c_rel = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"c": cid},
    )
    f_rel = _fort_religion_id(conn, fort_id) if fort_id else None
    if c_rel and c_rel[0] and (not f_rel or c_rel[0] == f_rel or f_rel == "rel_catholic"):
        faith_id = str(c_rel[0])
    else:
        faith_id = str(f_rel or (c_rel[0] if c_rel else "") or "rel_catholic")
    share = float(_rc.female_officer_share(faith_id))
    return _rel_h01(f"knight_sex|{faith_id}|{cid}") < share


def eligible_service_roles(conn, fort_id, cid, current_date=None):
    """Pure read of which household service roles (`SERVICE_TITLES`) `cid`
    could take at `fort_id` under `ensure_fort_household_roles`'s own
    age/sex/rank/charge rules. Returns `(roles_list, reason_when_empty)`."""
    if not fort_id or not cid:
        return [], "you keep no court"
    from db import lieges
    from db.household_generator import (
        _ensure_serves_column,
        _fort_nobles,
        _pages_of,
        role_key_of,
    )
    _ensure_serves_column(conn)
    ch = _char_map(conn, [cid]).get(cid)
    if not ch or ch["dead"]:
        return [], "the dead take no service"
    if lieges.is_ruler(conn, cid):
        return [], "a landed ruler does not take household service"
    if _is_chaplain(ch["roles"]):
        return [], "bound to holy orders"
    if _is_scholar(ch["roles"]):
        return [], "a scholar takes only a learned post"
    if ch["council_of"]:
        return [], "already sits on a council"
    if "Herald" in ch["roles"]:
        return [], "already serves as a herald"
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid) is not None:
            return [], "a captive cannot enter household service"
    except Exception:
        pass
    try:
        from db import herald
        if cid in set((herald._map(conn) or {}).values()):
            return [], "already serves as a herald"
    except Exception:
        pass
    try:
        from db import diplomacy
        if cid in diplomacy.envoy_cids(conn):
            return [], "posted abroad as an envoy"
    except Exception:
        pass
    is_seeker = False
    try:
        from db import seekers
        is_seeker = bool(seekers.is_active_seeker(conn, cid))
    except Exception:
        is_seeker = False
    bypass_former_post = bool(
        is_seeker
        and not ch["serves_cid"]
        and not ch["council_of"]
        and "Household Knight" not in ch["roles"]
    )
    if not bypass_former_post:
        if any(r in SERVICE_TITLES for r in ch["roles"]):
            return [], "already in household service"
        rk = role_key_of(ch["roles"])
        if rk is not None and rk != "courtier":
            return [], "already holds a household post"
        if "Household" in ch["roles"] and "Courtier" not in ch["roles"]:
            return [], "already in your household"
    if ch["serves_cid"]:
        return [], "already bound in service"

    spouses = _spouses_of(conn, cid)
    if spouses:
        c_fort = fort_of(conn, cid)
        for sp_id in spouses:
            sp_fort = fort_of(conn, sp_id)
            if (
                (sp_fort and sp_fort != fort_id)
                or (c_fort and c_fort != fort_id)
                or lieges.is_ruler(conn, sp_id)
            ):
                return [], "wed and keeping another court"

    today = current_date or _game_date(conn)
    age = _age_on(ch["dob"], today)
    if age is None or age < 7:
        return [], "too young for household service"

    gender = ch["gender"]
    is_noble = ch["is_noble"]
    married = bool(_spouses_of(conn, cid))
    nobles = sorted(_fort_nobles(conn, fort_id, include_ladies_in_waiting=False))
    nmap = _char_map(conn, nobles)
    pages = _pages_of(conn, nobles) if nobles else {}
    roles_out = []

    if gender == "Male":
        if 11 <= age <= 16 and not married:
            if any(nid != cid and nid in nmap and nmap[nid]["gender"] == "Male"
                   and not pages.get(nid) for nid in nobles):
                roles_out.append("Page")
        if 17 <= age <= 21:
            if squire_charge_for(conn, fort_id, cid):
                roles_out.append("Squire")
    elif gender == "Female":
        if 11 <= age <= 16 and not married and not is_noble:
            if any(nid != cid and nid in nmap and nmap[nid]["gender"] == "Female"
                   and not pages.get(nid) for nid in nobles):
                roles_out.append("Handmaid")
        if 7 <= age <= 16 and not married:
            if companion_charge_for(conn, fort_id, cid, ch["dob"]):
                roles_out.append("Companion")
        if 17 <= age <= 21:
            if _woman_may_be_squire(conn, fort_id, cid) and squire_charge_for(conn, fort_id, cid):
                roles_out.append("Squire")
        if age >= 16:
            mistress = lady_of_keep(
                conn, fort_id, allow_noble_fallback=True, exclude_cids={cid}
            )
            if mistress and (not married or is_noble or not is_noble):
                roles_out.append("Lady-in-waiting")
        if 18 <= age <= 60 and not is_noble:
            res_map = _char_map(conn, _fort_resident_ids(conn, fort_id))
            has_linen = any(
                not r["dead"] and "Keeper of the linen" in r["roles"]
                for r in res_map.values()
            )
            if not has_linen:
                roles_out.append("Keeper of the linen")

    if not roles_out:
        return [], "no suitable household post stands open for them"
    return roles_out, ""


def take_into_service(conn, lord_id, cid, role, day=None):
    """Assign `role` at `lord_id`'s court, clear any old `serves_cid`, and move
    `home_id` / `LOCATED_IN` / `SLEEPS_AT` (`knights.assign_bed_for`)."""
    if not lord_id or not cid or not role:
        return {"ok": False, "reason": "missing parameters"}
    from db import knights
    from db.household_generator import (
        _ensure_serves_column,
        _fort_nobles,
        _pages_of,
        bond_attendant,
        role_key_of,
    )
    _ensure_serves_column(conn)
    knights._ensure_home_col(conn)

    ch = _char_map(conn, [cid]).get(cid)
    if not ch or ch["dead"]:
        return {"ok": False, "reason": "the dead take no service"}

    # a castle-wide court post (C6b Part 7): the canonical catalog title, serves nobody
    staff_key = ""
    if role in COURT_STAFF_POSTS:
        from db.household_generator import ROLE_CATALOG
        staff_key = COURT_STAFF_POSTS[role][0]
        role = ROLE_CATALOG[staff_key]["title"]

    from db import dungeon, lieges
    if dungeon.edge_of(conn, lord_id) is not None or dungeon.edge_of(conn, cid) is not None:
        return {"ok": False, "reason": "a captive cannot enter household service"}
    if lieges.is_ruler(conn, cid):
        return {"ok": False, "reason": "a landed ruler does not take household service"}
    if _is_chaplain(ch["roles"]) and staff_key not in ("physician", "tutor"):
        return {"ok": False, "reason": "bound to holy orders"}
    if _is_scholar(ch["roles"]) and staff_key not in LEARNED_STAFF_KEYS:
        return {"ok": False, "reason": "a scholar takes only a learned post"}
    if ch.get("council_of"):
        return {"ok": False, "reason": "already sits on a council"}
    if "Herald" in (ch.get("roles") or []):
        return {"ok": False, "reason": "already serves as a herald"}
    try:
        from db import diplomacy
        if cid in diplomacy.envoy_cids(conn):
            return {"ok": False, "reason": "posted abroad as an envoy"}
    except Exception:
        pass
    if ch.get("dob") is not None:
        cur_date = (
            datetime.date.fromordinal(int(day))
            if isinstance(day, int) and day > 0
            else __import__("db.household_generator", fromlist=["_game_date"])._game_date(conn)
        )
        if _age_on(ch["dob"], cur_date) < 7:
            return {"ok": False, "reason": "too young for household service"}

    fort_id = fort_of(conn, lord_id) or knights.seat_fort_of(conn, lord_id)
    if not fort_id:
        return {"ok": False, "reason": "you keep no court"}
    keep_id = knights.keep_of_fort(conn, fort_id)
    dest = keep_id or fort_id

    old_fort = fort_of(conn, cid)
    if old_fort and old_fort != fort_id and role_key_of(ch["roles"]) == "household_knight":
        try:
            knights.on_leave(conn, cid, new_home=dest, strip_roles=True)
        except Exception:
            pass

    # Clear any old serves_cid first
    if ch.get("serves_cid"):
        conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = ''", {"id": cid})

    nobles = sorted(_fort_nobles(conn, fort_id, include_ladies_in_waiting=False))
    nmap = _char_map(conn, nobles)
    pages = _pages_of(conn, nobles) if nobles else {}

    target_serves = ""
    if role == "Page":
        male_unserved = [
            nid for nid in nobles
            if nid != cid and nid in nmap and nmap[nid]["gender"] == "Male" and not pages.get(nid)
        ]
        if lord_id in male_unserved:
            target_serves = lord_id
        elif male_unserved:
            target_serves = male_unserved[0]
        else:
            target_serves = lord_id
    elif role == "Squire":
        target_serves = squire_charge_for(conn, fort_id, cid) or lord_id
    elif role == "Handmaid":
        female_unserved = [
            nid for nid in nobles
            if nid != cid and nid in nmap and nmap[nid]["gender"] == "Female" and not pages.get(nid)
        ]
        mistress = lady_of_keep(conn, fort_id, allow_noble_fallback=True, exclude_cids={cid})
        if mistress and mistress in female_unserved:
            target_serves = mistress
        elif female_unserved:
            target_serves = female_unserved[0]
        else:
            target_serves = mistress or ""
    elif role == "Companion":
        target_serves = companion_charge_for(conn, fort_id, cid, ch["dob"], exclude_cids={cid}) or ""
    elif role == "Lady-in-waiting":
        target_serves = lady_of_keep(conn, fort_id, allow_noble_fallback=True, exclude_cids={cid}) or ""
    elif role == "Keeper of the linen" or staff_key:
        target_serves = ""
    else:
        target_serves = lord_id

    fresh = _char_map(conn, [cid]).get(cid) or ch
    new_roles = [r for r in fresh["roles"]
                 if r not in SERVICE_TITLES and r not in SCHOLAR_ROLES and r != "Courtier"]
    if staff_key:
        # one court post at a time: an earlier staff title (a Tutor made Physician) is left behind
        from db.household_generator import ROLE_CATALOG as _RC
        _old = {_RC[k]["title"] for k in OFFER_STAFF_KEYS} | {"Court Musician"}
        new_roles = [r for r in new_roles if r not in _old]
    for tag in ("Resident", "Household", role):
        if tag not in new_roles:
            new_roles.append(tag)

    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = $r, c.serves_cid = $s, c.home_id = $h",
        {"id": cid, "r": new_roles, "s": target_serves or "", "h": dest},
    )

    conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"id": cid, "loc": dest},
    )
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict) and cid in locs:
            locs[cid] = dest
    except Exception:
        pass

    bed_room = knights.assign_bed_for(conn, cid, dest)

    if role in ("Page", "Handmaid") and target_serves:
        try:
            bond_attendant(conn, target_serves, cid)
        except Exception:
            pass

    try:
        from db import seekers
        today_i = int(day) if isinstance(day, int) and day > 0 else _game_date(conn).toordinal()
        seekers.on_hired_into_household(conn, lord_id, cid, today_i)
    except Exception as exc:
        print(f"[household_roles] seeker close skipped for {cid}: {exc}")

    return {
        "ok": True,
        "cid": cid,
        "lord_id": lord_id,
        "fort_id": fort_id,
        "home_id": dest,
        "room_id": bed_room or "",
        "role": role,
        "serves_cid": target_serves or "",
    }


def reassign(conn, dead_or_departed_cid, fort_id=None):
    """Re-point every living Lady-in-waiting, Companion, or Squire whose
    `serves_cid` was `dead_or_departed_cid` (and refresh the fort's roles when
    its mistress changes). Pages and handmaids are left to the attendant law.
    """
    if not dead_or_departed_cid:
        return 0
    from db.household_generator import _ensure_serves_column
    _ensure_serves_column(conn)

    affected_rows = _rows(
        conn,
        "MATCH (c:Character) WHERE c.serves_cid = $cid "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, c.dob, coalesce(c.is_noble, false) ORDER BY c.id",
        {"cid": dead_or_departed_cid},
    )
    forts = set()
    if fort_id:
        forts.add(fort_id)
    dep_fort = fort_of(conn, dead_or_departed_cid)
    if dep_fort:
        forts.add(dep_fort)

    changed = 0
    for cid, roles, dob, is_noble in affected_rows:
        roles = list(roles or [])
        c_fort = fort_of(conn, cid) or fort_id or dep_fort
        if c_fort:
            forts.add(c_fort)

        if "Lady-in-waiting" in roles:
            # Check if she is a commoner officer's wife or daughter
            kin = fort_officer_kin(conn, c_fort) if c_fort else {"wives": [], "daughters": []}
            wife_ids = {w["cid"] for w in kin["wives"]}
            daughter_ids = {d["cid"] for d in kin["daughters"]}
            if cid in wife_ids:
                next_lady = lady_of_keep(
                    conn, c_fort, allow_noble_fallback=False,
                    exclude_cids={dead_or_departed_cid, cid},
                )
                if next_lady:
                    if _set_role_and_serves(conn, cid, roles, "Lady-in-waiting", next_lady):
                        changed += 1
                else:
                    if _set_role_and_serves(conn, cid, roles, "Keeper of the linen", ""):
                        changed += 1
            elif cid in daughter_ids:
                next_lady = lady_of_keep(
                    conn, c_fort, allow_noble_fallback=False,
                    exclude_cids={dead_or_departed_cid, cid},
                )
                if next_lady:
                    if _set_role_and_serves(conn, cid, roles, "Lady-in-waiting", next_lady):
                        changed += 1
                else:
                    if _set_role_and_serves(conn, cid, roles, None, ""):
                        changed += 1
            else:
                next_lady = lady_of_keep(
                    conn, c_fort, allow_noble_fallback=True,
                    exclude_cids={dead_or_departed_cid, cid},
                )
                new_serves = next_lady or ""
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
                    {"id": cid, "s": new_serves},
                )
                changed += 1

        elif "Companion" in roles:
            next_charge = companion_charge_for(
                conn, c_fort, cid, dob, exclude_cids={dead_or_departed_cid, cid}
            )
            if next_charge:
                if _set_role_and_serves(conn, cid, roles, "Companion", next_charge):
                    changed += 1
            else:
                if _set_role_and_serves(conn, cid, roles, None, ""):
                    changed += 1

        elif "Squire" in roles:
            next_knight = squire_charge_for(
                conn, c_fort, cid, exclude_cids={dead_or_departed_cid, cid}
            )
            if next_knight:
                if _set_role_and_serves(conn, cid, roles, "Squire", next_knight):
                    changed += 1
            else:
                if _set_role_and_serves(conn, cid, roles, None, ""):
                    changed += 1
        # Pages and handmaids keep whatever the attendant law does today.

    return changed


def pass_attendants(conn, dead_cid, heir_cid=None):
    """A dead noble's page or handmaid (reassign leaves them alone). The
    attendant passes to `heir_cid` — the heir of his top title — when the
    heir is of the sex the post serves (a page for a lord, a handmaid for a
    lady) and has no attendant yet; otherwise he is freed (serves_cid '')
    into the household, where the attendant law may bind him to a noble who
    lacks one. Before this a page served the corpse: woke him of a morning
    in his prompt, slept on a pallet in the dead man's chamber, read "Page
    to <dead lord>" in the dossier. A new ruler who was himself in service
    (a minor heir who was some lord's page or squire) leaves it.
    POST-COMMIT only. Returns (passed, freed)."""
    if not dead_cid:
        return 0, 0
    from db.household_generator import (_ensure_serves_column, page_of,
                                        bond_attendant)
    _ensure_serves_column(conn)
    if heir_cid:
        hrow = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.roles, coalesce(c.serves_cid, '')", {"id": heir_cid})
        if hrow and (hrow[1] or any(r in SERVICE_TITLES for r in (hrow[0] or []))) \
                and _one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(:TitleNode) "
                               "RETURN c.id", {"id": heir_cid}):
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r, "
                         "c.serves_cid = ''",
                         {"id": heir_cid,
                          "r": [r for r in (hrow[0] or []) if r not in SERVICE_TITLES]})
    rows = _rows(conn,
                 "MATCH (p:Character) WHERE p.serves_cid = $d "
                 "AND coalesce(p.is_dead, false) = false "
                 "AND ('Page' IN p.roles OR 'Handmaid' IN p.roles) "
                 "RETURN p.id, p.roles ORDER BY p.id", {"d": dead_cid})
    if not rows:
        return 0, 0
    want = None
    if heir_cid:
        g = _one(conn, "MATCH (c:Character {id: $id}) "
                       "WHERE coalesce(c.is_dead, false) = false RETURN c.gender",
                 {"id": heir_cid})
        if g and not page_of(conn, heir_cid):
            want = "Handmaid" if g[0] == "Female" else "Page"
    passed = freed = 0
    for pid, roles in rows:
        if want and want in (roles or []):
            conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $s",
                         {"id": pid, "s": heir_cid})
            bond_attendant(conn, heir_cid, pid)
            want = None
            passed += 1
        else:
            conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = ''",
                         {"id": pid})
            freed += 1
    print(f"[household] {dead_cid}'s attendant(s): {passed} pass to "
          f"{heir_cid or 'nobody'}, {freed} freed")
    return passed, freed


def on_marriage(conn, groom_cid, bride_cid, mover_cid=None, old_fort_id=None):
    """Handle marriage transitions:
    1. If a lady leaves `old_fort_id` by marriage (`mover_cid`), re-point anyone
       at `old_fort_id` who served her, and clear her own youth/unmarried service
       role if she moved keeps or married.
    2. At the destination keep (e.g., a lord who marries after world-gen), refresh
       household roles so his new wife becomes the mistress of the keep's
       ladies-in-waiting and officer wives.
    """
    new_fort = fort_of(conn, groom_cid) or fort_of(conn, bride_cid)
    # If the bride was an unmarried officer daughter serving as Lady-in-waiting or Companion,
    # marriage ends her unmarried daughter role unless she married an officer at the same keep.
    if bride_cid:
        brow = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.serves_cid, '')",
            {"id": bride_cid},
        )
        if brow:
            broles = list(brow[0] or [])
            if mover_cid == bride_cid and old_fort_id and old_fort_id != new_fort:
                if "Lady-in-waiting" in broles or "Companion" in broles:
                    _set_role_and_serves(conn, bride_cid, broles, None, "")
    if mover_cid and old_fort_id and old_fort_id != new_fort:
        reassign(conn, mover_cid, fort_id=old_fort_id)
        ensure_fort_household_roles(conn, old_fort_id, is_doctor=True)
    if new_fort:
        ensure_fort_household_roles(conn, new_fort, is_doctor=True)


def on_officer_dismissed(conn, ruler_cid, officer_cid):
    """When an officer is dismissed from the council (`council_engine.dismiss_officer`),
    re-point any squire serving him (e.g., if he was the Marshal) and refresh the keep's
    officer-kin roles.
    """
    fort_id = fort_of(conn, officer_cid) or fort_of(conn, ruler_cid)
    reassign(conn, officer_cid, fort_id=fort_id)
    _treasury_keys(conn, ruler_cid)


def on_officer_appointed(conn, ruler_cid, officer_cid):
    """When an officer is appointed to the council (`council_engine.appoint`),
    assign household roles to his family at the keep.
    """
    fort_id = fort_of(conn, officer_cid) or fort_of(conn, ruler_cid)
    if fort_id:
        ensure_fort_household_roles(conn, fort_id, is_doctor=True)
    _treasury_keys(conn, ruler_cid)


def _treasury_keys(conn, ruler_cid):
    """The office changed hands: the treasury chest's keys follow it (cases C2a)."""
    try:
        from db import treasury_chest
        treasury_chest.reconcile_ruler(conn, ruler_cid)
    except Exception as exc:
        print(f"[treasury-chest] keys not reconciled: {exc}")


def is_gentle_born(conn, cid):
    """True if `cid` is a commoner officer or the commoner spouse or child of an officer.
    Nobles return False here because they already display the 'Noble' chip.
    """
    if not cid:
        return False
    cmap = _char_map(conn, [cid])
    ch = cmap.get(cid)
    if not ch or ch["is_noble"]:
        return False
    if _is_officer_char(ch):
        return True
    # Spouse of an officer?
    spouses = _spouses_of(conn, cid)
    if spouses:
        smap = _char_map(conn, spouses)
        for sid in spouses:
            sch = smap.get(sid)
            if sch and not sch["is_noble"] and _is_officer_char(sch):
                return True
    # Child of an officer?
    parents = _all_parents_of(conn, cid)
    if parents:
        pmap = _char_map(conn, parents)
        for pid in parents:
            pch = pmap.get(pid)
            if pch and not pch["is_noble"] and _is_officer_char(pch):
                return True
    return False


def format_dossier_serves(conn, pid, cid, roles, council_of, serves_cid, perceived_fn, fam_ids=None):
    """Format the role-specific dossier `serves` string for `cid` as viewed by `pid`.

    - "Lady-in-waiting to {Name}" (or "Lady-in-waiting to a lady of the house" if unknown)
    - "Companion to {Name}" (or "Companion to a lady of the house" if unknown)
    - "Squire to {Name}"
    - "Page to {Name}"
    - "Handmaid to {Name}" (or "Handmaid to a lady of the house" if unknown)
    - "Serves {Name}" for a councillor (`council_of`) or other bound servant
    """
    roles_list = list(roles or [])
    target_id = ""
    prefix = None

    if "Lady-in-waiting" in roles_list and serves_cid:
        target_id = serves_cid
        prefix = "Lady-in-waiting to"
    elif "Companion" in roles_list and serves_cid:
        target_id = serves_cid
        prefix = "Companion to"
    elif "Squire" in roles_list and serves_cid:
        target_id = serves_cid
        prefix = "Squire to"
    elif "Page" in roles_list and serves_cid:
        target_id = serves_cid
        prefix = "Page to"
    elif ("Handmaid" in roles_list or "handmaid" in roles_list) and serves_cid:
        target_id = serves_cid
        prefix = "Handmaid to"
    elif council_of:
        target_id = council_of
        prefix = "Serves"
    elif serves_cid:
        target_id = serves_cid
        prefix = "Serves"

    if not target_id or target_id == cid or not prefix:
        return None

    trow = _one(
        conn,
        "MATCH (l:Character {id: $id}) WHERE coalesce(l.is_dead, false) = false "
        "RETURN l.name, l.gender, l.dob, l.roles, coalesce(l.is_noble, false)",
        {"id": target_id},
    )
    if not trow or not trow[0]:
        return None                 # nobody serves the dead (station-follows-title)
    t_name, t_gender, t_dob, t_roles, t_noble = (
        trow[0], trow[1] or "", trow[2], list(trow[3] or []), bool(trow[4])
    )

    if target_id == pid:
        shown = t_name
        known = True
    elif perceived_fn is not None:
        today = _game_date(conn)
        p_info = perceived_fn(
            conn, pid, target_id, t_name,
            roles=t_roles, gender=t_gender,
            age=_age_on(t_dob, today), fam_ids=fam_ids,
        )
        known = bool(p_info.get("known"))
        shown = p_info.get("name") or t_name
    else:
        known = True
        shown = t_name

    if not known:
        if t_gender == "Female":
            return f"{prefix} a lady of the house"
        return f"{prefix} {shown}"

    # When known, ensure the appropriate honorific (Lady / Lord / Sir / Dame) is present
    # if the stored name does not already start with a title/honorific.
    titled_prefixes = (
        "Lady ", "Lord ", "Sir ", "Dame ", "King ", "Queen ", "Duke ", "Duchess ",
        "Count ", "Countess ", "Prince ", "Princess ", "Emperor ", "Empress ",
        "Father ", "Mother ", "Brother ", "Sister ", "Bishop ", "Abbot ",
    )
    if not shown.startswith(titled_prefixes):
        if prefix in ("Lady-in-waiting to", "Companion to", "Handmaid to") and t_gender == "Female":
            shown = f"Lady {shown}"
        elif prefix == "Squire to":
            shown = f"Dame {shown}" if t_gender == "Female" else f"Sir {shown}"
        elif prefix == "Page to" and t_noble:
            shown = f"Lord {shown}" if t_gender == "Male" else f"Lady {shown}"

    return f"{prefix} {shown}"


def doctor_all(conn):
    """Idempotent world doctor for existing worlds:
    assigns mistresses to existing ladies-in-waiting and roles to existing
    officer kin across every Fortification in the world.
    Never creates or deletes a Character, never removes an existing handmaid,
    and never mints HAS_MET.
    """
    from db.household_generator import _ensure_serves_column, doctor_captains, free_knight_pages
    _ensure_serves_column(conn)
    total = doctor_captains(conn)
    total += free_knight_pages(conn)
    forts = [
        r[0] for r in _rows(
            conn,
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id",
        )
    ]
    for fid in forts:
        total += ensure_fort_household_roles(conn, fid, is_doctor=True)
    if total:
        print(f"[doctor] household-roles: updated {total} household role/service assignment(s).")
    return total


# =====================================================================
# C6b Part 7 - 'Offer a post': one enumeration, one dispatcher
# =====================================================================
# eligible_posts_for(...) lists every post a soul may be offered at a lord's court; appoint_post(...)
# is THE dispatcher every sealed offer (and every council handoff) goes through, and it calls the
# EXISTING appoint doors - never a second appointment path. A filled post offered to another soul
# by the PLAYER is not taken from its holder behind the table's back: it is staged as a handoff
# record (diplomacy_state["post_handoffs"]) for the council to settle (Part 8 builds the motion).
# Servants never come through here: they auto-refill.

ADULT_POST_AGE = 16
HIGHER_FAMILIES = ("council", "herald", "castellan", "envoy", "spy")
_COUNCIL_LABEL = {"chancellor": "Chancellor", "marshal": "Marshal", "steward": "Steward",
                  "spymaster": "Spymaster", "chaplain": "Chaplain",
                  "captain": "Captain of the Guard"}
_HANDOFF_KEEP = 24          # closed handoff records kept (open ones are never pruned)


def _post(post_key, family, role, label, skill="", seat="", fort_id="", target_tids=(),
          filled_by="", filled_name=""):
    return {"post_key": post_key, "family": family, "role": role, "seat": seat,
            "fort_id": fort_id or "", "target_tids": list(target_tids), "label": label,
            "skill": skill, "filled_by": filled_by or "", "filled_name": filled_name or ""}


def _open_offer_post_keys(conn, lord_id):
    """post_keys already promised: an open handoff, or an open 'service' contract this lord made
    that names the post - so one filled post is never offered to two souls at once."""
    keys = set()
    try:
        from db import diplomacy as dp
        st = dp.load_state(conn)
    except Exception:
        return keys
    for h in (st.get("post_handoffs") or {}).values():
        if isinstance(h, dict) and h.get("lord_id") == lord_id and h.get("state") == "open":
            keys.add(h.get("post_key") or "")
    for inst in (st.get("instruments") or {}).values():
        c = ((inst or {}).get("payload") or {}).get("contract")
        if not isinstance(c, dict) or c.get("kind") != "service" or c.get("state") != "open":
            continue
        if c.get("proposer") != lord_id:
            continue
        det = c.get("detail") or {}
        if det.get("post"):
            keys.add(det["post"])
    keys.discard("")
    return keys


def _staff_holder(conn, fort_id, key, exclude="", res=None):
    """(cid, name) of the living resident of `fort_id` holding catalog staff `key`, or ('', '').
    `res`: the residents' _char_map when the caller asks for several keys in one go."""
    from db.household_generator import role_key_of
    if not fort_id:
        return "", ""
    if res is None:
        res = _char_map(conn, _fort_resident_ids(conn, fort_id))
    for cid in sorted(res):
        ch = res[cid]
        if ch["dead"] or cid == exclude:
            continue
        if role_key_of(ch["roles"]) == key:
            return cid, ch["name"]
    return "", ""


def _name_of_char(conn, cid):
    return (_char_map(conn, [cid]).get(cid) or {}).get("name", "") if cid else ""


def eligible_posts_for(conn, lord_id, target_id, current_date=None, *, roles_list=None,
                       ignore_pending=False):
    """Every post `target_id` could be offered at `lord_id`'s court: a list of
    {post_key, family: council|herald|castellan|envoy|staff|service|spy, role, seat, fort_id,
    target_tids, label, skill, filled_by, filled_name}. Each family asks its OWN engine (the council's
    appoint_candidates, the herald's candidates, the castellans' view, the envoy gate), so what is
    listed is what the door will accept. Seated court staff and a household knight are offered HIGHER
    posts only (council - except chaplain for a knight - herald, castellan, envoy, spy); clergy only the
    chaplain's seat, an envoy, physician or tutor. A post already promised (open handoff / open
    offer) is left out unless `ignore_pending`. `roles_list`: the legacy service roles when the caller
    already has them. Never raises."""
    out = []
    try:
        if not lord_id or not target_id or lord_id == target_id:
            return out
        from db import dungeon, lieges
        from db.household_generator import ROLE_CATALOG, role_key_of
        ch = _char_map(conn, [target_id]).get(target_id)
        if not ch or ch["dead"] or lieges.is_ruler(conn, target_id):
            return out
        if dungeon.edge_of(conn, target_id) is not None:
            return out
        roles = ch["roles"]
        if ch["serves_cid"] or any(r in SERVICE_TITLES for r in roles):
            return out                                  # an attendant is bound to one master
        today = current_date or _game_date(conn)
        if isinstance(today, int):
            today = datetime.date.fromordinal(today)
        age = _age_on(ch["dob"], today)
        adult = age is not None and age >= ADULT_POST_AGE
        rk = role_key_of(roles)
        clergy = _is_chaplain(roles)
        scholar = _is_scholar(roles)
        knight = rk == "household_knight"
        promoting = rk in OFFER_STAFF_KEYS or knight
        fort = fort_of(conn, lord_id) or ""
        day_ord = today.toordinal()
        pending = set() if ignore_pending else _open_offer_post_keys(conn, lord_id)

        def add(p):
            if p["post_key"] in pending:
                return
            out.append(p)

        if adult and not scholar and not ch["council_of"] and "Herald" not in roles:
            # ---- council seats
            try:
                from db import council_engine as ce, officer_missions as om, skills
                st = ce._fstate(conn)
                cctx = {}                               # one request's reads, shared by the seats
                for seat in ce.SEATS:
                    if clergy and seat != "chaplain":
                        continue
                    if knight and seat == "chaplain":
                        continue
                    # the council's own per-soul rule (the pool is not scored for one soul)
                    _in_pool, _swap, _why = ce.candidate_ok(conn, lord_id, seat, target_id,
                                                            day=day_ord, state=st, ctx=cctx)
                    if not _in_pool or _why:
                        continue                         # a swap candidate with a why_not cannot sit
                    holder = om.seat_holder(conn, lord_id, seat) or ""
                    if holder == target_id:
                        continue
                    add(_post(f"council:{seat}", "council", _COUNCIL_LABEL[seat],
                              _COUNCIL_LABEL[seat], skills.SEAT_SKILL.get(seat, ""), seat=seat,
                              fort_id=fort, filled_by=holder,
                              filled_name=_name_of_char(conn, holder)))
            except Exception as exc:
                print(f"[household_roles] council posts skipped: {exc}")
            # ---- herald
            if not clergy:
                try:
                    from db import herald
                    if target_id in {c["cid"] for c in herald.candidates(conn, lord_id)}:
                        h = herald.herald_of(conn, lord_id) or ""
                        if h != target_id:
                            add(_post("herald", "herald", "Herald", "Herald", "diplomacy", fort_id=fort,
                                      filled_by=h, filled_name=_name_of_char(conn, h)))
                except Exception as exc:
                    print(f"[household_roles] herald post skipped: {exc}")
            # ---- castellans (the player's own castles)
            if not clergy and lord_id == lieges.player_id(conn):
                try:
                    from db import castellans, finance_engine as fe
                    v = castellans.view(conn, fe._load_state(conn), lord_id, today)
                    for castle in v.get("castles") or []:
                        keeper = (castle.get("castellan") or {}).get("cid", "")
                        if keeper == target_id:
                            continue
                        if target_id not in {c["cid"] for c in castle.get("candidates") or []}:
                            continue
                        add(_post(f"castellan:{castle['fort_id']}", "castellan", "Castellan",
                                  "Castellan", "stewardship", fort_id=castle["fort_id"],
                                  filled_by=keeper,
                                  filled_name=(castle.get("castellan") or {}).get("name", "")))
                except Exception as exc:
                    print(f"[household_roles] castellan posts skipped: {exc}")
            # ---- resident envoy
            try:
                from db import diplomacy as dp, officer_missions as om2
                if target_id not in dp.envoy_cids(conn):
                    pool = getattr(dp, "envoy_pool_ok", None)
                    if pool:
                        pool_ok = bool(pool(conn, lord_id, target_id))
                    else:
                        pool_ok = bool(ch["is_noble"] or clergy or target_id in {
                            c["cid"] for c in dp.envoy_candidates(conn, lord_id)})
                    mx_fn = getattr(dp, "envoy_max_of", None)
                    mx = int(mx_fn(conn, lord_id)) if mx_fn else int(dp.ENVOY_MAX)
                    if pool_ok and len(dp.envoys_of(conn, lord_id)) < mx:
                        _pc = dp._pass_for(conn, lord_id) if hasattr(dp, "_pass_for") else None
                        if _pc is not None:      # a request's envoy pass already holds both
                            g, st_dp = _pc["g"], _pc["st"]
                        else:
                            g = om2._graph(conn)
                            st_dp = dp.load_state(conn)
                        open_courts = getattr(dp, "open_envoy_courts", None)
                        if open_courts:
                            courts = open_courts(conn, st_dp, lord_id, g, day_ord)
                        else:
                            courts = [t for t in om2._realm_targets(
                                conn, lord_id, "embassy", g, {"missions": []}, day_ord)
                                if not dp._envoy_gate(conn, st_dp, lord_id, t["id"], g)]
                        tids = [t["id"] for t in courts]
                        if tids:
                            p_env = _post("envoy", "envoy", "Envoy", "Envoy", "diplomacy",
                                          fort_id=fort, target_tids=tids)
                            # the offer form's court picker names them (C6 UI)
                            p_env["targets"] = [{"id": t["id"], "name": t.get("name") or t["id"]}
                                                for t in courts]
                            add(p_env)
            except Exception as exc:
                print(f"[household_roles] envoy post skipped: {exc}")

        # ---- court staff and service (never for a soul being PROMOTED: higher posts only)
        if not promoting and fort:
            if adult:
                staff_res = _char_map(conn, _fort_resident_ids(conn, fort))   # once, not per key
                for key in OFFER_STAFF_KEYS:
                    if rk == key:
                        continue
                    if clergy and key not in ("physician", "tutor"):
                        continue
                    if scholar and key not in LEARNED_STAFF_KEYS:
                        continue
                    spec = ROLE_CATALOG[key]
                    h, hname = _staff_holder(conn, fort, key, exclude=target_id, res=staff_res)
                    skill = next((v[1] for v in COURT_STAFF_POSTS.values() if v[0] == key), "")
                    label = "Master of Hounds" if key == "huntsman" else spec["title"]
                    add(_post(f"staff:{key}", "staff", spec["title"], label, skill, fort_id=fort,
                              filled_by=h, filled_name=hname))
            if not scholar:
                if roles_list is None and not clergy:
                    roles_list, _why = eligible_service_roles(conn, fort, target_id, today)
                for title in (roles_list or []):
                    add(_post(f"service:{title}", "service", title, title, fort_id=fort))

        # ---- spy staff plug-in (ruling c6a.1 A1: spy posts go through this door too)
        try:
            from db import spy_staff as _ss
            fn = getattr(_ss, "eligible_spy_posts_for", None)
            if fn and adult and not scholar:
                for p in fn(conn, lord_id, target_id) or []:
                    if isinstance(p, dict) and p.get("post_key") and p["post_key"] not in pending:
                        p = dict(p)
                        p.setdefault("family", "spy")
                        out.append(p)
        except ImportError:
            pass
        except Exception as exc:
            print(f"[household_roles] spy posts skipped: {exc}")
    except Exception as exc:
        print(f"[household_roles] eligible_posts_for failed: {exc}")
    return out


def staff_post_for(conn, lord_id, target_id, key, current_date=None):
    """The ONE court-staff post `staff:<key>` as eligible_posts_for would list it for `target_id`
    at `lord_id`'s court, or None. The same gates, but only the staff family: bug 20261120-220837
    ('Sit here' hung 16 s) - the monthly NPC offer wanted two staff posts and paid for the council
    engine, herald, castellans, envoy and service roles of every candidate on Day 1. Never raises."""
    try:
        if not lord_id or not target_id or lord_id == target_id or key not in OFFER_STAFF_KEYS:
            return None
        from db import dungeon, lieges
        from db.household_generator import ROLE_CATALOG, role_key_of
        ch = _char_map(conn, [target_id]).get(target_id)
        if not ch or ch["dead"] or lieges.is_ruler(conn, target_id):
            return None
        if dungeon.edge_of(conn, target_id) is not None:
            return None
        roles = ch["roles"]
        if ch["serves_cid"] or any(r in SERVICE_TITLES for r in roles):
            return None                                 # an attendant is bound to one master
        today = current_date or _game_date(conn)
        if isinstance(today, int):
            today = datetime.date.fromordinal(today)
        age = _age_on(ch["dob"], today)
        rk = role_key_of(roles)
        fort = fort_of(conn, lord_id) or ""
        if not fort or age is None or age < ADULT_POST_AGE or rk == key:
            return None
        if rk in OFFER_STAFF_KEYS or rk == "household_knight":
            return None                                 # a soul being PROMOTED is offered higher posts only
        if _is_chaplain(roles) and key not in ("physician", "tutor"):
            return None
        if _is_scholar(roles) and key not in LEARNED_STAFF_KEYS:
            return None
        if f"staff:{key}" in _open_offer_post_keys(conn, lord_id):
            return None
        spec = ROLE_CATALOG[key]
        h, hname = _staff_holder(conn, fort, key, exclude=target_id)
        skill = next((v[1] for v in COURT_STAFF_POSTS.values() if v[0] == key), "")
        label = "Master of Hounds" if key == "huntsman" else spec["title"]
        return _post(f"staff:{key}", "staff", spec["title"], label, skill, fort_id=fort,
                     filled_by=h, filled_name=hname)
    except Exception as exc:
        print(f"[household_roles] staff_post_for failed: {exc}")
        return None


# ------------------------------------------------------------------ handoff staging

def _handoff_id(lord_id, post_key, target_id, day):
    return "ph_%08x" % zlib.crc32(f"{lord_id}|{post_key}|{target_id}|{int(day)}".encode())


def open_handoffs(conn, lord_id=None):
    """The open post handoffs [{id, lord_id, post_key, post_detail, outgoing_cid, incoming_cid,
    accepted_day, state: 'open'}] (one lord's, or all), oldest first."""
    from db import diplomacy as dp
    rows = [dict(h) for h in (dp.load_state(conn).get("post_handoffs") or {}).values()
            if isinstance(h, dict) and h.get("state") == "open"
            and (not lord_id or h.get("lord_id") == lord_id)]
    return sorted(rows, key=lambda h: (int(h.get("accepted_day") or 0), h["id"]))


def get_handoff(conn, hid):
    from db import diplomacy as dp
    h = (dp.load_state(conn).get("post_handoffs") or {}).get(hid)
    return dict(h) if isinstance(h, dict) else None


def stage_handoff(conn, lord_id, post_detail, outgoing_cid, incoming_cid, day_ord):
    """Write the open handoff record (the ONE store: diplomacy_state['post_handoffs']). Part 8's
    council motion reads it. -> the record, or None when that post is already promised."""
    from db import diplomacy as dp
    day = int(day_ord)
    key = post_detail.get("post_key") or ""
    hid = _handoff_id(lord_id, key, incoming_cid, day)
    rec = {"id": hid, "lord_id": lord_id, "post_key": key, "post_detail": dict(post_detail),
           "outgoing_cid": outgoing_cid, "incoming_cid": incoming_cid, "accepted_day": day,
           "state": "open", "incoming_fort": fort_of(conn, incoming_cid) or ""}

    def fn(st):
        book = st.setdefault("post_handoffs", {})
        if any(isinstance(h, dict) and h.get("lord_id") == lord_id and h.get("post_key") == key
               and h.get("state") == "open" for h in book.values()):
            return None
        book[hid] = rec
        done = sorted((h for h in book.values() if h.get("state") != "open"),
                      key=lambda h: (int(h.get("closed_day") or 0), h["id"]))
        for old in done[:max(0, len(done) - _HANDOFF_KEEP)]:
            book.pop(old["id"], None)
        return rec
    return dp.edit(conn, fn)


def close_handoff(conn, hid, state, day_ord=None):
    """Close a staged handoff: state 'settled' | 'withdrawn' | 'declined'. Nothing was moved when
    it was staged, so there is nothing to give back. -> True when an open record was closed."""
    from db import diplomacy as dp

    def fn(st):
        h = (st.get("post_handoffs") or {}).get(hid)
        if not isinstance(h, dict) or h.get("state") != "open":
            return False
        h["state"] = state
        h["closed_day"] = int(day_ord or 0)
        return True
    return bool(dp.edit(conn, fn))


def mint_office_handed_off(conn, lord_id, outgoing, incoming, day_ord, post_key=""):
    """THE minting point of the `office_handed_off` deed (actor = the lord, outgoing, incoming):
    public, so the old holder and the court's witnesses know and react. -> the deed id or ''."""
    from db import life_deeds
    day = int(day_ord)
    witnesses = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $l "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"l": lord_id})]
    people = [x for x in (lord_id, outgoing, incoming) if x]
    return life_deeds.mint(
        conn, "office_handed_off", lord_id, minute=day * 1440 + 720,
        deed_id=f"deed_handoff_{lord_id}_{outgoing}_{incoming}_{day}",
        roles={outgoing: "outgoing", incoming: "incoming"}, parties=people,
        knowers=sorted(set(people) | set(witnesses)), allow_player=tuple(people)) or ""


# ------------------------------------------------------------------ the dispatcher

def _incumbent_of(conn, lord_id, p):
    fam = p.get("family")
    try:
        if fam == "council":
            from db import officer_missions as om
            return om.seat_holder(conn, lord_id, p.get("seat") or "") or ""
        if fam == "herald":
            from db import herald
            return herald.herald_of(conn, lord_id) or ""
        if fam == "castellan":
            from db import finance_engine as fe
            return ((fe._load_state(conn).get("castellans") or {}).get(p.get("fort_id")) or {}).get("cid", "") or ""
        if fam == "staff":
            return _staff_holder(conn, fort_of(conn, lord_id) or "", p["post_key"].split(":", 1)[1])[0]
    except Exception:
        pass
    return p.get("filled_by") or ""


def _strip_staff_titles(conn, cid):
    """Take every court-staff title off `cid` (an old post left behind, or a holder put out);
    he stays in the household as a resident. -> the staff key he held, or ''."""
    from db.household_generator import ROLE_CATALOG, role_key_of
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if not row:
        return ""
    roles = list(row[0] or [])
    key = role_key_of(roles)
    if key not in OFFER_STAFF_KEYS:
        return ""
    titles = {ROLE_CATALOG[k]["title"] for k in OFFER_STAFF_KEYS}
    kept = [r for r in roles if r not in titles]
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r", {"id": cid, "r": kept or ["Resident"]})
    return key


def _move_into_court(conn, lord_id, cid):
    """Bring an outsider under `lord_id`'s roof (home + location). -> an undo record, or None when
    he is there already."""
    from db import knights
    fort = fort_of(conn, lord_id) or knights.seat_fort_of(conn, lord_id)
    if not fort or fort_of(conn, cid) == fort:
        return None
    knights._ensure_home_col(conn)
    dest = knights.keep_of_fort(conn, fort) or fort
    old_home = (_one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')", {"id": cid}) or [""])[0]
    old_loc = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                                         "RETURN l.id ORDER BY l.id", {"id": cid})]
    old_roles = list((_one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid}) or [[]])[0] or [])
    roles = list(old_roles)
    for tag in ("Resident", "Household"):
        if tag not in roles:
            roles.append(tag)
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h, c.roles = $r",
                 {"id": cid, "h": dest, "r": roles})
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"id": cid, "loc": dest})
    return {"cid": cid, "home": old_home, "loc": old_loc[0] if old_loc else "", "roles": old_roles}


def _undo_move(conn, u):
    if not u:
        return
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h, c.roles = $r",
                 {"id": u["cid"], "h": u["home"], "r": u["roles"]})
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": u["cid"]})
    if u["loc"]:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"id": u["cid"], "loc": u["loc"]})


def _fail(reason, p=None):
    return {"ok": False, "reason": reason, "lines": [], "post_key": (p or {}).get("post_key", "")}


def _resolve_post(conn, lord_id, target_id, post_detail, day_ord):
    """-> the full post dict. Accepts a post dict, a post_key string, or the legacy {"role": "Squire"}."""
    if isinstance(post_detail, str):
        post_detail = {"post_key": post_detail}
    d = dict(post_detail or {})
    key = d.get("post_key") or d.get("post") or ""
    if not key and d.get("role"):
        key = f"service:{d['role']}"
    if d.get("family") and key:
        d["post_key"] = key
        return d
    d["post_key"] = key
    for p in eligible_posts_for(conn, lord_id, target_id, datetime.date.fromordinal(int(day_ord)),
                                ignore_pending=True):
        if p["post_key"] == key:
            p = dict(p)
            if d.get("target_tid"):
                p["target_tid"] = d["target_tid"]
            return p
    return None


def appoint_post(conn, lord_id, target_id, post_detail, day_ord, *, via_council=False):
    """THE dispatcher: seat `target_id` in the post `post_detail` names, through the post's OWN
    appoint door. A post with a live incumbent: the PLAYER's is not taken from him here - a
    handoff is staged for the council ({ok, handoff_id, deferred_to_council}) and the soul is not
    moved yet; with `via_council` (the council settled it) or for an NPC lord the incumbent is put
    out through the post's own door and `office_handed_off` is minted. A seated staffer promoted
    to a higher post leaves his old post vacant (it waits or refills by the posts rule).
    -> {ok, reason, lines, post_key, family, cid, incumbent, vacated_post, deed_id, handoff_id?,
    deferred_to_council?}."""
    day = int(day_ord)
    from db import lieges
    p = _resolve_post(conn, lord_id, target_id, post_detail, day)
    if not p:
        return _fail("that post is not open to them")
    ch_target = _char_map(conn, [target_id]).get(target_id)
    if ch_target and _is_scholar(ch_target["roles"]) and p.get("post_key") not in {
        f"staff:{k}" for k in LEARNED_STAFF_KEYS
    }:
        return _fail("a scholar takes only a learned post", p)
    fam = p.get("family")
    incumbent = _incumbent_of(conn, lord_id, p)
    if incumbent == target_id:
        return _fail("they hold that post already", p)
    if incumbent and not via_council and lord_id == lieges.player_id(conn):
        rec = stage_handoff(conn, lord_id, p, incumbent, target_id, day)
        if not rec:
            return _fail("that post is already promised", p)
        return {"ok": True, "handoff_id": rec["id"], "deferred_to_council": True, "reason": "",
                "lines": [], "post_key": p["post_key"], "family": fam, "cid": target_id,
                "incumbent": incumbent, "vacated_post": "", "deed_id": ""}
    # ---- the new man must be seatable BEFORE the old one is put out: an incumbent is never
    # stranded stripped with the post empty because the target became ineligible meanwhile
    if incumbent:
        try:
            if fam == "council":
                from db import council_engine as ce
                _in_pool, _swap, _why = ce.candidate_ok(conn, lord_id, p.get("seat") or "",
                                                        target_id, day=day)
                if not _in_pool or _why:
                    return _fail("he can no longer be seated there", p)
            elif fam == "herald":
                from db import herald
                if target_id not in {c["cid"] for c in herald.candidates(conn, lord_id)}:
                    return _fail("he can no longer be seated there", p)
        except Exception as exc:
            print(f"[household_roles] seat check skipped: {exc}")
    old_incumbent_roles = None
    if incumbent and fam == "staff":
        old_incumbent_roles = (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                                    {"id": incumbent}) or [None])[0]
    # ---- put the incumbent out through the post's own door
    if incumbent:
        if fam == "council":
            from db import council_engine as ce
            r = ce.dismiss_officer(conn, lord_id, p.get("seat") or "", cid=incumbent, insult=False,
                                   grace=False, day=day)
            if not r.get("ok"):
                return _fail(r.get("reason") or "he cannot be put out of the seat", p)
        elif fam == "herald":
            from db import herald
            if herald.riding(conn, incumbent):
                return _fail("the herald is out on a cry", p)
            herald.unseat(conn, lord_id, incumbent)
        elif fam == "staff":
            _strip_staff_titles(conn, incumbent)
        # castellan: castellans.appoint sends the old keeper home itself
    undo = None
    res = None
    if fam == "council":
        from db import council_engine as ce
        res = ce.appoint(conn, lord_id, p.get("seat") or "", target_id, day=day)
    elif fam == "herald":
        from db import herald
        res = herald.appoint(conn, lord_id, target_id)
    elif fam == "castellan":
        from db import castellans, finance_engine as fe
        st = fe._load_state(conn)
        res = castellans.appoint(conn, st, lord_id, p.get("fort_id") or "", target_id,
                                 datetime.date.fromordinal(day))
        if res.get("ok"):
            fe._save_state(conn, st)
    elif fam == "envoy":
        from db import diplomacy as dp
        tid = p.get("target_tid") or ((p.get("target_tids") or [""])[0])
        if not tid:
            return _fail("no court would receive the envoy", p)
        undo = _move_into_court(conn, lord_id, target_id)
        res = dp.post_envoy(conn, lord_id, target_id, tid, day)
        if not res.get("ok"):
            _undo_move(conn, undo)
    elif fam in ("staff", "service"):
        res = take_into_service(conn, lord_id, target_id, p.get("role") or "", day)
    elif fam == "spy":
        try:
            from db import spy_staff as _ss
            res = _ss.appoint_from_offer(conn, lord_id, target_id, p, day)
        except ImportError:
            res = {"ok": False, "reason": "no spy staff keeps that post"}
    else:
        res = {"ok": False, "reason": "that post is not open to them"}
    if not isinstance(res, dict) or not res.get("ok"):
        if old_incumbent_roles is not None:                  # the staff post he lost is his again
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                         {"id": incumbent, "r": list(old_incumbent_roles)})
        out = _fail((res or {}).get("reason") or "the post could not be filled", p)
        if isinstance(res, dict):
            out["lines"] = list(res.get("lines") or [])
        return out
    vacated = ""
    if fam in HIGHER_FAMILIES:
        vacated = _strip_staff_titles(conn, target_id)       # his old court post falls vacant
    if fam == "staff" and p.get("post_key") == "staff:foreman":
        # a master of a works named foreman leaves his works: the row falls vacant and the
        # succession lane fills it, as when a master dies (his home has moved with take_into_service)
        try:
            from db import foreman as _fm
            _fm.vacate_industry_of(conn, target_id, day)
        except Exception as exc:
            print(f"[household_roles] foreman's works not vacated: {exc}")
    deed = ""
    if incumbent:
        deed = mint_office_handed_off(conn, lord_id, incumbent, target_id, day, p["post_key"])
    return {"ok": True, "reason": "", "lines": list(res.get("lines") or []), "post_key": p["post_key"],
            "family": fam, "cid": target_id, "incumbent": incumbent, "vacated_post": vacated,
            "deed_id": deed, "serves_cid": res.get("serves_cid", ""), "result": res}


def settle_handoff(conn, hid, day_ord):
    """The council (or the lord, when his table is not required) carries the staged handoff out:
    appoint_post(via_council=True) and close the record. -> appoint_post's result."""
    h = get_handoff(conn, hid)
    if not h or h.get("state") != "open":
        return _fail("there is no such handoff")
    r = appoint_post(conn, h["lord_id"], h["incoming_cid"], h["post_detail"], day_ord, via_council=True)
    if r.get("ok"):
        close_handoff(conn, hid, "settled", day_ord)
    return r
