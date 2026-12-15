"""RULERS MEET EACH OTHER (world-titles epic, user 10-28: "Rulers should have regard pairs between
each other. And if they don't, they should!" -> refined: regard comes from MEETING, through the
existing fields and the existing seeder, never a separate repute system).

Measured on a branch-born world: 100 living rulers, 9,900 ordered pairs, one OPINION_OF. Genesis
(population_engine.build_gen_met) lets the PLAYER meet a few rulers and his own court meet each other,
but NPC rulers never meet EACH OTHER, so the war engine's opinion / fear terms (war_engine.WarContext,
the R7 gate), the alliance pass and the contract pass read zero between two rulers.

    meet(conn, cids=None)   idempotent; introduces the rulers of each other's CIRCLE

THE CIRCLE (who meets whom). Each living NPC ruler (any holder of a TitleNode) is introduced, through
acquaintance.ensure_has_met - the one door HAS_MET forms through in play, which also runs
household_generator.first_glance - to: the rulers on the full de facto liege chain of every county
bordering one of his (count, duke, king alike), his de facto liege and direct vassals, and his kin who
rule (parent, child, spouse, sibling, and the in-law houses joined by their children's or siblings'
marriages). ensure_has_met writes HAS_MET both ways and the first glance; it is NOT given KNOWS_NAME
(a face, not a name: the unmet-rival law).

THE PLAYER IS A RULER LIKE ANY OTHER FOR MEETINGS (user 10-28). His circle meets him, both ways:
HAS_MET and KNOWS_NAME (name_knowledge.ensure_knows_name, via 'station'). He holds no regard edges
himself (he acts by chips): only the rulers' view of HIM is written, by main.seed_default_regard, the
ONE writer of those edges; it adds view()'s political terms (faith, kin, duty, grievance, rivalry,
fear of the stronger) to its own, so first_glance never writes them for a player pair. What he already
met at genesis (build_gen_met) is untouched: only absent edges are written. THE LAW of
station_meetings stands: a raw PLACEHOLDER ruler is never given an edge toward the player (he meets
him when enriched, as the lord's liege and vassals do); no enrichment is queued for the whole circle.

THE POLITICAL TERMS (political()). When first_glance is asked about a pair of rulers it adds, to its
ordinary rolls, the terms a ruler feels about a ruler: OPINION_OF from faith (bulk reads, no per-pair
query), kin, duty (liege/vassal), de jure grievance, rival ambition and a keyed variance, and FEAR_OF
toward a STRONGER bordering ruler or the liege. A commoner's first glance is unchanged. NEVER ESTEEM_OF
(virtues.judge is the one door). Only absent edges are ever written (the 10-23 double-seeding trap:
world_doctors.collapse_regard_dupes, rev 15).
"""
import math
import zlib


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


OPINION_CLAMP = 60          # the sum at seeding, both ways
FEAR_CLAMP = 60
KIN_CLOSE = 15              # spouse / parent / child who rules
KIN_FAR = 8                 # sibling / in-law who rules
SAME_FAITH = 5
RIVAL_AMBITION = 50         # both bordering rulers at or above -> each -8
RIVAL_TERM = -8
DEJURE_LIEGE_TO_BREAKER = -20
DEJURE_BREAKER_TO_LIEGE = -10
FEAR_PER_DOUBLING = 20      # ratio 1 -> 0, 2 -> 20, 4 -> 40
FEAR_RATIO_CAP = 40


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _player_ids(conn):
    try:
        return {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")}
    except Exception:
        return set()


def _kin_maps(conn, rulers):
    """(parents_of, children_of, spouses_of): dicts of sets, bulk, for the
    people around the rulers. IS_PARENT_OF and IS_CHILD_OF both (either
    encoding). Read in full once: a few thousand rows at most."""
    parents, children, spouses = {}, {}, {}

    def link(p, c):
        parents.setdefault(c, set()).add(p)
        children.setdefault(p, set()).add(c)

    for p, c in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                            "RETURN p.id, c.id"):
        link(p, c)
    try:
        for c, p in _rows(conn, "MATCH (c:Character)-[:IS_CHILD_OF]->(p:Character) "
                                "RETURN c.id, p.id"):
            link(p, c)
    except Exception:
        pass
    for a, b in _rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                            "RETURN a.id, b.id"):
        spouses.setdefault(a, set()).add(b)
        spouses.setdefault(b, set()).add(a)
    return parents, children, spouses


