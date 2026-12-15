"""The five skills -- diplomacy, martial, stewardship, intrigue, learning.

Every skill is a 0..20 number derived ONCE per soul from keyed dice, exact-token
traits, role and blood, then written back to `Character.<skill>` (INT64
DEFAULT -1 = unset). A skill the player reads must never change from one glance
to the next, so the number is deterministic and sticks.

martial and stewardship keep their doors (`war_engine.martial_of`,
`finance_engine.stewardship_of`), and all five skills share ONE derivation
(`_derive` + `base_roll`).

`skill_of(conn, cid, name)` is the one front door. The rest of this module is
what the player's eye needs: a CK3-style word per band, and the rule for WHO
KNOWS a skill (station, or a learned `skill_<name>` KNOWS_FACT key -- the key,
never the value; a stranger's skill reads unknown, never 0).

Trait tokens below are lower-cased exact tokens (NOT substrings: 'unintelligent'
must not feed the 'intelligent' bonus). Each cites its home in db/traits.json.
"""
import os
import sys
import weakref
import zlib

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SKILLS = ("diplomacy", "martial", "stewardship", "intrigue", "learning")
SKILL_MIN, SKILL_MAX = 0, 20
NEW_SKILLS = ("diplomacy", "intrigue", "learning")

# The council seat each skill serves (council_engine's seat names).
SEAT_SKILL = {"chancellor": "diplomacy", "spymaster": "intrigue",
              "chaplain": "learning", "steward": "stewardship",
              "marshal": "martial",
              # Knights II K5 (user 10-26): the Captain of the Guard sits on
              # the council; he shares martial with the Marshal.
              "captain": "martial"}

# --- Trait mods -------------------------------------------------------------
# Source of every token: backend/db/traits.json (visible axes at lines 3-28,
# physical 30-46, hidden 47-, hidden_personality_conditions 115-).
_TRAIT_MODS = {
    "diplomacy": (
        ("gregarious", 2),     # traits.json:15  [Gregarious, Shy]
        ("shy", -2),           # traits.json:15
        ("witty", 1),          # traits.json:27  visible independent (a ready tongue)
        ("honest", 1),         # traits.json:12  [Honest, Deceitful]
        ("humble", 1),         # traits.json:8   [Humble, Arrogant]
        ("arrogant", -1),      # traits.json:8
        ("patient", 1),        # traits.json:14  [Patient, Impatient]
        ("impatient", -1),     # traits.json:14
        ("forgiving", 1),      # traits.json:9   [Forgiving, Vengeful]
        ("vengeful", -1),      # traits.json:9
        ("calm", 1),           # traits.json:19  [Calm, Wrathful]
        ("wrathful", -1),      # traits.json:19
        ("genius", 2),         # traits.json:21
        ("intelligent", 1),    # traits.json:21
        ("unintelligent", -1),  # traits.json:21
        ("imbecile", -3),      # traits.json:21
        ("lisping", -1),       # traits.json:43  physical independent
        ("stuttering", -2),    # traits.json:44  physical independent
        ("hideous", -1),       # traits.json:32  [..., Hideous]
    ),
    "martial": (
        ("brave", 2),          # traits.json:18  [Brave, Craven]
        ("craven", -2),        # traits.json:18
        ("strong", 2),         # traits.json:33  [Strong, Frail]
        ("frail", -2),         # traits.json:33
        ("genius", 2),         # traits.json:21
        ("intelligent", 1),    # traits.json:21
        ("unintelligent", -1),  # traits.json:21
        ("imbecile", -3),      # traits.json:21
        ("wrathful", 1),       # traits.json:19  [Calm, Wrathful]
        ("diligent", 1),       # traits.json:7   [Diligent, Lazy]
        ("lazy", -1),          # traits.json:7
        ("blind", -4),         # traits.json:37  physical independent
        ("clubfooted", -1),    # traits.json:38  physical independent
        ("hunchbacked", -1),   # traits.json:42  physical independent
    ),
    "stewardship": (
        ("diligent", 3),       # traits.json:7   [Diligent, Lazy]
        ("intelligent", 2),    # traits.json:21
        ("greedy", 1),         # traits.json:10  [Generous, Greedy]
        ("paranoid", 1),       # traits.json:16  [Trusting, Paranoid]
        ("ambitious", 1),      # traits.json:17  [Ambitious, Content]
        ("content", -1),       # traits.json:17
        ("trusting", -1),      # traits.json:16
        ("gluttonous", -1),    # traits.json:13  [Temperate, Drunkard, Gluttonous]
        ("lazy", -3),          # traits.json:7
        ("unintelligent", -2),  # traits.json:21
        ("drunkard", -2),      # traits.json:13
        ("blind", -2),         # traits.json:37  physical independent
    ),
    "intrigue": (
        ("deceitful", 2),      # traits.json:12  [Honest, Deceitful]
        ("honest", -1),        # traits.json:12
        ("paranoid", 1),       # traits.json:16  [Trusting, Paranoid]
        ("trusting", -2),      # traits.json:16
        ("patient", 1),        # traits.json:14
        ("impatient", -1),     # traits.json:14
        ("ambitious", 1),      # traits.json:17  [Ambitious, Content]
        ("genius", 2),         # traits.json:21
        ("intelligent", 1),    # traits.json:21
        ("unintelligent", -1),  # traits.json:21
        ("imbecile", -3),      # traits.json:21
        ("schemer", 3),        # traits.json:57  hidden independent
        ("spy", 3),            # traits.json:60  hidden independent
        ("sociopath", 1),      # traits.json:118 hidden_personality_conditions
    ),
    "learning": (
        ("genius", 4),         # traits.json:21
        ("intelligent", 2),    # traits.json:21
        ("unintelligent", -2),  # traits.json:21
        ("imbecile", -4),      # traits.json:21
        ("diligent", 2),       # traits.json:7   [Diligent, Lazy]
        ("lazy", -2),          # traits.json:7
        ("zealous", 1),        # traits.json:6   [Zealous, Cynical]
        ("patient", 1),        # traits.json:14
        ("shy", 1),            # traits.json:15  "happier behind a book"
        ("eccentric", 1),      # traits.json:24  visible independent
        ("lunatic", -1),       # traits.json:25  visible independent
        ("blind", -2),         # traits.json:37  physical independent
        ("autistic", 1),       # traits.json:117 hidden_personality_conditions
    ),
}

