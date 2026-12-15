"""TEMPERAMENT (Realm Statecraft 1.1): every ruling-house soul has a character.

Distant rulers and the whole of their houses are minted as traitless
placeholders - the realm AI, first glance (FEAR/ATTRACTION) and the war
engine's `_ultimatum_yields` had nothing to read. ONE door fixes it:

    roll_for(conn, cid, age)   a soul with < 2 visible traits is dealt a whole
                               temperament, deterministically from its id
                               (crc32("ruler-traits|" + cid)), outlook_rolled=1
    roll_traits(cid, age)      the same dice as a pure tuple (mint sites)
    seat(conn, cid)            roll_for for a placeholder just seated on a title
    values_of / values_for     NINE AI VALUES, -100..100, from one trait table
    archetype_words(vals)      a descriptive phrase for the two strongest axes

Nothing here touches the global `random` stream: every draw is on a local
`random.Random`, so the mint paths stay byte-identical in every other draw.

`Character.outlook_rolled INT64 DEFAULT 0` (schema.POST_BIRTH_MIGRATIONS) is
the flag that makes enrichment KEEP this outlook (staff and officers carry no
flag and re-roll it, as before). Rolled is not seen: the player learns traits
only through the existing dossier gate.
"""
import random
import zlib

AXES = ("boldness", "compassion", "greed", "honour", "rationality",
        "sociability", "vengefulness", "zeal", "ambition")
_SHORT = {"bold": "boldness", "comp": "compassion", "greed": "greed",
          "hon": "honour", "rat": "rationality", "soc": "sociability",
          "venge": "vengefulness", "zeal": "zeal", "amb": "ambition"}

# Axis deltas per trait; a missing axis is 0.
_RAW = {
    "Brave": "bold+50", "Craven": "bold-50 rat+10",
    "Wrathful": "bold+20 venge+30 rat-20", "Calm": "rat+20 venge-15",
    "Compassionate": "comp+50 venge-10", "Callous": "comp-50 greed+10",
    "Generous": "greed-50 comp+15", "Greedy": "greed+50 hon-10",
    "Just": "hon+40 comp+10", "Arbitrary": "hon-30 rat-15",
    "Honest": "hon+35 soc+5", "Deceitful": "hon-40",
    "Forgiving": "venge-50 comp+15", "Vengeful": "venge+50",
    "Zealous": "zeal+60", "Cynical": "zeal-50 rat+10",
    "Diligent": "amb+25 rat+10", "Lazy": "amb-30",
    "Humble": "amb-15 soc+10 greed-10", "Arrogant": "amb+20 soc-10 bold+10",
    "Patient": "rat+25 bold-10", "Impatient": "rat-20 bold+15",
    "Gregarious": "soc+50", "Shy": "soc-45",
    "Trusting": "soc+15 hon+10 rat-10", "Paranoid": "soc-25 rat-10",
    "Ambitious": "amb+60 greed+10", "Content": "amb-50",
    "Temperate": "rat+15", "Drunkard": "rat-20 bold+5",
    "Gluttonous": "greed+15 amb-10", "Chaste": "zeal+10",
    "Lustful": "soc+10 zeal-10", "Loyal": "hon+30",
    "Fickle": "hon-20 rat-10", "Stubborn": "venge+10 rat-10",
    "Genius": "rat+40", "Intelligent": "rat+20",
    "Unintelligent": "rat-20", "Imbecile": "rat-45",
    "Eccentric": "rat-10 soc+5", "Lunatic": "rat-40 bold+20",
    "Possessed": "rat-30 zeal+20", "Heretic": "zeal-20",
    "Witty": "soc+15",
    # hidden
    "Sadistic": "comp-60 venge+20", "Schemer": "hon-30 amb+25",
    "Murderer": "comp-30", "Kinslayer": "hon-30 comp-20",
    "Embezzler": "greed+40 hon-20", "Traitor": "hon-50",
    "Spy": "hon-15 soc-5", "Thief": "greed+25 hon-15",
    "Cannibal": "comp-40 rat-20", "Witch": "zeal-20",
    # conditions
    "Sociopath": "comp-50 hon-20", "Psychopath": "comp-70 bold+20",
    "Narcissist": "amb+30 comp-25 soc+10",
    "Paranoid Personality": "soc-30 rat-15",
}


def _parse(spec):
    out = {}
    for tok in spec.split():
        i = max(tok.rfind("+"), tok.rfind("-"))
        key, val = tok[:i], int(tok[i:])
        out[_SHORT[key]] = val
    return out


TRAIT_TABLE = {name: _parse(spec) for name, spec in _RAW.items()}