def _close_blood(x, parents, children):
    """x, his parents, his children, his siblings (the alliances.bond_between shape)."""
    out = {x} | set(parents.get(x, ())) | set(children.get(x, ()))
    for p in parents.get(x, ()):
        out |= children.get(p, set())
    return out


def _kin_term(a, b, parents, children, spouses):
    """The kin bonus a feels toward b (symmetric): 15 spouse/parent/child,
    8 sibling or in-law, else 0. In-law: some x of a's close blood is married to
    some y of b's close blood (genesis marriages wed rulers' children and siblings,
    never the rulers). Rulers only ever get asked."""
    if b in spouses.get(a, ()) or b in parents.get(a, ()) or b in children.get(a, ()):
        return KIN_CLOSE
    cb_a = _close_blood(a, parents, children)
    if b in cb_a:                                   # a sibling
        return KIN_FAR
    cb_b = _close_blood(b, parents, children)
    for x in cb_a:
        if spouses.get(x, set()) & cb_b:
            return KIN_FAR
    return 0


def _picture(conn):
    """Everything the fill reads about the rulers, in a handful of bulk reads.
    Returns a dict, or None when there is no political graph to read."""
    from db import war_engine
    ctx = war_engine.WarContext(conn, 0)
    players = _player_ids(conn)
    rulers = sorted(set(ctx._ruler.values()))       # the player is a TARGET here, never a source
    if not rulers:
        return None
    rset = set(rulers)
    tier_rank = war_engine.de.TIER_ORDER
    # a ruler's highest title: the root of the strength he commands
    top_title = {}
    for cid in rulers:
        tids = ctx._char_titles.get(cid) or []
        top_title[cid] = sorted(tids, key=lambda t: (
            -tier_rank.get(ctx._title.get(t, ("",))[0], 0), t))[0]

    def liege_ruler(cid):
        """The other man who holds the de facto title above his: climb past his
        own demesne titles (a king's seat duchy is not a liege)."""
        cur, seen = top_title[cid], set()
        while cur in ctx._liege and cur not in seen and len(seen) < 6:
            seen.add(cur)
            cur = ctx._liege[cur]
            r = ctx._ruler.get(cur)
            if r and r != cid:
                return r
        return None

    liege = {c: liege_ruler(c) for c in rulers}
    liege = {c: l for c, l in liege.items() if l in rset}

    # borders: the SAME BORDERS query WarContext.border_pair asks, over every county seat at once
    loc_of = ctx._county_loc
    by_loc = {}
    for tid, loc in loc_of.items():
        by_loc.setdefault(loc, []).append(tid)
    border = set()          # unordered pairs (min, max) of bordering rulers

    def chain(tid):
        """Every ruler on the county's full de facto liege chain (count, duke, king)."""
        out, cur, seen = [], tid, set()
        while cur is not None and cur not in seen and len(seen) < 8:
            seen.add(cur)
            r = ctx._ruler.get(cur)
            if r and r not in out:
                out.append(r)
            cur = ctx._liege.get(cur)
        return out

    if by_loc:
        locs = sorted(by_loc)
        from db import war_engine as _we_rc
        _bs_rc = _we_rc._borders_all(conn)
        if _bs_rc is not None:
            _b_pairs = ((x, y) for x in locs for y in _bs_rc.get(x, ()) if y in by_loc)
        else:
            _b_pairs = _rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                                   "WHERE x.id IN $l AND y.id IN $l RETURN x.id, y.id",
                             {"l": locs})
        for x, y in _b_pairs:
            for tx in by_loc.get(x, ()):
                cx = chain(tx)
                for ty in by_loc.get(y, ()):
                    cy = chain(ty)
                    for a in cx:
                        for b in cy:
                            # a man and his own liege are in each other's circle already
                            # (liege / vassal): not a neighbour. One who lords only the OTHER's
                            # county, not his top title, still neighbours him over that border.
                            if a == b or liege.get(a) == b or liege.get(b) == a:
                                continue
                            if a in rset and b in rset:
                                border.add((min(a, b), max(a, b)))

    # de jure grievance: an independent title (no de facto liege) in a de jure
    # liege's lands; every de jure ancestor held by ANOTHER man holds the grievance
    grievance = set()       # ordered (liege_ruler, breaker)
    for tid, holder in sorted(ctx._ruler.items()):
        if holder not in rset or tid in ctx._liege:
            continue
        cur, seen = tid, set()
        while cur in ctx._dj_liege and cur not in seen and len(seen) < 6:
            seen.add(cur)
            cur = ctx._dj_liege[cur]
            r = ctx._ruler.get(cur)
            if r and r != holder and r in rset:
                grievance.add((r, holder))

    from db import temperament
    vals = temperament.values_for(conn, rulers)
    strength = {c: ctx.strength(top_title[c]) for c in rulers}
    parents, children, spouses = _kin_maps(conn, rulers)

    # faiths, fervor, excommunication: bulk, no per-pair query, no religion caches
    faith = {}
    for i in range(0, len(rulers), 400):
        for cid, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                                    "WHERE c.id IN $c RETURN c.id, r.id ORDER BY c.id, r.id",
                              {"c": rulers[i:i + 400]}):
            faith.setdefault(cid, rid)
    fervor = {}
    try:
        fervor = {r[0]: int(r[1] or 50) for r in _rows(
            conn, "MATCH (r:ReligionNode) RETURN r.id, r.fervor")}
    except Exception:
        pass
    excom = set()
    try:
        excom = {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $c AND coalesce(c.excommunicated, false) "
                  "RETURN c.id", {"c": rulers})}
    except Exception:
        pass                    # the column appears with religion_mechanics.ensure_schema

    # existing edges among the rulers (set difference in Python; Kuzu law 1)
    have = {"OPINION_OF": set(), "FEAR_OF": set()}
    for tbl in have:
        for i in range(0, len(rulers), 400):
            chunk = rulers[i:i + 400]
            for a, b in _rows(conn, f"MATCH (a:Character)-[r:{tbl}]->(b:Character) "
                                    "WHERE a.id IN $c AND b.id IN $ids RETURN a.id, b.id",
                              {"c": chunk, "ids": rulers}):
                have[tbl].add((a, b))
    met = set()
    for i in range(0, len(rulers), 400):
        for a, b in _rows(conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
                                "WHERE a.id IN $c AND b.id IN $ids RETURN a.id, b.id",
                          {"c": rulers[i:i + 400], "ids": rulers}):
            met.add((a, b))
    have["HAS_MET"] = met
    named = set()
    for i in range(0, len(rulers), 400):
        for a, b in _rows(conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                                "WHERE a.id IN $c AND b.id IN $ids RETURN a.id, b.id",
                          {"c": rulers[i:i + 400], "ids": rulers}):
            named.add((a, b))
    have["KNOWS_NAME"] = named
    placeholder = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $c AND coalesce(c.is_placeholder, false) "
              "RETURN c.id", {"c": rulers})}
    return {"rulers": rulers, "liege": liege, "border": border,
            "grievance": grievance, "vals": vals, "strength": strength,
            "kin": (parents, children, spouses), "have": have,
            "faith": faith, "fervor": fervor, "excom": excom, "players": players,
            "placeholder": placeholder}


