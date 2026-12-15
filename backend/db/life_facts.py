"""The dated facts of a life — ONE reckoning, four readers.

The graph has always held every `dob`, every `died_on` and every
`death_cause`, and nothing ever said them out loud. The dialogue prompt
carried the speaker's own birthdate and nothing else; no lane read a
parent's death year; and there was no wedding date at all — the timeline
RECKONED one on every read, inside `player_api._wedding_day`, where nobody
else could reach it.

This module is that one place. It holds:

  * `wedding_day` — the reckoning, moved here unchanged in rule. THE GRAPH
    HOLDS NO WEDDING, so the day is dealt from what the graph does hold, and
    dealt the SAME on every read (seeded on the pair's sorted ids).
  * `ensure_wed_column` / `stamp_weddings` — the day, once dealt, written
    onto the edge (`MARRIED_TO.wed`, and `WIDOW_OF.wed` for a marriage death
    has already ended), so every later reader agrees without re-reckoning.
  * `facts_of` — the dated life of one soul as plain sentences, in first,
    second and third person, ready for a prompt or a timeline.

NO SECRET IS A LIFE FACT. The affair's `since` year is deliberately absent
here: it rides inside the secret text only, where the secret's own rules
already hold. A block that any viewer may read must never be the door a
secret walks through.
"""
import datetime
import random

from db.ages import ROMANCE_MIN


# ---------------------------------------------------------------------------
# small helpers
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


def _as_date(d):
    if isinstance(d, datetime.datetime):
        return d.date()
    return d if isinstance(d, datetime.date) else None


# ---------------------------------------------------------------------------
# THE WEDDING DAY — the one reckoning
# ---------------------------------------------------------------------------

def wedding_day(a_id, a_dob, b_id, b_dob, first_child_dob=None, game_date=None):
    """The day two souls wed, dealt once and the same on every read.

    THE GRAPH HOLDS NO WEDDING. MARRIED_TO carried no date, so the year is
    reckoned from what the graph does hold: a marriage stands before its
    first child (a dealt one to two years before that birth) and after both
    were of age (db.ages.ROMANCE_MIN); childless, a dealt day between the
    later coming-of-age and the world's present. Seeded on the pair, so the
    day never moves between one reading and the next.

    `game_date` is the ceiling for a childless match; the caller passes the
    world's clock rather than this module reaching for one, so the forge (no
    GameState yet) and the runtime can both ask.
    """
    lo, hi = (a_id, b_id) if str(a_id) < str(b_id) else (b_id, a_id)
    rng = random.Random(f"wedding:{lo}|{hi}")

    def _adult(d):
        d = _as_date(d)
        if not d:
            return None
        try:
            return d.replace(year=d.year + ROMANCE_MIN)
        except ValueError:
            return d.replace(year=d.year + ROMANCE_MIN, day=28)

    floors = [x for x in (_adult(a_dob), _adult(b_dob)) if x]
    floor = max(floors) if floors else datetime.date(1040, 1, 1)
    ceiling = _as_date(game_date) or datetime.date(1066, 1, 1)
    first_child_dob = _as_date(first_child_dob)
    if first_child_dob:
        ceiling = min(ceiling,
                      first_child_dob - datetime.timedelta(days=rng.randint(300, 720)))
    if ceiling <= floor:
        return floor
    return floor + datetime.timedelta(days=rng.randrange((ceiling - floor).days))


def ensure_wed_column(conn):
    """Lazy `wed DATE` on both marriage edges. Idempotent, silent when present.

    WIDOW_OF carries it too: a marriage that ended still HAPPENED, and the
    survivor's timeline says the year they wed as readily as the year they
    were widowed. `death_engine` copies the day across when it severs.
    """
    if conn.__dict__.get("_sov_ddl_wed_col"):
        return
    ok = True
    for table in ("MARRIED_TO", "WIDOW_OF"):
        try:
            res = conn.execute(f"CALL TABLE_INFO('{table}') RETURN *")
            cols = set()
            while res.has_next():
                cols.add(res.get_next()[1])
            if "wed" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD wed DATE")
        except Exception:
            ok = False  # no such table yet (WIDOW_OF is lazy), or already there
    if ok:
        conn.__dict__["_sov_ddl_wed_col"] = True