# Souls dealt at a mint never receive these: they have mechanical bodies or
# bedroom consequences a UPDATE-time roll cannot honour (Vampire needs its
# turning door; Schizoid rewrites sexuality; the sexual scandals need partners).
_NEVER_DEALT = frozenset({
    "Vampire", "Time Traveler", "Sterile", "Fecund", "Adulterer",
    "Incestuous", "Against Nature", "Deviant", "Schizoid", "Heretic"})


def h01(key):
    """The house pattern: a keyed hash in [0, 1)."""
    return (zlib.crc32(str(key).encode()) % 100000) / 100000.0


# ---------------------------------------------------------------- the roll

def roll_traits(cid, age):
    """(visible_traits, hidden_traits, values, outlook) for soul `cid` of
    `age`, a pure function of the id. None for an infant (no personality yet).
    Never touches the global random state."""
    from db import generator, soul
    rng = random.Random(zlib.crc32(("ruler-traits|" + str(cid)).encode()) & 0xFFFFFFFF)
    vis, values, outlook = generator.roll_personality(int(age), rng)
    if outlook is None and not vis:
        return None
    vis = [t for t in (vis or []) if t]
    values = list(values or [])
    hid = []
    if int(age) >= 16:
        hrng = random.Random(zlib.crc32(("ruler-hidden|" + str(cid)).encode()) & 0xFFFFFFFF)
        traits_db = generator.load_traits()
        if hrng.random() < generator._CONDITION_RATE:
            pool = {t: w for t, w in traits_db.get("hidden_personality_conditions", {}).items()
                    if t not in _NEVER_DEALT}
            if pool:
                hid.append(generator.weighted_choice(pool, hrng))
        if hrng.random() < generator._SCANDAL_RATE:
            pool = {t: w for t, w in traits_db.get("hidden_scandalous_traits", {}).items()
                    if t not in _NEVER_DEALT}
            if pool:
                hid.append(generator.weighted_choice(pool, hrng))
    return vis, hid, values, int(outlook if outlook is not None else 50)


def roll_for(conn, cid, age):
    """Deal `cid` a whole temperament if its sheet is thin (< 2 visible
    traits). True when it wrote. Idempotent: a dealt soul has >= 2 traits."""
    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits",
        {"id": cid})
    if not res.has_next():
        return False
    row = res.get_next()
    have = [t for t in (row[0] or []) if t and str(t).strip()]
    if len(have) >= 2:
        return False
    rolled = roll_traits(cid, age)
    if rolled is None:
        return False
    vis, hid, values, outlook = rolled
    vis = _keep_visible(have, vis)
    hid = _keep_hidden(row[1], hid)
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
        "c.hidden_traits = $h, c.values = $vals, c.outlook = $o, "
        "c.outlook_rolled = 1",
        {"id": cid, "v": vis, "h": hid, "vals": values, "o": outlook})
    # unset derived stats stay -1 and derive from the new sheet on next ask;
    # a stored skill (>= 0) is NEVER wiped (skills never reset on succession).
    # ASK the catalog, never try-and-catch: ensure_rulers calls this inside its
    # BEGIN TRANSACTION, and a SET on a missing column aborts the whole
    # transaction in Kuzu — its COMMIT then threw, the realm doctor died at
    # birth, and households, stars and every house's home anchor were skipped
    # (10-13: the player and his kin had no LOCATED_IN; the intro went blank).
    from db.outfit_store import has_column
    for col in ("martial", "stewardship", "diplomacy", "intrigue", "learning"):
        if has_column(conn, "Character", col):
            conn.execute(
                f"MATCH (c:Character {{id: $id}}) "
                f"WHERE coalesce(c.{col}, -1) < 0 SET c.{col} = -1",
                {"id": cid})
    return True


def _keep_visible(have, rolled):
    """The visible sheet a dealt soul ends with: the trait it may already
    carry (a thin sheet has at most one) plus the roll, minus any rolled trait
    that shares a mutually exclusive group with it.

    The lone trait can be load-bearing: vampire.make_vampire stamps Lunatic
    for the berserk week, and a whole-list SET at succession wiped it
    (Argon review, 2026-10-14)."""
    keep = [t for t in (have or []) if t and str(t).strip()]
    if not keep:
        return list(rolled or [])
    from db import generator
    groups = [set(g) for g in generator.load_traits()
              .get("visible_personality", {}).get("mutually_exclusive_groups", [])]
    for t in rolled or []:
        if t in keep:
            continue
        if any(t in g and any(k in g for k in keep) for g in groups):
            continue
        keep.append(t)
    return keep