def _opinion(a, b, pic, circle):
    """a's repute-opinion of b, an int in [-60, +60]. `circle` is the set of
    reasons the pair is in a's circle (see circles). Pure: the faith term is
    religion.interfaith_opinion's, computed from the picture's bulk reads."""
    from db import religion, religion_catalog as cat
    parents, children, spouses = pic["kin"]
    total = 0
    ra, rb = pic["faith"].get(a), pic["faith"].get(b)
    if ra and rb:
        term = religion._TOL_OPINION.get(cat.tolerance(ra, rb), 0)
        if term:
            term = int(term * pic["fervor"].get(cat.resolve_id(ra), 50) / 50.0)
        same = cat.resolve_id(ra) == cat.resolve_id(rb)
        if same and b in pic["excom"]:
            term -= 20
        total += term
        if not term and same:
            total += SAME_FAITH
    total += _kin_term(a, b, parents, children, spouses)
    liege = pic["liege"]
    vals = pic["vals"]
    if liege.get(a) == b:                       # a is b's vassal
        total += 5 + int(vals.get(a, {}).get("honour", 0)) // 10
    if liege.get(b) == a:                       # a is b's liege
        total += 5
    if (a, b) in pic["grievance"]:
        total += DEJURE_LIEGE_TO_BREAKER
    if (b, a) in pic["grievance"]:
        total += DEJURE_BREAKER_TO_LIEGE
    if "border" in circle \
            and int(vals.get(a, {}).get("ambition", 0)) >= RIVAL_AMBITION \
            and int(vals.get(b, {}).get("ambition", 0)) >= RIVAL_AMBITION:
        total += RIVAL_TERM
    total += int(round(h01(f"{a}|{b}|repute") * 20 - 10))
    return _clamp(total, -OPINION_CLAMP, OPINION_CLAMP)