def _first_child_dobs(conn):
    """{frozenset({a, b}): earliest shared child's dob} for the whole realm.

    ONE query rather than one per marriage: a pair query per couple was two
    round trips each on a world with hundreds of marriages, and this pass
    runs at the forge where the bar is already tight.
    """
    out = {}
    try:
        rows = _rows(conn,
                     "MATCH (a:Character)-[:IS_PARENT_OF]->(k:Character)"
                     "<-[:IS_PARENT_OF]-(b:Character) "
                     "WHERE a.id <> b.id RETURN a.id, b.id, k.dob "
                     "ORDER BY a.id, b.id, k.dob")
    except Exception:
        return out
    for a_id, b_id, dob in rows:
        dob = _as_date(dob)
        if not dob:
            continue
        key = frozenset((a_id, b_id))
        if key not in out or dob < out[key]:
            out[key] = dob
    return out


def stamp_weddings(conn, game_date=None):
    """Deal a wedding day onto every marriage edge that has none.

    Returns the number of PAIRS stamped. Idempotent by construction: a row
    that already carries a day is never read for a second reckoning, so a
    boot on a stamped world costs one scan and writes nothing.

    Kuzu note: the null test is done in PYTHON on the read rows rather than
    trusted to an `IS NULL` inside a SET — the read is needed anyway (both
    dobs, the pair) and one honest pass beats two clever ones.
    """
    stamped = 0
    children = None
    for table in ("MARRIED_TO", "WIDOW_OF"):
        try:
            rows = _rows(conn,
                         f"MATCH (a:Character)-[r:{table}]->(b:Character) "
                         "RETURN a.id, b.id, a.dob, b.dob, r.wed "
                         "ORDER BY a.id, b.id")
        except Exception:
            continue   # lazy table, or a world with no `wed` column at all
        pairs = {}
        for a_id, b_id, a_dob, b_dob, wed in rows:
            if wed is not None:
                continue
            key = frozenset((a_id, b_id))
            if key not in pairs:
                pairs[key] = (a_id, b_id, a_dob, b_dob)
        if not pairs:
            continue
        if children is None:
            children = _first_child_dobs(conn)
        for key, (a_id, b_id, a_dob, b_dob) in pairs.items():
            try:
                day = wedding_day(a_id, a_dob, b_id, b_dob,
                                  children.get(key), game_date)
                if not day:
                    continue
                # BOTH directed rows carry it, like `matrilineal`: a reader
                # that walks the edge from either end must get one answer.
                # WIDOW_OF has only the survivor's row, so the mirror simply
                # matches nothing.
                for x, y in ((a_id, b_id), (b_id, a_id)):
                    conn.execute(
                        f"MATCH (p:Character {{id: $a}})-[r:{table}]->"
                        "(q:Character {id: $b}) SET r.wed = $d",
                        {"a": x, "b": y, "d": day})
                stamped += 1
            except Exception:
                continue
    return stamped


def wed_day_of(conn, a_id, b_id, game_date=None):
    """The stamped day for one pair, reckoned on the spot if unstamped.

    Never a SECOND rule — the fallback is `wedding_day` itself, so a world
    whose doctor has not run yet still reads the day it will be stamped with.
    """
    for table in ("MARRIED_TO", "WIDOW_OF"):
        try:
            row = _one(conn,
                       f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                       "(b:Character {id: $b}) RETURN r.wed, a.dob, b.dob "
                       "ORDER BY r.wed LIMIT 1",
                       {"a": a_id, "b": b_id})
        except Exception:
            row = None
        if row is None:
            try:
                row = _one(conn,
                           f"MATCH (b:Character {{id: $b}})-[r:{table}]->"
                           "(a:Character {id: $a}) RETURN r.wed, a.dob, b.dob "
                           "ORDER BY r.wed LIMIT 1",
                           {"a": a_id, "b": b_id})
            except Exception:
                row = None
        if row is None:
            continue
        if row[0] is not None:
            return _as_date(row[0])
        kid = None
        try:
            k = _one(conn,
                     "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(k:Character)"
                     "<-[:IS_PARENT_OF]-(b:Character {id: $b}) "
                     "RETURN k.dob ORDER BY k.dob LIMIT 1",
                     {"a": a_id, "b": b_id})
            kid = k[0] if k else None
        except Exception:
            kid = None
        return wedding_day(a_id, row[1], b_id, row[2], kid, game_date)
    return None


# ---------------------------------------------------------------------------
# THE YEARS — one soul's dated life, as sentences
# ---------------------------------------------------------------------------

_KIN_WORD = {
    "parent": ("mother", "father"),
    "child": ("daughter", "son"),
    "spouse": ("wife", "husband"),
}