# Role keys come from household_generator.role_key_of (ROLE_SYNONYMS ~127;
# chancellor/spymaster/chaplain are catalog keys ~62-114; 'herald' maps to
# 'courier' at ~162).
_ROLE_MODS = {
    "diplomacy": {"chancellor": 3, "courier": 1},
    "martial": {"marshal": 2, "household_knight": 2,
                "guard_sergeant": 2, "guard": 1},
    "stewardship": {"steward": 3, "chamberlain": 2,
                    "butler": 1, "pantler": 1},
    "intrigue": {"spymaster": 3},
    "learning": {"chaplain": 3, "tutor": 2, "physician": 2},
}


def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def base_roll(name, cid):
    """Deterministic Beta(3,5) base on 0..20 via 40-step inverse-CDF bisection."""
    u = _h01(f"{name}|{cid}")
    lo, hi = 0.0, 1.0
    for _ in range(40):
        x = 0.5 * (lo + hi)
        x2 = x * x
        ix = (x2 * x) * (35.0 - 105.0 * x + 126.0 * x2
                         - 70.0 * x2 * x + 15.0 * x2 * x2)
        if ix < u:
            lo = x
        else:
            hi = x
    return int(round(20.0 * 0.5 * (lo + hi)))


def role_mod(name, roles):
    """The role contribution to `name` alone (keyed by role_key_of)."""
    table = _ROLE_MODS.get(name)
    if not table or not roles:
        return 0
    rlist = [roles] if isinstance(roles, str) else list(roles)
    try:
        from db.household_generator import role_key_of
        rk = role_key_of(rlist)
        if rk:
            return int(table.get(rk, 0))
    except Exception:
        pass
    for r in rlist:
        norm = str(r).strip().lower()
        if norm in table:
            return int(table[norm])
    return 0


def _derive(name, cid, traits, roles, noble):
    """The single derivation for all five skills, shared by single and batch reads."""
    tokens = {str(t).strip().lower() for t in (traits or [])}
    v = base_roll(name, cid)
    for tok, mod in _TRAIT_MODS[name]:
        if tok in tokens:
            v += mod
    v += role_mod(name, roles)
    if noble:
        v += 1
    return max(SKILL_MIN, min(SKILL_MAX, int(v)))


# --- Schema -----------------------------------------------------------------