def _fear(a, b, pic, circle):
    """a's fear of b, [0, 60], or None when a has no cause (b neither a
    stronger neighbour nor a's liege)."""
    sa, sb = pic["strength"].get(a, 0), pic["strength"].get(b, 0)
    ratio = (sb + 1.0) / (sa + 1.0)
    is_liege = pic["liege"].get(a) == b
    stronger = ratio > 1.0 and "border" in circle
    if not (is_liege or stronger):
        return None
    base = min(FEAR_RATIO_CAP, FEAR_PER_DOUBLING * math.log2(ratio)) if ratio > 1.0 else 0
    vb, va = pic["vals"].get(b, {}), pic["vals"].get(a, {})
    x = base + int(vb.get("boldness", 0)) / 5.0 + int(vb.get("vengefulness", 0)) / 10.0 \
        - int(va.get("boldness", 0)) / 5.0
    return _clamp(int(round(x)), 0, FEAR_CLAMP)


def circles(pic):
    """{(a, b): {reasons}} for every ordered pair in a's circle."""
    out = {}

    def add(a, b, why):
        if a != b:
            out.setdefault((a, b), set()).add(why)

    rset = set(pic["rulers"])
    for a, b in pic["border"]:
        add(a, b, "border")
        add(b, a, "border")
    for a, l in pic["liege"].items():
        add(a, l, "liege")
        add(l, a, "vassal")
    for l, breaker in pic["grievance"]:
        add(l, breaker, "dejure")
        add(breaker, l, "dejure")
    parents, children, spouses = pic["kin"]
    for a in pic["rulers"]:
        # only walk kin that are rulers: the candidate set is small
        cand = set(spouses.get(a, ()))
        cb = _close_blood(a, parents, children)
        cand |= cb
        for x in cb:
            for y in spouses.get(x, ()):
                cand |= _close_blood(y, parents, children)
        for b in cand:
            if b in rset and b != a and _kin_term(a, b, parents, children, spouses):
                add(a, b, "kin")
    return out


_ACTIVE = {"pic": None}     # the picture meet() is working from: first_glance reads it, not a rebuild
_CACHE = {"pic": None, "t": 0.0, "conn": None}     # a picture view() built, good for a few seconds


def _quick_pic(conn):
    """A recent picture (with its circles) for the one-off readers; None if there are no rulers."""
    import time
    if _ACTIVE["pic"] is not None:
        return _ACTIVE["pic"]
    if (_CACHE["pic"] is not None and _CACHE["conn"] == id(conn)
            and time.monotonic() - _CACHE["t"] < 20):
        return _CACHE["pic"]
    pic = _picture(conn)
    if pic is not None:
        pic["_circ"] = circles(pic)
    _CACHE["pic"], _CACHE["t"], _CACHE["conn"] = pic, time.monotonic(), id(conn)
    return pic