def _word(bucket, gender):
    female, male = _KIN_WORD[bucket]
    return female if gender == "Female" else male


def _poss(gender):
    return "her" if gender == "Female" else "his"


def _subj(gender):
    return "she" if gender == "Female" else "he"


def _year_of(d):
    d = _as_date(d)
    return d.year if d else None


def _viewer_context(conn, cid, viewer):
    """What the viewer already knows of this soul — the dossier's own rule.

    Mirrors the timeline's kin gate and its `intimate` line exactly: the
    house's SHAPE once the kin fact is learned (or blood, or a public figure
    already met), the NAMES only with real familiarity.
    """
    from db import familiarity as _fam
    own = (viewer == cid)
    fam_ids = set()
    for q in (
        "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(x:Character) RETURN DISTINCT x.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(x:Character) RETURN DISTINCT x.id",
        "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(x:Character) RETURN DISTINCT x.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(:Character)"
        "<-[:IS_CHILD_OF]-(x:Character) RETURN DISTINCT x.id",
    ):
        try:
            for r in _rows(conn, q, {"id": viewer}):
                if r[0] and r[0] != viewer:
                    fam_ids.add(r[0])
        except Exception:
            pass
    known = set(_fam.FACTS) if own else _fam.learned_facts(conn, viewer, cid)
    try:
        tier = 2 if own else _fam.tier(conn, viewer, cid, fam_ids=fam_ids,
                                       is_player=True)
    except Exception:
        tier = 0
    is_public = False
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.is_noble, false)", {"id": cid})
        is_public = bool(row and row[0])
        if not is_public:
            is_public = bool(_one(conn,
                                  "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode) RETURN t.name ORDER BY t.name LIMIT 1",
                                  {"id": cid}))
    except Exception:
        pass
    return {"fam_ids": fam_ids, "known": known, "tier": tier,
            "relation": cid in fam_ids, "is_public_figure": is_public}