def ensure_schema(conn):
    """Idempotent. Asks the catalog first: never try-and-catch an ALTER that
    could be reached from inside a transaction (10-13 birth trap)."""
    if conn.__dict__.get("_sov_ddl_skills"):
        return
    from db.outfit_store import has_column
    ok = True
    for col in NEW_SKILLS:
        if not has_column(conn, "Character", col):
            try:
                conn.execute(f"ALTER TABLE Character ADD {col} INT64 DEFAULT -1")
            except Exception as e:
                ok = False
                print(f"[skills] could not add {col}: {e}")
    if ok:
        conn.__dict__["_sov_ddl_skills"] = True


_cols_ok = weakref.WeakSet()   # connections seen with all three columns


def _has_new_cols(conn):
    from db.outfit_store import has_column
    if conn in _cols_ok:
        return True
    if all(has_column(conn, "Character", c) for c in NEW_SKILLS):
        _cols_ok.add(conn)
        return True
    return False


# --- The front door ---------------------------------------------------------

def skill_of(conn, cid, name):
    if name not in SKILLS:
        raise ValueError(f"unknown skill {name!r}")
    if not cid:
        return 0
    if name == "martial":
        from db import war_engine
        return war_engine.martial_of(conn, cid)
    if name == "stewardship":
        from db import finance_engine
        return finance_engine.stewardship_of(conn, cid)
    cols = _has_new_cols(conn)
    if cols:
        row = _one(conn, f"MATCH (c:Character {{id: $c}}) RETURN "
                         f"coalesce(c.{name}, -1), c.visible_traits, "
                         "c.hidden_traits, c.physical_traits, c.roles, "
                         "coalesce(c.is_noble, false)", {"c": cid})
    else:   # pre-schema world: derive without caching
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN -1, "
                         "c.visible_traits, c.hidden_traits, c.physical_traits, "
                         "c.roles, coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return 0
    if int(row[0] if row[0] is not None else -1) >= 0:
        return int(row[0])
    v = _derive(name, cid, (row[1] or []) + (row[2] or []) + (row[3] or []),
                row[4], row[5])
    if cols:
        try:
            conn.execute(f"MATCH (c:Character {{id: $c}}) SET c.{name} = $v",
                         {"c": cid, "v": v})
        except Exception:
            pass   # a read-only path still gets the derived value
    return v


def skills_of(conn, cids):
    """{cid: {skill: value}} -- the cached values in ONE query; only the
    unset ones are derived (all five through _derive with visible + hidden +
    physical traits) and written back."""
    cids = [c for c in dict.fromkeys(cids or []) if c]
    out = {c: {} for c in cids}
    if not cids:
        return out
    from db.outfit_store import has_column
    have = {n: has_column(conn, "Character", n) for n in SKILLS}
    sel = ", ".join(f"coalesce(c.{n}, -1)" if have[n] else "-1" for n in SKILLS)
    res = conn.execute(
        f"MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, {sel}, "
        "c.visible_traits, c.hidden_traits, c.physical_traits, c.roles, "
        "coalesce(c.is_noble, false)", {"ids": cids})
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    seen = set()
    for r in rows:
        cid = r[0]
        seen.add(cid)
        tr = (r[6] or []) + (r[7] or []) + (r[8] or [])
        for i, n in enumerate(SKILLS):
            v = int(r[1 + i] if r[1 + i] is not None else -1)
            if v < 0:
                v = _derive(n, cid, tr, r[9], r[10])
                if have[n]:
                    try:
                        conn.execute(f"MATCH (c:Character {{id: $c}}) "
                                     f"SET c.{n} = $v", {"c": cid, "v": v})
                    except Exception:
                        pass
            out[cid][n] = v
    for c in cids:
        if c not in seen:
            out[c] = {n: 0 for n in SKILLS}
    return out


def add_skill(conn, cid, skill, delta, why=""):
    """The one write door for every in-play skill change (Knights II K7).
    Materialises `skill` first through `skill_of` (so an unset `-1` derives
    before moving — never `+delta` on `-1`), clamps `0..20`, and writes
    `Character.<skill>`. Returns the new clamped value."""
    if skill not in SKILLS:
        raise ValueError(f"unknown skill {skill!r}")
    if conn is None or not cid:
        return 0
    if skill in NEW_SKILLS and not _has_new_cols(conn):
        ensure_schema(conn)
    cur = int(skill_of(conn, cid, skill))
    new_val = max(SKILL_MIN, min(SKILL_MAX, cur + int(delta or 0)))
    conn.execute(
        f"MATCH (c:Character {{id: $c}}) SET c.{skill} = $v",
        {"c": cid, "v": int(new_val)},
    )
    return int(new_val)