def meet(conn, cids=None):
    """Introduce the rulers of each other's circle (see the module doc). `cids` limits it to pairs
    where either end is in it (a ruler just seated or sworn). Only ABSENT edges are written; a pair
    that is complete is skipped. Never raises. -> {"rulers": n, "pairs": n, "player": n, "thin": [ruler ids in the
    player's circle still raw placeholders, left unmet]}."""
    made = {"rulers": 0, "pairs": 0, "player": 0, "thin": []}
    try:
        _CACHE["pic"] = None
        pic = _picture(conn)
        if pic is None:
            return made
        made["rulers"] = len(pic["rulers"])
        only = set(cids) if cids else None
        from db.acquaintance import ensure_has_met
        circ = circles(pic)
        pic["_circ"] = circ
        _ACTIVE["pic"] = pic
        players, ph = pic["players"], pic["placeholder"]
        have = pic["have"]
        npc, pl = set(), set()
        for (a, b) in circ:
            if only is not None and a not in only and b not in only:
                continue
            if a in players and b in players:
                continue
            if a in players or b in players:
                pl.add((a, b) if b in players else (b, a))       # (ruler, player)
            else:
                npc.add((min(a, b), max(a, b)))
        from db import name_knowledge
        for a, b in sorted(npc):
            complete = all((x, y) in have["HAS_MET"] and (x, y) in have["OPINION_OF"]
                           and (x, y) in have["KNOWS_NAME"] for x, y in ((a, b), (b, a)))
            if complete:
                for x, y in ((a, b), (b, a)):
                    f = _fear(x, y, pic, circ.get((x, y), set()))
                    if f is not None and f > 0 and (x, y) not in have["FEAR_OF"]:
                        complete = False
            if complete:
                continue
            ensure_has_met(conn, a, b)
            for x, y in ((a, b), (b, a)):
                name_knowledge.ensure_knows_name(conn, x, y, "station", 0)
            made["pairs"] += 1
        # the player: both ways HAS_MET and KNOWS_NAME; the ruler's view of him is the seeder's
        if players and pl:
            from db.acquaintance import _create_edges
            from db.regard_seed import seed_default_regard as seeder
            for r, pid in sorted(pl):
                if r in ph:
                    made["thin"].append(r)      # the station_meetings law: no edge on a raw placeholder
                    continue
                todo = [{"x": x, "y": y} for x, y in ((pid, r), (r, pid))
                        if (x, y) not in have["HAS_MET"]]
                _create_edges(conn, todo)
                for x, y in ((pid, r), (r, pid)):
                    name_knowledge.ensure_knows_name(conn, x, y, "station", 0)
                if todo:
                    try:
                        import portrait_engine
                        portrait_engine.enqueue(conn, r)
                    except Exception:
                        pass
                if seeder is not None and (r, pid) not in have["OPINION_OF"]:
                    row = _rows(conn, "MATCH (c:Character {id: $c}) "
                                      "RETURN c.visible_traits, c.hidden_traits, c.dob", {"c": r})
                    gd = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
                    age = 30
                    if row and row[0][2] and gd and gd[0][0]:
                        age = gd[0][0].year - row[0][2].year
                    traits = ((row[0][0] or []) + (row[0][1] or [])) if row else []
                    seeder(conn, r, pid, traits, age)
                if todo or (r, pid) not in have["KNOWS_NAME"]:
                    made["player"] += 1
    except Exception as exc:
        print(f"[ruler_circle] skipped: {exc}")
    finally:
        _ACTIVE["pic"] = None
        _CACHE["pic"] = None
    return made