def facts_of(conn, cid, *, game_date=None, viewer=None, viewer_ctx=None,
             exclude_own_death=False):
    """One soul's dated life, oldest first.

    Each fact is
        {year, date, kind, line_first, line_second, line_third, about_id}
    where `kind` is 'born' | 'married' | 'child' | 'death'. The three lines
    are the SAME sentence in three voices — first person for the soul's own
    prompt, second for their own page, third for anyone reading about them —
    so no caller ever has to munge a string into another person.

    `viewer` masks kin NAMES through the viewer's own knowledge, exactly as
    the dossier and the timeline do: the dead are public, a living relative
    is a stranger's descriptor until the viewer can put a name to them.
    `viewer_ctx` lets a caller that has already computed that knowledge
    (the timeline endpoint has) hand it over instead of paying for it twice.

    NO AFFAIR, NO SECRET, NO HIDDEN TRAIT ever appears here.
    """
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.name, c.dob, c.gender, "
               "coalesce(c.is_dead, false), c.died_on, c.death_cause",
               {"id": cid})
    if not row:
        return []
    _name, dob, gender, is_dead, died_on, death_cause = row
    own = (viewer is None) or (viewer == cid)
    ctx = viewer_ctx
    if viewer is not None and viewer != cid and ctx is None:
        ctx = _viewer_context(conn, cid, viewer)
    ctx = ctx or {}
    known = ctx.get("known") or set()
    fam_ids = ctx.get("fam_ids") or set()
    tier = ctx.get("tier") or 0
    relation = ctx.get("relation")
    is_public_figure = ctx.get("is_public_figure")

    facts = []

    def _add(kind, date, year, first, second, third, about=None):
        if year is None and date is None:
            return
        y = int(year if year is not None else _as_date(date).year)

        def _title(line):
            # The same sentence without its year, for a page that already
            # prints the year beside the row (the timeline names it twice
            # otherwise). Every line is built as "In YYYY ..." above.
            head = f"In {y} "
            body = line[len(head):] if line.startswith(head) else line
            return body[:1].upper() + body[1:]

        facts.append({
            "year": y,
            "date": _as_date(date),
            "kind": kind,
            "line_first": first,
            "line_second": second,
            "line_third": third,
            "title_second": _title(second),
            "title_third": _title(third),
            "about_id": about,
        })

    # --- BORN. A birth is a fact the viewer must have LEARNED: a blurred age
    #     is not a year, so a stranger's birth is not on this list at all.
    if dob and (own or "birthday" in known):
        y = _year_of(dob)
        _add("born", dob, y,
             f"In {y} I was born.",
             f"In {y} you were born.",
             f"In {y} {_subj(gender)} was born.")

    # --- THE SOUL'S OWN DEATH. The dead are public; nothing is masked.
    if is_dead and died_on and not exclude_own_death:
        y = _year_of(died_on)
        tail = f" of {death_cause}" if death_cause else ""
        _add("death", died_on, y,
             f"In {y} I died{tail}.",
             f"In {y} you died{tail}.",
             f"In {y} {_subj(gender)} died{tail}.")

    # --- KIN, under the dossier's own gate: the house's shape once the kin
    #     fact is learned (or blood, or a public figure already met).
    if not (own or "kin" in known or relation
            or (is_public_figure and tier >= 1)):
        facts.sort(key=lambda f: (f["year"], f["date"] or datetime.date.min))
        return facts

    intimate = own or bool(relation) or cid in fam_ids or tier >= 2

    def _kin_name(kid, kname, kgender, kdob, kroles, kin_dead):
        if own or kid == viewer:
            return kname
        # THE DEAD ARE PUBLIC. A name on a grave is not a secret, and the
        # timeline has always shown it; only the living need familiarity.
        if kin_dead:
            return kname
        try:
            from db.name_knowledge import perceived_npc as _pnpc
            return _pnpc(conn, viewer, kid, kname, roles=kroles, gender=kgender,
                         age=_age_at(kdob, game_date),
                         known=(intimate or None), fam_ids=fam_ids)["name"]
        except Exception:
            return kname

    kin_q = ("RETURN DISTINCT x.id, x.name, x.gender, x.dob, x.roles, "
             "coalesce(x.is_dead, false), x.died_on, x.death_cause")
    buckets = (
        ("parent", f"MATCH (c:Character {{id: $id}})-[:IS_CHILD_OF]->(x:Character) {kin_q}"),
        ("child", f"MATCH (c:Character {{id: $id}})-[:IS_PARENT_OF]->(x:Character) {kin_q}"),
        ("spouse", f"MATCH (c:Character {{id: $id}})-[:MARRIED_TO]-(x:Character) {kin_q}"),
        ("late_spouse", f"MATCH (c:Character {{id: $id}})-[:WIDOW_OF]-(x:Character) {kin_q}"),
    )
    seen_spouses = set()
    for bucket, q in buckets:
        try:
            krows = _rows(conn, q, {"id": cid})
        except Exception:
            continue   # WIDOW_OF is a lazy table
        for k in krows:
            kid, kname, kgender, kdob, kroles = k[0], k[1], k[2], k[3], k[4]
            kdead, kdied, kcause = k[5], k[6], k[7]
            shown = _kin_name(kid, kname, kgender, kdob, kroles, kdead)
            word = _word("spouse" if bucket == "late_spouse" else bucket, kgender)

            # A CHILD'S BIRTH.
            if bucket == "child" and kdob:
                y = _year_of(kdob)
                _add("child", kdob, y,
                     f"In {y} my {word} {shown} was born.",
                     f"In {y} your {word} {shown} was born.",
                     f"In {y} {_poss(gender)} {word} {shown} was born.",
                     about=kid)

            # THE WEDDING, read off the edge — never reckoned twice.
            if bucket in ("spouse", "late_spouse") and kid not in seen_spouses:
                seen_spouses.add(kid)
                wed = wed_day_of(conn, cid, kid, game_date)
                if wed:
                    y = _year_of(wed)
                    _add("married", wed, y,
                         f"In {y} I married {shown}.",
                         f"In {y} you married {shown}.",
                         f"In {y} {_subj(gender)} married {shown}.",
                         about=kid)

            # A DEATH IN THE HOUSE.
            if kdead and kdied:
                y = _year_of(kdied)
                tail = f" of {kcause}" if kcause else ""
                _add("death", kdied, y,
                     f"In {y} my {word} {shown} died{tail}.",
                     f"In {y} your {word} {shown} died{tail}.",
                     f"In {y} {_poss(gender)} {word} {shown} died{tail}.",
                     about=kid)

    facts.sort(key=lambda f: (f["year"], f["date"] or datetime.date.min))
    return facts


def _age_at(dob, game_date):
    dob, g = _as_date(dob), _as_date(game_date)
    if not (dob and g):
        return None
    return g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))


def game_date_of(conn):
    """The world's clock, for callers that have a connection and nothing else."""
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        return _as_date(row[0]) if row else None
    except Exception:
        return None