def add_martial(conn, cid, delta, why=""):
    """Thin alias onto `add_skill(conn, cid, 'martial', delta, why)`."""
    return add_skill(conn, cid, "martial", delta, why=why)



# --- Words ------------------------------------------------------------------
# UI narration: fixed words are fine. Five bands over 0..20.
_BANDS = (4, 8, 12, 16)   # <=4, <=8, <=12, <=16, above
BAND_SLUGS = ("hopeless", "green", "seasoned", "veteran", "master")
_WORDS = {
    "diplomacy": ("a graceless envoy", "an awkward speaker", "a fair negotiator",
                  "a smooth diplomat", "a master of the council table"),
    "martial": ("a hopeless soldier", "a green hand with a blade",
                "a seasoned soldier", "a veteran captain", "a master of war"),
    "stewardship": ("a spendthrift", "a careless steward", "a sound steward",
                    "a shrewd accountant", "a master of the ledger"),
    "intrigue": ("a babe in the plots", "easily deceived", "a watchful courtier",
                 "a practised schemer", "a master of whispers"),
    "learning": ("barely lettered", "poorly read", "a learned reader",
                 "a scholar", "a sage of rare learning"),
}


def sheet_bands(cid, traits, roles, noble, conn=None):
    """{skill: band slug} for the soul-sheet prompt (bug inbox 10-29: the
    sheet writer never saw the skills, so a lord's sister was handed the
    household accounts as her work). Band slugs, never _WORDS: "a shrewd
    accountant" would itself hand the model a job. With `conn`, a value the
    record already holds wins - READ ONLY, never written back (the sheet
    builders are pure reads) - else the one derivation, _derive."""
    stored = {}
    if conn is not None and cid:
        try:
            from db.outfit_store import has_column
            have = [n for n in SKILLS if has_column(conn, "Character", n)]
            if have:
                row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                           + ", ".join(f"coalesce(c.{n}, -1)" for n in have),
                           {"c": cid})
                if row:
                    stored = {n: int(v) for n, v in zip(have, row)
                              if v is not None and int(v) >= 0}
        except Exception:
            stored = {}
    return {n: band_slug(stored[n] if n in stored
                         else _derive(n, cid, traits, roles, noble))
            for n in SKILLS}


def band_slug(v):
    v = int(v or 0)
    for i, edge in enumerate(_BANDS):
        if v <= edge:
            return BAND_SLUGS[i]
    return BAND_SLUGS[-1]


def skill_word(name, v):
    v = int(v)
    for i, edge in enumerate(_BANDS):
        if v <= edge:
            return _WORDS[name][i]
    return _WORDS[name][-1]


# --- Who knows a skill ------------------------------------------------------

def _key(name):
    return "skill_" + name


def _learned_keys(conn, viewer, subject):
    out = set()
    res = conn.execute(
        "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
        "WHERE r.via <> 'claimed' RETURN DISTINCT r.key",
        {"a": viewer, "b": subject})
    while res.has_next():
        k = res.get_next()[0]
        if k and str(k).startswith("skill_"):
            out.add(k)
    return out


def _by_station(conn, viewer, subject, is_player=None):
    """Oneself, kin, and the inner circle (tier 2; day-0 starting councillors
    earn tier 2 via seed_player_circle, while newly hired strangers start at
    tier 1 and reveal skills through work or time together)."""
    if not viewer or not subject:
        return False
    if viewer == subject:
        return True
    from db import familiarity as _fam
    return _fam.tier(conn, viewer, subject, is_player=is_player) >= 2


def knows_skill(conn, viewer, subject, name, is_player=None):
    """`is_player`: the viewer's player-ness when the caller already knows it (one request, never
    stored); None asks familiarity as before."""
    if _by_station(conn, viewer, subject, is_player=is_player):
        return True
    if not viewer or not subject:
        return False
    return _key(name) in _learned_keys(conn, viewer, subject)


def learn_skill(conn, viewer, subject, name, via, minute):
    """Record that the viewer has SEEN this skill at work. Writes the KEY only."""
    if name not in SKILLS:
        return False
    from db import familiarity as _fam
    return _fam.ensure_fact(conn, viewer, subject, _key(name), via=via,
                            minute=minute)