def queue_thin(conn, thin):
    """Send the player's circle rulers who are still raw placeholders to the enrichment door
    (idle_engine.enqueue_enrichment: background, waits for main, parley-deferred, queues nothing
    under SOVEREIGN_NO_LLM). The door lives in main.py, so a process with no main (the forge's gen
    child, a probe) queues NOTHING, honestly: they stay unmet and meet him when the game enriches
    them (after_enrichment). Never raises. -> how many were queued."""
    n = 0
    try:
        import os
        import mainref
        if not thin or os.environ.get("SOVEREIGN_NO_LLM") == "1" or mainref.live_main() is None:
            return 0
        from db import idle_engine
        for r in sorted(set(thin)):
            if idle_engine.enqueue_enrichment(conn, r, why="in the lord's circle"):
                n += 1
    except Exception as exc:
        print(f"[ruler_circle] enrichment of the lord's circle not queued: {exc}")
    return n


def meet_player_circle(conn):
    """Meet the player's circle (every pair that includes him), queue the thin rulers for
    enrichment, print ONE line. For a boot (the forge's world has no main to enrich with, so its
    thin rulers wait for the first boot's queue) and any caller that wants only the lord's side.
    Never raises. -> meet()'s dict plus "queued"."""
    made = {"rulers": 0, "pairs": 0, "player": 0, "thin": [], "queued": 0}
    try:
        pids = _player_ids(conn)
        if not pids:
            return made
        made.update(meet(conn, cids=pids))
        made["queued"] = queue_thin(conn, made["thin"])
        print(f"[ruler_circle] the lord's circle: {made['player']} ruler(s) newly met, "
              f"{len(made['thin'])} still thin ({made['queued']} sent to be written; "
              f"the rest meet him when the game writes them)")
    except Exception as exc:
        print(f"[ruler_circle] the lord's circle skipped: {exc}")
    return made


def after_enrichment(conn, cid):
    """A soul has just been written whole (main._ondemand_write): if he holds a title, he may be in
    the player's circle and was left unmet while thin, so meet him now. Idempotent; a commoner
    costs one cheap query. Never raises."""
    try:
        if not _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode) RETURN 1",
                     {"c": cid}):
            return
        meet(conn, cids=[cid])
    except Exception as exc:
        print(f"[ruler_circle] meeting after enrichment skipped ({cid}): {exc}")


def view(conn, r, pid):
    """A ruler's political view of the PLAYER, for main.seed_default_regard to add to its own
    first impression: (opinion, fear or None), or None when either is no ruler. The seeder is the
    one writer of that edge; this only computes. Never raises."""
    try:
        if not _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode) RETURN 1",
                     {"c": r}):
            return None                         # no title: nothing to build a picture for
        pic = _quick_pic(conn)
        if pic is None or r in pic["players"]:
            return None
        rset = set(pic["rulers"])
        if r not in rset or pid not in rset:
            return None
        why = pic["_circ"].get((r, pid), set())
        return _opinion(r, pid, pic, why), _fear(r, pid, pic, why)
    except Exception as exc:
        print(f"[ruler_circle] view of the player skipped ({r}): {exc}")
        return None


def political(conn, a, b):
    """The political terms of a first glance between two rulers:
    {(x, y): {"OPINION_OF": int, "FEAR_OF": int or None}} for both directions, or None when the
    pair is not two living NPC rulers (a commoner's glance is unchanged). Never raises."""
    try:
        pic = _ACTIVE["pic"]
        if pic is None:
            held = {r[0] for r in _rows(
                conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $c "
                      "RETURN DISTINCT c.id", {"c": [a, b]})}
            if held != {a, b}:
                return None
            pic = _picture(conn)
            if pic is None:
                return None
            pic["_circ"] = circles(pic)
        if a in pic["players"] or b in pic["players"]:
            return None
        rset = set(pic["rulers"])
        if a not in rset or b not in rset:
            return None
        circ = pic.get("_circ")
        if circ is None:
            circ = pic["_circ"] = circles(pic)
        out = {}
        for x, y in ((a, b), (b, a)):
            why = circ.get((x, y), set())
            out[(x, y)] = {"OPINION_OF": _opinion(x, y, pic, why),
                           "FEAR_OF": _fear(x, y, pic, why)}
        return out
    except Exception as exc:
        print(f"[ruler_circle] political terms skipped ({a} <-> {b}): {exc}")
        return None