def _keep_hidden(existing, rolled):
    """The hidden sheet a dealt soul ends with: what it ALREADY hides, plus a
    rolled trait only where it has nothing of that kind yet.

    roll_for runs at succession and title transfer too (death_engine, titles),
    on souls who have lived: a thin placeholder heir made a Vampire in play
    carries Vampire in hidden_traits, and the old whole-list SET took it away
    (found 2026-10-14 by a review of 91b9473). The generator deals at most one
    condition and one scandal, so a rolled one joins only an empty category."""
    keep = [t for t in (existing or []) if t and str(t).strip()]
    if not rolled:
        return keep
    from db import generator
    traits_db = generator.load_traits()
    kinds = [set(traits_db.get(k, {})) for k in
             ("hidden_personality_conditions", "hidden_scandalous_traits")]
    for t in rolled:
        if t in keep:
            continue
        kind = next((k for k in kinds if t in k), None)
        if kind is not None and any(h in kind for h in keep):
            continue
        keep.append(t)
    return keep


def age_of(conn, cid):
    """A soul's age on the GameState date (30 when unreadable)."""
    import datetime
    try:
        res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": cid})
        dob = res.get_next()[0] if res.has_next() else None
        d = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        today = d.get_next()[0] if d.has_next() else datetime.date(1066, 1, 1)
        if dob and today:
            return max(0, today.year - dob.year
                       - ((today.month, today.day) < (dob.month, dob.day)))
    except Exception:
        pass
    return 30