def marshal_judgement(conn, marshal_cid, cid, lord_cid=None):
    """Return `(word, slug)` for how `marshal_cid` (or `lord_cid`'s own knowledge)
    judges `cid`'s martial (Knights II K8):
      - EXACT always when `lord_cid` knows `cid`'s martial himself (`knows_skill`).
      - When no Marshal is seated (`not marshal_cid`) and the lord does not know:
        returns `("untried", "")`.
      - When the Marshal's own martial >= 9: exact `(word, slug)`.
      - When the Marshal's own martial < 9: band index (0..4) shifted -1/0/+1 by
        keyed roll `_h01(f"marshal_judge|{marshal_cid}|{cid}")`.
    """
    if conn is None or not cid:
        return ("untried", "")
    cid_s = str(cid)
    c_val = int(skill_of(conn, cid_s, "martial"))
    idx = 0
    for b in _BANDS:
        if c_val > b:
            idx += 1
        else:
            break
    words = _WORDS["martial"]
    idx = max(0, min(len(words) - 1, idx))

    if lord_cid and knows_skill(conn, str(lord_cid), cid_s, "martial"):
        return (words[idx], BAND_SLUGS[idx])

    if not marshal_cid:
        return ("untried", "")

    m_val = int(skill_of(conn, str(marshal_cid), "martial"))
    if m_val < 9:
        roll = _h01(f"marshal_judge|{marshal_cid}|{cid_s}")
        if roll < (1.0 / 3.0):
            shift = -1
        elif roll < (2.0 / 3.0):
            shift = 0
        else:
            shift = 1
        idx = max(0, min(len(words) - 1, idx + shift))

    return (words[idx], BAND_SLUGS[idx])


# Band half-widths on the 0..1 track, for the dossier's foggy skill bars. The
# known/acquaintance widths are regard's own (relationship_text._KNOWN_HALF /
# _ACQUAINT_HALF); the stranger's is wider still -- a rough idea, not a blank.
# On the 0..20 scale: known ~3.6 pts wide, acquaintance ~8, stranger ~12.8.
_STRANGER_HALF = 0.32


def dossier_skills(conn, viewer, cid):
    """The five skills as the viewer may read them -- FOGGY BANDS, NEVER NUMBERS
    (user, 2026-10-18). Per skill: {name, tier, band, word}.
      known        (self / station tier >= 2 / that skill seen at work):
                   tight band + the band word
      acquaintance (met, familiarity tier 1): wide band, no word
      stranger     (everyone else): a very wide band, no word -- a rough idea
    The raw 0..20 value is blurred HERE by relationship_text's own helper (a
    stable hash-seeded off-centre offset, the true value always inside) and
    never leaves this function. band is [lo, hi] on 0..1."""
    from relationship_text import (_track_band, _KNOWN_HALF, _ACQUAINT_HALF)
    station = _by_station(conn, viewer, cid)
    learned = set() if station or not viewer else _learned_keys(conn, viewer, cid)
    known = {n: station or _key(n) in learned for n in SKILLS}
    acquainted = False
    if not station and viewer and cid:
        from db import familiarity as _fam
        acquainted = _fam.tier(conn, viewer, cid) >= 1
    vals = skills_of(conn, [cid]).get(cid, {})
    out = []
    for n in SKILLS:
        v = vals.get(n)
        if v is None:
            out.append({"name": n, "tier": "stranger", "band": None, "word": None})
            continue
        if known[n]:
            tier, half, word = "known", _KNOWN_HALF, skill_word(n, v)
        elif acquainted:
            tier, half, word = "acquaintance", _ACQUAINT_HALF, None
        else:
            tier, half, word = "stranger", _STRANGER_HALF, None
        # 0..20 -> the -100..100 scale the regard helper blurs
        b = _track_band(int(v) * 10 - 100, half, f"{cid}:skill_{n}")
        if viewer and viewer == cid:
            # The lord's OWN skills (bug inbox 10-21): exact. A band ~0.02
            # wide centred on the true value (v/20 on 0..1) - no raw number
            # (skills are feelings, user rule 2026-10-18); the narrow band IS
            # the exactness.
            c0 = int(v) / 20.0
            b = {"lo": max(0.0, round(c0 - 0.01, 4)),
                 "hi": min(1.0, round(c0 + 0.01, 4))}
        out.append({"name": n, "tier": tier, "band": [b["lo"], b["hi"]],
                    "word": word})
    return out