def seat(conn, cid):
    """A soul has just been seated on a title: if it is a placeholder with an
    empty sheet, deal it a temperament. Never raises (a seat must not fail)."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder, false)",
            {"id": cid})
        if not res.has_next() or not res.get_next()[0]:
            return False
        return roll_for(conn, cid, age_of(conn, cid))
    except Exception as exc:
        print(f"[temperament] seat roll skipped for {cid}: {exc}")
        return False


# ---------------------------------------------------------------- the values

def _vals(cid, vis, hid, admired, outlook):
    acc = {a: 0.0 for a in AXES}
    for t in list(vis or []) + list(hid or []):
        for ax, d in TRAIT_TABLE.get(t, {}).items():
            acc[ax] += d
    for pole in admired or []:
        for ax, d in TRAIT_TABLE.get(pole, {}).items():
            acc[ax] += d * 0.5
    swing = ((outlook if outlook is not None else 50) - 50) * 0.4
    acc["boldness"] += swing
    acc["ambition"] += swing
    out = {}
    for ax in AXES:
        v = acc[ax] + h01("temper|" + str(cid) + "|" + ax) * 20 - 10
        out[ax] = int(max(-100, min(100, round(v))))
    return out


def values_of(conn, cid, cache=None):
    """The soul's nine AI values, -100..100. `cache` (a dict) memoises per
    call-site."""
    if cache is not None and cid in cache:
        return cache[cid]
    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits, "
        "c.values, coalesce(c.outlook, 50)", {"id": cid})
    if res.has_next():
        vis, hid, adm, o = res.get_next()
        out = _vals(cid, vis, hid, adm, o)
    else:
        out = _vals(cid, [], [], [], 50)
    if cache is not None:
        cache[cid] = out
    return out


def values_for(conn, cids):
    """{cid: values} for many souls in ONE query (unknown ids get the
    jitter-only sheet)."""
    cids = list(dict.fromkeys(cids))
    out = {}
    if cids:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.visible_traits, "
            "c.hidden_traits, c.values, coalesce(c.outlook, 50)", {"ids": cids})
        while res.has_next():
            cid, vis, hid, adm, o = res.get_next()
            out[cid] = _vals(cid, vis, hid, adm, o)
    for cid in cids:
        out.setdefault(cid, _vals(cid, [], [], [], 50))
    return out


# ---------------------------------------------------------------- vanity

# A vain soul wants to be SEEN: ambition and company first, a bold man's swagger, less the devout
# (zeal turns him to the church, not the mirror). From the existing axes; traits only nudge.
_VANITY_W = (("ambition", 0.45), ("sociability", 0.30), ("boldness", 0.15))
_VANITY_ZEAL = 0.20
_VANITY_TRAIT = {"Arrogant": 25, "Narcissist": 25, "Ambitious": 8, "Gregarious": 5,
                 "Humble": -25, "Content": -10, "Shy": -5}


def vanity_of(vals, traits=()):
    """VANITY, -100..100, from the soul's nine AI values (`vals`: values_of / values_for) and,
    optionally, the names of his traits (a trait only nudges: Arrogant and Narcissist up, Humble
    down). 0 for a soul with no sheet. A pure function; the souls' display of wealth, a manor
    bought for the style of it, a feast held to be talked of, all weigh it (soul_spend)."""
    v = vals or {}
    x = sum(w * int(v.get(ax, 0) or 0) for ax, w in _VANITY_W)
    x -= _VANITY_ZEAL * max(0, int(v.get("zeal", 0) or 0))
    x += sum(_VANITY_TRAIT.get(str(t), 0) for t in (traits or ()))
    return int(max(-100, min(100, round(x))))


# ---------------------------------------------------------------- the words

# (axis, +/-) -> descriptive adjective; UI narration, not dialogue.
_WORDS = {
    ("boldness", 1): "bold", ("boldness", -1): "cautious",
    ("compassion", 1): "tender-hearted", ("compassion", -1): "hard-hearted",
    ("greed", 1): "grasping", ("greed", -1): "open-handed",
    ("honour", 1): "upright", ("honour", -1): "unscrupulous",
    ("rationality", 1): "level-headed", ("rationality", -1): "rash",
    ("sociability", 1): "gregarious", ("sociability", -1): "withdrawn",
    ("vengefulness", 1): "unforgiving", ("vengefulness", -1): "forbearing",
    ("zeal", 1): "devout", ("zeal", -1): "worldly",
    ("ambition", 1): "ambitious", ("ambition", -1): "unambitious",
}
_NOTABLE = 15


def archetype_words(vals):
    """A short third-person phrase from the two strongest axes; a neutral
    fallback when nothing stands out. Never empty."""
    ranked = sorted(((abs(v), ax, 1 if v > 0 else -1)
                     for ax, v in (vals or {}).items() if ax in AXES and v),
                    key=lambda r: (-r[0], r[1]))
    words = [_WORDS[(ax, sg)] for mag, ax, sg in ranked[:2] if mag >= _NOTABLE]
    if not words:
        return "of an even, unremarkable temper"
    return " and ".join(words)


# ---------------------------------------------------------------- the doctor

def backfill(conn):
    """Rev-8 doctor body: living rulers (title holders) and their heirs who
    are placeholders with a thin sheet are dealt a temperament; then first
    glance is redone for ruler<->ruler pairs that already carry an
    ATTRACTION_TO / FEAR_OF edge (those edges were rolled trait-blind).
    Idempotent. Returns (souls rolled, pairs redone)."""
    from db.death_engine import alive
    rows = []
    for q in (
        f"MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
        f"WHERE coalesce(c.is_placeholder, false) AND {alive('c')} RETURN DISTINCT c.id, c.dob ORDER BY c.id",
        f"MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) "
        f"WHERE coalesce(c.is_placeholder, false) AND {alive('c')} RETURN DISTINCT c.id, c.dob ORDER BY c.id",
    ):
        res = conn.execute(q)
        while res.has_next():
            rows.append(tuple(res.get_next()))
    d = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    import datetime
    today = d.get_next()[0] if d.has_next() else datetime.date(1066, 1, 1)
    rolled, seen = [], set()
    for cid, dob in rows:
        if cid in seen:
            continue
        seen.add(cid)
        age = 30
        if dob and today:
            age = max(0, today.year - dob.year
                      - ((today.month, today.day) < (dob.month, dob.day)))
        if roll_for(conn, cid, age):
            rolled.append(cid)
    redone = 0
    if rolled:
        holders = []
        res = conn.execute("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                           "RETURN DISTINCT c.id")
        while res.has_next():
            holders.append(res.get_next()[0])
        hset, rset = set(holders), set(rolled)
        pairs = set()
        for tbl in ("FEAR_OF", "ATTRACTION_TO"):
            res = conn.execute(
                f"MATCH (a:Character)-[:{tbl}]->(b:Character) "
                f"WHERE a.id IN $ids AND b.id IN $ids RETURN a.id, b.id",
                {"ids": holders})
            while res.has_next():
                a, b = res.get_next()
                if (a in rset or b in rset) and a in hset and b in hset:
                    pairs.add(tuple(sorted((a, b))))
        from db.household_generator import first_glance
        for a, b in sorted(pairs):
            for x, y in ((a, b), (b, a)):
                for tbl in ("FEAR_OF", "ATTRACTION_TO"):
                    conn.execute(
                        f"MATCH (p:Character {{id: $x}})-[r:{tbl}]->(q:Character {{id: $y}}) "
                        f"DELETE r", {"x": x, "y": y})
            first_glance(conn, a, b)
            redone += 1
    return len(rolled), redone
