"""
deeds.py — the Deed store (Crimes & Punishment C1).

NOT backend/deed_engine.py: that module is the deed CHANNEL (the chips and
menus a deed is chosen through). This one is the RECORD of what was done.

Everything done that matters to the law or to a secret is a Deed: who did
it, who else was in it (and as what), where and when, what the county's
law calls it, who knows it and how they came to, whether it was pressed,
the doom it drew and whether that doom absolved it. One store — a secret is
not a second list somewhere else, it is a deed that would shame its doer
and that few know (see is_secret). The user's rule (2026-10-10): one
system for one thing.

What is a deed: anything with a crime under ANY catalogued faith, the
intimacy family, violence, taking, trespass, and the concealments world-gen
deals as secrets. Moves, sits, doors, eating and drinking are NOT deeds (a
busy keep would mint ~1,500 rows a day); trespass is recorded once at the
threshold, never per step.

Kuzu law: every STRING column carries DEFAULT '' AND every CREATE passes
every column (law 10 — a NULL string insert corrupts the world); every
LIMIT has an ORDER BY; existence tests are done in Python, not with
correlated EXISTS (law 1). The schema is created at boot (main.py, beside
justice_engine.configure) and by world_doctors._birth_schema — NEVER inside
a caller's transaction: DDL auto-commits it (law 4).

Ids are deterministic so a replayed day or a re-run catch converges on the
same row (the justice_engine `case_<event_id>` discipline):
  live      deed_<kind>_<crc32(kind|sorted souls|minute|place)>
  overnight deed_<kind>_<cid>_<d_ord>        (off_screen_engine)
  worldgen  deed_wg_<cid>_<n>                (the secrets a soul is born with)
"""
import datetime
import json
import re
import zlib

from db import deed_catalog
from db import pass_memo

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_NODE_CREATES = [
    # facts: comma-joined truths the server read off the graph AT THE DEED
    # (married_other, unwed, kin, minor, ...) — the law reads these, so a
    # later marriage or a birthday never rewrites what the deed was.
    # ongoing + since_year: a concealment with a start and no end (a hidden
    # faith kept since 1180; a turning hidden since it happened).
    "CREATE NODE TABLE Deed (id STRING, kind STRING DEFAULT '', "
    "place_id STRING DEFAULT '', fort_id STRING DEFAULT '', "
    "county_id STRING DEFAULT '', minute INT64 DEFAULT 0, "
    "since_year INT64 DEFAULT 0, ongoing BOOLEAN DEFAULT false, "
    "crime_key STRING DEFAULT '', forum STRING DEFAULT '', "
    "victim_id STRING DEFAULT '', severity INT64 DEFAULT 0, "
    "facts STRING DEFAULT '', ref_id STRING DEFAULT '', "
    "punishment STRING DEFAULT '', absolved BOOLEAN DEFAULT false, "
    "absolved_by STRING DEFAULT '', origin STRING DEFAULT '', "
    "text STRING DEFAULT '', since_text STRING DEFAULT '', "
    "end_minute INT64 DEFAULT 0, part_of STRING DEFAULT '', "
    "rumour BOOLEAN DEFAULT false, rumour_of STRING DEFAULT '', "
    "rumour_origin STRING DEFAULT '', rumour_by STRING DEFAULT '', "
    # trail: the small JSON of what a crime left in the world (cases C3, db/case_trail.py)
    "trail_data STRING DEFAULT '', "
    "PRIMARY KEY (id))",
    # role: actor | partner | victim | subject | child | turner
    # text + seq: THIS soul's own first-person sentence about the deed and
    # its place in the soul's list of secrets (secret_store's order). One
    # affair is ONE deed; each lover's words about it ride their own edge.
    "CREATE REL TABLE INVOLVED_IN (FROM Character TO Deed, "
    "role STRING DEFAULT '', text STRING DEFAULT '', seq INT64 DEFAULT -1)",
    # The Word W0b: a rumour's alleged cast (never INVOLVED_IN, so a false
    # deed never becomes memory, conviction, esteem, trait reveal or doer row).
    "CREATE REL TABLE ALLEGED_IN (FROM Character TO Deed, "
    "role STRING DEFAULT '', text STRING DEFAULT '')",
    # via: did | saw | told | confessed | moot | letter | evidence | worldgen
    # stance (deed reactions P1): what the knower makes of it - the PARTY
    # scale (glad dutiful neutral reluctant unwilling aggrieved) for a soul it
    # was done to, the ONLOOKER scale (approving neutral against grieving) for
    # the rest; '' = has taken no view (a doer, the player, an old world).
    # stance_by 'rule' | 'mind'; stance_why a short KEY, never prose;
    # echo_day the day the circle's echo reached this knower (0 = never).
    # The Word W0a: source, sources, belief, hops, react_w, hushed_by,
    # hush_day, hush_how.
    "CREATE REL TABLE KNOWS_DEED (FROM Character TO Deed, "
    "via STRING DEFAULT '', minute INT64 DEFAULT 0, "
    "pressed BOOLEAN DEFAULT false, stance STRING DEFAULT '', "
    "stance_by STRING DEFAULT '', stance_day INT64 DEFAULT 0, "
    "stance_why STRING DEFAULT '', echo_day INT64 DEFAULT 0, "
    "source STRING DEFAULT '', sources STRING DEFAULT '', "
    "belief STRING DEFAULT '', hops INT64 DEFAULT 0, "
    "react_w INT64 DEFAULT 0, hushed_by STRING DEFAULT '', "
    "hush_day INT64 DEFAULT 0, hush_how STRING DEFAULT '')",
]
# Past as Deeds D1 (R3): end_minute = when a span of a deed ended (0 = an
# instant deed, or one still going - Deed.ongoing stays THE ongoing predicate);
# part_of = the deed this one is a part of ('' = none; never NULL, law 10).
# A world forged before this lacks them: ensure_schema adds them.
# Deed reactions P1: the KNOWS_DEED stance columns, likewise (also in
# schema.POST_BIRTH_MIGRATIONS; KNOWS_DEED itself is created lazily above).
# The Word W0a: rumour columns on Deed, and teller/belief/hops/hush columns on
# KNOWS_DEED.
_DEED_ALTERS = [
    "ALTER TABLE Deed ADD end_minute INT64 DEFAULT 0",
    "ALTER TABLE Deed ADD part_of STRING DEFAULT ''",
    "ALTER TABLE Deed ADD rumour BOOLEAN DEFAULT false",
    "ALTER TABLE Deed ADD rumour_of STRING DEFAULT ''",
    "ALTER TABLE Deed ADD rumour_origin STRING DEFAULT ''",
    "ALTER TABLE Deed ADD rumour_by STRING DEFAULT ''",
    "ALTER TABLE Deed ADD trail_data STRING DEFAULT ''",      # cases C3 (db/case_trail.py)
    "ALTER TABLE KNOWS_DEED ADD stance STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD stance_by STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD stance_day INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD stance_why STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD echo_day INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD source STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD sources STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD belief STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD hops INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD react_w INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD hushed_by STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD hush_day INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD hush_how STRING DEFAULT ''",
]
STANCE_COLS = ("stance", "stance_by", "stance_day", "stance_why", "echo_day")
WORD_COLS = ("source", "sources", "belief", "hops", "react_w",
             "hushed_by", "hush_day", "hush_how")
# CaseNode (justice_engine) points at its deed — one direction only; a Deed
# carries no case_id. Its deed_id column is justice_engine's (_CASE_ALTERS):
# CaseNode's columns live with CaseNode.

_configured = {"done": False}


def configure(conn):
    if conn.__dict__.get("_sov_ddl_deeds"):
        return
    ensure_schema(conn)
    _configured["done"] = True


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_deeds"):
        return
    for stmt in _NODE_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    for stmt in _DEED_ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # the column is already there
    # The DDL is TRIED once per connection (a retry would auto-commit a
    # caller's open transaction - law 4); whether the stance columns actually
    # stand is never inferred from this flag but ASKED (has_stance_cols).
    conn.__dict__["_sov_ddl_deeds"] = True
    conn.__dict__.pop("_sov_stance_cols", None)
    conn.__dict__.pop("_sov_word_cols", None)
    conn.__dict__.pop("_sov_alleged_in", None)
    _SCHEMA_SEEN.pop(_db_key(conn), None)


# "These columns / tables stand" answers, kept per DATABASE as well as per
# connection (The Word, merge audit): a counting wrapper or a fresh connection
# on the same world asked the catalogue again - three columns checks cost five
# extra queries on every deeds_known (deeds_window_probe A8). Only a True is
# kept, and ensure_schema forgets it, exactly as the per-connection flag does.
_SCHEMA_SEEN = {}


def _db_key(conn):
    db = getattr(conn, "database", None)
    return id(db) if db is not None else None


def _seen(conn, flag):
    if conn.__dict__.get(flag):
        return True
    k = _db_key(conn)
    return bool(k is not None and flag in _SCHEMA_SEEN.get(k, ()))


def _mark_seen(conn, flag):
    conn.__dict__[flag] = True
    k = _db_key(conn)
    if k is not None:
        _SCHEMA_SEEN.setdefault(k, set()).add(flag)


def has_stance_cols(conn):
    """Does this world's KNOWS_DEED carry the stance columns? ASKED of the
    catalogue (never tried: a failed statement inside a caller's Kuzu
    transaction aborts it - the birth-doctor lesson), and only a True answer
    is cached on the connection: a world that lacked them may gain them later
    on the same connection (ensure_schema, schema.ensure_migrations), and an
    ALTER that failed must not be taken for one that stood. A world whose
    KNOWS_DEED predates them writes and reads the old columns only."""
    if _seen(conn, "_sov_stance_cols"):
        return True
    got = False
    try:
        tables = {str(r[0]) for r in _rows(
            conn, "CALL show_tables() RETURN name, type")}
        if "KNOWS_DEED" in tables:
            cols = {str(r[1]) for r in _rows(
                conn, "CALL table_info('KNOWS_DEED') RETURN *")}
            got = set(STANCE_COLS) <= cols
    except Exception:
        got = False
    if got:
        _mark_seen(conn, "_sov_stance_cols")
    return got


def has_word_cols(conn):
    """Does this world's KNOWS_DEED carry the Word columns (source, sources,
    belief, hops, react_w, hushed_by, hush_day, hush_how)? ASKED of the
    catalogue (never tried: a failed statement inside a caller's Kuzu
    transaction aborts it), and only a True answer is cached on the
    connection."""
    if _seen(conn, "_sov_word_cols"):
        return True
    got = False
    try:
        tables = {str(r[0]) for r in _rows(
            conn, "CALL show_tables() RETURN name, type")}
        if "KNOWS_DEED" in tables:
            cols = {str(r[1]) for r in _rows(
                conn, "CALL table_info('KNOWS_DEED') RETURN *")}
            got = set(WORD_COLS) <= cols
    except Exception:
        got = False
    if got:
        _mark_seen(conn, "_sov_word_cols")
    return got


def has_alleged_in(conn):
    """Does this world have the ALLEGED_IN rel table? ASKED of the catalogue
    and cached only once True."""
    if _seen(conn, "_sov_alleged_in"):
        return True
    got = False
    try:
        tables = {str(r[0]) for r in _rows(
            conn, "CALL show_tables() RETURN name, type")}
        got = "ALLEGED_IN" in tables
    except Exception:
        got = False
    if got:
        _mark_seen(conn, "_sov_alleged_in")
    return got


# ---------------------------------------------------------------------------
# What kinds of deed there are
# ---------------------------------------------------------------------------

# kind -> (family, the secular crime it is wherever the law names it, or '')
# The county's faith may name MORE (C4: adultery, incest, heresy...); law_of
# is the one reader. Severity comes from justice_model.CRIMES when a crime is
# named, else from the family default below.
# Derived from db/deed_catalog.py (D0: the catalogue is the ONE table; the old
# names stay as facades). Rows and their comments live there.
KINDS = {k: (sp.family, sp.crime_key) for k, sp in deed_catalog.CATALOG.items()}
FAMILY_SEVERITY = {f: fs.severity for f, fs in deed_catalog.FAMILIES.items()}

# WHO IS GLAD OF A DEED (matters epic B4; the SUPPORTS retrofit). A crime
# always has someone who wanted it, or gains by it; Crimes & Punishment
# (10-11) recorded its deeds before beneficiaries existed (Realm Statecraft
# 1.8, 10-13). record() applies these rules when its caller names no
# beneficiary - deterministic and bounded (each rule reads a handful of
# edges, never a world scan). A beneficiary GAINS; he is not thereby the
# doer's friend: stake_of lets the victim's kin stay wronged, and the oath
# rail swears for the accused only on a friend's terms (justice_engine
# _glad_swears). The INSTIGATOR - the one who commissioned the deed, and
# answers for it - is a later role (plots against the lord); it slots in as
# another rule name here without touching the readers.
#   heir          the victim's heir, captured by death_engine.kill BEFORE
#                 succession moves the titles (record_death's heir_id) -
#                 written under the role 'heir' (a MOTIVE), never
#                 'beneficiary': an heir need be no close kin, and the glad
#                 readers would have him thank and swear for the killer
#   victim_rivals the victim's living rivals who think ill of him (<= -40)
#   doer_spouse   the doer's living spouse, who shares the purse
GLAD_RULES = {k: sp.glad for k, sp in deed_catalog.CATALOG.items()
              if sp.glad}
GLAD_RIVAL_CAP = 6           # bounded: never more rivals than this per deed
GLAD_RIVAL_OPINION = -40     # a rival glad of the victim's harm thinks this ill of him

# A deed is a SECRET while it would shame its doer and no more than this
# many souls outside it know it (is_secret). A court's reading makes it
# public whatever the count.
SECRET_MAX_KNOWERS = 4
SHAME_FAMILIES = tuple(f for f, fs in deed_catalog.FAMILIES.items()
                       if fs.shame)
# The Annals' blameless record (births, weddings, hunts...): a deed of these
# families is NEVER a secret entry, whatever its origin ('annals' or 'play').
BLAMELESS_FAMILIES = ("life", "bond", "rite", "gathering", "service",
                      "calamity")


def blameless(deed):
    """True for a deed of a blameless record family (never a secret)."""
    spec = deed_catalog.CATALOG.get((deed or {}).get("kind") or "")
    return bool(spec and spec.family in BLAMELESS_FAMILIES)


def h(key):
    return format(zlib.crc32(key.encode()) & 0xFFFFFFFF, "08x")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _now(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


def live_id(kind, souls, minute, place_id=""):
    return f"deed_{kind}_{h(f'{kind}|{chr(124).join(sorted(s for s in souls if s))}|{int(minute)}|{place_id}')}"


# ---------------------------------------------------------------------------
# The law: what the county calls a deed
# ---------------------------------------------------------------------------

def county_law(conn, county_id):
    """(faith id, strict) for a county: the faith whose law runs there (the
    user, 2026-10-10: the COUNTY's religion decides what is a crime) and
    whether it keeps a church court — the strict faiths that name adultery,
    fornication and incest as wrongs. ('', False) when unknown."""
    if not county_id:
        return "", False
    try:
        from db import religion, religion_catalog
        rid = religion.county_faith(conn, county_id) or ""
        return rid, bool(rid and religion_catalog.church_forum(rid))
    except Exception:
        return "", False


_ANTI_VAMPIRE_FAITHS = frozenset((
    "rel_catholic", "rel_orthodox", "rel_sunni", "rel_jewish", "rel_cathar",
))
_WITCH_DEED_KINDS = frozenset((
    "witch_craft", "witch_initiation", "witch_patronage", "witch_hex", "witch_coven",
))


def _is_vampire_concealment(deed):
    """True when `deed` is a concealment whose hidden nature is Vampire."""
    if not deed or (deed.get("kind") or "") != "concealment":
        return False
    return (str(deed.get("ref_id") or "").strip().casefold() == "vampire"
            or "vampire" in (deed.get("facts") or ()))


def _is_witch_concealment(deed):
    """True when `deed` is a concealment whose hidden nature is Witch."""
    if not deed or (deed.get("kind") or "") != "concealment":
        return False
    return (str(deed.get("ref_id") or "").strip().casefold() == "witch"
            or "witch" in (deed.get("facts") or ()))


def _is_dark_witch_deed(deed):
    """True when `deed` is a witchcraft deed punishable under strict faith."""
    if not deed:
        return False
    k = deed.get("kind") or ""
    if k not in _WITCH_DEED_KINDS:
        return False
    facts = set(deed.get("facts") or ())
    if k in ("witch_craft", "witch_patronage") and "white" in facts and "dark" not in facts:
        return False
    return True


def _is_faith_condemned_deed(deed):
    """Vampire/Witch concealment or dark witchcraft deed condemned by Abrahamic/Cathar clergy."""
    return (_is_vampire_concealment(deed)
            or _is_witch_concealment(deed)
            or _is_dark_witch_deed(deed))


def _is_vampire_condemning_clergy(conn, cid):
    """True when `cid` is living clergy of an Abrahamic or Cathar faith."""
    if conn is None or not cid:
        return False
    try:
        from db import religion, religion_catalog as rc, religion_mechanics as rm
        rid, _n = religion.religion_of(conn, cid)
        fid = rc.resolve_id(rid) if rid else ""
        if fid not in _ANTI_VAMPIRE_FAITHS:
            return False
        return bool(rm.is_faith_clergy(conn, cid, fid))
    except Exception:
        return False


_is_witch_condemning_clergy = _is_vampire_condemning_clergy


def law_of(conn, kind, facts=(), county_id="", doers=(), ref_id=""):
    """(crime_key, forum) for a deed of `kind` with `facts`, under the law
    of `county_id` ('' / '' when it is no crime there). THE one reader of
    what a deed IS in law (Crimes & Punishment C1 + C4):

    - the secular doom book: KINDS' crime column (theft, murder, poison,
      bite, embezzlement, debt_default, forestalling, false_measure,
      smuggling, cheating -> theft, assault, trespass, housebreak);
    - a wrong against a child (12 and under — the user's line): a secular
      crime under EVERY faith;
    - the county faith's own wrongs, heard by its CHURCH court where it
      keeps one: adultery (a soul wed to another), fornication (an unwed
      full intimacy), incest (close kin), heresy (a hidden faith or an
      exposed vampire). Where the faith keeps no church
      court (the pagan faiths, atheism) adultery and fornication are no
      crime, and incest is the secular moot's. An unwed bed of two of one
      sex (`doers`: its actor and partner) is the church's 'against_nature'
      (CASES C1) where it would be fornication; the accused's own faith may
      still exempt him at the charge door (deeds.press, justice_engine)."""
    facts = list(facts or ())
    if kind == "bite" and "willing" in facts:
        if "blood_share" in facts:
            _rid, strict = county_law(conn, county_id)
            return ("blood_rite", "church") if strict else ("", "")
        return ("", "")
    fam_crime = KINDS.get(kind, ("", ""))[1]
    if fam_crime:
        return fam_crime, "secular"
    if kind in ("intimacy", "tenderness"):
        if "minor" in facts:
            return "child_wrong", "secular"
        _rid, strict = county_law(conn, county_id)
        if "kin" in facts and kind == "intimacy":
            return "incest", ("church" if strict else "secular")
        if strict and "married_other" in facts and kind == "intimacy":
            return "adultery", "church"
        if strict and "unwed" in facts and kind == "intimacy":
            if doers and (_one_sex(conn, doers) or (
                    len(set(doers)) == 1 and any(
                        f in facts for f in ("same_sex", "against_nature",
                                             "against nature")))):
                return "against_nature", "church"
            return "fornication", "church"
    if kind == "concealment" and (
            "heresy" in facts
            or "vampire" in facts
            or "witch" in facts
            or str(ref_id or "").strip().casefold() in ("vampire", "witch")):
        # a hidden faith, exposed vampire, or exposed witch: heard by the church
        # court where the county's faith keeps one
        _rid, strict = county_law(conn, county_id)
        return ("heresy", "church") if strict else ("", "")
    if kind in _WITCH_DEED_KINDS:
        if "lethal" in facts:
            return "poison", "secular"
        if kind in ("witch_craft", "witch_patronage") and "white" in facts and "dark" not in facts:
            return "", ""
        _rid, strict = county_law(conn, county_id)
        return ("heresy", "church") if strict else ("", "")
    return "", ""


def effective_crime_key(deed, *, fallback_kind=False):
    """Crime key in law without falling back to unwilling 'bite' on willing bites."""
    if not deed:
        return ""
    ck = deed.get("crime_key") or ""
    if ck:
        return ck
    kind = deed.get("kind") or ""
    raw_f = deed.get("facts") or ()
    facts = raw_f.split(",") if isinstance(raw_f, str) else raw_f
    if kind == "bite" and "willing" in facts:
        return ""
    return KINDS.get(kind, ("", ""))[1] or (kind if fallback_kind else "")


def severity_of(kind, crime_key, ref_id="", text=""):
    base = FAMILY_SEVERITY.get(KINDS.get(kind, ("", ""))[0], 1)
    if kind == "concealment":
        base = max(base, int(deed_catalog.concealment_severity(ref_id or text)))
    if crime_key:
        try:
            from db import justice_model as jm
            spec = jm.spec_or_none(crime_key)
            if spec and spec.get("severity") is not None:
                c_sev = int(spec["severity"])
                return max(c_sev, base) if kind == "concealment" else c_sev
        except Exception:
            pass
    return base


# ---------------------------------------------------------------------------
# Facts read off the graph at the deed
# ---------------------------------------------------------------------------

def _spouses_from_spans(spans, cid, at_date):
    """The souls `cid` was married to on `at_date`, from the forge's own
    in-memory marriage years (db/past_dealer.marriage_spans, serialised as
    {cid: [[wed_ordinal, end_ordinal_or_0, spouse_id], ...]}). A marriage
    ended by a death (end) no longer stands after that day; a widow's
    affair after it is not adultery."""
    out = set()
    if at_date is None:
        return out
    day = at_date.toordinal()
    for row in (spans or {}).get(cid) or ():
        try:
            w, e, sp = int(row[0] or 0), int(row[1] or 0), row[2]
        except Exception:
            continue
        if w and w <= day and (not e or day <= e) and sp:
            out.add(sp)
    return out


def intimacy_facts(conn, a, b, minute=None, spans=None, *, marriages=None, ages=None):
    """What the server knows about a pair at the moment of an intimacy.
    married_other: either is married to a third soul. unwed: the two are
    neither married nor concubine-bound to each other. minor: either is 12
    or under (the user's line for the crime, 2026-10-10).
    minute (R21): the facts AS OF a deed at that minute - ages at that date,
    and only the marriages wed by that year count (a marriage with no wed
    stamp counts, as ever). None = today, every existing caller.
    spans (drama arcs, Stage S): a PAST deed dealt at the forge
    (db/past_dealer) carries the marriage years the forge reckoned in memory
    — wed day to the death that ended it — and married_other is read from
    those, not from the graph. At the forge the graph has no wed stamps yet
    and no WIDOW_OF (a dead spouse is still MARRIED_TO), so it would call a
    widow's later affair adultery. None (every existing caller) = the graph
    read below, unchanged."""
    facts = []
    if not a or not b:
        return facts
    at_date = date_of_abs_or_none(minute)
    at_year = at_date.year if at_date else None
    if spans is not None:
        spouses_a = _spouses_from_spans(spans, a, at_date)
        spouses_b = _spouses_from_spans(spans, b, at_date)
    elif marriages is not None and at_year is None:
        spouses_a = set(marriages.get(a, ()))
        spouses_b = set(marriages.get(b, ()))
    else:
        wed = _rows(conn,
                    "MATCH (x:Character {id: $a})-[m:MARRIED_TO]-(y:Character) "
                    "RETURN y.id, m.wed ORDER BY y.id", {"a": a})
        wed_b = _rows(conn,
                      "MATCH (x:Character {id: $b})-[m:MARRIED_TO]-(y:Character) "
                      "RETURN y.id, m.wed ORDER BY y.id", {"b": b})

        def _wed_by(row):
            # a marriage with no stamp counts (as today); one wed after the deed
            # does not exist yet
            if at_year is None or row[1] is None:
                return True
            try:
                return row[1].year <= at_year
            except Exception:
                return True

        spouses_a = {r[0] for r in wed if _wed_by(r)}
        spouses_b = {r[0] for r in wed_b if _wed_by(r)}
    if (spouses_a - {b}) or (spouses_b - {a}):
        facts.append("married_other")
    bound = b in spouses_a
    if not bound and spans is not None:
        # The forge's past deeds: married_other above must survive a failed
        # read here (the caller swallows an exception into no facts at all).
        try:
            bound = bool(_rows(conn,
                               "MATCH (x:Character {id: $a})-[:CONCUBINE_OF]-"
                               "(y:Character {id: $b}) RETURN y.id ORDER BY y.id",
                               {"a": a, "b": b}))
        except Exception:
            bound = False
    elif not bound:
        conc = _rows(conn,
                     "MATCH (x:Character {id: $a})-[:CONCUBINE_OF]-"
                     "(y:Character {id: $b}) RETURN y.id",
                     {"a": a, "b": b})
        bound = bool(conc)
    if bound and "married_other" in facts:
        # A co-wife or one's own concubine is a lawful bed, not adultery
        # (marriage-under-strain P0): bound to THIS partner, never married_other.
        facts.remove("married_other")
    if not bound:
        facts.append("unwed")
    try:
        from db import paternity
        from db.household_generator import _close_kin
        pa = (paternity.legal_parents_of(conn, a)
              | paternity.sired_by(conn, a))
        pb = (paternity.legal_parents_of(conn, b)
              | paternity.sired_by(conn, b))
        if _close_kin(conn, a, b) or a in pb or b in pa or bool(pa & pb):
            facts.append("kin")     # parent/child or siblings: the incest test
    except Exception:
        pass
    for cid in (a, b):
        age = ages[cid] if (ages is not None and cid in ages) else age_now(conn, cid, at_date)
        if age is not None and age <= CHILD_CRIME_AGE:
            facts.append("minor")
            break
    return facts


# A crime against a child: intimacy with a soul of this age or under (the
# user, 2026-10-10). The romance fence (contact_engine.romance_barred, under
# 16) still REFUSES every such act; this names the attempt or the deed.
CHILD_CRIME_AGE = 12


def date_of_abs_or_none(minute):
    """The calendar date of an abs minute; None for none / a stamp before
    year 1 (a 0 minute is 'no time', never a date)."""
    if not minute or int(minute) < 1440:
        return None
    try:
        from db.drama_engine import date_of_abs
        return date_of_abs(int(minute))
    except Exception:
        return None


def age_now(conn, cid, at_date=None):
    """A soul's age in whole years today (or on at_date), or None when it
    has no birthday."""
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob",
                   {"c": cid})
        dob = row[0] if row else None
        if not dob:
            return None
        from db.drama_engine import date_of_abs
        g = at_date or date_of_abs(_now(conn))
        return g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The one door: record a deed
# ---------------------------------------------------------------------------

def _fort_of_place(conn, place_id):
    if not place_id:
        return ""
    try:
        from db import crime_actions as ca
        return ca._fort_of_room(conn, place_id) or ""
    except Exception:
        return ""


def county_of_place(conn, place_id):
    """The County a place (a room, a structure, a settlement, a fort, or a
    travel singleton) lies in — routed through the single location_chain
    resolver (CONTAINS climb, self County, estate Hamlet, and active journey
    county for camp / column / deck)."""
    if not place_id:
        return ""
    from db import location_chain
    return location_chain.county_of_location(conn, place_id) or ""


def record(conn, kind, actor_id, *, partner_ids=(), victim_id="",
           subject_ids=(), place_id="", fort_id="", county_id="",
           minute=None, facts=(), text="", origin="play", ongoing=False,
           since_year=0, ref_id="", witnesses=(), deed_id=None,
           crime_key=None, roles=None, beneficiary_ids=(), heir_id="",
           victim_rivals=None, part_of="", forum=None, teach_doers=True,
           also=(), sctx=None):
    """Record one deed and return its id (an existing id when it was already
    recorded — check-before-create). Never raises: a failed record must not
    break the deed itself; it prints and returns None.
    teach_doers=False (deed reactions P1 fix): the doers are NOT taught via
    'did' here - the caller teaches exactly the parties it names, under one
    stance context (life_deeds.mint: never the dead whose death it is, never
    a newborn at its naming). also: extra (cid, role) INVOLVED_IN edges a
    `roles` dict cannot hold (a soul in two roles - a bride who arranged her
    own match), written with the rest BEFORE anyone learns the deed.

    actor_id did it. partner_ids shared it (an intimacy's other half).
    victim_id suffered it. subject_ids are what it is about (a child got of
    it). roles: extra {cid: role} (e.g. a vampire's turner). witnesses: cids
    who SAW it (KNOWS_DEED via 'saw'); the doers know it via 'did'.
    crime_key None = ask law_of; '' = no crime whatever the law says.
    beneficiary_ids GAIN from it (role 'beneficiary'): glad of it, not
    doers - see stake_of / add_beneficiary. When the caller names none,
    GLAD_RULES name them by kind (heir_id: the victim's heir, which only
    death_engine.kill can know, before succession runs).
    part_of: the deed this one is an OCCURRENCE of (an affair's parent -
    affair_of); written with the row, BEFORE any witness learns it, so the
    pieced-together and once-per-affair rules can read it. forum: with an
    explicit crime_key, the forum that crime is heard in (default secular)."""
    try:
        configure(conn)
        if minute is None:
            minute = _now(conn)
        minute = int(minute or 0)
        if not fort_id and place_id:
            fort_id = _fort_of_place(conn, place_id)
        if not county_id and fort_id:
            try:
                from db import justice_engine as je
                county_id = je.county_of(conn, fort_id) or ""
            except Exception:
                county_id = ""
        if not county_id and (place_id or fort_id):
            county_id = county_of_place(conn, place_id or fort_id)
        # An affair begun where no room was named (place_id '') still lies
        # under the law of the lovers' home county - else a strict county's
        # adultery/fornication got crime_key '' for good (review fix 2).
        if not county_id and kind in ("intimacy", "tenderness") and actor_id:
            county_id = _home_county(conn, actor_id) or ""
        facts = [f for f in (facts or ()) if f]
        if crime_key is None:
            crime_key, forum = law_of(conn, kind, facts, county_id,
                                      doers=[actor_id, *partner_ids],
                                      ref_id=ref_id)
        else:
            forum = (forum or "secular") if crime_key else ""
        souls = [actor_id, *partner_ids, victim_id, *subject_ids]
        did = deed_id or live_id(kind, souls, minute, place_id)
        have = _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.place_id, "
                          "d.fort_id, d.county_id, d.part_of", {"id": did})
        if have:
            if sctx is not None:
                for _k in ("fresh_deed", "fresh_deed_id", "known_set"):
                    sctx.pop(_k, None)
            if part_of and not (have[3] or ""):
                conn.execute("MATCH (d:Deed {id: $id}) SET d.part_of = $p",
                             {"id": did, "p": part_of})
            # A converged lane may know WHERE when the first did not (the
            # player's conceive() holds no room; eyeshot's does): fill an
            # empty place, never overwrite a known one — the county's law
            # (C4) reads it.
            if (not have[0] and place_id) or (not have[1] and fort_id) \
                    or (not have[2] and county_id):
                conn.execute(
                    "MATCH (d:Deed {id: $id}) SET d.place_id = $p, "
                    "d.fort_id = $f, d.county_id = $c",
                    {"id": did, "p": have[0] or place_id or "",
                     "f": have[1] or fort_id or "",
                     "c": have[2] or county_id or ""})
                if not have[2] and county_id:
                    _relaw(conn, did, county_id)
            for cid, role in also or ():
                if cid and role:
                    _involve(conn, cid, did, role)    # idempotent
            for w in witnesses or ():
                learn(conn, w, did, "saw", minute, sctx=sctx)
            return did
        conn.execute(
            "CREATE (:Deed {id: $id, kind: $kind, place_id: $place, "
            "fort_id: $fort, county_id: $county, minute: $minute, "
            "since_year: $since, ongoing: $ongoing, crime_key: $crime, "
            "forum: $forum, victim_id: $victim, severity: $sev, "
            "facts: $facts, ref_id: $ref, punishment: '', absolved: false, "
            "absolved_by: '', origin: $origin, text: $text, "
            "since_text: '', end_minute: 0, part_of: $part, "
            "rumour: false, rumour_of: '', rumour_origin: '', "
            "rumour_by: '', trail_data: ''})",
            {"id": did, "kind": kind or "", "place": place_id or "",
             "part": part_of or "",
             "fort": fort_id or "", "county": county_id or "",
             "minute": minute, "since": int(since_year or 0),
             "ongoing": bool(ongoing), "crime": crime_key or "",
             "forum": forum or "", "victim": victim_id or "",
             "sev": int(severity_of(kind, crime_key, ref_id=ref_id, text=text)),
             "facts": ",".join(facts), "ref": ref_id or "",
             "origin": origin or "", "text": text or ""})
        if not beneficiary_ids and kind in GLAD_RULES:
            beneficiary_ids = glad_for(conn, kind, actor_id, victim_id,
                                       heir_id=heir_id,
                                       partner_ids=partner_ids,
                                       victim_rivals=victim_rivals)
        if not beneficiary_ids:
            # deed reactions P1: the catalogue's EXTRA beneficiaries (a
            # separate field - GLAD_RULES stays the legacy seven)
            beneficiary_ids = benefit_for(conn, kind, actor_id, victim_id,
                                          partner_ids=partner_ids,
                                          victim_rivals=victim_rivals)
        involved = [(actor_id, "actor")]
        involved += [(p, "partner") for p in partner_ids or ()]
        if victim_id:
            involved.append((victim_id, "victim"))
        involved += [(s, "subject") for s in subject_ids or ()]
        involved += [(b, "beneficiary") for b in beneficiary_ids or ()
                     if b and b != actor_id and b not in partner_ids]
        # THE HEIR HAS A MOTIVE, NOT A GLAD HEART (Argon W1): he inherits by
        # the death, so he is recorded - a later suspicion can read it - but
        # under his own role, which no glad reader (stake_of, react, the oath
        # rail) counts. A beneficiary edge made a nephew or cousin heir, who
        # is no close kin, warm to his uncle's killer and swear for him.
        if heir_id and "heir" in GLAD_RULES.get(kind or "", ()) \
                and heir_id not in (actor_id, victim_id, *(partner_ids or ())) \
                and heir_id not in [c for c, _r in involved]:
            involved.append((heir_id, "heir"))
        involved += list((roles or {}).items())
        involved += [(c, r) for c, r in (also or ()) if c and r]
        _involve_all(conn, did, involved)
        # Every soul is in the deed BEFORE anyone learns it: a stance (and
        # its echo) reads the whole cast. One stance context for the burst.
        # A world-gen deed recorded now is the forge's past, not news: its
        # doers take no view (rule_stance's backfill).
        if sctx is None:
            sctx = {}
        if origin == "worldgen":
            sctx["backfill"] = True
        sctx["fresh_deed"] = True
        sctx["fresh_deed_id"] = did
        sctx["known_set"] = set()
        sctx.pop("echoed", None)
        for cid, role in involved:
            if teach_doers and role in ("actor", "partner", "turner", "plotter"):
                learn(conn, cid, did, "did", minute, sctx=sctx)
        for w in witnesses or ():
            learn(conn, w, did, "saw", minute, sctx=sctx)
        return did
    except Exception as exc:
        print(f"[deeds] record {kind} skipped: {exc}")
        return None


def _relaw(conn, deed_id, county_id):
    """A deed recorded before its county was known has no crime key: now the
    county is, recompute law_of and SET crime_key, forum and severity. Only
    fills an EMPTY crime key (never rewrites a known one)."""
    try:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind, d.facts, "
                         "d.crime_key, coalesce(d.ref_id, '')", {"d": deed_id})
        if not row or (row[2] or "") or not county_id:
            return False
        facts = [f for f in (row[1] or "").split(",") if f]
        ref = row[3] or ""
        ck, forum = law_of(conn, row[0] or "", facts, county_id, doers=[
            c for c, r in involved(conn, deed_id) if r in ("actor", "partner")],
            ref_id=ref)
        if not ck:
            return False
        conn.execute("MATCH (d:Deed {id: $d}) SET d.crime_key = $c, "
                     "d.forum = $f, d.severity = $s",
                     {"d": deed_id, "c": ck, "f": forum or "",
                      "s": int(severity_of(row[0] or "", ck, ref_id=ref))})
        return True
    except Exception as exc:
        print(f"[deeds] relaw {deed_id} skipped: {exc}")
        return False


def _rows_living(conn, query, var, params):
    """_rows with `{alive}` filled by a filter on `var`'s is_dead. Before
    death_engine.ensure_schema has run (the forge) Character has no is_dead
    column and the binder refuses the query ("Cannot find property is_dead",
    crime-flow A2 item 7): nobody has died yet, so the unfiltered query is
    the same answer."""
    try:
        return _rows(conn, query.replace(
            "{alive}", f"WHERE coalesce({var}.is_dead, false) = false "), params)
    except Exception as exc:
        if "is_dead" not in str(exc):
            raise
        return _rows(conn, query.replace("{alive}", ""), params)


def glad_for(conn, kind, actor_id, victim_id, heir_id="", partner_ids=(),
             victim_rivals=None, rule=None):
    """The souls GLAD_RULES name for a deed of `kind` - never the doers or
    the victim, never the dead, at most GLAD_RIVAL_CAP rivals. victim_rivals:
    a caller that read them before they were severed (death_engine.kill);
    None = read the IS_RIVAL edges now. Reads only; prints and returns what
    it has on a failure (a deed must still record). `rule`: the rule names
    to apply instead of the kind's GLAD_RULES (benefit_for)."""
    out = []
    if rule is None:
        rule = GLAD_RULES.get(kind or "", ())
    skip = {actor_id or "", victim_id or "", *(partner_ids or ())}
    try:
        # 'heir' is NOT glad: record() writes him under the role 'heir'.
        if "victim_rivals" in rule and victim_id:
            rivals = ([(r,) for r in sorted(victim_rivals)]
                      if victim_rivals is not None else _rows_living(
                    conn, "MATCH (r:Character)-[:IS_RIVAL]-(v:Character {id: $v}) "
                          "{alive}RETURN DISTINCT r.id ORDER BY r.id",
                    "r", {"v": victim_id}))
            for (rid,) in rivals:
                if len([c for c in out if c != heir_id]) >= GLAD_RIVAL_CAP:
                    break
                if rid in skip or rid in out:
                    continue
                if _score(conn, rid, victim_id, "OPINION_OF") <= GLAD_RIVAL_OPINION:
                    out.append(rid)
        if "doer_spouse" in rule and actor_id:
            for (sid,) in _rows_living(
                    conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(s:Character) "
                          "{alive}RETURN DISTINCT s.id ORDER BY s.id", "s",
                    {"a": actor_id}):
                if sid not in skip and sid not in out:
                    out.append(sid)
    except Exception as exc:
        print(f"[deeds] glad_for {kind} skipped: {exc}")
    return out


def benefit_for(conn, kind, actor_id, victim_id, partner_ids=(),
                victim_rivals=None):
    """The souls a kind's catalogue `benefit` rules name (deed reactions P1;
    deed_catalog.REACTIONS) - the user's additions beyond GLAD_RULES:
      victim_rivals  as glad_for's rule (the victim's rivals who think ill of
                     him, at most GLAD_RIVAL_CAP); assault: at a small stake
                     (deed_catalog.benefit_weight), lawful_kill: full
      accuser        the accuser of the latest case against the dead (an
                     execution, an outlaw slain): it was his charge
    Never the doers or the victim. Reads only; prints and returns what it
    has on a failure (a deed must still record)."""
    spec = deed_catalog.CATALOG.get(kind or "")
    rules = [r for r, _w in (spec.benefit if spec else ())]
    out = []
    if not rules:
        return out
    skip = {actor_id or "", victim_id or "", *(partner_ids or ())}
    try:
        if "accuser" in rules and victim_id:
            # ASK, DON'T TRY: CaseNode is created lazily (justice_engine);
            # a world without it has no accuser to name.
            if "CaseNode" in {str(r[0]) for r in _rows(
                    conn, "CALL show_tables() RETURN name, type")}:
                row = _one(conn,
                           "MATCH (k:CaseNode) WHERE k.accused_id = $v "
                           "AND coalesce(k.accuser_id, '') <> '' "
                           "RETURN k.accuser_id ORDER BY k.minted_minute DESC, "
                           "k.id LIMIT 1", {"v": victim_id})
                acc = (row[0] if row else "") or ""
                if acc and acc not in skip and _alive(conn, acc):
                    out.append(acc)
        if "victim_rivals" in rules and victim_id:
            for rid in glad_for(conn, "_benefit_rivals", actor_id, victim_id,
                                partner_ids=partner_ids,
                                victim_rivals=victim_rivals,
                                rule=("victim_rivals",)):
                if rid not in skip and rid not in out:
                    out.append(rid)
    except Exception as exc:
        print(f"[deeds] benefit_for {kind} skipped: {exc}")
    return out


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not row[0]


def add_beneficiary(conn, deed_id, cid):
    """`cid` gains from the deed: glad of it, and (witness_choice) never the
    one to press it. A role string on INVOLVED_IN - no schema. Read by
    stake_of / react / witness_choice, the oath rail (justice_engine
    _glad_swears), the audit's support_mod and the council's stakes; minted
    by GLAD_RULES at record time and by supports.note_gift."""
    _involve(conn, cid, deed_id, "beneficiary")


def beneficiaries(conn, deed_id):
    return [c for c, r in involved(conn, deed_id) if r == "beneficiary"]


def _involve_all(conn, deed_id, pairs):
    """_involve for the whole cast of a deed that was JUST created (so it has no INVOLVED_IN yet):
    the same edges in the same order, one statement instead of a read and a write per soul
    (each auto-commit write costs ~2 ms; perf plan 2026-10-25). A (soul, role) listed twice is
    written once, as _involve's own check would have it."""
    seen = set()
    rows = []
    for cid, role in pairs:
        if not cid or (cid, role or "") in seen:
            continue
        seen.add((cid, role or ""))
        rows.append({"c": cid, "role": role or ""})
    if not rows:
        return
    conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.c}), (d:Deed {id: $d}) "
                 "CREATE (c)-[:INVOLVED_IN {role: r.role, text: '', seq: -1}]->(d)",
                 {"rows": rows, "d": deed_id})


def _involve(conn, cid, deed_id, role):
    if not cid:
        return
    have = _rows(conn,
                 "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                 "(d:Deed {id: $d}) RETURN r.role",
                 {"c": cid, "d": deed_id})
    if any((r[0] or "") == role for r in have):
        return
    conn.execute("MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                 "CREATE (c)-[:INVOLVED_IN {role: $role, text: '', "
                 "seq: -1}]->(d)",
                 {"c": cid, "d": deed_id, "role": role or ""})


# Ways of learning a deed that move the heart (react). 'did' (the doers'
# own knowledge) and the world-gen backfill do not.
# cases C5h: what learning that a man was bound over costs the learner's opinion of him
BOUND_REGARD = -4
REACT_VIAS = ("saw", "told", "moot", "confessed", "letter", "evidence",
              "pieced_unknown")
BELIEF_W = {"certain": 100, "believed": 100, "heard": 50, "disbelieved": 0}
_CERTAIN_VIAS = ("did", "saw", "confessed", "worldgen")
# the ways a soul holds a deed WITHOUT knowing its doer (FR11 N13: one list, imported elsewhere)
UNKNOWN_DOER_VIAS = ("saw_unknown", "told_unknown", "pieced_unknown")
# the ways the lord learns a deed in play that a day-one pace-held card must not outlast
_PACE_TOLD_VIAS = ("told", "told_unknown", "moot", "confessed", "evidence", "saw_unknown",
                   "pieced_unknown", "letter")
_SOURCES_CAP = 8
# How strong a road to a known deed is (learn upgrades a weaker via to a
# stronger one): first-hand beats a confession or evidence beats hearsay.
# The *_unknown vias are handled by learn's re-made edge, not ranked here.
_VIA_RANK = {"told": 1, "moot": 1, "letter": 1, "pieced": 1,
             "evidence": 2, "confessed": 3, "saw": 4, "did": 5}


def belief_of(via, belief=""):
    """An explicit belief wins; legacy '' reads as 'certain' for via in
    ('did', 'saw', 'confessed', 'worldgen'), 'heard' for 'pieced_unknown',
    and 'believed' otherwise."""
    if belief:
        return str(belief)
    if (via or "") == "pieced_unknown":
        return "heard"
    return "certain" if (via or "") in _CERTAIN_VIAS else "believed"


def _resolve_hops(conn, via, source="", deed_id="", hops=None):
    v = str(via or "")
    src = str(source or "")
    if v in ("did", "saw"):
        return 0
    if hops is not None:
        return int(hops)
    if src and deed_id and has_word_cols(conn):
        srow = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN r.hops",
                    {"c": src, "d": deed_id})
        return (int(srow[0] or 0) + 1) if srow else 1
    return 1


# C1 / C8: second-hand vias arriving 'heard' for the player; NPC told-lean
_PLAYER_HEARD_VIAS = ("told", "told_unknown", "letter", "moot")
_BELIEF_TRUST = 40
_BELIEF_TRAIT_SHIFT = {"Trusting": -15, "Paranoid": 15, "Cynical": 15}
# the band of trust inside which a trait can change the answer (25 .. 70)
_BELIEF_LEAN_LO = _BELIEF_TRUST + sum(s for s in _BELIEF_TRAIT_SHIFT.values() if s < 0)
_BELIEF_LEAN_HI = _BELIEF_TRUST + sum(s for s in _BELIEF_TRAIT_SHIFT.values() if s > 0)


# The wrongs no court names (a liaison, a secret kept, a duel, an officer's unlawful act).
# deeds_api.WRONG_KINDS is these plus every kind the doom book names.
NON_CRIME_WRONGS = frozenset({
    "intimacy", "tenderness", "self_pleasure", "complicity", "concealment",
    "duel_slaying", "affair_ended", "unjust_arrest", "unlawful_search",
    "defied_summons",
    "witch_craft", "witch_initiation", "witch_patronage", "witch_hex", "witch_coven",
})


def _doubtable(conn, deed_id):
    """Is this a deed the lord weighs for himself: a WRONG (a crime the law names, or one of
    NON_CRIME_WRONGS)? Those arrive undecided when he is told them. Plain news of the realm (a
    death, a birth, a wedding) arrives as it always did - he may still mark it. Judged by the
    deed's KIND only, never by whether it is true: a tale of a theft and a theft answer alike."""
    try:
        d = get(conn, deed_id) or {}
        return bool(d.get("crime_key")) or (d.get("kind") or "") in NON_CRIME_WRONGS
    except Exception:
        return True


def _is_player_fast(conn, cid):
    """Is `cid` the player, WITHOUT a read per telling: the id _player_id_of
    keeps on the connection (confirmed there once per burst). Every telling of
    the daily word spread passes _resolve_word, so a point read here would
    add one query per telling (deed_reaction_probe Q pins the same law)."""
    if not cid:
        return False
    pid = conn.__dict__.get("_sov_player_id")
    if pid and cid != pid:
        return False          # (a stale id after a succession is refreshed by the next record())
    # the id matches the kept one, or none is kept: confirm it (the Player role moves at a
    # succession). The player's own learnings are few; every other soul's cost nothing above.
    return cid == _player_id_of(conn, {})


def _resolve_word(conn, knower, deed_id, via, source="", belief=None,
                  hops=None):
    """-> (source, sources, belief, hops, react_w) for a new learning."""
    src = str(source or "")
    v = str(via or "")
    h = _resolve_hops(conn, v, src, deed_id, hops)
    if belief is not None and str(belief) in BELIEF_W:
        bel = str(belief)
    elif v in ("did", "saw", "confessed"):
        bel = "certain"
    elif v == "pieced_unknown":
        bel = "heard"
    elif v in _PLAYER_HEARD_VIAS and _is_player_fast(conn, knower) \
            and _doubtable(conn, deed_id):
        bel = "heard"
    elif v in ("moot", "letter"):
        bel = "believed"
    elif v == "told" and src:
        thresh = _BELIEF_TRUST
        trust = _score(conn, knower, src, "TRUST_OF")
        # the hearer's nature leans it (user 11-26: "DO the lean"). The traits
        # are read ONLY where they can change the answer (inside the widest
        # shift either way): every telling of the daily word spread passes here
        if _BELIEF_LEAN_LO <= trust < _BELIEF_LEAN_HI:
            traits, _piety, _noble = _traits(conn, knower)
            for t, shift in _BELIEF_TRAIT_SHIFT.items():
                if t in traits:
                    thresh += shift
        bel = "believed" if trust >= thresh else "heard"
    else:
        bel = "believed"
    rw = int(BELIEF_W[bel])
    srcs = src if src else ""
    return src, srcs, bel, int(h), rw


@pass_memo.memo("deeds.cold_inquiries", r"CaseNode\s*\{|(?:CaseNode|_UNLABELED_)\.(?:state|detail|deed_id)\b|DELETE.*CaseNode")
def _cold_inquiry_deeds(conn):
    """Map {deed_id: (case_id, detail)} for every cold inquiry CaseNode (first by k.id)."""
    out = {}
    for cid, did, det in _rows(
            conn,
            "MATCH (k:CaseNode) WHERE k.state = 'inquiry' "
            "AND k.detail CONTAINS 'cold_since' "
            "RETURN k.id, k.deed_id, k.detail ORDER BY k.id"):
        if did and did not in out:
            out[did] = (cid, det)
    return out


def _after_new_learn(conn, knower, deed_id, via, minute, feel, queue, sctx,
                     source):
    if via in _PACE_TOLD_VIAS and minute is not None:
        try:        # R3-P8: what the lord learns IN PLAY is never pace-held (opening_pace / bearer)
            from db import opening_pace
            if opening_pace.active(minute) and _player_in(conn, sctx, knower):
                from db import bearer
                bearer.release_deed(conn, deed_id)
        except Exception as exc:
            print(f"[deeds] pace release for {deed_id} skipped: {exc}")
    if via in ("saw", "evidence", "confessed"):
        if not (sctx and sctx.get("fresh_deed")
                and sctx.get("fresh_deed_id") == deed_id):
            try:        # CASES C8: a new witness / proof / confession on a deed warms its cold inquiry
                # only the lord's own knowing, or a soul of the inquiry's circle (an investigator's
                # report): a private NPC-to-NPC confession or sighting does not warm his case
                cold = _cold_inquiry_deeds(conn).get(deed_id)
                if cold:
                    from db import justice_engine as _je, case_trail as _ct, word as _w
                    if knower == _w._player(conn) or knower in _ct._inquiry_circle(_ct._detail(cold[1])):
                        _je.warm_case(conn, cold[0])
            except Exception as exc:
                print(f"[deeds] cold case not warmed: {exc}")
    if via in ("saw", "saw_unknown", "told_unknown"):
        try:
            _piece_together(conn, knower, deed_id, minute, sctx=sctx)
        except Exception as exc:
            print(f"[deeds] piece {deed_id} skipped: {exc}")
    if feel and via in REACT_VIAS:
        try:
            # feel="esteem": judge the deed by the knower's values ONLY
            # (esteem-flags) - the regard/stake reactions stay as they were
            # for deeds that never moved a heart before.
            rw = (sctx.get("react_w") or {}).get(knower, 100)
            actor_only = knower in (sctx.get("actor_only") or ())
            react(conn, knower, deed_id, via=via,
                  esteem_only=(feel == "esteem"),
                  stance=(sctx.get("written") or {}).get(knower),
                  memo=(sctx.get("memo") or {}).get(knower), sctx=sctx,
                  scale=rw / 100.0, actor_only=actor_only)
        except Exception as exc:
            print(f"[deeds] react {deed_id} skipped: {exc}")
    if queue and via in ("saw", "saw_unknown"):
        try:
            from db import idle_engine
            idle_engine.queue_deed_witness(conn, knower, deed_id, minute)
        except Exception as exc:
            print(f"[deeds] witness queue {deed_id} skipped: {exc}")
    _maybe_record_lord_informed(conn, knower, deed_id, via, minute, source,
                                sctx)


def learn(conn, knower, deed_id, via, minute=None, pressed=False,
          feel=True, queue=True, sctx=None, *,
          source="", belief=None, hops=None, hushed_by="", hush_how=""):
    """knower now knows deed_id (check-then-create: Kuzu has no unique
    rel). Returns True when this is new knowledge — and then, for a way of
    learning in REACT_VIAS, the knower's regard of the doers moves (react).
    feel=False for knowledge that is not news (world-gen's known_to).

    EVERY new KNOWS_DEED takes a STANCE as it is written (deed reactions
    P1: rule_stance, whatever `via` or `feel` - a betrothed bride who learns
    it 'did' has a view too), and the subject's circle may ECHO it (echo).
    `sctx`: a dict a caller teaching many souls the SAME deed shares across
    its calls (life_deeds.know, record): the deed, its cast and the circles
    are read once, not per knower.

    A soul who SAW a deed in the player's own bubble is queued for a witness
    turn (idle_engine.queue_deed_witness - press, tell, confront, leverage or
    silence, deed_witness.resolve); queue=False for a caller that decides the
    choice itself (the overnight roll)."""
    if sctx is None:
        sctx = {}
    new = _learn(conn, knower, deed_id, via, minute, pressed, sctx=sctx,
                 source=source, belief=belief, hops=hops,
                 hushed_by=hushed_by, hush_how=hush_how)
    if not new and via in _PACE_TOLD_VIAS and minute is not None:
        try:        # told again / confessed: a pace-held card goes up all the same (r3 review)
            from db import opening_pace
            if opening_pace.active(minute) and _player_in(conn, sctx, knower):
                from db import bearer
                bearer.release_deed(conn, deed_id)
        except Exception as exc:
            print(f"[deeds] pace release for {deed_id} skipped: {exc}")
    if not new:
        if source:
            if _repeat_learn(conn, knower, deed_id, via, source=source,
                             hops=hops, feel=feel, sctx=sctx):
                _maybe_record_lord_informed(conn, knower, deed_id, via, minute,
                                            source, sctx)
        return False
    _after_new_learn(conn, knower, deed_id, via, minute, feel, queue, sctx,
                     source)
    return True


_PLOT_SECRET_KINDS = ("plot_begun", "conspired", "pledged", "sold_secret")


def _record_plot_informed(conn, deed, informer, recipient, *, minute=None,
                          doers=None, via="told", teach_recipient=True):
    """Mint (and, when `teach_recipient` is True, teach) the 'informed' deed
    when `informer` reports a secret plot deed (`plot_begun` / `conspired` /
    `pledged`) to `recipient`. Uses `plots.record_informed` when the PlotNode
    row exists, falling back to `deeds.record` on standalone deed fixtures."""
    if conn.__dict__.get("_sov_in_record_informed"):
        return None
    plot_id = ((deed or {}).get("ref_id") or "").strip()
    if not plot_id or not informer or not recipient or informer == recipient:
        return None
    m = int(minute if minute is not None else _now(conn))
    learn_via = via if via in ("told", "letter") else "told"
    conn.__dict__["_sov_in_record_informed"] = True
    try:
        inf_id = None
        try:
            from db import plots
            inf_id = plots.record_informed(
                conn, plot_id, informer, recipient,
                minute=m, place_id=deed.get("place_id") or "",
                teach_recipient=bool(teach_recipient and learn_via == "told"),
                reported_deed_id=deed.get("id") or "")
        except TypeError:
            from db import plots
            inf_id = plots.record_informed(
                conn, plot_id, informer, recipient,
                minute=m, place_id=deed.get("place_id") or "")
        except Exception:
            inf_id = None
        if inf_id:
            if teach_recipient and learn_via != "told":
                # a supporter's pledge teaches the pledge, never the ring
                root_did = ("" if deed.get("kind") == "pledged"
                            else f"deed_plot_begun_{plot_id}")
                learn(conn, recipient,
                      root_did if root_did and get(conn, root_did)
                      else deed["id"],
                      learn_via, m, queue=False)
                learn(conn, recipient, inf_id, learn_via, m, queue=False)
            elif teach_recipient and not via_of(conn, recipient, inf_id):
                learn(conn, recipient, inf_id, learn_via, m, queue=False)
            return inf_id
        inv = cast_of(conn, deed)
        kind = deed.get("kind") or ""
        if kind == "pledged":
            # ring compartmentalisation: only the supporter is exposed
            leader_cid = next((c for c, r in inv if r == "actor"), "")
        else:
            leader_cid = (next((c for c, r in inv if r == "actor"), "")
                          or (doers[0] if doers else ""))
        if not leader_cid or leader_cid == informer:
            return None
        all_plotters = [c for c, r in inv
                        if r in ("actor", "partner", "turner", "plotter")]
        for d in doers or ():
            if d and d not in all_plotters:
                all_plotters.append(d)
        co_roles = ({} if kind == "pledged" else
                    {c: "victim" for c in all_plotters
                     if c and c not in (informer, leader_cid)})
        target_cid = deed.get("victim_id") or ""
        bens = ([target_cid]
                if target_cid and target_cid != informer else [])
        inf_id = record(
            conn, "informed", informer,
            victim_id=leader_cid, roles=co_roles,
            beneficiary_ids=bens, ref_id=plot_id,
            place_id=deed.get("place_id") or "",
            fort_id=deed.get("fort_id") or "",
            minute=m, crime_key="",
            deed_id=f"deed_informed_{plot_id}_{informer}")
        if teach_recipient:
            root_did = ("" if kind == "pledged"
                        else f"deed_plot_begun_{plot_id}")
            learn(conn, recipient,
                  root_did if root_did and get(conn, root_did) else deed["id"],
                  learn_via, m, queue=False)
            if inf_id:
                learn(conn, recipient, inf_id, learn_via, m, queue=False)
        return inf_id
    except Exception as exc:
        print(f"[deeds] record_plot_informed {plot_id} skipped: {exc}")
        return None
    finally:
        conn.__dict__.pop("_sov_in_record_informed", None)


def _maybe_record_lord_informed(conn, knower, deed_id, via, minute, source,
                                sctx):
    """Speed-of-Word delivery hook: when a plot report reaches the player
    (walk-up `word._spoken` or letter `word.on_letter_read` ->
    `word._learn_reported_deed`), record and teach the informer's `informed`
    deed AT DELIVERY TIME rather than at `deed_witness._tell` queue time."""
    if conn.__dict__.get("_sov_in_record_informed"):
        return
    if via not in ("told", "letter") or not knower or not deed_id:
        return
    ctx = sctx if isinstance(sctx, dict) else {}
    if not _player_in(conn, ctx, knower):
        return
    deed = (ctx.get("deed")
            if (ctx.get("id") == deed_id and ctx.get("deed"))
            else get(conn, deed_id))
    if (not deed or deed.get("rumour")
            or (deed.get("kind") or "") not in _PLOT_SECRET_KINDS
            or not (deed.get("ref_id") or "").strip()):
        return
    informer = ""
    try:
        # the lord's own seated spymaster reporting his investigate_court find
        # is no third-party informer: no 'informed' deed for it
        for (det_raw,) in _rows(
                conn,
                "MATCH (e:EventNode) "
                "WHERE e.template_key = 'word_spymaster_find' "
                "AND e.detail CONTAINS $d "
                "RETURN e.detail ORDER BY e.abs_minute DESC, e.id DESC LIMIT 5",
                {"d": deed_id}):
            w_sm = json.loads(det_raw or "{}").get("word") or {}
            if w_sm.get("deed_id") != deed_id:
                continue
            # only for the spymaster's OWN find: a third party (a witness, a
            # defecting recruit) who informs the lord first is still recorded
            if (source and source == (w_sm.get("bearer")
                                      or w_sm.get("sender") or "")) \
                    or (not source and w_sm.get("state") == "delivered"):
                return
        for subj, det_raw in _rows(
                conn,
                "MATCH (e:EventNode) "
                "WHERE e.template_key = 'word_deed_report' "
                "AND e.detail CONTAINS $d "
                "RETURN e.subject_id, e.detail "
                "ORDER BY e.abs_minute DESC, e.id DESC LIMIT 5",
                {"d": deed_id}):
            w = (json.loads(det_raw or "{}").get("word") or {})
            if w.get("deed_id") == deed_id and w.get("state") in (
                    "pending", "carrying", "lettered", "delivered"):
                sub0 = ((w.get("subjects") or [""])[0] or "").strip()
                cand = (w.get("bearer") or sub0 or subj
                        or w.get("sender") or "").strip()
                if cand and cand != knower:
                    informer = cand
                    break
    except Exception:
        pass
    if not informer and source and source != knower:
        informer = str(source).strip()
    if not informer or informer == knower:
        return
    if not _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id",
                {"c": informer}):
        return
    _record_plot_informed(conn, deed, informer, knower, minute=minute,
                          via=via, teach_recipient=True)


def _bound_matter(conn, deed, facts):
    """The matter a bound_over deed was bound for ('a theft'): the crime stamped in its own facts
    (crime:<key>, cases C5h), else the case it marks. '' when unread."""
    try:
        import justice_api
        key = next((f[6:] for f in (facts or ()) if str(f).startswith("crime:")), "")
        if not key:
            from db import justice_engine as je
            key = (je.case_of(conn, deed.get("ref_id") or "") or {}).get("crime") or ""
        return justice_api.matter_of(key) if key else ""
    except Exception:
        return ""


def _bound_court(conn, deed, facts=None):
    """' at the shire court' / ' at the church court' / ' at the lord's moot' for a bound_over deed:
    the court of the case it marks (bind_over mints the mark for EVERY charge, moot and church cases
    too - 12-02). The court stamped in the deed's own facts at the binding (court:<c>) first, so a
    withdrawn charge or a later suspect on the same inquiry never rewrites it; the case it marks only
    for a mark minted before the stamp. '' when unread."""
    court = next((str(f)[6:] for f in (facts or deed.get("facts") or ()) if str(f).startswith("court:")), None)
    if court is None:
        try:
            from db import justice_engine as je
            court = (je.case_of(conn, deed.get("ref_id") or "") or {}).get("court") or ""
        except Exception:
            return ""
    return {"shire": " at the shire court", "church": " at the church court",
            "hall": " at the lord's moot"}.get(court, "")


def _repeat_learn(conn, knower, deed_id, via, source="", hops=None,
                  feel=True, sctx=None):
    """On a repeat learning from a new `source`: append to `sources` (cap 8),
    keep `hops = min(old, new)`, raise belief one band if 'heard' (->
    'believed', never lowered), and re-run react for `(new_w - old_w) / 100`
    when the weight changed and `feel` is true."""
    src = str(source or "")
    if not knower or not deed_id or not src or not has_word_cols(conn):
        return False
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                   "(d:Deed {id: $d}) RETURN r.via, r.source, r.sources, "
                   "r.belief, r.hops, r.react_w",
                   {"c": knower, "d": deed_id})
        if not row:
            return False
        old_via = row[0] or ""
        old_src = row[1] or ""
        raw_srcs = row[2] or ""
        raw_bel = row[3] or ""
        old_hops = int(row[4] or 0)
        raw_rw = int(row[5] or 0)
        srcs = [s for s in raw_srcs.split(",") if s]
        if old_src and old_src not in srcs:
            srcs.insert(0, old_src)
        if src in srcs:
            return False
        if len(srcs) < _SOURCES_CAP:
            srcs.append(src)
        new_srcs = ",".join(srcs)
        new_src = old_src or (src if old_via not in ("did", "saw") else "")
        nh = _resolve_hops(conn, via, src, deed_id, hops)
        eff_old_hops = (old_hops if (raw_bel or old_via in ("did", "saw")
                                     or old_hops > 0) else nh)
        best_hops = min(eff_old_hops, nh)
        cur_bel = belief_of(old_via, raw_bel)
        old_w = raw_rw if raw_bel else BELIEF_W.get(cur_bel, 100)
        new_bel = ("believed"
                   if cur_bel == "heard" and not _is_player_fast(conn, knower)
                   else cur_bel)
        new_w = int(BELIEF_W.get(new_bel, old_w))
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "SET r.source = $src, r.sources = $srcs, r.belief = $bel, "
            "r.hops = $hops, r.react_w = $rw",
            {"c": knower, "d": deed_id, "src": new_src, "srcs": new_srcs,
             "bel": new_bel, "hops": int(best_hops), "rw": int(new_w)})
        _rescale_party_move(conn, knower, deed_id, old_w, new_w)
        if new_w != old_w and feel and old_via in REACT_VIAS:
            ctx = sctx if sctx is not None else {}
            react(conn, knower, deed_id, via=old_via,
                  esteem_only=(feel == "esteem"),
                  memo=(ctx.get("memo") or {}).get(knower), sctx=ctx,
                  scale=(new_w - old_w) / 100.0)
        return True
    except Exception as exc:
        print(f"[deeds] repeat learn {deed_id} skipped: {exc}")
        return False


def _piece_together(conn, knower, deed_id, minute=None, sctx=None):
    """A SECOND sighting of the same affair by the same soul (another
    occurrence of the deed's parent) tells them it is going on: the parent is
    learned via 'pieced' - not a reacting via, so the heart does not move
    again. One sighting tells THAT, never since when."""
    deed = sctx.get("deed") if (sctx and sctx.get("id") == deed_id) else None
    if deed is not None:
        parent = (deed.get("part_of") or "")
    else:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.part_of",
                   {"d": deed_id})
        parent = (row[0] if row else "") or ""
    if not parent:
        return False
    if _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                  "(d:Deed {id: $p}) RETURN r.via", {"c": knower, "p": parent}):
        return False
    sib = _rows(conn,
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.part_of = $p AND d.id <> $d "
                "AND r.via IN ['saw', 'saw_unknown'] "
                "RETURN d.id ORDER BY d.id", {"c": knower, "p": parent,
                                              "d": deed_id})
    if not sib:
        return False
    return _learn(conn, knower, parent, "pieced", minute)


def _learn(conn, knower, deed_id, via, minute=None, pressed=False, sctx=None,
           *, source="", belief=None, hops=None, hushed_by="", hush_how=""):
    if not knower or not deed_id:
        return False
    try:
        fresh = bool(sctx and sctx.get("fresh_deed")
                     and sctx.get("fresh_deed_id") == deed_id)
        known_set = sctx.get("known_set") if fresh else None
        if fresh and known_set is not None and knower not in known_set:
            existing = None
        else:
            existing = _one(conn,
                            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                            "(d:Deed {id: $d}) RETURN r.via, r.pressed",
                            {"c": knower, "d": deed_id})
        old_via = ""
        kept_decision = None
        kept_echo = 0
        if existing:
            old_via = existing[0] or ""
            # A soul who only knew the deed happened with an unknown doer
            # ('saw_unknown' / 'told_unknown' - neither in REACT_VIAS; or
            # 'pieced_unknown', which reacted only against the partner)
            # upgrades when later learning who did it, so the stance and
            # reaction land.
            if old_via in ("saw_unknown", "told_unknown",
                           "pieced_unknown") and (via or "") not in (
                    "", "saw_unknown", "told_unknown", "pieced_unknown",
                    "pieced"):
                pressed = bool(pressed or existing[1])
                if has_stance_cols(conn):
                    srow = _one(
                        conn,
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) RETURN r.stance, r.stance_by, "
                        "r.stance_day, r.stance_why",
                        {"c": knower, "d": deed_id})
                    # the echo already taken outlives the re-made edge, or a
                    # second road fires it again (L4643)
                    erow = _one(
                        conn,
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) RETURN coalesce(r.echo_day, 0)",
                        {"c": knower, "d": deed_id})
                    kept_echo = int(erow[0] or 0) if erow else 0
                    if srow and (srow[3] or "") in (
                            "told", "kept_secret", "named", "owned", "denied",
                            "acknowledged", "unacknowledged"):
                        kept_decision = (
                            srow[0] or "",
                            srow[1] or "",
                            int(srow[2] or 0),
                            srow[3] or "",
                        )
                # The lord's own mark, Believed or Disbelieved, outlives the doer
                # being named (belief is his, user 11-26): the edge is re-made
                # below, and only his own eyes or a confession overturn what he
                # decided. An undecided ('heard') one is resolved afresh.
                if (belief is None
                        and (via or "") not in ("did", "saw", "confessed")
                        and has_word_cols(conn)
                        and _is_player_fast(conn, knower)):
                    brow = _one(
                        conn,
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) RETURN r.belief",
                        {"c": knower, "d": deed_id})
                    if brow and (brow[0] or "") in ("believed", "disbelieved"):
                        belief = brow[0]
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: $d}) DELETE r",
                    {"c": knower, "d": deed_id})
            else:
                if pressed:
                    set_pressed(conn, knower, deed_id)
                # A stronger road to a deed already known UPGRADES the edge's
                # via (and source): a 'told' later confessed to, shown the
                # evidence, or seen stays 'told' otherwise, and the hearing's
                # confessed / eyewitness counts never see it (crime-flow A2
                # item 4). Only first-hand ('saw', 'did') settles belief to
                # certain; any other upgrade leaves the knower's own belief.
                new_rank = _VIA_RANK.get(via or "", 0)
                if new_rank > _VIA_RANK.get(old_via, 0) and old_via in _VIA_RANK:
                    conn.execute(
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) SET r.via = $v",
                        {"c": knower, "d": deed_id, "v": via})
                    if has_word_cols(conn):
                        if via in ("saw", "did"):
                            conn.execute(
                                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                                "(d:Deed {id: $d}) SET r.source = $s, "
                                "r.hops = 0, r.belief = 'certain'",
                                {"c": knower, "d": deed_id,
                                 "s": str(source or "")})
                        elif via == "confessed":
                            # FR2 [8]: a confession is first-hand too (_CERTAIN_VIAS): it settles
                            # belief, or a heard/disbelieved row stays trapped (set_belief refuses it)
                            conn.execute(
                                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                                "(d:Deed {id: $d}) SET r.belief = 'certain'",
                                {"c": knower, "d": deed_id})
                            if source:
                                conn.execute(
                                    "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                                    "(d:Deed {id: $d}) SET r.source = $s",
                                    {"c": knower, "d": deed_id, "s": str(source)})
                        elif source:
                            conn.execute(
                                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                                "(d:Deed {id: $d}) SET r.source = $s",
                                {"c": knower, "d": deed_id, "s": str(source)})
                if hushed_by and has_word_cols(conn):
                    # A sacramental seal only binds what was learned IN confession (never retroactively
                    # silencing a priest who witnessed/knew the deed beforehand, or re-sealing a broken seal).
                    _can_seal = True
                    if str(hush_how or "") == "seal":
                        _hr_ex = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                                            "RETURN coalesce(r.hush_how, '')", {"c": knower, "d": deed_id})
                        _cur_hh = str(_hr_ex[0] or "") if _hr_ex else ""
                        if old_via != "confessed" or _cur_hh == "lapsed:seal":
                            _can_seal = False
                    if _can_seal:
                        hm = int(minute if minute is not None else _now(conn))
                        conn.execute(
                            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                            "(d:Deed {id: $d}) SET r.hushed_by = $hb, "
                            "r.hush_day = $hd, r.hush_how = $hh",
                            {"c": knower, "d": deed_id, "hb": str(hushed_by),
                             "hd": max(1, hm // 1440),
                             "hh": str(hush_how or "asked")})
                return False
        m = int(minute if minute is not None else _now(conn))
        ctx = sctx if sctx is not None else {}
        if old_via == "pieced_unknown":
            ctx.setdefault("actor_only", set()).add(knower)
        src, srcs, bel, h, rw = _resolve_word(
            conn, knower, deed_id, via, source=source, belief=belief,
            hops=hops)
        if not has_stance_cols(conn):
            ctx.setdefault("react_w", {})[knower] = rw
            conn.execute(
                "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                "CREATE (c)-[:KNOWS_DEED {via: $via, minute: $m, "
                "pressed: $p}]->(d)",
                {"c": knower, "d": deed_id, "via": via or "", "m": m,
                 "p": bool(pressed)})
            if known_set is not None:
                known_set.add(knower)
            return True
        # THE STANCE IS WRITTEN WITH THE EDGE (deed reactions P1): the rules
        # decider runs now, for every new knower; '' for a doer, the player
        # and the world-gen past. Every column, never NULL (Kuzu law 10).
        stance, why = "", ""
        try:
            _stance_ctx(conn, ctx, deed_id)
            stance, why = rule_stance(conn, knower, via, ctx)
            # A view already taken of the CONTRACT (db/contracts.py) is the
            # view held of the deed it became: the rules decider is not asked
            # twice (its own jitter could land a band away).
            pre = (ctx.get("preset") or {}).get(knower)
            if pre and pre[0]:
                stance, why = pre[0], pre[1] or why
        except Exception as exc:
            print(f"[deeds] stance {deed_id} skipped: {exc}")
            stance, why = "", ""
        if not has_word_cols(conn):
            conn.execute(
                "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                "CREATE (c)-[:KNOWS_DEED {via: $via, minute: $m, "
                "pressed: $p, stance: $st, stance_by: $sb, stance_day: $sd, "
                "stance_why: $sw, echo_day: 0}]->(d)",
                {"c": knower, "d": deed_id, "via": via or "", "m": m,
                 "p": bool(pressed), "st": stance or "",
                 "sb": "rule" if stance else "",
                 "sd": max(1, m // 1440) if stance else 0,
                 "sw": why or ""})
        else:
            hb = str(hushed_by or "")
            hh = str(hush_how or ("asked" if hb else ""))
            hd = max(1, m // 1440) if hb else 0
            conn.execute(
                "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                "CREATE (c)-[:KNOWS_DEED {via: $via, minute: $m, "
                "pressed: $p, stance: $st, stance_by: $sb, stance_day: $sd, "
                "stance_why: $sw, echo_day: 0, source: $src, sources: $srcs, "
                "belief: $bel, hops: $hops, react_w: $rw, hushed_by: $hb, "
                "hush_day: $hd, hush_how: $hh}]->(d)",
                {"c": knower, "d": deed_id, "via": via or "", "m": m,
                 "p": bool(pressed), "st": stance or "",
                 "sb": "rule" if stance else "",
                 "sd": max(1, m // 1440) if stance else 0,
                 "sw": why or "", "src": src, "srcs": srcs,
                 "bel": bel, "hops": int(h), "rw": int(rw),
                 "hb": hb, "hd": hd, "hh": hh})
        if kept_decision is not None:
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                "(d:Deed {id: $d}) SET r.stance = $st, r.stance_by = $sb, "
                "r.stance_day = $sd, r.stance_why = $sw",
                {"c": knower, "d": deed_id, "st": kept_decision[0],
                 "sb": kept_decision[1], "sd": kept_decision[2],
                 "sw": kept_decision[3]})
        if kept_echo:
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                "(d:Deed {id: $d}) SET r.echo_day = $e",
                {"c": knower, "d": deed_id, "e": kept_echo})
        if known_set is not None:
            known_set.add(knower)
        ctx.setdefault("written", {})[knower] = stance
        ctx.setdefault("react_w", {})[knower] = rw
        try:
            _after_stance(conn, knower, stance, m, ctx,
                          fresh_echo=not kept_echo)
        except Exception as exc:
            print(f"[deeds] echo {deed_id} skipped: {exc}")
        try:
            # THE MIND LANE (P2): an enriched knower with a stake in it is
            # asked what it makes of the deed; the rules stance above stands
            # until (unless) the model's answer lands.
            _ask_the_mind(conn, knower, deed_id, via, stance, why, m, ctx)
        except Exception as exc:
            print(f"[deeds] mind request {deed_id} skipped: {exc}")
        return True
    except Exception as exc:
        print(f"[deeds] learn {deed_id} skipped: {exc}")
        return False


def _prefetch_batch_scores(conn, sctx, batch):
    """Bulk-prefetch (batch x cast/subjects) OPINION_OF and bond-subject
    ATTRACTION_TO into sctx['scores'] for _score()."""
    deed = sctx.get("deed") or {}
    inv = sctx.get("inv") or ()
    spec = sctx.get("spec")
    if not deed or not batch:
        return
    subs = _subject_cids(sctx)
    kind = deed.get("kind") or ""
    sc = sctx.setdefault("scores", {})
    targets = list(dict.fromkeys(
        [c for c, _r in inv if c]
        + ([deed["victim_id"]] if deed.get("victim_id") else [])))
    if targets:
        op_from = None
        if (spec and spec.sides == "joy") or kind == "judgement":
            op_from = batch
        elif (spec and spec.weigh in ("bond", "jilt", "office", "rite", "favour")) \
                or any(r == "heir" for _c, r in inv):
            need = set(subs) | {c for c, r in inv if r == "heir"}
            op_from = [c for c in batch if c in need]
        if op_from:
            op_snap = _op_all(conn)
            if op_snap is not None:
                fwd = op_snap[0]
                for a in op_from:
                    for b in targets:
                        sc[("OPINION_OF", a, b)] = fwd.get((a, b), 0)
            else:
                found = {}
                for a, b, val in _rows(
                        conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                              "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                        {"a": op_from, "b": targets}):
                    found.setdefault((a, b), int(val or 0))
                for a in op_from:
                    for b in targets:
                        sc[("OPINION_OF", a, b)] = found.get((a, b), 0)
    if spec and spec.weigh in ("bond", "jilt") and len(subs) >= 2:
        att_from = [c for c in batch if c in subs]
        if att_from:
            att_snap = _attr_all(conn)
            if att_snap is not None:
                for a in att_from:
                    for b in subs:
                        sc[("ATTRACTION_TO", a, b)] = att_snap.get((a, b), 0)
            else:
                found = {}
                for a, b, val in _rows(
                        conn, "MATCH (a:Character)-[r:ATTRACTION_TO]->(b:Character) "
                              "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                        {"a": att_from, "b": subs}):
                    found.setdefault((a, b), int(val or 0))
                for a in att_from:
                    for b in subs:
                        sc[("ATTRACTION_TO", a, b)] = found.get((a, b), 0)


def _emit_bump(conn, ctx, frm, to, table, delta):
    if ctx is not None and "_edge_buf" in ctx:
        ctx["_edge_buf"].append((frm, to, table, int(delta)))
        return
    from db.drama_engine import _bump_edge
    _bump_edge(conn, frm, to, table, delta)


def learn_batch(conn, knowers, deed_id, via, minute=None, pressed=False,
                feel=True, queue=True, sctx=None, *,
                source="", belief=None, hops=None):
    """Batch version of learn() for any deed: splits already-known vs new
    knowers (1 bulk KNOWS_DEED check when not fresh), writes all new edges in
    ONE UNWIND CREATE, prefetches scores, and flushes buffered edge bumps and
    echo_day updates once at the end with exact learn() parity."""
    cids = list(dict.fromkeys(c for c in (knowers or ()) if c))
    if not cids or not deed_id:
        return 0
    if sctx is None:
        sctx = {}
    kw = dict(pressed=pressed, feel=feel, queue=queue, sctx=sctx,
              source=source, belief=belief, hops=hops)
    if len(cids) <= 1:
        return sum(1 for c in cids if learn(conn, c, deed_id, via, minute, **kw))
    fresh = bool(sctx.get("fresh_deed")
                 and sctx.get("fresh_deed_id") == deed_id)
    known_set = sctx.setdefault("known_set", set()) if fresh else None
    if fresh:
        already = [c for c in cids if c in known_set]
        batch = [c for c in cids if c not in known_set]
    else:
        existing = {}
        for cid, ov in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "WHERE c.id IN $ids RETURN c.id, coalesce(r.via, '')",
                {"d": deed_id, "ids": cids}):
            existing.setdefault(cid, ov or "")
        v = via or ""
        new_rank = _VIA_RANK.get(v, 0)
        can_unk_up = v not in ("", "saw_unknown", "told_unknown", "pieced_unknown", "pieced")
        already, batch = [], []
        for c in cids:
            if c not in existing:
                batch.append(c)
            else:
                ov = existing[c]
                if (pressed or source
                        or (ov in ("saw_unknown", "told_unknown", "pieced_unknown") and can_unk_up)
                        or (ov in _VIA_RANK and new_rank > _VIA_RANK[ov])
                        or (v in _PACE_TOLD_VIAS and minute is not None and _player_in(conn, sctx, c))):
                    already.append(c)
    told = sum(1 for c in already if learn(conn, c, deed_id, via, minute, **kw))
    if not batch:
        return told
    own_buf = "_edge_buf" not in sctx
    try:
        m = int(minute if minute is not None else _now(conn))
        has_st, has_wd = has_stance_cols(conn), has_word_cols(conn)
        if has_st:
            _stance_ctx(conn, sctx, deed_id)
            _prefetch_batch_scores(conn, sctx, batch)
        rows, computed, sd_val = [], [], max(1, m // 1440)
        for knower in batch:
            src, srcs, bel, h, rw = _resolve_word(
                conn, knower, deed_id, via, source=source, belief=belief, hops=hops)
            sctx.setdefault("react_w", {})[knower] = rw
            stance, why = "", ""
            if has_st:
                try:
                    stance, why = rule_stance(conn, knower, via, sctx)
                    pre = (sctx.get("preset") or {}).get(knower)
                    if pre and pre[0]:
                        stance, why = pre[0], pre[1] or why
                except Exception as exc:
                    print(f"[deeds] stance {deed_id} skipped: {exc}")
                    stance, why = "", ""
                sctx.setdefault("written", {})[knower] = stance
            computed.append((knower, stance, why))
            row = {"c": str(knower)}
            if has_st:
                row.update(st=str(stance or ""), sb="rule" if stance else "",
                           sd=sd_val if stance else 0, sw=str(why or ""))
                if has_wd:
                    row.update(src=str(src or ""), srcs=str(srcs or ""),
                               bel=str(bel or ""), hops=int(h), rw=int(rw))
            rows.append(row)
        props = "via: $via, minute: $m, pressed: $p"
        if has_st:
            props += (", stance: r.st, stance_by: r.sb, stance_day: r.sd, "
                      "stance_why: r.sw, echo_day: 0")
            if has_wd:
                props += (", source: r.src, sources: r.srcs, belief: r.bel, "
                          "hops: r.hops, react_w: r.rw, hushed_by: '', "
                          "hush_day: 0, hush_how: ''")
        conn.execute(
            f"UNWIND $rows AS r MATCH (c:Character {{id: r.c}}), (d:Deed {{id: $d}}) "
            f"CREATE (c)-[:KNOWS_DEED {{{props}}}]->(d)",
            {"rows": rows, "d": deed_id, "via": str(via or ""),
             "m": m, "p": bool(pressed)})
        if known_set is not None:
            known_set.update(batch)
        if own_buf:
            sctx["_edge_buf"] = []
            sctx["_echo_buf"] = []
        if has_st:
            for knower, stance, why in computed:
                try:
                    _after_stance(conn, knower, stance, m, sctx, fresh_echo=True)
                except Exception as exc:
                    print(f"[deeds] echo {deed_id} skipped: {exc}")
                try:
                    _ask_the_mind(conn, knower, deed_id, via, stance, why, m, sctx)
                except Exception as exc:
                    print(f"[deeds] mind request {deed_id} skipped: {exc}")
            if own_buf and feel and sctx.get("_edge_buf"):
                try:
                    from db.drama_engine import bump_edges_batch
                    bump_edges_batch(conn, sctx["_edge_buf"])
                except Exception as exc:
                    print(f"[deeds] edge batch {deed_id} skipped: {exc}")
                sctx["_edge_buf"] = []
                sctx.pop("scores", None)
        for knower, _stance, _why in computed:
            _after_new_learn(conn, knower, deed_id, via, minute, feel, queue,
                             sctx, source)
            told += 1
        return told
    except Exception as exc:
        print(f"[deeds] learn_batch {deed_id} skipped: {exc}")
        return told
    finally:
        sctx.pop("scores", None)
        if own_buf:
            edge_buf = sctx.pop("_edge_buf", None)
            echo_buf = sctx.pop("_echo_buf", None)
            if edge_buf:
                try:
                    from db.drama_engine import bump_edges_batch
                    bump_edges_batch(conn, edge_buf)
                except Exception as exc:
                    print(f"[deeds] edge batch {deed_id} skipped: {exc}")
            if echo_buf:
                try:
                    erows = [{"c": str(c), "e": int(d)} for c, d in echo_buf]
                    conn.execute(
                        "UNWIND $rows AS r MATCH (c:Character {id: r.c})-[k:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) SET k.echo_day = r.e",
                        {"rows": erows, "d": deed_id})
                except Exception as exc:
                    print(f"[deeds] echo_day batch {deed_id} skipped: {exc}")


def set_belief(conn, knower, deed_id, belief, minute=None, feel=True):
    """Set `belief` and `react_w` on an existing KNOWS_DEED edge and re-run
    react(scale=(new_w - old_w) / 100) when the weight changes and `feel` is
    true. Returns True when the belief or weight changed."""
    if not knower or not deed_id or belief not in BELIEF_W:
        return False
    if not has_word_cols(conn):
        return False
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                   "(d:Deed {id: $d}) RETURN r.via, r.belief, r.react_w",
                   {"c": knower, "d": deed_id})
        if not row:
            return False
        via = row[0] or ""
        raw_bel = row[1] or ""
        cur_bel = belief_of(via, raw_bel)
        old_w = int(row[2] or 0) if raw_bel else BELIEF_W.get(cur_bel, 100)
        new_w = int(BELIEF_W[belief])
        if cur_bel == belief and old_w == new_w and raw_bel == belief:
            return False
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "SET r.belief = $b, r.react_w = $rw",
            {"c": knower, "d": deed_id, "b": str(belief), "rw": new_w})
        _rescale_party_move(conn, knower, deed_id, old_w, new_w)
        if new_w != old_w and feel and via in REACT_VIAS:
            react(conn, knower, deed_id, via=via,
                  esteem_only=(feel == "esteem"),
                  scale=(new_w - old_w) / 100.0)
        return cur_bel != belief or new_w != old_w
    except Exception as exc:
        print(f"[deeds] set_belief {deed_id} skipped: {exc}")
        return False


def via_of(conn, knower, deed_id):
    """How `knower` came to know the deed ('' when they do not)."""
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) RETURN r.via",
               {"c": knower, "d": deed_id})
    return (row[0] if row else "") or ""


def belief_held(conn, knower, deed_id):
    """The belief stored on `knower`'s OWN edge to the deed ('' when they do
    not know it, or on a world without the word columns). One edge, one
    read: the case file asks it for the officer who reported a testimony."""
    if not knower or not deed_id or not has_word_cols(conn):
        return ""
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) RETURN r.belief",
               {"c": knower, "d": deed_id})
    return (row[0] if row else "") or ""


def is_pressed_by(conn, knower, deed_id):
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) RETURN r.pressed",
               {"c": knower, "d": deed_id})
    return bool(row and row[0])


def set_via(conn, knower, deed_id, via):
    """Upgrade how a knower knows a deed (a face seen but not named becomes
    a face SEEN when the hall puts the name to it)."""
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                 "(d:Deed {id: $d}) SET r.via = $v",
                 {"c": knower, "d": deed_id, "v": via})


def set_pressed(conn, knower, deed_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                 "(d:Deed {id: $d}) SET r.pressed = true",
                 {"c": knower, "d": deed_id})


def unpress(conn, knower, deed_id):
    """The knower takes back their press (the lord's Withdraw, 2026-10-12):
    KNOWS_DEED.pressed goes false again, so the deed may be pressed anew."""
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                 "(d:Deed {id: $d}) SET r.pressed = false",
                 {"c": knower, "d": deed_id})


def link_case(conn, case_id, deed_id):
    """CaseNode.deed_id — the case points at its deed (one direction)."""
    if not case_id or not deed_id:
        return
    try:
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.deed_id = $d",
                     {"k": case_id, "d": deed_id})
    except Exception as exc:
        print(f"[deeds] link {case_id} skipped: {exc}")


def set_outcome(conn, deed_id, punishment, absolved=False, absolved_by=""):
    """The doom a deed drew, and whether it absolved it (a paid bot or
    wergild, a pardon, a penance, a term served)."""
    if not deed_id:
        return
    try:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.punishment = $p, "
                     "d.absolved = $a, d.absolved_by = $b",
                     {"d": deed_id, "p": punishment or "",
                      "a": bool(absolved), "b": absolved_by or ""})
    except Exception as exc:
        print(f"[deeds] outcome {deed_id} skipped: {exc}")


# ---------------------------------------------------------------------------
# The lane doors — one call per kind of site, so every caller is one line
# ---------------------------------------------------------------------------

# How a death is recorded, by death_engine.kill's cause. A cause absent here
# (old_age, illness, childbirth, war) is no deed: nobody did it.
DEATH_KINDS = {cause: k for k, sp in deed_catalog.CATALOG.items()
               for cause in sp.death_causes}


def death_id(victim_id):
    """A soul dies once: every lane that records the same killing (the kill
    gate, the catch that saw it, the murder case) converges on this id."""
    return f"deed_death_{victim_id}"


def heard_via(conn, deed_id, knower, via="told", teller=""):
    """THE WORD (user, 10-27: "what if someone is secretly murdered?"): word
    of a DEATH is not word of its KILLER. A death that is a crime with a doer
    (the murder deed IS the death deed - death_id) heard by mouth or letter
    is known as 'told_unknown': he knows she was killed, not by whom (renders
    "someone"; word_spread never retells it; press cannot charge it; no
    stance moves against a killer he cannot name - every reader of
    'saw_unknown' that asks "does he know the doer?" reads it too, and the
    leads say "You were told", never "You saw"). Who did it travels as
    crimes do - a witness, a confession, a look into it, a court.
    HEARSAY OF AN UNKNOWN DOER NEVER NAMES HIM (crime-flow H): any deed heard
    from a `teller` who holds it saw_unknown / told_unknown / pieced_unknown
    is heard 'told_unknown' - the teller cannot give a name he does not have
    (the whodunnit's discoverer bringing word of a theft, opening_crimes).
    Any other deed, or a doer hearing of his own deed: `via` as given."""
    if via not in ("told", "letter") or not deed_id:
        return via
    if str(deed_id).startswith("deed_death_"):
        d = get(conn, deed_id)
        if d and d.get("crime_key"):
            doers = [c for c, r in cast_of(conn, d) if r == "actor"]
            if doers and knower not in doers:
                return "told_unknown"
    if teller and teller != knower and via_of(conn, teller, deed_id) in (
            "saw_unknown", "told_unknown", "pieced_unknown"):
        doers = [c for c, r in cast_of(conn, deed_id) if r in DOER_ROLES]
        if knower not in doers:
            return "told_unknown"
    return via


def record_death(conn, victim_id, cause, killer_id="", place_id="",
                 minute=None, fort_id="", heir_id="", victim_rivals=None):
    """death_engine.kill's door — called AFTER its transaction commits.
    Returns the deed id, or None when the cause is no deed. heir_id and
    victim_rivals: what kill() read BEFORE the death severed them (succession
    moves the titles; death_narrative cuts the IS_RIVAL edges) - glad of the
    death by GLAD_RULES."""
    kind = DEATH_KINDS.get(cause or "")
    if not kind or not victim_id:
        return None
    return record(conn, kind, killer_id or "", victim_id=victim_id,
                  place_id=place_id or "", fort_id=fort_id or "",
                  minute=minute, deed_id=death_id(victim_id),
                  facts=[f"cause:{cause}"], heir_id=heir_id or "",
                  victim_rivals=victim_rivals)


# Intimacy and tenderness converge per (pair, game hour): a consummation,
# the seers who saw it, and the scene that held it are one deed, not three —
# whichever lane knew the room first records it (place is NOT in the id: the
# player's conceive() lane holds no room, eyeshot's does).
def intimacy_id(kind, a, b, place_id, minute):
    hour = int(minute or 0) // 60
    pair = "|".join(sorted((a, b)))
    return f"deed_{kind}_{h(kind + '|' + pair + '|' + str(hour))}"


def occurrence_ids(conn, parent_id):
    """The deeds that are OCCURRENCES of `parent_id` (part_of = it), by id."""
    if not parent_id:
        return []
    return [r[0] for r in _rows(
        conn, "MATCH (d:Deed) WHERE d.part_of = $p RETURN d.id ORDER BY d.id",
        {"p": parent_id})]


def affair_of(conn, a, b, minute=None, place_id="", fort_id="", county_id="",
              mint=True):
    """The OPEN parent of the pair's acts: a deed of kind 'intimacy', still
    `ongoing`, no parent of its own, with both souls in it as actor or
    partner - a world-gen secret between them is such a parent. With none
    open, MINTS one on the first live act (origin 'play', ongoing, minute =
    that act; its crime comes from law_of like any intimacy deed), unless
    mint=False. Returns the parent's id, or None. Past as Deeds D5 (4c):
    every live act is an OCCURRENCE (record_intimacy stamps part_of), so a
    witness of one act knows that act and not the affair (learn: pieced)."""
    if not a or not b or a == b:
        return None
    found = _rows(
        conn, "MATCH (x:Character {id: $a})-[r1:INVOLVED_IN]->(d:Deed)"
              "<-[r2:INVOLVED_IN]-(y:Character {id: $b}) "
              "WHERE d.kind = 'intimacy' AND d.ongoing = true "
              "AND coalesce(d.part_of, '') = '' "
              "AND r1.role IN ['actor', 'partner'] "
              "AND r2.role IN ['actor', 'partner'] "
              "RETURN DISTINCT d.id, d.minute, d.county_id, d.crime_key "
              "ORDER BY d.minute, d.id",
        {"a": a, "b": b})
    if found:
        # An open parent begun with no place has no county and no crime key:
        # the first placed sighting (or the lovers' home county) fills them.
        if not (found[0][2] or "") or not (found[0][3] or ""):
            try:
                record(conn, "intimacy", a, partner_ids=[b],
                       place_id=place_id or "", fort_id=fort_id or "",
                       county_id=county_id or "", deed_id=found[0][0])
                if not (found[0][3] or ""):
                    cty = (_one(conn, "MATCH (d:Deed {id: $d}) RETURN "
                                      "d.county_id", {"d": found[0][0]})
                           or [""])[0] or _home_county(conn, a)
                    _relaw(conn, found[0][0], cty or "")
            except Exception as exc:
                print(f"[deeds] affair relaw skipped: {exc}")
        return found[0][0]
    if not mint:
        return None
    if minute is None:
        minute = _now(conn)
    minute = int(minute or 0)
    pair = "|".join(sorted((a, b)))
    did = f"deed_affair_{h('affair|' + pair + '|' + str(minute // 60))}"
    facts = intimacy_facts(conn, a, b, minute)
    when = date_of_abs_or_none(minute)
    return record(conn, "intimacy", a, partner_ids=[b], place_id=place_id or "",
                  fort_id=fort_id or "", county_id=county_id or "",
                  minute=minute, facts=facts, origin="play", ongoing=True,
                  since_year=when.year if when else 0, deed_id=did)


def record_intimacy(conn, a, b, place_id="", minute=None, kind="intimacy",
                    witnesses=(), fort_id="", consummated=True, night=True):
    """A pair's intimacy (kind 'intimacy': lying together, consummation) or
    tenderness (kind 'tenderness': a KISS only - user, 2026-10-21: an embrace
    or a caress raises eyebrows, no more; its callers gate it). Recorded
    only when the pair is NOT openly bound or the act is otherwise one the
    law or a faith may name (intimacy_facts non-empty): a married couple's
    bed is no deed. Returns the deed id or None.

    Each act is an OCCURRENCE of the pair's affair (affair_of): its part_of is
    the open parent, minted by the first act of 'intimacy' (a kiss joins an
    affair that exists; it never starts one - a kiss is no crime)."""
    if not a or not b:
        return None
    try:
        facts = intimacy_facts(conn, a, b)
    except Exception as exc:
        print(f"[deeds] intimacy facts skipped: {exc}")
        return None
    if not facts:
        return None
    if minute is None:
        minute = _now(conn)
    parent = ""
    try:
        parent = affair_of(conn, a, b, minute=minute, place_id=place_id or "",
                           fort_id=fort_id or "",
                           mint=(kind == "intimacy")) or ""
    except Exception as exc:
        print(f"[deeds] affair of {a} and {b} skipped: {exc}")
    did = record(conn, kind, a, partner_ids=[b], place_id=place_id or "",
                 fort_id=fort_id or "", minute=minute, facts=facts,
                 witnesses=witnesses, part_of=parent,
                 deed_id=intimacy_id(kind, a, b, place_id or "", minute))
    # ONE NIGHT (deed reactions P3, the user's design): a bed between two
    # who hold no lover tie opens the one-night matter - both answer, and
    # only both yes makes lovers (db/contracts.py). Idempotent per pair.
    # BEFORE the adultery law below: the other's answer weighs a married
    # soul who is no Adulterer (contracts.night_wants_more), and the law
    # would make them one by this very bed. `night=False`: a bed whose
    # lover tie is another lane's to make (a drama affair thread's tryst -
    # its culmination binds them) opens no night.
    if did and kind == "intimacy" and consummated and night:
        try:
            from db import contracts
            contracts.on_bed(conn, a, b, did, parent, minute)
        except Exception as exc:
            print(f"[deeds] one-night matter skipped: {exc}")
    # Every intimacy - be intimate or more - leaves its traits (user,
    # 2026-10-30); a kiss is 'tenderness' and leaves none.
    if kind == "intimacy":
        intimacy_traits(conn, a, b)
    return did


def against_nature_exempt_soul(conn, cid):
    """True when this soul's faith (the secret one when it keeps one - what
    it truly holds - else the open one) counts same-sex love no scandal
    (religion_catalog.against_nature_exempt). Never raises."""
    try:
        from db import religion, religion_catalog
        rid = religion.secret_religion_of(conn, cid) or religion.religion_of(conn, cid)[0]
        return religion_catalog.against_nature_exempt(rid)
    except Exception:
        return False


def _exempt_same_sex_deed(conn, knower, deed, inv=None):
    """AGAINST NATURE IS JUDGED BY THE VIEWER (user, 2026-11-04: "A sister
    seeing someone with Against Nature doesn't care. A Catholic does."). True
    when this KNOWER's faith counts same-sex love no scandal AND the deed is
    just that: an intimacy/tenderness between two of one sex (world-gen's
    ref_id "Against Nature", or a live deed whose two doers share a gender).
    Never for adultery (married_other), incest (kin) or a minor: those judge
    for everyone. Never raises."""
    try:
        if (deed.get("kind") or "") not in ("intimacy", "tenderness"):
            return False
        facts = deed.get("facts") or ()
        if any(f in facts for f in ("married_other", "kin", "minor")):
            return False
        if not against_nature_exempt_soul(conn, knower):
            return False
        if str(deed.get("ref_id") or "").strip().casefold() == "against nature":
            return True
        if inv is None:
            inv = involved(conn, deed["id"])
        return _one_sex(conn, [c for c, r in inv if r in ("actor", "partner")])
    except Exception:
        return False


def _one_sex(conn, doers):
    """True when the doers are exactly two souls of one recorded sex (the
    same-sex test _exempt_same_sex_deed and law_of share). Never raises."""
    try:
        doers = list(dict.fromkeys(c for c in doers or () if c))
        if len(doers) != 2:
            return False
        rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender",
                     {"ids": doers})
        sex = {r[0]: str(r[1] or "").strip().lower()[:1] for r in rows}
        return bool(sex.get(doers[0])) and sex.get(doers[0]) == sex.get(doers[1])
    except Exception:
        return False


def _add_hidden(conn, cid, trait):
    """Append one hidden trait (a STRING[] column, never NULL); idempotent."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.hidden_traits", {"c": cid})
    if row is None:
        return
    held = list(row[0] or [])
    if trait in held:
        return
    conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $h",
                 {"c": cid, "h": held + [trait]})


def implied_traits(same_sex, kin, wed_other):
    """THE ONE PAIR-TRAIT TABLE (bugs-1124 P7), for ONE soul of a romance pair:
    Against Nature (the pair is one sex) and Incestuous (close kin) are the
    PAIR's, both souls hold them; Adulterer is the soul's OWN - only a soul wed
    to a THIRD soul (8771c0e5: the unwed partner is not one). Pure; the
    intimacy stamp, the dossier card, the past dealer's binding and the
    world-gen lover pass all read this and nothing else."""
    out = []
    if same_sex:
        out.append("Against Nature")
    if kin:
        out.append("Incestuous")
    if wed_other:
        out.append("Adulterer")
    return out


def _pair_kin(conn, a, b):
    try:
        from db import paternity
        from db.household_generator import _close_kin
        pa = paternity.legal_parents_of(conn, a) | paternity.sired_by(conn, a)
        pb = paternity.legal_parents_of(conn, b) | paternity.sired_by(conn, b)
        return bool(_close_kin(conn, a, b) or a in pb or b in pa or (pa & pb))
    except Exception as exc:
        print(f"[deeds] incest law skipped: {exc}")
        return False


def pair_traits(conn, a, b, wed=None, *, sex=None, kin=None, bound=None):
    """{cid: [traits]} the pair's romance implies PER SOUL (implied_traits).
    `wed` ({cid: bool}) overrides the graph's 'wed to a third soul' (a dated
    reading); an open bond (lovers.openly_bound) is never adultery. Never raises."""
    out = {a: [], b: []}
    if not a or not b or a == b:
        return out
    if sex is None:
        try:
            rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender",
                         {"ids": [a, b]})
            sex = {r[0]: str(r[1] or "").strip().lower()[:1] for r in rows}
        except Exception as exc:
            print(f"[deeds] against-nature law skipped: {exc}")
            sex = {}
    same = bool(sex.get(a)) and sex.get(a) == sex.get(b)
    if kin is None:
        kin = _pair_kin(conn, a, b)
    if bound is None:
        bound = False
        try:
            from db import lovers
            bound = bool(lovers.openly_bound(conn, a, b))
        except Exception as exc:
            print(f"[deeds] adultery law bond check skipped: {exc}")
    for cid, other in ((a, b), (b, a)):
        w = False
        if not bound:
            if wed is not None and cid in wed:
                w = bool(wed[cid])
            else:
                try:
                    w = any(r[0] and r[0] != other for r in _rows(
                        conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) "
                              "RETURN y.id", {"c": cid}))
                except Exception as exc:
                    print(f"[deeds] adultery law skipped for {cid}: {exc}")
        out[cid] = implied_traits(same, kin, w)
    return out


def intimacy_traits(conn, a, b, *, wed=None, sex=None, kin=None, bound=None):
    """THE DEED MAKES THE TRAIT, live (user, 2026-10-30): an intimacy - be
    intimate or more - stamps what pair_traits says each soul holds: BOTH
    Against Nature (one sex) and Incestuous (close kin), and Adulterer only
    on whoever is married to a THIRD soul. The lord too: the trait is the
    record of what he did. Called by record_intimacy, handshake's intimacy
    settles (an UNSEEN be_intimate records no deed, and must still leave its
    mark), off-screen affairs and the world-gen lover pass. Idempotent,
    fail-soft."""
    if not a or not b or a == b:
        return
    for cid, traits in pair_traits(conn, a, b, wed=wed, sex=sex, kin=kin,
                                   bound=bound).items():
        for t in traits:
            _add_hidden(conn, cid, t)


# CaseNode crime -> the deed kind it is (justice_model.CRIMES keys), read off
# KINDS - the ONE table - so a crime added there (C4's housebreaking ->
# 'housebreak') needs no second entry here. The first kind naming a crime
# wins (theft, not cheating).
CASE_KINDS = {sp.crime_key: k for k, sp in deed_catalog.CATALOG.items()
              if sp.case}


def record_case(conn, case_id, crime, accused_id="", victim_id="",
                fort_id="", county_id="", minute=None, deed_id=""):
    """justice_engine.mint_case's door: every case points at a deed. When
    the lane that minted it already recorded the deed, pass deed_id and it
    is only linked; otherwise a deed is recorded from the case's fields."""
    if not case_id:
        return None
    did = deed_id
    if not did:
        # a replayed mint keeps the link the case already has
        row = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
                   {"k": case_id})
        if row and row[0]:
            return row[0]
        kind = CASE_KINDS.get(crime or "", crime or "")
        did = record(conn, kind, accused_id or "", victim_id=victim_id or "",
                     fort_id=fort_id or "", county_id=county_id or "",
                     minute=minute, crime_key=crime or "",
                     deed_id=f"deed_{case_id}")
    if did:
        link_case(conn, case_id, did)
    return did


# How a settled case leaves its deed: the doom spoken, and whether it
# absolved (a pardon; a doom paid in full; a term served is absolved when
# the term ends — the gaol release writes that, not this).
def outcome_of_doom(doom_kind, detail=None):
    detail = detail or {}
    if doom_kind in ("pardon", "pardoned"):
        return True, "pardon"
    if doom_kind in ("penance", "public_penance"):
        # the church's absolution (C6): a penance paid in full answers the
        # wrong in its eyes; what is still owed does not
        if not int(detail.get("owed") or 0):
            return True, "penance"
        return False, ""
    if doom_kind in ("stocks", "flog"):
        # C9: the body has paid for it (a brand does NOT - the mark stays,
        # and so does the wrong; banishment answers nothing, it removes)
        return True, "doom"
    if doom_kind in ("guilty", "guilty_wergild", "bot", "wite", "wergild"):
        owed = int(detail.get("owed") or 0)
        days = int(detail.get("days") or 0)
        if not owed and not days:
            return True, "doom"
    return False, ""


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------

_DEED_COLS = ("d.id, d.kind, d.place_id, d.fort_id, d.county_id, d.minute, "
              "d.since_year, d.ongoing, d.crime_key, d.forum, d.victim_id, "
              "d.severity, d.facts, d.ref_id, d.punishment, d.absolved, "
              "d.absolved_by, d.origin, d.text, d.part_of, "
              "d.rumour, d.rumour_of, d.rumour_origin, d.rumour_by")
_DEED_KEYS = ("id", "kind", "place_id", "fort_id", "county_id", "minute",
              "since_year", "ongoing", "crime_key", "forum", "victim_id",
              "severity", "facts", "ref_id", "punishment", "absolved",
              "absolved_by", "origin", "text", "part_of",
              "rumour", "rumour_of", "rumour_origin", "rumour_by")


def _as_deed(row):
    d = dict(zip(_DEED_KEYS, row))
    d["facts"] = [f for f in (d.get("facts") or "").split(",") if f]
    if "rumour" in d:
        d["rumour"] = bool(d.get("rumour"))
    return d


def get(conn, deed_id):
    row = _one(conn, f"MATCH (d:Deed {{id: $d}}) RETURN {_DEED_COLS}",
               {"d": deed_id})
    return _as_deed(row) if row else None


def deeds_of(conn, cid, roles=None, limit=12, whole=False):
    """Deeds `cid` is involved in, newest first ({..., 'role': role}).
    whole=True leaves out the OCCURRENCES of a larger deed (part_of set): an
    affair's hourly acts would crowd its parent out of any LIMIT.
    limit=None: the whole set (the Deeds window ranks nothing before it
    has them all)."""
    cap = "" if limit is None else f" LIMIT {int(limit)}"
    cut ="WHERE coalesce(d.part_of, '') = '' " if whole else ""
    rows = _rows(conn,
                 f"MATCH (c:Character {{id: $c}})-[r:INVOLVED_IN]->(d:Deed) "
                 f"{cut}RETURN {_DEED_COLS}, r.role "
                 f"ORDER BY d.minute DESC, d.id{cap}",
                 {"c": cid})
    out = []
    for row in rows:
        d = _as_deed(row[:-1])
        d["role"] = row[-1] or ""
        if roles and d["role"] not in roles:
            continue
        out.append(d)
    return out


def known_by(conn, cid, limit=12, include_disbelieved=False):
    """Deeds `cid` knows, newest learned first ({..., 'via', 'pressed',
    'learned', and the knower's stance: 'stance', 'stance_by', 'stance_day',
    'stance_why', 'echo_day' - '' / 0 on a world without them}). Drops rows
    whose belief is 'disbelieved' unless include_disbelieved=True.
    limit=None: the whole set (known_lines ranks them itself - R24: a LIMIT
    by learned minute cut the oldest deeds before the scorer ever saw them)."""
    cap = "" if limit is None else f" LIMIT {int(limit)}"
    st = has_stance_cols(conn)
    wc = has_word_cols(conn)
    # crime-flow H: nobody knows a deed before the minute they learned it (a forge-laid
    # opening crime's finder learns it on the day of finding, not at the forge)
    cut = ("WHERE coalesce(r.belief, '') <> 'disbelieved' AND coalesce(r.minute, 0) <= $now "
           if (wc and not include_disbelieved) else "WHERE coalesce(r.minute, 0) <= $now ")
    extra = (", r.stance, r.stance_by, r.stance_day, r.stance_why, r.echo_day"
             if st else "")
    rows = _rows(conn,
                 f"MATCH (c:Character {{id: $c}})-[r:KNOWS_DEED]->(d:Deed) "
                 f"{cut}RETURN {_DEED_COLS}, r.via, r.pressed, r.minute{extra} "
                 f"ORDER BY r.minute DESC, d.id{cap}",
                 {"c": cid, "now": int(_now(conn) or 0) or 10 ** 12})
    n = len(_DEED_KEYS)
    out = []
    for row in rows:
        d = _as_deed(row[:n])
        d["via"], d["pressed"], d["learned"] = row[n] or "", bool(row[n + 1]), \
            int(row[n + 2] or 0)
        tail = row[n + 3:] if st else ("", "", 0, "", 0)
        d["stance"], d["stance_by"] = tail[0] or "", tail[1] or ""
        d["stance_day"], d["stance_why"] = int(tail[2] or 0), tail[3] or ""
        d["echo_day"] = int(tail[4] or 0)
        out.append(d)
    return out


# INFAMY (Crimes & Punishment C9) - a READ, never a stored column: the sum of
# the severity of the shameful deeds the VIEWER knows the DOER did and no
# court or mercy has absolved. What one soul thinks of another is exactly what
# that soul has heard; the same doer is notorious to one and unknown to
# another.
INFAMY_TALKED = 1        # at least this: "talked of"
INFAMY_ILL_REPUTE = 4    # "of ill repute"
INFAMY_NOTORIOUS = 9     # "notorious"


# A deed the viewer holds with an UNKNOWN doer (seen or told of, no one named, not pressed) adds to
# NOBODY's repute: counting it would raise the true doer's word in the dossier and the book before
# the viewer knows it was him (deeds book, Neon 11-26). The rule deeds_api._shown_cast keeps.
_INFAMY_KNOWN_DOER = ("AND NOT (k.via IN ['saw_unknown', 'told_unknown', 'pieced_unknown'] "
                      "AND coalesce(k.pressed, false) = false) ")


def infamy(conn, viewer, doer):
    """Sum of severity over the unabsolved shameful deeds `viewer` knows of
    `doer` (as an actor or partner, including believed/heard rumours via
    ALLEGED_IN). 0 for a soul's view of itself."""
    if not viewer or not doer or viewer == doer:
        return 0
    wc = has_word_cols(conn)
    b_cut = "AND coalesce(k.belief, '') <> 'disbelieved' " if wc else ""
    rows = _rows(
        conn,
        f"MATCH (v:Character {{id: $v}})-[k:KNOWS_DEED]->(d:Deed)"
        f"<-[r:INVOLVED_IN]-(x:Character {{id: $x}}) "
        f"WHERE r.role IN ['actor', 'partner'] "
        f"AND NOT (r.role = 'partner' AND d.kind = 'pledged') "
        f"AND coalesce(d.absolved, false) = false {b_cut}{_INFAMY_KNOWN_DOER}"
        f"RETURN DISTINCT {_DEED_COLS}, k.via, " + ("coalesce(k.belief, '')" if wc else "''")
        + " ORDER BY d.id",
        {"v": viewer, "x": doer})
    n = len(_DEED_KEYS)
    by_id, bel = {}, {}
    for row in rows:
        by_id[row[0]] = _as_deed(row[:n])
        bel[row[0]] = belief_of(row[n] or "", row[n + 1] or "")
    if wc and has_alleged_in(conn):
        for row in _rows(
                conn,
                f"MATCH (v:Character {{id: $v}})-[k:KNOWS_DEED]->(d:Deed)"
                f"<-[r:ALLEGED_IN]-(x:Character {{id: $x}}) "
                f"WHERE r.role IN ['actor', 'partner'] "
                f"AND NOT (r.role = 'partner' AND d.kind = 'pledged') "
                f"AND coalesce(d.absolved, false) = false "
                f"AND coalesce(k.belief, '') <> 'disbelieved' {_INFAMY_KNOWN_DOER}"
                f"RETURN DISTINCT {_DEED_COLS}, k.via, coalesce(k.belief, '') ORDER BY d.id",
                {"v": viewer, "x": doer}):
            if row[0] not in by_id:
                by_id[row[0]] = _as_deed(row[:n])
                bel[row[0]] = belief_of(row[n] or "", row[n + 1] or "")
    firm, heard = 0, 0
    standing = _infamy_standing(conn, [i for i, b in bel.items() if b not in ("certain", "believed")],
                                viewer=viewer, doer=doer)
    for did, deed in by_id.items():
        if is_shameful(deed):
            sev = max(0, int(deed.get("severity") or 0))
            if bel.get(did) in ("certain", "believed") or punished(deed) or did in standing:
                firm += sev
            else:
                heard += sev
    return infamy_blend(firm, heard)


def infamy_blend(firm, heard):
    """crime-flow C1 (Q3): a merely heard claim may make a soul "talked of", never "of ill repute"
    or "notorious" - only what the knower believes, a court ruled, or a standing charge counts past
    that band. Shared with deeds_api._infamy_totals."""
    return max(int(firm), min(int(firm) + int(heard), INFAMY_ILL_REPUTE - 1)) if heard else int(firm)


# an acquittal is a doom that clears: it never makes a heard claim firm (FR2 [10];
# justice_engine.ACQUITTAL_KINDS, plus "" = no doom)
_NOT_PUNISHED = ("", "acquitted", "acquitted_by_oath", "ordeal_clean")


def punished(deed):
    """A doom that stands against the doer (not an acquittal)."""
    return str((deed or {}).get("punishment") or "") not in _NOT_PUNISHED


def _infamy_standing(conn, deed_ids, viewer="", doer="", pairs=False):
    """The deeds among `deed_ids` a court ruled AGAINST (a doom, not an acquittal, stands on its case)
    or a charge stands on (accused / bound over / tried). Public law, not the hidden truth. FR2 [10]:
    a case counts only against its own accused (`doer`, when given; `pairs=True` -> {(deed, accused)}),
    and when `viewer` is the player only a case justice_api.case_view lets him see. Fail-soft: empty."""
    if not deed_ids:
        return set()
    out = set()
    try:
        is_player = None            # read lazily: only a row that counts needs it
        for kid, did, acc, state, det in _rows(
                conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $ids AND (k.state IN "
                      "['accused', 'bound_over', 'tried'] OR k.detail CONTAINS '\"doom\"') "
                      "RETURN k.id, k.deed_id, coalesce(k.accused_id, ''), k.state, "
                      "coalesce(k.detail, '') ORDER BY k.id", {"ids": sorted(deed_ids)}):
            if doer and acc != doer:
                continue
            if state not in ("accused", "bound_over", "tried"):
                try:
                    kind = ((json.loads(det) if det else {}).get("doom") or {}).get("kind") or ""
                except Exception:
                    kind = ""
                if not kind or kind in _NOT_PUNISHED:
                    continue
            if is_player is None:
                is_player = bool(viewer) and bool(_rows(
                    conn, "MATCH (c:Character {id: $c}) WHERE 'Player' IN c.roles RETURN c.id",
                    {"c": viewer}))
            if is_player:
                import justice_api
                from db import justice_engine as je
                _v, hidden = justice_api.case_view(conn, viewer, je.case_of(conn, kid))
                if hidden:
                    continue
            out.add((did, acc) if pairs else did)
        return out
    except Exception as exc:
        print(f"[deeds] infamy standing skipped: {exc}")
        return set()


def infamy_word(score):
    """The score as a word: '' (none), talked of, of ill repute, notorious."""
    score = int(score or 0)
    if score >= INFAMY_NOTORIOUS:
        return "notorious"
    if score >= INFAMY_ILL_REPUTE:
        return "of ill repute"
    if score >= INFAMY_TALKED:
        return "talked of"
    return ""


def infamy_word_of(conn, viewer, doer):
    return infamy_word(infamy(conn, viewer, doer))


def involved_bulk(conn, deed_ids):
    """{deed_id: involved(conn, deed_id)} in ONE query (same order: by role
    then id). Every id is a key, an empty list when nobody is in it."""
    ids = sorted({d for d in deed_ids if d})
    out = {d: [] for d in ids}
    if ids:
        for did, cid, role in _rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                      "WHERE d.id IN $d RETURN d.id, c.id, r.role "
                      "ORDER BY d.id, r.role, c.id", {"d": ids}):
            out[did].append((cid, role or ""))
    return out


# Pass memo (db/pass_memo.py): a deed's cast changes only by a write naming INVOLVED_IN or the
# edge's role, so the cast is read once between writes. (List of immutable pairs: the memo
# hands each caller its own list.)
@pass_memo.memo("deeds.involved", r"INVOLVED_IN|\brole\b")
def involved(conn, deed_id):
    """[(cid, role)] for a deed, by role then id."""
    return [(r[0], r[1] or "") for r in _rows(
        conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
              "RETURN c.id, r.role ORDER BY r.role, c.id", {"d": deed_id})]


def cast_bulk(conn, deed_ids):
    """{deed_id: cast_of(conn, deed_id)} in at most TWO queries (same order:
    by role then id). Reads ALLEGED_IN when a deed's `rumour` is true,
    INVOLVED_IN otherwise. Every id is a key, an empty list when nobody is in
    it."""
    ids = sorted({(d.get("id") if isinstance(d, dict) else d)
                  for d in deed_ids if d})
    ids = [d for d in ids if d]
    if not has_word_cols(conn):
        return involved_bulk(conn, ids)
    out = {d: [] for d in ids}
    if not ids:
        return out
    for did, cid, role in _rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.id IN $d AND coalesce(d.rumour, false) = false "
                  "RETURN d.id, c.id, r.role "
                  "ORDER BY d.id, r.role, c.id", {"d": ids}):
        out[did].append((cid, role or ""))
    if has_alleged_in(conn):
        for did, cid, role in _rows(
                conn, "MATCH (c:Character)-[r:ALLEGED_IN]->(d:Deed) "
                      "WHERE d.id IN $d AND coalesce(d.rumour, false) = true "
                      "RETURN d.id, c.id, r.role "
                      "ORDER BY d.id, r.role, c.id", {"d": ids}):
            out[did].append((cid, role or ""))
    return out


def cast_of(conn, deed_or_id):
    """[(cid, role)] for a deed, by role then id: reads ALLEGED_IN when the
    deed's `rumour` is true, INVOLVED_IN otherwise."""
    if isinstance(deed_or_id, dict):
        did = deed_or_id.get("id") or ""
        if not did:
            return []
        if "rumour" in deed_or_id:
            is_rumour = bool(deed_or_id.get("rumour"))
        elif has_word_cols(conn):
            row = _one(conn, "MATCH (d:Deed {id: $d}) "
                             "RETURN coalesce(d.rumour, false)", {"d": did})
            is_rumour = bool(row and row[0])
        else:
            is_rumour = False
    else:
        did = deed_or_id or ""
        if not did:
            return []
        if has_word_cols(conn):
            row = _one(conn, "MATCH (d:Deed {id: $d}) "
                             "RETURN coalesce(d.rumour, false)", {"d": did})
            is_rumour = bool(row and row[0])
        else:
            is_rumour = False
    if is_rumour:
        if not has_alleged_in(conn):
            return []
        return [(r[0], r[1] or "") for r in _rows(
            conn, "MATCH (c:Character)-[r:ALLEGED_IN]->(d:Deed {id: $d}) "
                  "RETURN c.id, r.role ORDER BY r.role, c.id", {"d": did})]
    return involved(conn, did)


def knowers(conn, deed_id):
    """[(cid, via, pressed)] — everyone who knows the deed, doers included."""
    return [(r[0], r[1] or "", bool(r[2])) for r in _rows(
        conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
              "RETURN DISTINCT c.id, r.via, r.pressed ORDER BY c.id",
        {"d": deed_id})]


def _merge_knowers(rows_by_cid, extra):
    """Fold knower rows (cid, via, pressed) into {cid: row}; a 'moot' row
    wins (a court's reading makes the deed public whoever else knows)."""
    for cid, via, pressed in extra:
        old = rows_by_cid.get(cid)
        if old is None or (via == "moot" and old[1] != "moot"):
            rows_by_cid[cid] = (cid, via, pressed)
    return rows_by_cid


def knowers_all(conn, deed_id, stances=False):
    """knowers() of the deed UNION the knowers of its occurrences (D5 4c): a
    liaison seen by six is no secret, though each knower may only SAY what
    they themselves know (known_by / KNOWS_DEED stay per deed).
    stances=True (deed reactions P1): the same souls as dicts {cid, via,
    pressed, stance, stance_by, stance_day, stance_why, echo_day} - the stance
    each holds on THIS deed ('' for one who knows only an occurrence). The
    default stays the (cid, via, pressed) tuples every reader unpacks."""
    if stances:
        rows = knowers_all(conn, deed_id)
        held = {}
        if has_stance_cols(conn):
            for r in _rows(conn,
                           "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                           "RETURN c.id, r.stance, r.stance_by, r.stance_day, "
                           "r.stance_why, r.echo_day ORDER BY c.id",
                           {"d": deed_id}):
                held.setdefault(r[0], r[1:])
        out = []
        for cid, via, pressed in rows:
            s = held.get(cid) or ("", "", 0, "", 0)
            out.append({"cid": cid, "via": via, "pressed": pressed,
                        "stance": s[0] or "", "stance_by": s[1] or "",
                        "stance_day": int(s[2] or 0), "stance_why": s[3] or "",
                        "echo_day": int(s[4] or 0)})
        return out
    merged = _merge_knowers({}, knowers(conn, deed_id))
    occ = occurrence_ids(conn, deed_id)
    if occ:
        merged = _merge_knowers(merged, [
            (r[0], r[1] or "", bool(r[2])) for r in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.id IN $d RETURN DISTINCT c.id, r.via, "
                      "r.pressed ORDER BY c.id", {"d": occ})])
    return sorted(merged.values())


def seen_by(conn, deed_id):
    """Who SAW it — the caught know who saw them (unless unseen)."""
    return [c for c, via, _p in knowers(conn, deed_id) if via == "saw"]


def is_shameful(deed):
    fam = KINDS.get(deed.get("kind") or "", ("", ""))[0]
    if deed.get("crime_key"):
        return True
    if deed.get("origin") == "worldgen":
        return True                       # dealt AS a secret
    if fam in SHAME_FAMILIES and deed.get("kind") not in ("lawful_kill",
                                                          "duel_slaying"):
        return True
    facts = deed.get("facts") or []
    if any(f in facts for f in ("married_other", "kin", "minor")):
        return True
    # unwed alone shames a full intimacy (fornication, to the strict faiths),
    # never a kiss
    return "unwed" in facts and deed.get("kind") == "intimacy"


def little_known(inside, knower_rows):
    """THE rule for 'few know it': not read out at a court (a 'moot'
    knower makes it public), and no more than SECRET_MAX_KNOWERS souls
    outside the deed know it. inside: the involved cids; knower_rows:
    [(cid, via, pressed)]. One rule, used by is_secret and entries_bulk."""
    outside = 0
    for cid, via, _p in knower_rows:
        if via == "moot":
            return False
        if cid not in inside:
            outside += 1
    return outside <= SECRET_MAX_KNOWERS


def is_secret(conn, deed):
    """Shameful, not read out at a court, and known to few outside it."""
    if not deed or blameless(deed) or not is_shameful(deed):
        return False
    inside = {c for c, _r in cast_of(conn, deed)}
    return little_known(inside, knowers_all(conn, deed["id"]))


# ---------------------------------------------------------------------------
# Secrets: the deeds a soul keeps hidden, in secret_store's entry shape
# ---------------------------------------------------------------------------
# secret_store is the API every reader uses; these two functions are what its
# graph doors (read / write) stand on. An entry is
#   {text, kind, with, since, known_to, deed_id}
# where `kind` is the secret's TOKEN (a hidden trait verbatim, a domain key, a
# faith id — the field truth_of compares), stored on the deed as ref_id.

# Secret tokens whose deed is a pair's intimacy (the partner rides `with`).
PAIR_TOKENS = ("Adulterer", "Incestuous", "Against Nature", "Secret Child")


def _secret_deed_id(cid, entry, seq):
    tok = entry.get("kind") or ""
    other = entry.get("with") or ""
    if other and tok:
        return f"deed_wg_{h(f'{tok}|{chr(124).join(sorted((cid, other)))}')}"
    if tok:
        return f"deed_wg_{h(f'{tok}|{cid}')}"
    text = entry.get("text") or ""
    return f"deed_wg_{h(cid + '|' + str(seq) + '|' + text)}"


def entries_of(conn, cid):
    """A soul's secrets as secret_store entries, in the soul's own order.

    1. Every deed the soul holds its OWN SENTENCE about (INVOLVED_IN.text —
       world-gen's secrets, a lover's child, a hidden faith), by seq.
    2. Then every deed done in PLAY that is a secret of theirs (is_secret)
       and has no sentence of theirs: its line is rendered from the deed's
       fields (render_secret) — no model call per deed. A world-gen deed is
       held only by the souls dealt a sentence of it (a partner named by one
       side only holds no secret; the opening hook's skip depends on it).

    ONE implementation: this is entries_bulk for a single soul, so the
    many-soul reader (fetch_characters) and the one-soul reader can never
    disagree."""
    return entries_bulk(conn, [cid]).get(cid, [])


def _other_party(conn, deed_id, cid):
    for other, role in involved(conn, deed_id):
        if other != cid and role in ("actor", "partner"):
            return other
    return None


def _told(conn, deed_id, cid):
    """Who ELSE knows it — every knower outside the deed's doers."""
    inside = {c for c, r in involved(conn, deed_id) if r in ("actor",
                                                             "partner")}
    return [c for c, _via, _p in knowers_all(conn, deed_id)
            if c != cid and c not in inside]


# The world's first morning (1066-01-01): a world-gen secret is older than it.
WORLD_START_ORD = datetime.date(1066, 1, 1).toordinal()


def gen_deed_minute(deed_id, year=0):
    """A real abs minute for a world-gen secret (R29): Jan 1 of `year` plus a
    deterministic offset by the deed id's hash, never at or after the world's
    start; with no year, a year before the start. (A 0 minute is 'no time' -
    every date word and the age math treat it as nothing.)"""
    y = int(year or 0)
    if y <= 0 or y >= 1066:
        y = 1065
    try:
        import datetime
        base = datetime.date(y, 1, 1).toordinal() * 1440
    except Exception:
        base = (WORLD_START_ORD - 365) * 1440
    off = zlib.crc32(str(deed_id).encode()) % (365 * 1440)
    return min(base + off, WORLD_START_ORD * 1440 - 1)


_AGO_WORDS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
              "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
              "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
              "nineteen": 19, "twenty": 20}
_AGO_RX = re.compile(r"\b(a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
                     r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
                     r"eighteen|nineteen|twenty|\d{1,2})\s+(?:years?|summers?|"
                     r"winters?)\s+ago\b", re.I)


def _year_from_text(text):
    """The year a world-gen secret's own words put it in ("three years ago" ->
    1063), or 0. A yearless entry was given a stand-in day in 1065, so the
    Deeds tab dated "I broke the good crock three years ago" to 4 March 1065
    (bug inbox 10-20). The words are the only witness to when it was."""
    m = _AGO_RX.search(text or "")
    if not m:
        return 0
    w = m.group(1).lower()
    n = int(w) if w.isdigit() else _AGO_WORDS.get("a" if w == "an" else w, 0)
    return 1066 - n if 0 < n < 60 else 0


def write_entries(conn, cid, entries, origin="worldgen"):
    """Replace the soul's OWN sentences about its secrets with `entries` (the
    secret_store.write contract). Each entry becomes (or updates) a deed and
    this soul's INVOLVED_IN sentence + place in the list; an entry the soul
    no longer holds loses this soul's sentence (and the deed itself, when it
    was world-gen's and nobody else holds words about it). Deeds done in play
    (no sentence) are never touched by a rewrite — the lover-child erasure
    trap (PRESERVED_KINDS) cannot happen to them. Returns entries written."""
    configure(conn)
    keep = set()
    n = 0
    for seq, e in enumerate(entries or []):
        text = str(e.get("text") or "").strip()
        if not text:
            continue
        did = e.get("deed_id") or ""
        existing = get(conn, did) if did else None
        if existing and existing.get("origin") not in ("worldgen", "told") \
                and not _one(conn,
                             "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                             "(d:Deed {id: $d}) WHERE r.text <> '' "
                             "RETURN d.id", {"c": cid, "d": did}):
            # a play deed rendered by entries_of, handed back unchanged
            keep.add(did)
            continue
        if not did:
            did = _secret_deed_id(cid, e, seq)
        tok = e.get("kind") or ""
        other = e.get("with") or ""
        kind = "intimacy" if tok in PAIR_TOKENS and other else "concealment"
        facts = []
        since = str(e.get("since") or "")
        year = int(since) if since.isdigit() else _year_from_text(text)
        gen_minute = gen_deed_minute(did, year)
        # A PAST DEED DEALT AT THE FORGE (db/past_dealer, drama arcs Stage S):
        # the entry names its own kind (an ended `intimacy`, a theft, a
        # poisoning...), its victim, its minute and when it ended, and the
        # marriage years married_other is read from. Every other entry
        # (no `past`) takes exactly the path below as before.
        past = e.get("past") if isinstance(e.get("past"), dict) else None
        victim = ""
        if past:
            kind = str(past.get("deed") or kind)
            victim = str(past.get("victim") or "")
            try:
                gen_minute = int(past.get("minute") or gen_minute)
            except Exception:
                pass
            # The deed's year is its own minute's (a conceiving night falls
            # the year before a winter birth; `since` stays the entry's).
            _pd = date_of_abs_or_none(gen_minute)
            if _pd is not None:
                year = _pd.year
        if kind == "intimacy":
            try:
                facts = intimacy_facts(
                    conn, cid, other, minute=gen_minute,
                    spans=(past.get("spans") or {}) if past else None)
            except Exception:
                facts = []
            if tok == "Incestuous" and "kin" not in facts:
                facts.append("kin")
        # An intimacy secret is the PARENT of any live act between the pair
        # (affair_of): it takes its crime from law_of like every intimacy deed
        # (D5 R14), so a pressed affair has something to press. Every other
        # concealment stays '' (no crime whatever the law says).
        gen_county = ""
        _vamp_tok = str(tok or "").strip().casefold() in ("vampire", "witch")
        if kind == "intimacy" or _vamp_tok:
            try:
                gen_county = _home_county(conn, cid)
            except Exception:
                gen_county = ""
        if past:
            # Origin stays the caller's 'worldgen' (Argon B4: entries_bulk
            # reads a non-worldgen shameful deed as an in-play secret). A
            # past deed is not ongoing; its crime is the law's (law_of), as
            # an intimacy secret's is, so a pressed one has something to press.
            record(conn, kind, cid, partner_ids=[other] if other else (),
                   victim_id=victim, facts=facts, origin=origin,
                   ongoing=False, since_year=year, ref_id=tok, deed_id=did,
                   minute=gen_minute, county_id=gen_county, crime_key=None)
            try:
                _end = int(past.get("end_minute") or 0)
            except Exception:
                _end = 0
            if _end > gen_minute:
                conn.execute("MATCH (d:Deed {id: $d}) SET d.end_minute = $e",
                             {"d": did, "e": _end})
        else:
            record(conn, kind, cid, partner_ids=[other] if other else (),
                   facts=facts, origin=origin, ongoing=True, since_year=year,
                   ref_id=tok, deed_id=did, minute=gen_minute,
                   county_id=gen_county,
                   crime_key=None if (kind == "intimacy" or _vamp_tok) else "")
        if since:
            conn.execute("MATCH (d:Deed {id: $d}) SET d.since_text = $s",
                         {"d": did, "s": since})
        _set_words(conn, cid, did, text, seq)
        for k in e.get("known_to") or ():
            # the secret's dealt knowers are its past, not news: no view
            # (rule_stance's backfill) - one who learns it IN PLAY does take one
            learn(conn, k, did, "told", gen_minute, feel=False,
                  sctx={"backfill": True})
        keep.add(did)
        n += 1
    # entries the soul no longer holds: drop its words (and an orphaned
    # world-gen deed)
    for row in _rows(conn,
                     "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                     "WHERE r.text <> '' RETURN d.id, d.origin, "
                     "coalesce(d.ongoing, false) ORDER BY d.id",
                     {"c": cid}):
        did, org, live = row[0], row[1], bool(row[2])
        if did in keep:
            continue
        conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                     "(d:Deed {id: $d}) SET r.text = '', r.seq = -1",
                     {"c": cid, "d": did})
        # ONLY THE SYNTHETIC SECRET DEEDS GO (Argon finding 13). The entry
        # path above records every plain secret (a concealment, a live
        # affair) ongoing = true; a deed of the RECORDED PAST — the forge's
        # dealt affair, night, theft or killing (`past` entries, recorded
        # ongoing = false), a conceiving night, an affair closed in play
        # (life_deeds.close_affair) — has ended, and stays in the graph
        # though nobody holds words about it any more.
        if org == "worldgen" and live:
            still = _one(conn,
                         "MATCH (x:Character)-[r:INVOLVED_IN]->"
                         "(d:Deed {id: $d}) WHERE r.text <> '' RETURN x.id",
                         {"d": did})
            if not still:
                conn.execute("MATCH (d:Deed {id: $d}) DETACH DELETE d",
                             {"d": did})
    return n


def _home_county(conn, cid):
    """The county a soul lives in (their bed's room, else where they stand),
    or '' - the law a world-gen secret is judged under."""
    # NEVER RAISES. record() calls this for every intimacy with no named room,
    # and at WORLD-GEN the SLEEPS_AT table does not exist yet (the household
    # pass creates it later): an uncaught Binder error here made record()
    # skip the deed, so every gen-time secret (a lover's child, the dealt
    # Incestuous pair) was silently never written. No bed or place yet = ''
    # (the default law), exactly as before the home-county lookup existed.
    # ASK, DON'T TRY: a failing query inside a Kuzu transaction aborts the
    # whole transaction even when caught (the birth-doctor lesson, 10-13), so
    # the tables are checked first and no query here can fail on a missing one.
    have = _rel_tables(conn)
    rels = [r for r in ("SLEEPS_AT", "LOCATED_IN") if r in have]
    if not rels:
        return ""
    try:
        row = _one(conn, f"MATCH (c:Character {{id: $c}})-[:{'|'.join(rels)}]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": cid})
    except Exception:
        row = None
    return county_of_place(conn, row[0]) if row else ""


def _rel_tables(conn):
    """The REL table names this world has (one catalogue read)."""
    try:
        return {r[0] for r in _rows(conn, "CALL show_tables() RETURN name, type")
                if str(r[1]).upper() == "REL"}
    except Exception:
        return set()


def _set_words(conn, cid, deed_id, text, seq):
    """This soul's sentence about a deed and its place in its list. The soul
    is involved as actor when it was not already (a world-gen secret is the
    holder's deed)."""
    rows = _rows(conn,
                 "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                 "(d:Deed {id: $d}) RETURN r.role ORDER BY r.role",
                 {"c": cid, "d": deed_id})
    if not rows:
        _involve(conn, cid, deed_id, "actor")
        d_min = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.minute",
                     {"d": deed_id})
        learn(conn, cid, deed_id, "did", int(d_min[0] or 0) if d_min else 0,
              sctx={"backfill": True})
    conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                 "(d:Deed {id: $d}) SET r.text = $t, r.seq = $s",
                 {"c": cid, "d": deed_id, "t": text, "s": int(seq)})


def _name(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
               {"c": cid})
    return (row[0] if row else "") or ""


def _tidy(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + " and " + names[-1]


def _deed_county_name(conn, deed, ctx=None):
    """The name of a deed's county (or place), else a place:/county: fact, else ''."""
    for key in ("county_id", "place_id", "fort_id"):
        lid = (deed.get(key) or "").strip()
        if not lid:
            continue
        if ctx is not None and lid in ctx.get("place", {}):
            nm = ctx["place"][lid] or ""
        else:
            row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name",
                       {"l": lid})
            nm = (row[0] if row else "") or ""
        if nm:
            return nm
    for f in deed.get("facts") or ():
        if isinstance(f, str) and f.startswith(("place:", "county:")):
            val = f.split(":", 1)[1].strip()
            if val:
                return val
    return ""


def render_secret(conn, cid, deed, inv=None, names=None):
    """The soul's own line for a secret deed done in play: fixed NARRATION
    from the deed's fields, first person, plain (it is context the soul
    knows, never a line anyone speaks — and no phrasing a model could lift:
    prompt law). '' when the deed has no line. `inv` (the deed's involved()
    rows) and `names` ({cid: name}) are a bulk caller's prefetch; without
    them the reads are made here."""
    kind = deed.get("kind") or ""
    facts = deed.get("facts") or []
    if inv is None:
        other_id = _other_party(conn, deed["id"], cid)
    else:
        other_id = next((o for o, r in inv
                         if o != cid and r in ("actor", "partner")), None)

    def _nm(c):
        if names is not None:
            return names.get(c, "") if c else ""
        return _name(conn, c)

    other = _nm(other_id)
    victim = _nm(deed.get("victim_id"))
    if kind == "complicity":
        rows_ = inv if inv is not None else involved(conn, deed["id"])
        bens = [_nm(c) for c, r in rows_ if r == "beneficiary" and c != cid]
        bens = [b for b in bens if b]
        if bens:
            return f"I keep {_tidy(bens)}'s secret."
        return ""
    if kind == "self_pleasure":
        return "I was seen taking a private pleasure."
    if kind == "slander":
        return (f"I spread a false tale against {victim}." if victim
                else "I spread a false tale.")
    if kind in ("unjust_arrest", "unlawful_search", "defied_summons"):     # cases C6c
        rows_ = inv if inv is not None else involved(conn, deed["id"])
        a_id = next((c for c, r in rows_ if r == "actor"), "")
        thing = {"unjust_arrest": ("I had {v} seized without lawful cause.", "{a} had me seized without lawful cause."),
                 "unlawful_search": ("I searched {v}'s chamber without cause.", "{a} searched my chamber without cause."),
                 "defied_summons": ("I refused my lord's summons.", "")}[kind]
        if cid == a_id:
            return thing[0].format(v=victim or "someone")
        if cid == deed.get("victim_id") and thing[1]:
            return thing[1].format(a=_nm(a_id) or "someone")
        return ""
    if kind == "bound_over":        # cases C5h: his own mark
        _bm = _bound_matter(conn, deed, facts)
        _bc = _bound_court(conn, deed, facts)
        return f"I was bound over to answer for {_bm}{_bc}." if _bm else f"I was bound over to answer{_bc}."
    if kind == "false_witness" and "lord" in facts:     # cases C5d: cracked when the lord pressed him
        return "I lied to my lord about it and took it back when pressed."
    if kind == "false_witness":
        return (f"I swore falsely against {victim} and took it back before the court." if victim
                else "I swore falsely and took it back before the court.")
    if kind == "intimacy" and other             and (deed.get("ref_id") or "") == "Secret Child":
        # THE SECRET CHILD (paternity epic), first person: the child is the
        # secret, not the night. The mother is the deed's partner, the sire
        # its actor; the child (INVOLVED_IN role 'child') once born.
        rows_ = inv if inv is not None else involved(conn, deed["id"])
        mine = next((r for o, r in rows_ if o == cid), "")
        kid = _nm(next((o for o, r in rows_ if r == "child"), ""))
        if mine == "partner":
            if "unwed" in facts:
                return (f"{kid}'s father is {other}." if kid
                        else f"The child I carry is {other}'s.")
            return (f"{kid} is {other}'s child, not my husband's." if kid
                    else f"The child I carry is {other}'s, not my husband's.")
        if mine == "actor":
            return (f"{kid}, whom {other} bore, is my child." if kid
                    else f"{other} carries my child.")
    if kind in ("intimacy", "tenderness") and other:
        verb = "lain with" if kind == "intimacy" else "shown a lover's tenderness to"
        tail = []
        if "married_other" in facts:
            tail.append("one of us is wed to another")
        if "kin" in facts:
            tail.append("we are kin")
        return (f"I have {verb} {other}"
                + (f", and {' and '.join(tail)}" if tail else "") + ".")
    if kind in ("intimacy", "tenderness") and "minor" in facts and victim:
        return f"I tried to lay hands on {victim}, a child."
    if kind in ("theft", "embezzlement"):
        if (deed.get("ref_id") or "").startswith("purse_") and victim:
            return f"I took coin from {victim}'s purse."
        _what = item_words(conn, deed)
        if _what == "what was not theirs":
            _what = "what was not mine"
        return f"I took {_what}{f' from {victim}' if victim else ''}."
    if kind == "cheating":
        return "I won at dice with loaded dice."
    if kind == "debt_default":
        return f"I let my pledge to {victim} go unpaid." if victim else "I let my pledge go unpaid."
    if kind == "forestalling":
        return "I bought up grain before market to sell it dear."
    if kind == "false_measure":
        return "I gave short weight at the measure."
    if kind == "smuggling":
        return "I landed a cargo past the customs."
    if kind == "perjury":
        return "I swore falsely before the court."
    if kind == "bribery":
        return "I offered coin to an officer to look away."
    if kind == "suborned" and "refused" in facts:      # a lost ask: he would not be bought
        return "I tried to buy a false oath, and was refused."
    if kind == "suborned":      # cases C5g-2a: the weak link, from either end
        _rows_s = inv if inv is not None else involved(conn, deed["id"])
        if other and any(c == cid and r == "partner" for c, r in _rows_s):     # the bought end of it
            return f"{other} bought my word."
        return (f"I bought {other}'s word." if other else "I bought a word.")
    if kind == "assault" and victim:
        return f"I struck {victim}."
    if kind == "murder" and victim:
        return (f"I drained {victim} dry." if "bite" in facts
                else f"I killed {victim}.")
    if kind == "poison" and victim:
        return f"I poisoned {victim}."
    if kind == "bite":
        _bt = victim or other
        if _bt:
            if "willing" in facts:
                rows_ = inv if inv is not None else involved(conn, deed["id"])
                if any(c == cid and r == "partner" for c, r in rows_):
                    return f"I gave {_bt} my throat and let them drink."
                return f"I drank from {_bt}'s throat, by their leave."
            if "turned" in facts:
                return f"I bit {_bt} at the throat and made them as I am."
            return f"I drank from {_bt}'s throat against their will."
    if kind in ("open_granary", "hoard_in_dearth", "claim_wreck",
                "return_wreck", "ravage_lands"):
        county = _deed_county_name(conn, deed)
        if kind == "open_granary":
            return (f"I opened my barns to the hungry of {county}." if county
                    else "I opened my barns to the hungry.")
        if kind == "hoard_in_dearth":
            return (f"I kept my barns shut while the hungry of {county} starved."
                    if county else "I kept my barns shut while the hungry starved.")
        if kind == "claim_wreck":
            return (f"I claimed the goods of a ship wrecked on the coast of {county}."
                    if county else "I claimed the goods of a wrecked ship.")
        if kind == "return_wreck":
            return (f"I restored the goods of a ship wrecked on the coast of {county}."
                    if county else "I restored the goods of a wrecked ship.")
        if kind == "ravage_lands":
            return (f"I ravaged the lands of {county}." if county
                    else "I ravaged the countryside.")
    if kind == "plot_begun" and victim:
        return f"I am plotting in secret against {victim}."
    if kind == "conspired" and victim:
        rows_ = inv if inv is not None else involved(conn, deed["id"])
        my_roles = {r for c, r in rows_ if c == cid}
        if other and "actor" in my_roles:
            return f"I drew {other} into my plot against {victim}."
        if other and "partner" in my_roles:
            return f"I joined {other} in a plot against {victim}."
        return f"I am sworn to a plot against {victim}."
    if kind == "pledged" and victim:
        rows_ = inv if inv is not None else involved(conn, deed["id"])
        if not rows_ or any(c == cid and r == "actor" for c, r in rows_):
            return f"I have pledged my support to a plot against {victim}."
        return ""
    if kind == "informed" and victim:
        return f"I informed on {victim}'s plot."
    if kind == "sold_secret" and victim:
        return f"I sold what I knew of {victim}'s house, by letter, for coin."
    if kind == "opened_gate" and victim:
        return f"I unbarred {victim}'s gate to the men outside the walls."
    return ""


def secret_deed_for(conn, subject, claim=""):
    """The deed behind ONE of the subject's secrets: the one a disclosure
    `claim` names (most words in common with the secret's prose), else the
    oldest. '' when the subject has none. The bridge from the dossier's
    KNOWS_FACT{secret} flag to a per-deed KNOWS_DEED (D5 R17)."""
    ents = [e for e in entries_of(conn, subject) if e.get("deed_id")]
    if not ents:
        return ""
    words = set(re.findall(r"[a-z]{3,}", (claim or "").lower()))
    if words:
        best, best_n = None, 0
        for e in ents:
            n = len(words & set(re.findall(r"[a-z]{3,}",
                                           (e.get("text") or "").lower())))
            if n > best_n:
                best, best_n = e, n
        if best is not None:
            return best["deed_id"]

    def when(e):
        d = get(conn, e["deed_id"]) or {}
        return (int(d.get("minute") or 0) or 10 ** 12, e["deed_id"])
    return min(ents, key=when)["deed_id"]


def secrets_of(conn, cid, limit=40):
    """The deeds that are `cid`'s secrets: shameful, little known, and
    `cid` is in them as actor, partner, turner or the concealer. Oldest
    first (world-gen secrets lead, as the old list did)."""
    out = []
    for d in deeds_of(conn, cid, limit=limit, whole=True):
        if d["role"] not in ("actor", "partner", "turner"):
            continue
        if d.get("kind") == "pledged" and d["role"] != "actor":
            continue
        if is_secret(conn, d):
            out.append(d)
    out.sort(key=lambda d: (d.get("origin") != "worldgen",
                            d.get("since_year") or 0, d.get("minute") or 0,
                            d["id"]))
    return out


def entries_bulk(conn, cids):
    """{cid: entries_of(conn, cid)} for many souls in a FIXED handful of
    queries (entries_of costs ~20 per soul — fetch_characters pulls every
    soul that is in any deed on every call, and 120 of those was 1.7 s).

    entries_of IS this function for one soul — there is one implementation.
    Its rules mirror is_secret / secrets_of / _told / _other_party over
    pre-fetched rows; secret_deeds_probe pins them equal per soul."""
    cids = list(dict.fromkeys(c for c in (cids or ()) if c))
    out = {c: [] for c in cids}
    if not cids:
        return out
    rows = _rows(conn,
                 f"MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                 f"WHERE c.id IN $ids "
                 f"RETURN c.id, r.role, r.text, r.seq, d.since_text, "
                 f"{_DEED_COLS}", {"ids": cids})
    mine = {}                  # cid -> [(role, text, seq, since_text, deed)]
    for row in rows:
        deed = _as_deed(row[5:])
        mine.setdefault(row[0], []).append(
            (row[1] or "", row[2] or "", row[3], row[4], deed))
    # the deeds whose parties and knowers are needed: the ones a soul holds a
    # sentence of, and the play deeds a soul may hold as a secret
    texted = {c: sorted(((seq, d["id"], text, since, d)
                         for _r, text, seq, since, d in lst
                         if text and not blameless(d)),
                        key=lambda t: (t[0], t[1]))
              for c, lst in mine.items()}
    play = {}
    for c, lst in mine.items():
        # occurrences (part_of set) are never listed - the affair's PARENT is
        # the secret - and must not crowd it out of the newest 40
        newest = sorted((t for t in lst if not t[4].get("part_of")),
                        key=lambda t: (-int(t[4].get("minute") or 0),
                                       t[4]["id"]))[:40]
        held = {t[1] for t in texted.get(c, ())}
        cand = [d for role, _t, _s, _si, d in newest
                if role in ("actor", "partner", "turner")
                and (d.get("kind") != "pledged" or role == "actor")
                and d.get("origin") != "worldgen" and not blameless(d)
                and d["id"] not in held and is_shameful(d)]
        play[c] = cand
    need = {t[1] for lst in texted.values() for t in lst}
    need |= {d["id"] for lst in play.values() for d in lst}
    inv, kn = {}, {}
    if need:
        needl = sorted(need)
        for did, cid, role in _rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                      "WHERE d.id IN $d RETURN d.id, c.id, r.role "
                      "ORDER BY d.id, r.role, c.id", {"d": needl}):
            inv.setdefault(did, []).append((cid, role or ""))
        for did, cid, via, pressed in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.id IN $d "
                      "RETURN DISTINCT d.id, c.id, r.via, r.pressed "
                      "ORDER BY d.id, c.id", {"d": needl}):
            kn.setdefault(did, []).append((cid, via or "", bool(pressed)))
        # the knowers of a parent's OCCURRENCES count with its own (knowers_all)
        occ_of = {}
        for par, oid in _rows(
                conn, "MATCH (o:Deed) WHERE o.part_of IN $p "
                      "RETURN o.part_of, o.id ORDER BY o.id", {"p": needl}):
            occ_of.setdefault(par, []).append(oid)
        if occ_of:
            allocc = sorted({o for v in occ_of.values() for o in v})
            okn = {}
            for oid, cid, via, pressed in _rows(
                    conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                          "WHERE d.id IN $d RETURN DISTINCT d.id, c.id, "
                          "r.via, r.pressed ORDER BY d.id, c.id",
                    {"d": allocc}):
                okn.setdefault(oid, []).append((cid, via or "", bool(pressed)))
            for par, oids in occ_of.items():
                merged = _merge_knowers(
                    {r[0]: r for r in kn.get(par, [])},
                    [r for o in oids for r in okn.get(o, [])])
                kn[par] = sorted(merged.values())

    def other_party(did, cid):
        for other, role in inv.get(did, ()):
            if other != cid and role in ("actor", "partner"):
                return other
        return None

    def told(did, cid):
        inside = {c for c, r in inv.get(did, ()) if r in ("actor", "partner")}
        return [c for c, _v, _p in kn.get(did, ())
                if c != cid and c not in inside]

    def secret(deed):
        return little_known({c for c, _r in inv.get(deed["id"], ())},
                            kn.get(deed["id"], ()))

    # the play secrets each soul will render, and the names those lines use
    # (one query for all of them, not an involved() + _name() per deed)
    cands = {}
    want = set()
    for c in cids:
        cand = [d for d in play.get(c, ()) if secret(d)
                and ((d.get("ref_id") or "") != "Secret Child"
                     or any(k == c for k, _v, _p in kn.get(d["id"], ())))]
        cand.sort(key=lambda d: (d.get("origin") != "worldgen",
                                 d.get("since_year") or 0,
                                 d.get("minute") or 0, d["id"]))
        cands[c] = cand
        for d in cand:
            want.add(other_party(d["id"], c))
            want.add(d.get("victim_id"))
            for oc, role in inv.get(d["id"], ()):
                if role == "child":
                    want.add(oc)
    want.discard(None)
    want.discard("")
    names = {}
    if want:
        for nid, nname in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids "
                      "RETURN c.id, c.name", {"ids": sorted(want)}):
            names[nid] = nname or ""

    for c in cids:
        for _seq, did, text, since, _d in texted.get(c, ()):
            out[c].append({"text": text, "kind": _d.get("ref_id") or None,
                           "with": other_party(did, c),
                           "since": since or None,
                           "known_to": told(did, c), "deed_id": did})
        for d in cands[c]:
            line = render_secret(conn, c, d, inv=inv.get(d["id"], ()),
                                 names=names)
            if not line:
                continue
            out[c].append({"text": line, "kind": d.get("ref_id") or d["kind"],
                           "with": other_party(d["id"], c), "since": None,
                           "known_to": told(d["id"], c),
                           "deed_id": d["id"]})
    return out


# ---------------------------------------------------------------------------
# Stake, the heart's answer, and the witness's choice (Crimes & Punishment C3)
# ---------------------------------------------------------------------------
# The LAW and the FEELING are separate (plan §2): the county's faith decides
# whether a deed is a crime (law_of); each knower's own kinship, faith and
# station decide how much it matters to THEM and what they do about it. All
# of it is keyed dice on stable graph facts — no model call decides.

# How much a deed matters to a knower, by what they are to it (0..1).
STAKE = {
    "victim": 1.0,      # it was done to them
    "betrayed": 1.0,    # their spouse lay with another
    "kin": 0.7,         # the victim is their close kin
    "rival": 0.5,       # they have a quarrel with the doer
    "faith": 0.5,       # their faith calls it a wrong (scaled by piety)
    "household": 0.35,  # they hold the wronged dear
    "bystander": 0.15,
    "beneficiary": 0.7,  # they GAIN by it (glad; positive in stake_of)
    # deed reactions P1 (user, 10-21): the DOER's own kin and friends are
    # against the deed too, but softened toward him - a smaller drop than a
    # stranger's. Only where nothing stronger ties them (a doer's brother who
    # is also the victim's brother is kin of the victim, 0.7).
    "doer_kin": 0.08,
}
# The kinds of stake that are GLAD (stake_of returns them positive).
GLAD_KINDS = ("beneficiary", "claimant", "hater")


def _traits(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, "
                     "c.hidden_traits, coalesce(c.piety, 0), "
                     "coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return set(), 0, False
    return set((row[0] or []) + (row[1] or [])), int(row[2] or 0), bool(row[3])


@pass_memo.snapshot("deeds.op_all", r"OPINION_OF|(?:OPINION_OF|_UNLABELED_)\.score\b")
def _op_all(conn):
    fwd, rev = {}, {}
    for a, b, sc in _rows(
            conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) RETURN a.id, b.id, r.score"):
        if a and b:
            v = int(sc or 0)
            if (a, b) not in fwd:
                fwd[(a, b)] = v
                rev.setdefault(b, []).append((a, v))
    return (fwd, rev)


@pass_memo.snapshot("deeds.attr_all", r"ATTRACTION_TO|(?:ATTRACTION_TO|_UNLABELED_)\.score\b")
def _attr_all(conn):
    out = {}
    for a, b, sc in _rows(
            conn, "MATCH (a:Character)-[r:ATTRACTION_TO]->(b:Character) RETURN a.id, b.id, r.score"):
        if a and b:
            out.setdefault((a, b), int(sc or 0))
    return out


def _score(conn, frm, to, table, ctx=None):
    if ctx is not None:
        sc = ctx.get("scores")
        if sc is not None:
            v = sc.get((table, frm, to))
            if v is not None:
                return v
    if table == "OPINION_OF":
        snap = _op_all(conn)
        if snap is not None:
            return snap[0].get((frm, to), 0)
    elif table == "ATTRACTION_TO":
        snap = _attr_all(conn)
        if snap is not None:
            return snap.get((frm, to), 0)
    row = _one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                     f"(b:Character {{id: $b}}) RETURN r.score",
               {"a": frm, "b": to})
    return int(row[0] or 0) if row else 0


def _wed(conn, a, b):
    # in a daily pass the kin index answers (db/kin.py, db/pass_memo.py)
    from db import kin as _kin
    return _kin.answer(conn, "deeds.wed", a, lambda g, x: b in g.mar.get(x, ()),
                       lambda c, x: _wed_q(c, x, b))


def _wed_q(conn, a, b):
    return bool(_one(conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-"
                           "(y:Character {id: $b}) RETURN y.id",
                     {"a": a, "b": b}))


def _rivals(conn, a, b):
    from db import kin as _kin
    return _kin.answer_social(conn, "deeds.rivals", a,
                              lambda g, x: b in g.rival.get(x, ()),
                              lambda c, x: _rivals_q(c, x, b))


def _rivals_q(conn, a, b):
    return bool(_one(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-"
                           "(y:Character {id: $b}) RETURN y.id",
                     {"a": a, "b": b}))


def _kin(conn, a, b):
    if _wed(conn, a, b):
        return True
    try:
        from db.household_generator import _close_kin
        return bool(_close_kin(conn, a, b))
    except Exception:
        return False


def _strict_faith(conn, cid):
    """The knower's faith keeps a church court (the strict faiths, which
    name adultery and incest as wrongs)."""
    try:
        from db import religion, religion_catalog
        rid, _n = religion.religion_of(conn, cid)
        return bool(rid) and bool(religion_catalog.church_forum(rid))
    except Exception:
        return False


def _nbrs_q(conn, rel, cid):
    return {r[0] for r in _rows(
        conn, f"MATCH (x:Character {{id: $a}})-[:{rel}]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": cid})}


def warm_stake_memo(conn, knower, pairs):
    """A memo for stake_of over many deeds of ONE knower: the knower's
    spouses, rivals, close kin and opinions answered in a fixed handful of
    queries instead of several per deed. `pairs` = [(deed, involved rows)].
    A key left out simply falls back to stake_of's own live query, so a
    failure here only costs speed. Same answers as the per-call helpers."""
    memo = {}
    try:
        doers, victims = set(), set()
        for d, inv in pairs:
            doers |= {c for c, r in inv if r in ("actor", "partner")}
            if d.get("victim_id"):
                victims.add(d["victim_id"])
        # in a daily pass the kin / social indexes answer these three (db/kin.py)
        from db import kin as _kin
        spouses = _kin.answer(conn, "deeds.wsm_spouses", knower,
                              lambda g, c: set(g.mar.get(c, ())),
                              lambda c, k: _nbrs_q(c, "MARRIED_TO", k))
        rivals = _kin.answer_social(conn, "deeds.wsm_rivals", knower,
                                    lambda g, c: set(g.rival.get(c, ())),
                                    lambda c, k: _nbrs_q(c, "IS_RIVAL", k))
        friends = _kin.answer_social(conn, "deeds.wsm_friends", knower,
                                     lambda g, c: set(g.friend.get(c, ())),
                                     lambda c, k: _nbrs_q(c, "IS_FRIEND", k))
        from db.household_generator import close_kin_set
        kin = close_kin_set(conn, knower) if (doers or victims) else set()
        for c in doers:
            memo[("wed", knower, c)] = c in spouses
            memo[("riv", knower, c)] = c in rivals
            memo[("kin", knower, c)] = c in spouses or c in kin
            memo[("friend", knower, c)] = c in friends
        if victims:
            for v in victims:
                memo[("friend", knower, v)] = v in friends
            scores = {}
            for vid, sc in _rows(
                    conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                          "(b:Character) WHERE b.id IN $v "
                          "RETURN b.id, r.score ORDER BY b.id",
                    {"a": knower, "v": sorted(victims)}):
                scores.setdefault(vid, int(sc or 0))
            for v in victims:
                memo[("kin", knower, v)] = v in spouses or v in kin
                memo[("score", knower, v, "OPINION_OF")] = scores.get(v, 0)
    except Exception:
        pass
    return memo


def stake_of(conn, knower, deed, inv=None, memo=None):
    """(what the knower is to the deed, SIGNED weight) — the strongest tie,
    the ONE answer every caller reads. Negative = WRONGED (magnitude 0..1,
    exactly the weights this function always returned); positive = GLAD
    (a beneficiary of the deed; for a statecraft deed the claimant, the
    rival of the wronged...). A soul with both takes the stronger. 'doer'
    is 0.0. Callers that only mean "how much does it matter" use abs(w);
    one that means "was he wronged" tests w < 0 (or kind in GLAD_KINDS).
    A statecraft deed (declared_war) is answered by _statecraft_stake.
    `inv` is a bulk caller's prefetched involved() rows; `memo` a
    warm_stake_memo dict (also fills with the knower-constant reads)."""
    if inv is None:
        inv = cast_of(conn, deed)
    if KINDS.get(deed.get("kind") or "", ("", ""))[0] == "statecraft":
        if memo is None:
            return _statecraft_stake(conn, knower, deed, inv)
        key = ("state", knower, deed["id"])     # the stance pass, then react
        if key not in memo:
            memo[key] = _statecraft_stake(conn, knower, deed, inv)
        return memo[key]
    kind, w = _wronged_stake_of(conn, knower, deed, inv, memo)
    if kind == "doer":
        return kind, 0.0
    # The victim, the betrayed and the victim's close kin are WRONGED even
    # when a rule makes them glad (an heir inherits by his father's murder;
    # he does not thank the killer). Explicit, so a re-weighting of STAKE
    # can never flip it (matters epic A3.9). A beneficiary's stake is the
    # kind's catalogue benefit weight (an assault's glad rivals, 0.35); a
    # kind with no benefit rules keeps STAKE["beneficiary"].
    bw = deed_catalog.benefit_weight(deed.get("kind") or "",
                                     STAKE["beneficiary"])
    if kind not in ("victim", "betrayed", "kin") and bw > w and any(
            c == knower and r == "beneficiary" for c, r in inv):
        return "beneficiary", bw
    return kind, -w


def _wronged_stake_of(conn, knower, deed, inv=None, memo=None):
    """The wronged side of stake_of: (kind, weight 0..1), unchanged."""
    def M(key, fn, *args):
        if memo is None:
            return fn(conn, *args)
        if key not in memo:
            memo[key] = fn(conn, *args)
        return memo[key]

    did = deed["id"]
    if inv is None:
        inv = cast_of(conn, deed)
    if any(c == knower and r in ("actor", "partner", "plotter")
           for c, r in inv):
        return "doer", 0.0
    doers = [c for c, r in inv if r in ("actor", "partner")]
    victim = deed.get("victim_id") or ""
    if victim and knower == victim:
        return "victim", STAKE["victim"]
    best = ("bystander", STAKE["bystander"])
    facts = deed.get("facts") or []
    if deed.get("kind") in ("intimacy", "tenderness") \
            and "married_other" in facts:
        if any(M(("wed", knower, d), _wed, knower, d) for d in doers):
            return "betrayed", STAKE["betrayed"]
    if victim and M(("kin", knower, victim), _kin, knower, victim):
        best = max(best, ("kin", STAKE["kin"]), key=lambda t: t[1])
    if any(M(("riv", knower, d), _rivals, knower, d) for d in doers):
        best = max(best, ("rival", STAKE["rival"]), key=lambda t: t[1])
    if any(f in facts for f in ("married_other", "kin", "minor")) \
            and M(("faith", knower), _strict_faith, knower):
        _t, piety, _n = M(("traits", knower), _traits, knower)
        w = STAKE["faith"] * (0.5 + piety / 200.0)
        best = max(best, ("faith", w), key=lambda t: t[1])
    if (_is_faith_condemned_deed(deed)
            and M(("vclergy", knower), _is_vampire_condemning_clergy, knower)):
        _t, piety, _n = M(("traits", knower), _traits, knower)
        w = STAKE["faith"] * (0.75 + piety / 200.0)
        best = max(best, ("faith", w), key=lambda t: t[1])
    if victim and (M(("score", knower, victim, "OPINION_OF"), _score,
                     knower, victim, "OPINION_OF") >= 40
                   or M(("friend", knower, victim), _friends, knower, victim)):
        # holds the wronged dear - or is his FRIEND (IS_FRIEND, read since
        # deed reactions P1)
        best = max(best, ("household", STAKE["household"]),
                   key=lambda t: t[1])
    if best[0] == "bystander" and any(
            M(("kin", knower, d), _kin, knower, d)
            or M(("friend", knower, d), _friends, knower, d) for d in doers):
        # the DOER's own kin or friend (deed reactions P1): against it, but
        # softer than a stranger - never in place of a stronger tie
        best = ("doer_kin", STAKE["doer_kin"])
    return best


def _friends(conn, a, b):
    return bool(_one(conn, "MATCH (x:Character {id: $a})-[:IS_FRIEND]-"
                           "(y:Character {id: $b}) RETURN y.id",
                     {"a": a, "b": b}))


def _statecraft_stake(conn, knower, deed, inv):
    """Signed stake for a deed of state: the dungeon's fates are
    dungeon.stake's (D10); a declaration of war is war_deeds'; an officer
    put out of his seat is council_engine's (2.5)."""
    if deed.get("kind") == "officer_dismissed":
        try:
            from db import council_engine
            return council_engine.dismissal_stake(conn, knower, deed, inv)
        except Exception as exc:
            print(f"[deeds] dismissal stake skipped: {exc}")
            return "none", 0.0
    if str(deed.get("kind") or "").startswith("prisoner_") \
            or deed.get("kind") == "escape_attempt":
        try:
            from db import dungeon
            return dungeon.stake(conn, knower, deed, inv)
        except Exception as exc:
            print(f"[deeds] dungeon stake skipped: {exc}")
            return "none", 0.0
    try:
        from db import war_deeds
        return war_deeds.stake(conn, knower, deed, inv)
    except Exception as exc:
        print(f"[deeds] statecraft stake skipped: {exc}")
        return "none", 0.0


CRUEL_STATECRAFT = tuple(k for k, sp in deed_catalog.CATALOG.items()
                         if sp.cruel)


def _is_player(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN 'Player' IN c.roles",
               {"c": cid})
    return bool(row and row[0])


def _reacted_to_affair(conn, knower, deed):
    """Has the knower already had their heart move over this AFFAIR - a
    reacting KNOWS_DEED on its parent or on another occurrence of it?"""
    root = deed.get("part_of") or (
        deed["id"] if deed.get("kind") == "intimacy" and deed.get("ongoing")
        else "")
    if not root:
        return False
    ids = {root, *occurrence_ids(conn, root)}
    ids.discard(deed["id"])
    if not ids:
        return False
    return bool(_rows(
        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
              "WHERE d.id IN $d AND r.via IN $v RETURN d.id ORDER BY d.id",
        {"c": knower, "d": sorted(ids), "v": list(REACT_VIAS)}))


def _react_regard(conn, knower, deed, spec, inv=None, *, scale=1.0, sctx=None):
    """A catalogued kind's own regard rule (deed_catalog KindSpec.regard):
    ('glad', role) - the soul in that role warms to the actor; ('grief',
    role) - cools. Fires only for a knower who IS in that role."""
    if not scale:
        return
    mode, role = spec.regard[0], spec.regard[1]
    if inv is None:
        inv = cast_of(conn, deed)
    lead = spec.roles[0] if spec.roles else ""
    # A catalogue kind whose regard role IS the lead role (knighting's knight,
    # fosterage's ward, ...) may be recorded with the recipient as 'actor':
    # read 'actor' as the lead role (review fix 4).
    mine = {r for c, r in inv if c == knower}
    held_role = role if role in mine else (
        "actor" if (role == lead and "actor" in mine) else "")
    if not held_role:
        return
    others = set(spec.roles[1:]) | {"partner"}
    targets = []
    for c, r in inv:
        if c == knower or c in targets:
            continue
        if held_role == "actor":
            ok = r in others
        else:
            ok = r in ("actor", "partner") or (lead and r == lead)
        if ok:
            targets.append(c)
    w = STAKE["beneficiary"] if mode == "glad" else STAKE["victim"]
    for t in targets:
        try:
            if mode == "glad":
                op = int(round(30 * w * scale))
                _emit_bump(conn, sctx, knower, t, "OPINION_OF", op)
                _emit_bump(conn, sctx, knower, t, "TRUST_OF", int(round(op / 2.0)))
            else:
                _emit_bump(conn, sctx, knower, t, "OPINION_OF",
                           -int(round(30 * w * scale)))
                _emit_bump(conn, sctx, knower, t, "TRUST_OF",
                           -int(round(25 * w * scale)))
        except Exception as exc:
            print(f"[deeds] regard {knower}->{t} skipped: {exc}")


_GRACED_ROLES = ("beneficiary", "saved", "captive")
_GRACED_VICTIM_KINDS = ("prisoner_released", "prisoner_ransomed")
_FIRSTHAND_VIAS = ("saw", "confessed", "evidence")


def _esteem_judge(conn, knower, deed, via, inv=None, *, scale=1.0,
                  actor_only=False):
    """Esteem-flags P3: the knower judges the deed's actor(s)/partner(s) by
    the values they hold (virtues.judge, the one door). Runs BEFORE react()'s
    regard/shame/beneficiary early returns, or no virtuous deed would reach
    it. Never raises: it is inside the caller's transaction. `inv`: react's
    cast, already read."""
    if not scale or (deed and deed.get("rumour")):
        return
    try:
        from db import virtues
        kind = deed.get("kind") or ""
        shows, betrays = virtues.deed_virtues_for(kind, deed.get("facts"))
        if inv is None:
            inv = involved(conn, deed["id"])
        mine = {r for c, r in inv if c == knower}
        if "plotter" in mine or (kind == "pledged" and "partner" in mine):
            return
        if kind == "alliance_broken" and not any(r == "broken" for _, r in inv):
            return    # the bond simply ended (life_deeds.alliance_broken, no breaker): nobody's betrayal, first- or second-hand (OPEN_ITEMS L2563)
        # AGAINST NATURE IS JUDGED BY THE VIEWER (user, 2026-11-04): the bed
        # of a same-sex pair dealt as that scandal is no matter to a knower of
        # a faith that allows it (Sisters of the Moon). A WED partner's
        # adultery (married_other) is still the knower's to judge.
        if _exempt_same_sex_deed(conn, knower, deed, inv):
            return
        if kind in ("intimacy", "tenderness") and mine & {"actor", "partner"}:
            return        # a lover does not judge the bed they share (nor a spouse their own marriage bed)
        graced = bool(mine & set(_GRACED_ROLES)) or (
            "victim" in mine and kind in _GRACED_VICTIM_KINDS)
        # WRONGED (jealousy J1): the deed was done TO the knower - the victim
        # or the betrayed (an affair against her, a plot against him). Only a
        # deed that betrays something; a retraction (scale < 0) wrongs no one.
        wronged = False
        if betrays and scale > 0 \
                and KINDS.get(kind, ("", ""))[0] != "statecraft":
            try:
                wronged = stake_of(conn, knower, deed, inv)[0] in (
                    "betrayed", "victim")
            except Exception:
                wronged = False
        if not (shows or betrays or graced):
            return
        weight = (virtues.W_FIRSTHAND if via is None or via in _FIRSTHAND_VIAS
                  else virtues.W_SECONDHAND) * abs(scale)
        fam = KINDS.get(kind, ("", ""))[0]
        if FAMILY_SEVERITY.get(fam, 0) >= virtues.SEVERITY_BOOST_AT:
            weight *= virtues.SEVERITY_BOOST
        if scale < 0:
            shows, betrays = betrays, shows
            graced = False
        doer_roles = ("actor",) if kind == "pledged" else ("actor", "partner")
        doers = [c for c, r in inv if r in doer_roles and c != knower]
        if via == "pieced_unknown":
            judge_roles = tuple(r for r in doer_roles if r != "actor")
        elif actor_only:
            judge_roles = ("actor",)
        else:
            judge_roles = doer_roles
        judged = [c for c, r in inv if r in judge_roles and c != knower]
        for cid in dict.fromkeys(judged):
            if kind in ("intimacy", "tenderness"):
                others = [d for d in doers if d != cid]
                if any(_one(conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-"
                                  "(y:Character {id: $b}) RETURN 1",
                            {"a": cid, "b": d}) for d in others):
                    continue          # a married pair: not a breach of chastity
                try:
                    from db import lovers
                    if any(lovers.openly_bound(conn, cid, d) for d in others):
                        continue      # a wife or a concubine of his own: lawful
                except Exception:
                    pass
            c_shows, c_betrays = shows, betrays
            if kind in ("intimacy", "tenderness") and "married_other" in (deed.get("facts") or ()):
                # LOYAL is betrayed only by the one wed to a THIRD soul (implied_traits' test), never by an
                # unwed partner of an adulterer
                others = [d for d in doers if d != cid]
                wed = _rows(conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) RETURN y.id",
                            {"c": cid})
                if not any(r[0] and r[0] not in others for r in wed):
                    c_shows = tuple(v for v in shows if v != "Loyal")
                    c_betrays = tuple(v for v in betrays if v != "Loyal")
            virtues.judge(conn, knower, cid, c_shows, c_betrays, weight,
                          why=f"{kind} deed", deed_id=deed["id"], graced=graced,
                          wronged=wronged,
                          affair=kind in ("intimacy", "tenderness"))
    except Exception as exc:
        print(f"[deeds] esteem {knower} skipped: {exc}")


def severity_factor(deed):
    """How much a deed's SEVERITY scales an onlooker's (and kin's) move (user,
    10-21): severity / 4, clamped to 0.5..1.5 - an assault (4) moves exactly
    as before, a murder half as much again, a theft three quarters. The
    victim's own move (and the betrayed spouse's) is never scaled."""
    try:
        sev = int((deed or {}).get("severity") or 0)
    except Exception:
        sev = 0
    f = max(0.5, min(1.5, sev / 4.0))
    # THE JEWELLER (2026-11-12): a gift engraved with the RECEIVER'S own name (the gift's facts
    # carry `engraved_cid:<receiver>`, written only when the cid is the receiver's) counts
    # double - a ring with her name on it is no common present.
    if (deed or {}).get("kind") == "gift" and any(
            str(x).startswith("engraved_cid:") for x in (deed.get("facts") or ())):
        f *= 2.0
    return f


# Stake kinds that are the deed done TO the knower: their move is not scaled.
_UNSCALED_STAKES = ("victim", "betrayed")


def react(conn, knower, deed_id, via=None, esteem_only=False, stance=None,
          memo=None, sctx=None, *, scale=1.0, actor_only=False):
    """The knower's heart moves on learning a deed, by the SIGNED stake.
    WRONGED (a shameful deed): opinion and trust of the doers fall by the
    stake; a killing or a bite breeds fear. GLAD (a beneficiary; a
    statecraft deed's claimant or rival): opinion of the doers RISES, trust
    by half, never fear. A statecraft deed moves opinion by 30 x w either
    way and trust by half that. Once per (knower, deed) - learn() calls it
    only for NEW knowledge.
    Deed reactions P1: an onlooker's or kin's move (not the victim's, not a
    statecraft deed's - its delegations already scale) is multiplied by
    severity_factor; the HEIR follows his own stance (`stance`, the one
    learn() just wrote; read back when None): an approving heir is not
    wronged and nothing falls. `memo`: the stance pass's stake memo.
    `sctx`: learn()'s stance context - when it holds THIS deed, its deed,
    cast and the player's id are reused (a public deed's burst reads them
    once, not per knower)."""
    if not scale:
        return
    ctx = sctx if (sctx and sctx.get("id") == deed_id
                   and sctx.get("deed")) else None
    if ctx is not None:
        if _player_in(conn, ctx, knower):
            return    # THE PLAYER'S HEART IS NEVER SCORED (familiarity.py)
        deed, inv = ctx["deed"], list(ctx["inv"])
    else:
        if _is_player(conn, knower):
            return    # THE PLAYER'S HEART IS NEVER SCORED (familiarity.py)
        deed, inv = get(conn, deed_id), None
    if not deed:
        return
    if _reacted_to_affair(conn, knower, deed):
        return        # once per knower per AFFAIR, not per sighting
    if inv is None:
        inv = cast_of(conn, deed)
    _esteem_judge(conn, knower, deed, via, inv, scale=scale,
                  actor_only=actor_only)   # B1: before every early return
    if esteem_only:
        return        # learn(feel="esteem"): the old stake lanes are not asked
    if _exempt_same_sex_deed(conn, knower, deed, inv):
        return        # a Sister of the Moon does not care: no opinion/trust move (user, 2026-11-04)
    kind0 = deed.get("kind") or ""
    if kind0 == "bound_over":
        # cases C5h (plan 10m 1): learning that a man was bound over costs the learner's regard of
        # him a little, cleared or not (nothing undoes it). Once per (knower, deed): learn() calls
        # react only for new knowledge. Not the accused himself, the dead, his close kin / spouse /
        # lovers (they keep their regard), nor one who holds him dear (opinion >= 60: their
        # resentment belongs to the accuser - justice_engine.pay_binding does that).
        if not any(c == knower and r == "actor" for c, r in inv) and _alive(conn, knower):
            try:
                from db import kin
                for a in dict.fromkeys(c for c, r in inv if r == "actor" and c != knower):
                    near = set(kin.close_kin(conn, a, include_self=False))
                    near |= {r_[0] for r_ in _rows(
                        conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) RETURN y.id", {"c": a})}
                    near |= {r_[0] for r_ in _rows(
                        conn, "MATCH (x:Character {id: $c})-[:IS_LOVER]-(y:Character) RETURN y.id", {"c": a})}
                    if knower in near:
                        continue
                    op = _one(conn, "MATCH (x:Character {id: $k})-[r:OPINION_OF]->(y:Character {id: $a}) "
                                    "RETURN r.score", {"k": knower, "a": a})
                    if op and op[0] is not None and int(op[0]) >= 60:
                        continue
                    _emit_bump(conn, ctx, knower, a, "OPINION_OF", int(round(BOUND_REGARD * scale)))
            except Exception as exc:
                print(f"[deeds] bound-over regard {knower} skipped: {exc}")
        return
    if kind0 == "informed":
        mine = {r for c, r in inv if c == knower}
        if deed.get("victim_id") == knower:
            mine.add("victim")
        if mine & set(DOER_ROLES):
            return
        actors = ([] if via == "pieced_unknown" else list(dict.fromkeys(
            c for c, r in inv if r == "actor" and c != knower)))
        if "victim" in mine:
            op = -int(round(30 * scale))
            tr = -int(round(25 * scale))
            for a in actors:
                try:
                    _emit_bump(conn, ctx, knower, a, "OPINION_OF", op)
                    _emit_bump(conn, ctx, knower, a, "TRUST_OF", tr)
                except Exception as exc:
                    print(f"[deeds] react {knower}->{a} skipped: {exc}")
        elif "beneficiary" in mine:
            op = int(round(15 * scale))
            tr = int(round(8 * scale))
            for a in actors:
                try:
                    _emit_bump(conn, ctx, knower, a, "OPINION_OF", op)
                    _emit_bump(conn, ctx, knower, a, "TRUST_OF", tr)
                except Exception as exc:
                    print(f"[deeds] react {knower}->{a} skipped: {exc}")
        return
    if kind0 == "judgement":
        # deeds-book P7 (WP-B B3): how a soul takes a doom spoken in the hall.
        # Inputs come ONLY from what this reactor holds (bonds, own crime belief,
        # harshness against justice_model.CRIMES); never reads truth (Deed.rumour,
        # crime INVOLVED_IN, or hidden case detail).
        _J_OP = 30.0
        _J_TR_UP_DIV = 2.0
        _J_TR_DN = 25.0
        _J_FOND = 40
        _J_DOOM_CLASS = {
            "acquit": 0, "pardon": 0,
            "bot": 1, "wite": 1, "wergild": 1,
            "stocks": 2, "flog": 2, "gaol": 2,
            "brand": 3, "banish": 3,
            "hang": 4, "outlaw": 4, "outlawed": 4,
            # the church court's dooms (town_court._CHURCH_PLAIN / _CHURCH_SEVERE): without them nobody
            # took a church doom at all (Neon 11-29: an excommunication is not a petty fine)
            "penance": 1, "heresy_recant": 1, "heresy_fine": 1,
            "public_penance": 2, "heresy_gaol": 2,
            "excommunicate": 3, "heresy_exile": 3, "heresy_excommunicate": 3,
            "heresy_execution": 4,
        }
        _J_SEV_MID, _J_SEV_HIGH = 4, 8
        _J_EXP_LOW, _J_EXP_MID, _J_EXP_HIGH = 1, 2, 4
        _J_DOOMED_BEL = {"disbelieves": 1.0, "open": 0.6, "believes": 0.3}
        _J_HARSH_STEP = 0.5
        _J_WRONGED_PUN = {"believes": 1.0, "open": 0.5, "disbelieves": 0.0}
        _J_LIGHT_MULT = 0.5
        # AN ACQUITTAL IS TAKEN ALIKE WHATEVER HE BELIEVED (review 11-26): the court that clears a
        # TALE first marks its audience 'disbelieved' (_on_rumour_acquitted) and a true deed's
        # audience keeps its belief, so reading belief here made a tale and a true deed play
        # differently (the user's rule: the same right or wrong). One flat weight.
        _J_WRONGED_CLR = {"believes": 0.6, "open": 0.6, "disbelieves": 0.6}

        if any(c == knower and r == "actor" for c, r in inv) or not _alive(conn, knower):
            return
        doomed = deed.get("victim_id") or next((c for c, r in inv if r == "victim"), "")
        # justice_engine._bump_regard already moves the doomed soul's own regard of the judge
        if doomed and knower == doomed:
            return
        facts = deed.get("facts") or ()
        doom_key = next((str(f).split(":", 1)[1] for f in facts if str(f).startswith("doom:")), "")
        if doom_key not in _J_DOOM_CLASS:
            return
        crime_key = next((str(f).split(":", 1)[1] for f in facts if str(f).startswith("crime:")), "")
        wronged, crime_did = "", ""
        ref_id = deed.get("ref_id") or ""
        _jx = sctx if sctx is not None else {}
        if ref_id:
            try:
                from db import justice_engine as _je_j
                if ("jcase", ref_id) not in _jx:      # once per burst, never per hall witness
                    _jx[("jcase", ref_id)] = _je_j.case_of(conn, ref_id)
                _jcase = _jx[("jcase", ref_id)]
                if _jcase:
                    wronged = _jcase.get("victim_id") or ""
                    crime_did = _jcase.get("deed_id") or ""
                    if not crime_key:
                        crime_key = _jcase.get("crime") or ""
            except Exception as exc:
                print(f"[deeds] judgement case {ref_id} skipped: {exc}")

        def _j_bond(target):
            if not target:
                return 0.0
            if knower == target:
                return STAKE["victim"]
            if _kin(conn, knower, target):
                return STAKE["kin"]
            if _score(conn, knower, target, "OPINION_OF", ctx) >= _J_FOND or _friends(conn, knower, target):
                return STAKE["household"]
            return 0.0

        bond_doomed = _j_bond(doomed)
        bond_wronged = _j_bond(wronged)
        if bond_doomed <= 0.0 and bond_wronged <= 0.0:
            return
        bel_raw, _v_c = "", ""
        if crime_did:
            try:
                from db import dungeon as _du_j
                _v_c, bel_raw = _du_j._knows_belief(conn, knower, crime_did)
            except Exception:
                bel_raw, _v_c = "", ""
        belief = ("believes" if bel_raw in ("certain", "believed")
                  else "disbelieves" if bel_raw == "disbelieved" else "open")
        # HIS belief that THE DOOMED did it, not that the deed happened (review 11-26): a soul who
        # holds the deed without its doer is open; one who holds it WITH a doer who is not the
        # doomed knows another did it. All from his own edge and the deed as he holds it.
        if _v_c in ("", "saw_unknown", "told_unknown", "pieced_unknown"):
            belief = "open"
        elif crime_did and doomed and belief == "believes":
            try:
                if ("jcast", crime_did) not in _jx:
                    _cd = get(conn, crime_did)
                    _jx[("jcast", crime_did)] = {c for c, r in (cast_of(conn, _cd) if _cd else ())
                                                 if r in DOER_ROLES}
                if doomed not in _jx[("jcast", crime_did)]:
                    belief = "disbelieves"
            except Exception as exc:
                print(f"[deeds] judgement cast of {crime_did} skipped: {exc}")
        from db import justice_model as _jm_j
        sev = int((_jm_j.CRIMES.get(crime_key) or {}).get("severity") or 0)
        expected = (_J_EXP_HIGH if sev >= _J_SEV_HIGH
                    else _J_EXP_MID if sev >= _J_SEV_MID else _J_EXP_LOW)
        doom_cls = _J_DOOM_CLASS[doom_key]
        harsh = doom_cls - expected
        w = 0.0
        if doom_cls > 0:
            if bond_doomed > 0.0:
                w -= bond_doomed * _J_DOOMED_BEL[belief] * (1.0 + _J_HARSH_STEP * max(harsh, 0))
            if bond_wronged > 0.0:
                wt = bond_wronged * _J_WRONGED_PUN[belief]
                if harsh < 0:
                    wt *= _J_LIGHT_MULT
                w += wt
        else:
            if bond_doomed > 0.0:
                w += bond_doomed
            if bond_wronged > 0.0:
                w -= bond_wronged * _J_WRONGED_CLR[belief]
        # thin_proof_doom and _wrong_glad are separate causes and read global/truth state; not queried here
        net = w * scale
        if not net:
            return
        actors = list(dict.fromkeys(c for c, r in inv if r == "actor" and c != knower))
        if net > 0:
            op = int(round(_J_OP * net))
            tr = int(round(op / _J_TR_UP_DIV))
        else:
            aw = abs(net)
            op = -int(round(_J_OP * aw))
            tr = -int(round(_J_TR_DN * aw))
        for a in actors:
            try:
                if op:
                    _emit_bump(conn, ctx, knower, a, "OPINION_OF", op)
                if tr:
                    _emit_bump(conn, ctx, knower, a, "TRUST_OF", tr)
            except Exception as exc:
                print(f"[deeds] judgement react {knower}->{a} skipped: {exc}")
        return
    if kind0 in deed_catalog.NEW_KINDS:
        spec = deed_catalog.CATALOG[kind0]
        if spec.regard:
            _react_regard(conn, knower, deed, spec, inv, scale=scale, sctx=ctx)
            return
        if not spec.shame:
            return    # a blameless record deed moves no heart
    statecraft = KINDS.get(deed.get("kind") or "", ("", ""))[0] == "statecraft"
    if not statecraft and not is_shameful(deed):
        # a deed that shames no one still gladdens its beneficiaries
        if not any(c == knower and r == "beneficiary" for c, r in inv):
            return
    kind, w = stake_of(conn, knower, deed, inv, memo)
    if kind == "doer" or w == 0:
        return
    # JEALOUSY J2: learning a partner's affair or a partner's plot against oneself scars the disposition
    # (jealousy_heat.on_deed_learned decides and keeps its own once-per-affair/plot ledger). Only a real
    # learning (scale > 0: a retraction scars nothing), never a rumour, only the betrayed / the victim, and
    # only the kinds it can act on - so a public burst of any other deed pays nothing for it.
    if scale > 0 and kind in ("betrayed", "victim") and not deed.get("rumour") \
            and (deed.get("kind") or "") in ("intimacy", "plot_begun", "conspired", "poison", "assault"):
        try:
            from db import jealousy_heat
            if via == "pieced_unknown":
                j_inv = [cr for cr in inv if cr[1] != "actor"]
            elif actor_only:
                j_inv = [cr for cr in inv if cr[1] != "partner"]
            else:
                j_inv = inv
            jealousy_heat.on_deed_learned(conn, knower, deed, j_inv)
        except Exception as exc:
            print(f"[deeds] jealousy scar skipped: {exc}")
    if w < 0 and any(c == knower and r == "heir" for c, r in inv):
        # THE HEIR DECIDES (user, 10-21): he is wronged as kin only while
        # he grieves; an heir who is glad of the death takes no hurt from it.
        if stance is None:
            row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                             "(d:Deed {id: $d}) RETURN r.stance",
                       {"c": knower, "d": deed_id}) if has_stance_cols(conn) \
                else None
            stance = (row[0] if row else "") or ""
        if stance == "approving":
            return
    for cid, table, delta in _react_moves(deed, inv, knower, kind, w,
                                          statecraft, scale=scale, via=via,
                                          actor_only=actor_only):
        try:
            _emit_bump(conn, ctx, knower, cid, table, delta)
        except Exception as exc:
            print(f"[deeds] react {knower}->{cid} skipped: {exc}")


def _react_moves(deed, inv, knower, kind, w, statecraft, *, scale=1.0,
                 via=None, actor_only=False):
    """The edge moves react() makes for a SIGNED stake: [(doer, table,
    delta)]. Pure - the mind lane's restance reads the same moves to reverse
    or apply an heir's hurt (set_mind_stance)."""
    glad = w > 0
    if not statecraft and kind not in _UNSCALED_STAKES:
        w = w * severity_factor(deed)
    blood = deed.get("kind") in ("murder", "bite", "poison")
    doer_roles = (("actor",) if deed.get("kind") == "pledged"
                  else ("actor", "partner"))
    if via == "pieced_unknown":
        doer_roles = tuple(r for r in doer_roles if r != "actor")
    elif actor_only:
        doer_roles = ("actor",)
    moves = []
    for cid, role in inv:
        if role not in doer_roles or cid == knower:
            continue
        if glad or statecraft:
            op = int(round(30 * w * scale))
            moves.append((cid, "OPINION_OF", op))
            moves.append((cid, "TRUST_OF", int(round(op / 2.0))))
            # D10: a CRUEL deed of state (an execution, a sacrifice, a
            # torture) breeds fear in the wronged, as blood does.
            if statecraft and w < 0 and deed.get("kind") in CRUEL_STATECRAFT:
                moves.append((cid, "FEAR_OF",
                              int(round(20 * abs(w) * scale))))
            continue
        aw = abs(w)
        moves.append((cid, "OPINION_OF", -int(round(30 * aw * scale))))
        moves.append((cid, "TRUST_OF", -int(round(25 * aw * scale))))
        if blood:
            moves.append((cid, "FEAR_OF", int(round(20 * aw * scale))))
    return moves


# ---------------------------------------------------------------------------
# The STANCE (deed reactions P1, 2026-10-21) - what a knower makes of a deed
# ---------------------------------------------------------------------------
# Taken ONCE, as the KNOWS_DEED edge is written (_learn), by RULES: keyed
# dice on stable graph facts, never Python random, never a model call (P2's
# "mind" may later upgrade an enriched soul's; the rules answer always stands
# first). The catalogue (deed_catalog.REACTIONS) says who the deed is done TO
# (subjects -> the PARTY scale) and how everyone else splits (sides -> the
# ONLOOKER scale). The numbers still move where they always did (react); the
# stance is what is remembered and told (known_lines). Readers: known_by,
# knowers_all(stances=True), react (the heir), the echo below.

PARTY_STANCES = ("glad", "dutiful", "neutral", "reluctant", "unwilling",
                 "aggrieved")
ONLOOKER_STANCES = ("approving", "neutral", "against", "grieving")
# A party's stance, signed, for the echo (grieving moves no one at anyone).
PARTY_VALUE = {"glad": 1.0, "dutiful": 0.3, "neutral": 0.0, "reluctant": -0.5,
               "unwilling": -1.0, "aggrieved": -1.0}
DOER_ROLES = ("actor", "partner", "turner", "arranger", "plotter")
# Killing kinds: the victim's kin GRIEVE (and are wronged in the numbers).
_DEATH_DEEDS = ("murder", "poison", "duel_slaying", "lawful_kill",
                "prisoner_executed", "prisoner_sacrificed")
# The soul a subject of an office / rite kind answers to (the weigher reads
# the subject's opinion of him).
_LORD_ROLE = {"office_granted": "lord", "knighting": "lord",
              "oath_of_fealty": "lord", "fosterage": "foster_parent",
              "apprenticeship": "master", "squire_service": "knight"}
# THE ECHO (user, 10-21): one hop, once. A PARTY stance carries to the
# subject's close kin (x0.5) and friends (x0.35) who know the deed and stand
# under the same roof now; the subject's rivals lean the other way (x0.35).
ECHO_BASE = 20
ECHO_KIN, ECHO_FRIEND, ECHO_RIVAL = 0.5, 0.35, 0.35
ECHO_FOND = 40            # opinion of the subject that counts as a friend
# A betrothed subject's own regard of whoever ARRANGED the match moves by
# her stance (unscaled: it was done to her).
PARTY_MOVE = 15
# The ring's poles the bond weigher reads (db/traits.json value_axes: there is
# NO love-match pole in the ring; the nearest are these). A soul who embodies
# or ADMIRES the Lustful pole weighs desire hard; Loyal (to a lover) makes one
# set aside cost more; the dutiful poles accept a match without joy.
_PASSION_POLES = ("Lustful",)
_LOYAL_POLES = ("Loyal",)
_DUTY_POLES = ("Loyal", "Humble", "Content", "Patient", "Chaste")


def _h01(key):
    """Deterministic 0..1 (the de.h01 dice: crc32 mod 100000)."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _stance_ctx(conn, ctx, deed_id):
    """Fill `ctx` (a caller-shared dict) for `deed_id`: the deed, its cast,
    its spec. Reset when the dict last served another deed."""
    if ctx.get("id") == deed_id and "deed" in ctx:
        return ctx
    # what outlives a change of deed: who the player is, whether this burst
    # is the forge's backfill, and a contract's PRESET stances (deed
    # reactions P3: a party who took a view of the match while it was a
    # contract keeps that view when the sealed deed reaches them)
    keep_keys = ("pid", "backfill", "preset", "now_abs")
    if ctx.get("id") in (None, deed_id) and ctx.get("fresh_deed_id") == deed_id:
        keep_keys += ("fresh_deed", "fresh_deed_id", "known_set")
    keep = {k: ctx[k] for k in keep_keys if k in ctx}
    ctx.clear()
    ctx.update(keep)
    ctx["id"] = deed_id
    ctx["deed"] = get(conn, deed_id)
    ctx["inv"] = cast_of(conn, ctx["deed"]) if ctx["deed"] else []
    ctx["spec"] = deed_catalog.CATALOG.get((ctx["deed"] or {}).get("kind") or "")
    if ctx.get("fresh_deed") and ctx.get("fresh_deed_id") == deed_id:
        ctx.setdefault("stanced", {})
    return ctx


def _player_id_of(conn, ctx):
    """The player's id, read ONCE per context (a caller that already holds it
    - life_deeds.mint - seeds ctx['pid']); '' when there is none. The id last
    found is kept on the connection and CONFIRMED by one point read, so a
    single record() does not scan every Character for it; a stale one (the
    Player role moved) falls back to the scan."""
    if "pid" not in ctx:
        try:
            pid = conn.__dict__.get("_sov_player_id") or ""
            if not (pid and _is_player(conn, pid)):
                row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                                 "RETURN p.id ORDER BY p.id LIMIT 1")
                pid = (row[0] if row else "") or ""
                conn.__dict__["_sov_player_id"] = pid
            ctx["pid"] = pid
        except Exception as exc:
            print(f"[deeds] stance read player skipped: {exc}")
            ctx["pid"] = ""
    return ctx["pid"]


def _player_in(conn, ctx, cid):
    """Is `cid` the player? Against the id read once per context - never a
    read per knower on a public deed's burst."""
    return bool(cid) and cid == _player_id_of(conn, ctx)


def _dead_in_cast(conn, ctx):
    """The souls of the deed's cast (involved + its victim) who are dead,
    read ONCE per deed: the dead take no view of anything - the man whose
    death or funeral it is, a murdered victim. (Every knower list a caller
    hands learn - kin_circle, household, spouses_of - is of the living.)"""
    if "dead" not in ctx:
        cast = {c for c, _r in ctx.get("inv") or ()}
        v = (ctx.get("deed") or {}).get("victim_id") or ""
        if v:
            cast.add(v)
        got = set()
        if cast:
            try:
                got = {r[0] for r in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "AND coalesce(c.is_dead, false) = true RETURN c.id",
                    {"ids": sorted(cast)})}
            except Exception as exc:
                print(f"[deeds] stance read dead skipped: {exc}")
        ctx["dead"] = got
    return ctx["dead"]


def _cached(ctx, key, fn):
    if key not in ctx:
        try:
            ctx[key] = fn()
        except Exception as exc:
            print(f"[deeds] stance read {key[0]} skipped: {exc}")
            ctx[key] = set() if key[0] in ("kin", "friends", "rivals",
                                           "fond") else None
    return ctx[key]


def _kin_of(conn, ctx, cid):
    """Close kin (parents, children, siblings - household_generator's test)
    and spouses of `cid`, self out. Once per soul per deed."""
    def read():
        from db.household_generator import close_kin_set
        from db import kin as _kin
        out = set(close_kin_set(conn, cid))
        out |= _kin.answer(conn, "deeds.married", cid,
                           lambda g, c: set(g.mar.get(c, ())), _married_q)
        out.discard(cid)
        return out
    return _cached(ctx, ("kin", cid), read)


def _married_q(conn, cid):
    return {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": cid})}


def _friends_q(conn, cid):
    return {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:IS_FRIEND]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": cid})} - {cid}


def _rivals_set_q(conn, cid):
    return {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": cid})} - {cid}


def _friends_of(conn, ctx, cid):
    from db import kin as _kin
    return _cached(ctx, ("friends", cid), lambda: _kin.answer_social(
        conn, "deeds.friends", cid, lambda g, c: set(g.friend.get(c, ())) - {c}, _friends_q))


def _rivals_of(conn, ctx, cid):
    from db import kin as _kin
    return _cached(ctx, ("rivals", cid), lambda: _kin.answer_social(
        conn, "deeds.rivals_of", cid, lambda g, c: set(g.rival.get(c, ())) - {c}, _rivals_set_q))


def _fond_of(conn, ctx, cid):
    """Souls whose opinion of `cid` is ECHO_FOND or more (one read)."""
    def read():
        snap = _op_all(conn)
        if snap is not None:
            return {a for a, sc in snap[1].get(cid, ()) if sc >= ECHO_FOND} - {cid}
        return {r[0] for r in _rows(
            conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character {id: $b}) "
                  "WHERE r.score >= $f RETURN a.id", {"b": cid, "f": ECHO_FOND})} - {cid}
    return _cached(ctx, ("fond", cid), read)


@pass_memo.snapshot("deeds.char_sheet_all", r"visible_traits|hidden_traits|\bvalues\b|\bdob\b|Character\s*\{")
def _char_sheet_all(conn):
    out = {}
    for cid, vis, hid, vals, dob in _rows(
            conn, "MATCH (c:Character) RETURN c.id, c.visible_traits, c.hidden_traits, c.values, c.dob"):
        if cid:
            out[cid] = (tuple(vis or ()), tuple(hid or ()), tuple(vals or ()), dob)
    return out


def _char_sheet_row(conn, cid):
    snap = _char_sheet_all(conn)
    if snap is not None:
        return snap.get(cid)
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                     "c.visible_traits, c.hidden_traits, c.values, c.dob",
               {"c": cid})
    if not row:
        return None
    return (tuple(row[0] or ()), tuple(row[1] or ()), tuple(row[2] or ()), row[3])


@pass_memo.snapshot("deeds.lovers_all", r"IS_LOVER|is_dead")
def _lovers_all(conn):
    out = {}
    for a, b, da, db_ in _rows(
            conn,
            "MATCH (a:Character)-[:IS_LOVER]->(b:Character) "
            "RETURN a.id, b.id, coalesce(a.is_dead, false), coalesce(b.is_dead, false)"):
        if a and b:
            if not db_:
                out.setdefault(a, set()).add(b)
            if not da:
                out.setdefault(b, set()).add(a)
    return {k: tuple(sorted(v)) for k, v in out.items()}


def _sheet(conn, ctx, cid):
    """(traits, values, age, faith id) of a soul, once per deed."""
    def read():
        row = _char_sheet_row(conn, cid)
        traits = set(row[0]) | set(row[1]) if row else set()
        values = set(row[2]) if row else set()
        age = None
        if row and row[3]:
            try:
                from db.drama_engine import date_of_abs
                now_abs = ctx.get("now_abs")
                if now_abs is None:
                    now_abs = _now(conn)
                    ctx["now_abs"] = now_abs
                g = date_of_abs(now_abs)
                dob = row[3]
                age = g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))
            except Exception:
                age = None
        from db import religion as _rel_sh
        rid, _ = _rel_sh.religion_of(conn, cid)
        return (traits, values, age, rid or "")
    got = _cached(ctx, ("sheet", cid), read)
    return got or (set(), set(), None, "")


def _fort_now(conn, ctx, cid):
    """The Fortification `cid` stands under right now ('' when none):
    LOCATED_IN one node, then CONTAINS climbed (law 3)."""
    def read():
        from db import life_deeds as _ld
        lid = _ld.location_of(conn, cid)
        return _ld.home_fort(conn, lid) if lid else ""
    return _cached(ctx, ("fort", cid), read) or ""


def _subject_roles(spec, mine):
    """The catalogue subject roles a soul holding `mine` plays (the lead role
    also matches 'actor', the second 'partner' - _react_regard's reading)."""
    subjects = set(spec.subjects or ())
    if not subjects:
        return set()
    got = set(mine) & subjects
    roles = spec.roles or ()
    if "actor" in mine and roles and roles[0] in subjects:
        got.add(roles[0])
    if "partner" in mine and len(roles) > 1 and roles[1] in subjects:
        got.add(roles[1])
    return got


def _subject_cids(ctx):
    """Every soul the deed is done TO (the subjects), in cast order."""
    if "subjects" in ctx:
        return ctx["subjects"]
    spec, deed = ctx.get("spec"), ctx.get("deed") or {}
    out = []
    if spec and spec.subjects:
        for c, r in ctx.get("inv") or ():
            if c not in out and _subject_roles(spec, {r}):
                out.append(c)
        v = deed.get("victim_id") or ""
        if v and "victim" in spec.subjects and v not in out:
            out.append(v)
    ctx["subjects"] = out
    return out


def _roles_of(ctx, cid):
    mine = {r for c, r in ctx.get("inv") or () if c == cid}
    if (ctx.get("deed") or {}).get("victim_id") == cid:
        mine.add("victim")
    return mine


def rule_stance(conn, knower, via, ctx):
    """(stance, why) for `knower` learning ctx's deed - THE RULES DECIDER.
    '' when the knower takes no view: the player (his heart is never scored),
    the dead, a doer who is not a subject, and the world-gen BACKFILL (the
    Annals' 'worldgen' knowers; a secret's dealt doers and knowers - ctx
    'backfill'). A world-gen deed a soul learns IN PLAY (confessed, pressed,
    told) is news like any other and takes a view. Everyone else holds one -
    'neutral' at the least."""
    deed, spec = ctx.get("deed"), ctx.get("spec")
    if not deed or not spec or not knower:
        return "", ""
    if via == "worldgen" or ctx.get("backfill"):
        return "", ""
    if _player_in(conn, ctx, knower):
        return "", ""
    if knower in _dead_in_cast(conn, ctx):
        return "", ""         # the dead take no view (never a stance written)
    mine = _roles_of(ctx, knower)
    subj = _subject_roles(spec, mine)
    kind = deed.get("kind") or ""
    if kind == "informed":
        if mine & set(DOER_ROLES):
            return "", ""
        if "victim" in mine:
            return "aggrieved", "victim"
        if "beneficiary" in mine:
            return "approving", "beneficiary"
        return "neutral", ""
    if kind in deed_catalog._ECON_KINDS and spec.family == "statecraft":
        if subj:
            return "aggrieved", "victim"
        if mine & set(DOER_ROLES):
            return "", ""
        from db import virtues
        shows, betrays = virtues.DEED_VIRTUES.get(kind, ((), ()))
        if shows and not betrays:
            return "approving", "virtue"
        if betrays and not shows:
            return "against", "virtue"
    if subj:
        return _party_stance(conn, knower, subj, ctx)
    if mine & set(DOER_ROLES):
        if spec.weigh == "loss":
            return "grieving", "loss"   # the parents of a child lost
        return "", ""
    return _onlooker_stance(conn, knower, mine, ctx)


def _band(s, duty, glad_at=25, keep_at=0, low_at=-25):
    if s >= glad_at:
        return "glad"
    if s >= keep_at:
        return "dutiful" if duty else "neutral"
    if s >= low_at:
        return "dutiful" if duty else "reluctant"
    return "reluctant" if duty and s >= low_at - 20 else "unwilling"


def _why_of(parts, default):
    big = [(abs(v), k) for k, v in parts.items() if abs(v) >= 8]
    return max(big)[1] if big else default


def _weigh_bond(conn, knower, intended, ctx, adjust=None):
    """A match, from the inside: desire and regard for the intended, a lover
    set aside, the gap in years, the intended's faith, and the soul's own
    poles. -> (party stance, why). `adjust` {why key: points}: extra terms a
    caller adds (deed reactions P3: the channel a contract was told by -
    db/contracts.py); None for every deed's own weighing."""
    traits, values, age, faith = _sheet(conn, ctx, knower)
    poles = traits | values
    parts = dict(adjust or {})
    if intended:
        _t2, _v2, age2, faith2 = _sheet(conn, ctx, intended)
        _rmin = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
        if (age is not None and age >= _rmin
                and age2 is not None and age2 >= _rmin):
            # under the romance floor the attraction is the mask (-100), never a feeling
            att = _score(conn, knower, intended, "ATTRACTION_TO", ctx)
            k = 0.5 if poles & set(_PASSION_POLES) else 0.3
            parts["love_match" if att > 0 else "no_desire"] = att * k
        parts["opinion"] = _score(conn, knower, intended, "OPINION_OF", ctx) * 0.3
        if age is not None and age2 is not None:
            gap = abs(age - age2)
            if gap > 25:
                parts["age_gap"] = -35
            elif gap > 15:
                parts["age_gap"] = -20
            elif gap > 10:
                parts["age_gap"] = -8
        if faith and faith2 and faith != faith2:
            parts["faith"] = -30 if "Zealous" in poles else -12
    _lsnap = _lovers_all(conn)
    if _lsnap is not None:
        lovers = [x for x in _lsnap.get(knower, ()) if x != intended]
    else:
        lovers = [r[0] for r in _rows(
            conn, "MATCH (x:Character {id: $a})-[:IS_LOVER]-(y:Character) "
                  "WHERE coalesce(y.is_dead, false) = false "
                  "RETURN DISTINCT y.id ORDER BY y.id", {"a": knower})
            if r[0] != intended]
    if lovers:
        parts["set_aside_lover"] = -35 - (15 if poles & set(_LOYAL_POLES) else 0)
    duty = bool(poles & set(_DUTY_POLES))
    s = sum(parts.values()) + (_h01(f"stance|{ctx['id']}|{knower}") - 0.5) * 10
    st = _band(s, duty)
    return st, _why_of(parts, "duty" if st == "dutiful" else "match")


def _weigh_office(conn, knower, ctx):
    """An office, a rite, a placement: what the soul thinks of the lord (or
    the foster house) it binds them to, and Ambitious / Content."""
    kind = ctx["deed"].get("kind") or ""
    traits, values, _age, _f = _sheet(conn, ctx, knower)
    parts = {}
    want = _LORD_ROLE.get(kind, "")
    spec = ctx["spec"]
    lords = [c for c, r in ctx["inv"] if c != knower and want and (
        r == want or (r == "partner" and len(spec.roles) > 1
                      and spec.roles[1] == want))]
    if lords:
        parts["opinion"] = _score(conn, knower, lords[0], "OPINION_OF", ctx) * 0.5
    if "Ambitious" in traits:
        parts["ambition"] = 25
    if "Content" in traits:
        parts["content"] = -20
    if kind == "vows":
        if "Zealous" in traits or "Zealous" in values:
            parts["faith"] = 30
        if "Lustful" in traits:
            parts["lust"] = -25
    s = sum(parts.values()) + (_h01(f"stance|{ctx['id']}|{knower}") - 0.5) * 10
    duty = bool((traits | values) & set(_DUTY_POLES))
    st = _band(s, duty, glad_at=20, keep_at=-10, low_at=-35)
    return st, _why_of(parts, "duty" if st == "dutiful" else "office")


def _party_stance(conn, knower, subj_roles, ctx):
    """The PARTY scale: the deed was done TO or FOR the knower."""
    spec, deed, inv = ctx["spec"], ctx["deed"], ctx["inv"]
    w = spec.weigh
    if w == "crime":
        return "aggrieved", "victim"
    if w == "loss":
        return "grieving", "loss"
    if w == "life":
        return "glad", "new_life"
    if w in ("bond", "jilt"):
        others = [c for c in _subject_cids(ctx) if c != knower]
        if w == "jilt":
            others = [c for c, r in inv if r in ("actor", "jilter")
                      and c != knower] or others
        st, why = _weigh_bond(conn, knower, others[0] if others else "", ctx)
        if w == "jilt":
            # a match she never wanted is a match she is glad to lose
            if st in ("reluctant", "unwilling"):
                return "glad", "freed"
            if st == "neutral":
                return "neutral", why
            return "aggrieved", "jilted"
        return st, why
    if w in ("office", "rite"):
        return _weigh_office(conn, knower, ctx)
    if w == "inherit":
        traits, _v, _a, _f = _sheet(conn, ctx, knower)
        if {"Ambitious", "Greedy"} & traits:
            return "glad", "ambition"
        return "dutiful", "duty"
    if w == "favour":
        givers = [c for c, r in inv if r in DOER_ROLES and c != knower]
        if givers and _score(conn, knower, givers[0], "OPINION_OF", ctx) <= -40:
            return "reluctant", "grudge"
        return "glad", "favour"
    if w == "gain":
        lead = spec.roles[0] if spec.roles else ""
        return ("glad", "gain") if lead in subj_roles else ("aggrieved", "loss")
    if w == "statecraft":
        memo = ctx.setdefault("memo", {}).setdefault(knower, {})
        _k, sw = stake_of(conn, knower, deed, inv, memo)   # react reuses it
        if sw > 0:
            return "glad", "state"
        if sw < 0:
            return "aggrieved", "state"
        return "neutral", "state"
    return "neutral", ""


def _heir_stance(conn, knower, ctx):
    """THE HEIR DECIDES (user, 10-21: not glad automatically): he grieves,
    unless he thought ill of the dead (<= -20) AND is Ambitious or Greedy."""
    deed = ctx["deed"]
    dead = deed.get("victim_id") or next(
        (c for c, r in ctx["inv"] if r == "deceased"), "")
    traits, _v, _a, _f = _sheet(conn, ctx, knower)
    if dead and _score(conn, knower, dead, "OPINION_OF", ctx) <= -20 \
            and {"Ambitious", "Greedy"} & traits:
        return "approving", "heir_ambition"
    return "grieving", "heir"


def _opinion_band(op, up="approving"):
    if op >= -20:
        return up
    if op <= -50:
        return "against"
    return "neutral"


def _wrong_interested(conn, ctx):
    """Every soul stake_of could find a tie for on ctx's deed - the victim's
    kin, friends and the fond (household), the doers' kin, spouses (the
    betrayed), friends and rivals, anyone in the cast - read ONCE per deed.
    None of them = a bystander, with no per-knower read. A deed whose facts
    wake the strict faiths (married_other / kin / minor) has no shortcut:
    the faith stake is the knower's own, so every knower is 'interested'."""
    if "interested" in ctx:
        return ctx["interested"]
    deed, inv = ctx["deed"], ctx["inv"]
    facts = deed.get("facts") or []
    if any(f in facts for f in ("married_other", "kin", "minor")):
        ctx["interested"] = _Everyone()
        return ctx["interested"]
    s = {c for c, _r in inv}
    v = deed.get("victim_id") or ""
    if v:
        s |= {v} | _kin_of(conn, ctx, v) | _friends_of(conn, ctx, v) \
            | _fond_of(conn, ctx, v)
    for d in {c for c, r in inv if r in ("actor", "partner")}:
        s |= _kin_of(conn, ctx, d) | _friends_of(conn, ctx, d) \
            | _rivals_of(conn, ctx, d)
    ctx["interested"] = s
    return s


class _Everyone:
    def __contains__(self, _x):
        return True


def _onlooker_stance(conn, knower, mine, ctx):
    """The ONLOOKER scale: approving / neutral / against / grieving."""
    spec, deed, inv = ctx["spec"], ctx["deed"], ctx["inv"]
    if "heir" in mine:
        return _heir_stance(conn, knower, ctx)
    if _exempt_same_sex_deed(conn, knower, deed, inv):
        return ("neutral", "bystander")    # judged by the viewer (user, 2026-11-04)
    sides = spec.sides
    subjects = _subject_cids(ctx)
    if sides == "wrong":
        if knower not in _wrong_interested(conn, ctx):
            # no tie to the deed at all (read once per deed, not per
            # knower - a public deed teaches dozens): stake_of's bystander
            return (("against", "shame") if is_shameful(deed)
                    else ("neutral", "bystander"))
        memo = ctx.setdefault("memo", {}).get(knower)
        if memo is None:
            memo = warm_stake_memo(conn, knower, [(deed, inv)])
            ctx["memo"][knower] = memo
        k, w = stake_of(conn, knower, deed, inv, memo)
        if k == "doer":
            return "", ""
        if w > 0:
            return "approving", k
        if k == "kin":
            return (("grieving", "kin_of_dead") if deed.get("kind") in _DEATH_DEEDS
                    else ("against", "kin_of_victim"))
        if k in ("betrayed", "rival", "faith", "household", "doer_kin"):
            return "against", k
        return ("against", "shame") if is_shameful(deed) else ("neutral",
                                                               "bystander")
    if sides == "state":
        memo = ctx.setdefault("memo", {}).setdefault(knower, {})
        k, w = stake_of(conn, knower, deed, inv, memo)   # react reuses it
        if w > 0:
            return "approving", k or "state"
        if w < 0:
            return "against", k or "state"
        return "neutral", "state"
    if sides == "joy":
        bond = spec.weigh == "bond"
        for s in subjects:
            if knower in _kin_of(conn, ctx, s):
                # each family judges the OTHER party (a bond); else the soul
                if bond:
                    other = next((o for o in subjects if o != s), "")
                    if other:
                        st = _opinion_band(_score(conn, knower, other,
                                                  "OPINION_OF", ctx))
                        _t, kv, _a, kf = _sheet(conn, ctx, knower)
                        _t2, _v2, _a2, of = _sheet(conn, ctx, other)
                        if st == "approving" and kf and of and kf != of \
                                and ("Zealous" in _t or "Zealous" in kv):
                            # KIN BEFORE FAITH: it is the family's tie that makes the
                            # stance strong (the mind lane asks it); the faith
                            # only sets which way it falls
                            return "against", "kin_of_subject"
                        return st, "kin_of_subject"
                return (_opinion_band(_score(conn, knower, s, "OPINION_OF", ctx)),
                        "kin_of_subject")
        for s in subjects:
            if knower in _friends_of(conn, ctx, s):
                return "approving", "friend_of_subject"
        return "neutral", ""
    if sides == "grief":
        if mine & {"mourner", "chief_mourner"}:
            return "grieving", "mourner"
        mourned = [c for c, r in inv if r == "deceased"]
        if deed.get("victim_id"):
            mourned.append(deed["victim_id"])
        if spec.weigh == "loss" and not spec.subjects:
            # a child lost unborn or still: its kin are its parents' kin
            mourned += [c for c, r in inv if r in ("actor", "father")]
        if spec.subjects and not mourned:
            mourned = list(subjects)
        for s in dict.fromkeys(mourned):
            if knower in _kin_of(conn, ctx, s):
                return "grieving", "kin_of_dead"
            if knower in _friends_of(conn, ctx, s):
                return "grieving", "friend_of_dead"
        return "neutral", ""
    if sides == "grievance":
        for s in subjects:
            if knower in _kin_of(conn, ctx, s):
                return "against", "kin_of_subject"
            if knower in _friends_of(conn, ctx, s):
                return "against", "friend_of_subject"
        return "neutral", ""
    if sides == "houses":
        lead = spec.roles[0] if spec.roles else ""
        for s in subjects:
            if knower in _kin_of(conn, ctx, s):
                is_lead = lead in _subject_roles(spec, _roles_of(ctx, s))
                return (("approving", "kin_of_subject") if is_lead
                        else ("against", "kin_of_subject"))
        return "neutral", ""
    return "neutral", ""


# Onlooker axes whose circle react() ALREADY moves by the knower's own tie: a
# crime's victim's kin, household and friends fall toward the doer through
# stake_of ('wrong'); a deed of state's through its delegations ('state'). An
# echo there would move the same pair twice (Argon P1 review) - so the echo
# runs only where react leaves the circle unmoved: a match and its arrangers,
# a slight, a favour, a rite.
_SCORED_SIDES = ("wrong", "state")


def _echoes(ctx):
    """Does ctx's deed carry an echo at all (its circle not already scored)?"""
    spec = ctx.get("spec")
    return (bool(spec) and spec.kind != "informed"
            and (spec.sides or "") not in _SCORED_SIDES)


def _echo_targets(ctx, subject):
    """Whom the subject's circle turns toward: whoever ARRANGED it, else the
    doers who are not themselves subjects. [] = no echo."""
    inv = ctx.get("inv") or ()
    subs = set(_subject_cids(ctx))
    arr = [c for c, r in inv if r == "arranger" and c != subject]
    if arr:
        return list(dict.fromkeys(arr))
    return list(dict.fromkeys(c for c, r in inv if r in ("actor", "partner")
                              and c not in subs and c != subject))


def _stanced(conn, ctx):
    """{subject: party stance} of the subjects who have taken one (read once
    per context; _after_stance keeps it current)."""
    if "stanced" not in ctx:
        subs = _subject_cids(ctx)
        got = {}
        if subs:
            for cid, st in _rows(
                    conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                          "WHERE c.id IN $s AND r.stance <> '' "
                          "RETURN c.id, r.stance ORDER BY c.id",
                    {"d": ctx["id"], "s": subs}):
                got[cid] = st
            if ctx.get("spec") is not None and ctx["spec"].weigh == "bond":
                # a subject who disbelieves the tale holds no stance (rev3 R3-A)
                _rw_map = ctx.get("react_w") or {}
                got = {c: st for c, st in got.items()
                       if (_rw_map[c] if c in _rw_map else _stored_w(conn, c, ctx["id"]))}
        ctx["stanced"] = got
    return ctx["stanced"]


def _echo_tie(conn, ctx, subject, receiver):
    """The receiver's signed echo weight toward `subject`'s stance."""
    if receiver in _kin_of(conn, ctx, subject):
        return ECHO_KIN
    if receiver in _friends_of(conn, ctx, subject) \
            or receiver in _fond_of(conn, ctx, subject):
        return ECHO_FRIEND
    if receiver in _rivals_of(conn, ctx, subject):
        return -ECHO_RIVAL
    return 0.0


def _echo_best(conn, ctx, receiver, stanced=None):
    """What an echo WOULD move for `receiver`: {target: delta}, per target the
    strongest stanced subject's pull (the reading half of _echo_into, so the
    mind lane's restance can ask the same question of an old and a new
    stance). `stanced`: {subject: party stance} to read instead of the
    context's own. {} when nothing echoes."""
    if not receiver or receiver in _subject_cids(ctx):
        return {}
    if not _echoes(ctx):
        return {}             # react already scores this circle's tie
    if _roles_of(ctx, receiver) & set(DOER_ROLES):
        return {}             # who did or arranged it holds his own view
    best = {}
    held = stanced if stanced is not None else _stanced(conn, ctx)
    for subj, st in sorted(held.items()):
        v = PARTY_VALUE.get(st, 0.0)
        if not v or subj == receiver:
            continue
        tie = _echo_tie(conn, ctx, subj, receiver)
        if not tie:
            continue
        if _player_in(conn, ctx, receiver):
            return {}         # THE PLAYER'S HEART IS NEVER SCORED
        here = _fort_now(conn, ctx, subj)
        if not here or _fort_now(conn, ctx, receiver) != here:
            continue
        for t in _echo_targets(ctx, subj):
            if t == receiver:
                continue
            d = ECHO_BASE * v * tie
            if abs(d) > abs(best.get(t, 0.0)):
                best[t] = d
    return {t: int(round(d)) for t, d in best.items() if int(round(d))}


def _echo_into(conn, ctx, receiver, day):
    """ONE echo for `receiver` over every stanced subject: per target the
    strongest subject's pull, applied once and marked (echo_day). Only a
    receiver under the subject's own roof (she sees how it is taken); the
    rest hear it with the word (P4). Returns {target: delta} applied."""
    best = _echo_best(conn, ctx, receiver)
    if not best:
        return {}
    for t, d in sorted(best.items()):
        _emit_bump(conn, ctx, receiver, t, "OPINION_OF", d)
    if "_echo_buf" in ctx:
        ctx["_echo_buf"].append((receiver, int(day)))
    else:
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) SET r.echo_day = $e",
                     {"c": receiver, "d": ctx["id"], "e": int(day)})
    ctx.setdefault("echoed", set()).add(receiver)
    return best


def _stored_w(conn, knower, deed_id):
    """The knower's stored belief weight (react_w) of a deed, 100 for a doer,
    an eyewitness, a pre-Word edge or a world without the columns - read the
    way set_belief reads it."""
    if not has_word_cols(conn):
        return 100
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) RETURN r.via, r.belief, r.react_w",
               {"c": knower, "d": deed_id})
    if not row:
        return 100
    raw_bel = row[1] or ""
    return (int(row[2] or 0) if raw_bel
            else BELIEF_W.get(belief_of(row[0] or "", raw_bel), 100))


def _rescale_party_move(conn, knower, deed_id, old_w, new_w):
    """A bond subject's belief changed (set_belief, a second source): her
    regard of whoever arranged it follows her stance at the NEW weight less
    what it moved at the old (L4644). Never raises."""
    try:
        if old_w == new_w:
            return
        cur = stance_of(conn, knower, deed_id)
        v = PARTY_VALUE.get((cur or {}).get("stance") or "", 0.0)
        if not v:
            return
        ctx = {}
        _stance_ctx(conn, ctx, deed_id)
        if not ctx.get("deed") or ctx["spec"].weigh != "bond"                 or knower not in _subject_cids(ctx):
            return
        d = (int(round(PARTY_MOVE * v * new_w / 100.0))
             - int(round(PARTY_MOVE * v * old_w / 100.0)))
        if not d:
            return
        from db.drama_engine import _bump_edge
        for t in dict.fromkeys(c for c, r in ctx["inv"]
                               if r == "arranger" and c != knower):
            _bump_edge(conn, knower, t, "OPINION_OF", d)
    except Exception as exc:
        print(f"[deeds] party rescale {deed_id} skipped: {exc}")


def _after_stance(conn, knower, stance, minute, ctx, fresh_echo=False):
    """What a newly written stance sets moving: a PARTY stance carries to the
    subject's circle who already know (echo) and moves the subject's own
    regard of whoever arranged a match; an onlooker who learns of a deed
    whose subject has already taken a party stance takes the echo now."""
    if not ctx.get("deed"):
        return
    day = max(1, int(minute or 0) // 1440)
    subs = _subject_cids(ctx)
    if knower in subs:
        if stance not in PARTY_STANCES and stance != "grieving":
            return
        w = 1.0
        if ctx["spec"].weigh == "bond":
            # scaled by what he believes of it (react_w, The Word): a tale he
            # disbelieves gives him no stance at all - no echo (L4644, rev3 R3-A)
            rw = (ctx.get("react_w") or {}).get(knower)
            w = int(_stored_w(conn, knower, ctx["id"]) if rw is None
                    else rw) / 100.0
            if not w:
                return
        _stanced(conn, ctx)[knower] = stance
        v = PARTY_VALUE.get(stance, 0.0)
        if not v:
            return
        if ctx["spec"].weigh == "bond":       # (the player took no stance)
            arr = [c for c, r in ctx["inv"] if r == "arranger" and c != knower]
            if arr and w:
                for t in dict.fromkeys(arr):
                    _emit_bump(conn, ctx, knower, t, "OPINION_OF",
                               int(round(PARTY_MOVE * v * w)))
        if not _echoes(ctx):
            return
        ks = ctx.get("known_set")
        if (ctx.get("fresh_deed") and ctx.get("fresh_deed_id") == ctx.get("id")
                and ks is not None and ks.issubset(subs)):
            return
        echoed = ctx.get("echoed") or ()
        for cid, echo in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "RETURN c.id, coalesce(r.echo_day, 0) ORDER BY c.id",
                {"d": ctx["id"]}):
            if cid == knower or int(echo or 0) or cid in echoed:
                continue
            _echo_into(conn, ctx, cid, day)
        return
    if _echoes(ctx) and _stanced(conn, ctx):
        # Once per knower: a deed re-learned by a second road does not fire
        # its echo again (echo_day marks the one already taken - L4643).
        if knower in (ctx.get("echoed") or ()):
            return
        if not fresh_echo:
            done = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                              "(d:Deed {id: $d}) RETURN coalesce(r.echo_day, 0)",
                        {"c": knower, "d": ctx["id"]})
            if done and int(done[0] or 0):
                return
        _echo_into(conn, ctx, knower, day)


# The stance as plain narration for the prompt's known-deeds block (fixed
# narration, second person; never a spoken line).
STANCE_WORDS = {
    "glad": "You are glad of it.",
    "dutiful": "You accept it as your duty.",
    "neutral": "You take no side in it.",
    "reluctant": "You go along with it reluctantly.",
    "unwilling": "You are set against it.",
    "aggrieved": "You hold it a wrong done to you.",
    "approving": "You approve of it.",
    "against": "You think ill of it.",
    "grieving": "You grieve over it.",
}
# How much a held stance makes a deed worth raising (known_lines' weight for
# a deed carried by its stance alone).
_STANCE_WEIGHT = {"glad": 0.8, "dutiful": 0.5, "neutral": 0.15,
                  "reluctant": 0.7, "unwilling": 1.0, "aggrieved": 1.0,
                  "approving": 0.5, "against": 0.6, "grieving": 0.8}


def stance_of(conn, knower, deed_id):
    """{stance, stance_by, stance_day, stance_why, echo_day} of a knower's
    KNOWS_DEED ({} when they do not know it or the world has no stances)."""
    if not has_stance_cols(conn):
        return {}
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) RETURN r.stance, r.stance_by, "
                     "r.stance_day, r.stance_why, r.echo_day",
               {"c": knower, "d": deed_id})
    if not row:
        return {}
    return {"stance": row[0] or "", "stance_by": row[1] or "",
            "stance_day": int(row[2] or 0), "stance_why": row[3] or "",
            "echo_day": int(row[4] or 0)}


# ---------------------------------------------------------------------------
# THE MIND LANE's door into the stance (deed reactions P2, 2026-10-21)
# ---------------------------------------------------------------------------
# db/reaction_lane asks an ENRICHED soul's model what it makes of a deed that
# has come to it; the answer REPLACES the rules stance written by _learn
# (stance_by 'mind', stance_why 'mind') through set_mind_stance, which moves
# the numbers only by the DIFFERENCE the rules stance had already moved them.

# Why-keys (rule_stance's second value) that mark a STRONG tie to a deed - the
# victim, a victim's or subject's kin, a beneficiary, the heir, the spouse
# betrayed. An ordinary bystander, a friend, a rival or an onlooker of public
# news holds none of them and is never asked (the mind lane's budget).
STRONG_WHY = frozenset((
    "victim", "kin_of_victim", "kin_of_dead", "kin_of_subject", "kin",
    "beneficiary", "betrayed", "heir", "heir_ambition", "loss",
    # a deed of state's own strong ties (war_deeds / dungeon / council stakes)
    # and the mourner of a death - asked as well (Argon P2 review)
    "spouse", "claimant", "defender", "mourner"))
HEIR_WHY = frozenset(("heir", "heir_ambition"))


def asks_the_mind(ctx, knower, stance, why):
    """Does this knower's fresh stance earn a model decision (reaction_lane)?
    True for a SUBJECT of the deed (a party stance) or one holding a strong
    tie (STRONG_WHY). Cheap: it reads only what the stance pass already knew."""
    if not stance or not ctx.get("deed") or not ctx.get("spec"):
        return False
    if knower in _subject_cids(ctx):
        return True
    return why in STRONG_WHY


def _ask_the_mind(conn, knower, deed_id, via, stance, why, minute, ctx):
    """_learn's hook (after the rules stance and its echo are written): queue
    the soul for the mind lane when it earns one. Never raises."""
    if ctx.get("backfill") or via == "worldgen":
        return False
    if not asks_the_mind(ctx, knower, stance, why):
        return False
    from db import reaction_lane
    return reaction_lane.request(
        conn, knower, "stance",
        {"deed_id": deed_id, "via": via or "", "rule": stance,
         "why": why or ""}, None)      # None: asked as of the game's NOW


def _restance_heir(conn, knower, ctx, old, stance):
    """An HEIR the mind lane re-stanced: react() wrongs him as kin only while
    he does not approve (an approving heir takes no hurt - P1). When the
    change crosses that line, the hurt react() moved is applied (he now
    grieves, or is neutral) or taken back (he now approves) - the SAME moves
    (_react_moves), once, and only for a knower whose heart react() had
    scored (a REACT_VIAS learning)."""
    wronged_old, wronged_new = old != "approving", stance != "approving"
    if wronged_old == wronged_new:
        return
    deed, inv = ctx["deed"], ctx["inv"]
    if _is_player(conn, knower):
        return
    v = via_of(conn, knower, ctx["id"])
    if v not in REACT_VIAS:
        return
    kind0 = deed.get("kind") or ""
    if kind0 in deed_catalog.NEW_KINDS:
        spec = deed_catalog.CATALOG[kind0]
        if spec.regard or not spec.shame:
            return
    statecraft = KINDS.get(kind0, ("", ""))[0] == "statecraft"
    if not statecraft and not is_shameful(deed):
        return
    kind, w = stake_of(conn, knower, deed, inv)
    if kind == "doer" or w >= 0:
        return
    from db.drama_engine import _bump_edge
    sign = 1 if wronged_new else -1
    for cid, table, delta in _react_moves(deed, inv, knower, kind, w,
                                          statecraft, via=v):
        try:
            _bump_edge(conn, knower, cid, table, sign * delta)
        except Exception as exc:
            print(f"[deeds] heir restance {knower}->{cid} skipped: {exc}")


def set_mind_stance(conn, knower, deed_id, stance, minute=None):
    """The model's stance REPLACES the rules one (stance_by 'mind'). Returns
    the OLD stance ('' when the soul holds none - a doer, the player: nothing
    to replace, nothing written), or None when it knows no such deed.

    The numbers follow the difference and no more: a bond's subject's own
    regard of whoever ARRANGED it (PARTY_MOVE x the value of each stance), and
    - only where the echo has ALREADY FIRED for a receiver (echo_day set) - the
    receiver's echo of the new stance less the echo of the old. A receiver who
    has not echoed yet reads the new stance when he does. Never double."""
    cur = stance_of(conn, knower, deed_id)
    if not cur:
        return None
    old = cur["stance"]
    if not old or stance not in PARTY_STANCES + ONLOOKER_STANCES:
        return ""
    m = int(minute if minute is not None else _now(conn))
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                 "(d:Deed {id: $d}) SET r.stance = $s, r.stance_by = 'mind', "
                 "r.stance_day = $sd, r.stance_why = 'mind'",
                 {"c": knower, "d": deed_id, "s": stance,
                  "sd": max(1, m // 1440)})
    if stance == old:
        return old
    ctx = {}
    _stance_ctx(conn, ctx, deed_id)
    if ctx.get("deed") and any(c == knower and r == "heir"
                               for c, r in ctx["inv"]):
        _restance_heir(conn, knower, ctx, old, stance)
        return old
    if not ctx.get("deed") or knower not in _subject_cids(ctx):
        return old
    if old not in PARTY_STANCES + ("grieving",) \
            or stance not in PARTY_STANCES + ("grieving",):
        return old
    if ctx["spec"].weigh == "bond" and not _stored_w(conn, knower, deed_id):
        return old   # a disbelieved tale: no stance to move, no echo (rev3 R3-A)
    from db.drama_engine import _bump_edge
    held = dict(_stanced(conn, ctx))
    before = dict(held, **{knower: old})
    after = dict(held, **{knower: stance})
    ctx["stanced"] = after
    if ctx["spec"].weigh == "bond":
        # at the weight he believes it (react_w), as _after_stance moved it
        w = _stored_w(conn, knower, deed_id) / 100.0
        d = (int(round(PARTY_MOVE * PARTY_VALUE.get(stance, 0.0) * w))
             - int(round(PARTY_MOVE * PARTY_VALUE.get(old, 0.0) * w)))
        if d:
            for t in dict.fromkeys(c for c, r in ctx["inv"]
                                   if r == "arranger" and c != knower):
                _bump_edge(conn, knower, t, "OPINION_OF", d)
    if _echoes(ctx):
        for cid, echo in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "RETURN c.id, coalesce(r.echo_day, 0) ORDER BY c.id",
                {"d": deed_id}):
            if cid == knower:
                continue
            if not int(echo or 0):
                # NOT ECHOED YET (a neutral rules stance echoes nothing, and
                # an echo that moved nothing is never marked): the new stance
                # is his FIRST echo - applied once and marked, so a rules
                # 'neutral' the mind upgrades to 'unwilling' still reaches
                # the circle (Argon P2 review).
                _echo_into(conn, ctx, cid, max(1, m // 1440))
                continue
            b = _echo_best(conn, ctx, cid, before)
            a = _echo_best(conn, ctx, cid, after)
            for t in sorted(set(a) | set(b)):
                diff = a.get(t, 0) - b.get(t, 0)
                if diff:
                    _bump_edge(conn, cid, t, "OPINION_OF", diff)
    return old


def restance(conn, knower, deed_id, stance, why="", by="rule", minute=None):
    """MOVE a stance a soul already holds (deed reactions P3: a contract
    party who learned the sealed deed before they were told of the match
    takes the worse view the contract's rules give them - db/contracts.py).
    An UPDATE of an existing KNOWS_DEED, never a CREATE (learn stays the one
    door to knowing). No echo is re-run: the circle echoed the first view.
    -> True when a row was moved."""
    if not knower or not deed_id or not stance or not has_stance_cols(conn):
        return False
    m = int(minute if minute is not None else _now(conn))
    try:
        if not _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN r.via",
                    {"c": knower, "d": deed_id}):
            return False
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                     "(d:Deed {id: $d}) SET r.stance = $st, r.stance_by = $sb, "
                     "r.stance_day = $sd, r.stance_why = $sw",
                     {"c": knower, "d": deed_id, "st": stance,
                      "sb": by or "rule", "sd": max(1, m // 1440),
                      "sw": why or ""})
        return True
    except Exception as exc:
        print(f"[deeds] restance {deed_id} skipped: {exc}")
        return False


# The witness's choices. press: bring it before the court (the case goes
# 'accused'); tell: carry it to the betrayed or the lord; confront: face the
# doer; leverage: keep it, and hold it over them; silent: keep it to oneself.
# abet: KEEP THEIR SECRET (D5) - a witness who is fond of the doers pledges
# silence; it mints a complicity deed (abet), the pair warm to them, and they
# answer for it if the affair is ever pressed.
CHOICES = ("press", "tell", "confront", "leverage", "silent", "abet")

# The private-act kinds a witness may keep secret, and the only deeds of the
# PLAYER'S that an NPC witness acts on (his crimes have their own catch lanes).
ABETTABLE_KINDS = ("intimacy", "tenderness", "self_pleasure", "concealment")
ABET_FOND_FLOOR = 20


def _holds_secret_of_kind(conn, cid, kind, skip_id=""):
    rows = _rows(conn,
                 "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                 "WHERE d.kind = $k AND r.role IN ['actor', 'partner'] "
                 "AND coalesce(d.part_of, '') = '' AND d.id <> $s "
                 "RETURN d.id ORDER BY d.id", {"c": cid, "k": kind, "s": skip_id})
    return bool(rows)


def _abet_weight(conn, knower, deed, stake_kind, traits, doers):
    """The weight of keeping the doers' secret: fond of BOTH (the MIN of the
    knower's opinion of each doer), a beneficiary, a keeper of a secret of the
    same kind, a faith (or a county) that names no crime."""
    if (deed.get("kind") or "") not in ABETTABLE_KINDS:
        return 0.0
    if stake_kind in ("victim", "betrayed") or not doers:
        return 0.0
    others = [d for d in doers if d != knower]
    if not others:
        return 0.0
    fond = min(_score(conn, knower, d, "OPINION_OF") for d in others)
    if fond < ABET_FOND_FLOOR:
        return 0.0
    p = 0.5 * min(1.0, (fond - ABET_FOND_FLOOR) / 60.0)
    if stake_kind == "beneficiary":
        p += 0.25
    if stake_kind == "kin":
        p *= 0.5
    if _holds_secret_of_kind(conn, knower, deed.get("kind") or "",
                             deed.get("part_of") or deed["id"]):
        p *= 1.5
    if not deed.get("crime_key"):
        p *= 1.3
    if not _strict_faith(conn, knower):
        p *= 1.2
    if "Honest" in traits or "Just" in traits:
        p *= 0.5
    return round(p, 4)


def witness_choice(conn, knower, deed, forbid=(), sctx=None):
    """What a knower does about a deed — ONE keyed roll on stake, station,
    fear, regard and nature. Never asked of the player (he chooses).
    forbid: choices struck out of the roll (a deed of the PLAYER'S is never
    pressed nor burst in upon)."""
    ctx_ok = bool(sctx and sctx.get("id") == deed.get("id"))
    inv = sctx["inv"] if (ctx_ok and "inv" in sctx) else None
    memo = (sctx.get("memo") or {}).get(knower) if ctx_ok else None
    kind, w = stake_of(conn, knower, deed, inv=inv, memo=memo)
    if kind == "doer":
        return "silent"
    # A sworn member of the ring a plot deed belongs to is one of its doers too, though the
    # deed's cast names only who did that step (a supporter who joined later knows the
    # founding 'plot_begun' but is no actor in it). He never presses or tells his own ring's
    # deed through this roll - betraying it is the plots' own 'informed' lane
    # (plots.record_informed). Found 11-04: court_plots_handoff_probe HH.5, the supporter
    # pressed the leader's plot_begun and the plot fell 'exposed' within the fortnight.
    if (deed.get("kind") or "") in ("plot_begun", "conspired", "pledged") and deed.get("ref_id"):
        try:
            from db import plots as _plots_wc
            if any(m["cid"] == knower for m in _plots_wc.members_of(conn, deed["ref_id"])):
                return "silent"
        except Exception as _e_wc:
            print(f"[deeds] plot ring unread for {deed.get('id')}: {_e_wc}")
    traits, _piety, k_noble = _traits(conn, knower)
    all_doers = [c for c, r in (inv if inv is not None else involved(conn, deed["id"]))
                 if r in ("actor", "partner")]
    if w > 0:
        # GLAD: he gains by it. Never press it, never carry it to the
        # wronged, never face the doer; he keeps it, or holds it over
        # someone (the SUPPORTS design note: press 0, silent and leverage
        # up). Same keyed die as the wronged path, which is untouched.
        p = {"press": 0.0, "tell": 0.0, "confront": 0.0,
             "leverage": 0.0, "silent": 0.6, "abet": 0.0}
        if "Deceitful" in traits or "Greedy" in traits \
                or "Ambitious" in traits:
            p["leverage"] = 0.4 * max(w, 0.3)
        if "Honest" in traits:
            p["leverage"] = 0.0
        p["abet"] = _abet_weight(conn, knower, deed, kind, traits, all_doers)
        for c in forbid:
            p[c] = 0.0
        total = sum(p.values()) or 1.0
        roll = int(h(f"{deed['id']}|{knower}|choice"), 16) / 0xFFFFFFFF * total
        acc = 0.0
        for c in CHOICES:
            acc += p[c]
            if roll < acc:
                return c
        return "silent"
    w = abs(w)
    doers = all_doers
    actor = doers[0] if doers else ""
    a_noble = _traits(conn, actor)[2] if actor else False
    fear = max(0, _score(conn, knower, actor, "FEAR_OF")) if actor else 0
    fond = _score(conn, knower, actor, "OPINION_OF") if actor else 0
    crime = bool(deed.get("crime_key")) or (
        _is_faith_condemned_deed(deed)
        and _is_vampire_condemning_clergy(conn, knower))
    p = {
        "press": (0.7 * w) if crime else 0.0,
        "tell": 0.4 * w,
        "confront": 0.3 * w if kind in ("victim", "betrayed", "kin") else 0.05,
        "leverage": 0.0,
        "silent": 0.25,
        "abet": 0.0,
    }
    # The cost of pressing upward (plan §2, class): a commoner weighs it
    # hard, and would sooner carry it to someone who can.
    if a_noble and not k_noble:
        p["press"] *= 0.4
        p["tell"] *= 1.3
        p["confront"] *= 0.3
    p["press"] *= 1.0 - min(fear, 100) / 200.0
    p["confront"] *= 1.0 - min(fear, 100) / 100.0
    if fond >= 40:
        p["press"] *= 0.5
        p["silent"] += 0.2
    if "Just" in traits:
        p["press"] *= 1.4
    if "Vengeful" in traits:
        p["confront"] *= 1.5
        p["press"] *= 1.2
    if "Craven" in traits or "Shy" in traits:
        p["confront"] *= 0.3
        p["silent"] += 0.2
    if "Deceitful" in traits or "Greedy" in traits or "Ambitious" in traits:
        p["leverage"] = 0.25 * max(w, 0.3)
    if "Honest" in traits:
        p["leverage"] = 0.0
    p["abet"] = _abet_weight(conn, knower, deed, kind, traits, all_doers)
    for c in forbid:
        p[c] = 0.0
    total = sum(p.values()) or 1.0
    roll = int(h(f"{deed['id']}|{knower}|choice"), 16) / 0xFFFFFFFF * total
    acc = 0.0
    for c in CHOICES:
        acc += p[c]
        if roll < acc:
            return c
    return "silent"


def complicity_id(witness, parent_id):
    return f"deed_complicity_{h(f'{witness}|{parent_id}')}"


def abet(conn, witness, deed_id, minute=None):
    """The witness KEEPS THE DOERS' SECRET: ONE complicity deed per (witness,
    parent affair) - actor = the witness, a beneficiary of it each doer, ref_id
    the parent, its crime the parent's (so pressing the affair can charge the
    abettor). Each doer then learns it 'told' with queue=False, so their glad
    reaction (the catalogue's ('glad', 'beneficiary') rule) runs ONCE. Returns
    the complicity deed id, or None."""
    deed = get(conn, deed_id)
    if not deed or not witness:
        return None
    parent_id = deed.get("part_of") or deed_id
    parent = get(conn, parent_id) or deed
    doers = [c for c, r in involved(conn, parent_id)
             if r in ("actor", "partner") and c != witness]
    if not doers:
        doers = [c for c, r in involved(conn, deed_id)
                 if r in ("actor", "partner") and c != witness]
    if not doers:
        return None
    if minute is None:
        minute = _now(conn)
    comp = complicity_id(witness, parent_id)
    # The parent affair may hold no place/crime (begun with no room named):
    # the witnessed occurrence knows where it was seen.
    def _pick_of(field):
        return parent.get(field) or deed.get(field) or ""
    crime = _pick_of("crime_key")
    did = record(conn, "complicity", witness, beneficiary_ids=doers,
                 minute=minute, origin="play", ref_id=parent_id,
                 place_id=_pick_of("place_id"),
                 fort_id=_pick_of("fort_id"),
                 county_id=_pick_of("county_id"),
                 crime_key=crime, forum=_pick_of("forum") or None,
                 deed_id=comp)
    if not did:
        return None
    for d in doers:
        learn(conn, d, did, "told", minute, queue=False)
    return did


def abettors_of(conn, deed):
    """[(complicity deed id, abettor cid)] of an affair: complicity deeds whose
    ref_id is this deed or its parent."""
    ids = [i for i in {deed["id"], deed.get("part_of") or ""} if i]
    out = []
    for cid_, comp in _rows(
            conn, "MATCH (d:Deed) WHERE d.kind = 'complicity' "
                  "AND d.ref_id IN $r RETURN d.id, d.crime_key "
                  "ORDER BY d.id", {"r": sorted(ids)}):
        if not comp:
            continue            # the parent had no crime: nothing to charge
        actors = [c for c, r in involved(conn, cid_) if r == "actor"]
        if actors:
            out.append((cid_, actors[0]))
    return out


MERGED_WITNESS_CAP = 12


def _merge_witnesses(det, witnesses):
    """Fold the press's witnesses ([{cid, standing, hops}], closest to the deed
    first) into a case detail's 'witnesses', de-duplicated by cid, the new
    list's order first (a re-press with fresher word re-orders it)."""
    if witnesses is None:
        return det
    merged, seen = [], set()
    for w in list(witnesses) + list(det.get("witnesses") or []):
        cid = w.get("cid") if isinstance(w, dict) else w
        if not cid or cid in seen:
            continue
        seen.add(cid)
        merged.append(dict(w) if isinstance(w, dict)
                      else {"cid": cid, "standing": "was told", "hops": 0})
    if len(merged) > MERGED_WITNESS_CAP:
        # a detail is one Kuzu string: keep the strongest standing (the list is closest-first,
        # saw / evidence before 'was told'; sorted() is stable so the order stays)
        rank = {"saw": 0, "evidence": 1}
        keep = sorted(range(len(merged)), key=lambda i: (
            rank.get((merged[i] or {}).get("standing"), 2), i))[:MERGED_WITNESS_CAP]
        merged = [merged[i] for i in sorted(keep)]
    det["witnesses"] = merged
    return det


def press(conn, knower, deed_id, minute=None, _chain=False, against="",
          witnesses=None, new_evidence=False, bound_by=None):
    """The knower brings the deed before the court. The deed's case goes to
    'accused' (minted now if the deed had none and the law names it a
    crime), the knower is its accuser, KNOWS_DEED.pressed is set. Returns
    the case id, or None when there is nothing to press (no crime here, an
    unknown doer, a case already doomed).

    `witnesses` ([{cid, standing, hops}] - matters.press_witnesses, the souls
    the lord's word came through): merged into the case's detail['witnesses']
    whether the case is new or already stood (bug inbox 10-30), and the moot
    summons them (moot_session._witnesses_of).

    CASES C1: a deed under INQUIRY is pressed by charging its doer
    (justice_engine.charge_from_inquiry); no soul presses his own deed and
    the dead are not tried (§4f.8); a doer who already stands charged with
    this crime in this county is not charged twice - that case is returned
    (§4f.2: two tellings of one tale); a TALE of a charge he was acquitted of
    is refused unless `new_evidence`."""
    deed = get(conn, deed_id)
    if not deed:
        return None
    is_rumour = bool(deed.get("rumour"))
    kind = deed.get("kind") or ""
    cast = cast_of(conn, deed)
    actors = [c for c, r in cast if r == "actor"]
    actor = actors[0] if actors else ""
    if not actor:
        return None
    # The accused may be the other lover (a partner of the deed): the lord
    # pressed it against the one he stands before. Never the partner of a
    # 'pledged' deed: that is the ringleader, and a supporter's pledge
    # exposes only the supporter (plan.md ring compartmentalisation).
    if against and against != actor and kind != "pledged" and any(
            c == against and r == "partner" for c, r in cast):
        actor = against
    # CASES C1 edge rules (§4f.8): nobody presses his own deed (a confession
    # is another door), and the dead are beyond the doom of men.
    if actor == knower or not _alive(conn, actor):
        return None
    # a plot deed minted before treason was its crime still presses cleanly
    crime_key = effective_crime_key(deed)
    county = deed.get("county_id") or ""
    _vamp_church = False
    if not crime_key:
        if is_rumour and kind == "secret_affair":
            crime_key = "adultery"
        elif _is_faith_condemned_deed(deed):
            if not county:
                county = _home_county(conn, actor) or ""
            _cf, _strict = county_law(conn, county)
            if _strict or _is_vampire_condemning_clergy(conn, knower):
                crime_key = "heresy"
                _vamp_church = True
            else:
                return None
        else:
            return None
    elif _is_faith_condemned_deed(deed) and crime_key == "heresy":
        if not county:
            county = _home_county(conn, actor) or ""
        if (deed.get("forum") or "") == "church" or _is_vampire_condemning_clergy(conn, knower):
            _vamp_church = True
    if _vamp_church and not (deed.get("crime_key") or ""):
        try:
            conn.execute(
                "MATCH (d:Deed {id: $d}) SET d.crime_key = 'heresy', "
                "d.forum = 'church', d.county_id = $c, d.severity = $s",
                {"d": deed_id, "c": county or "",
                 "s": max(int(deed.get("severity") or 0),
                          int(severity_of(kind or "concealment", "heresy",
                                          ref_id=deed.get("ref_id") or "")))})
        except Exception as exc:
            print(f"[deeds] faith church-forum backfill skipped: {exc}")
    # the sin against nature is never charged to a soul whose own faith holds
    # it no sin: his unwed bed is still the county faith's fornication
    if crime_key == "against_nature" and against_nature_exempt_soul(conn, actor):
        crime_key = "fornication"
    # A 'conspired' deed has TWO accusable doers (leader and recruit): each
    # carries his own case, so the press is keyed per accused.
    per_doer = kind in _PLOT_SECRET_KINDS
    if minute is None:
        minute = _now(conn)
    from db import justice_engine as je
    # PRESSING A CASE AGAINST A FACE (user, 2026-10-11): a witness who saw a
    # stranger do it ('saw_unknown') and has not since learned the name may
    # still press - the case is minted against the TRUE doer (the deed knows
    # him) and flagged detail.by_face. Only the lord's moot ('hall') takes
    # the flag: the shire and the church court hear it as any named charge.
    by_face = False
    cur_via = ""
    try:
        cur_via = via_of(conn, knower, deed_id)
        if cur_via in ("saw_unknown", "told_unknown", "pieced_unknown"):
            from db import name_knowledge as nk
            by_face = not nk.knows_name(conn, knower, actor)
            if by_face and je.court_for(
                    conn, actor, crime_key, deed_id=deed_id,
                    county_id=deed.get("county_id") or "") != "hall":
                by_face = False
    except Exception as exc:
        print(f"[deeds] by-face test skipped: {exc}")
    def _case_row():
        if per_doer:
            return _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d AND "
                              "(k.accused_id = $a OR coalesce(k.accused_id, '') = '') "
                              "RETURN k.id, k.state, k.accuser_id, k.accused_id "
                              "ORDER BY k.id", {"d": deed_id, "a": actor})
        return _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                          "RETURN k.id, k.state, k.accuser_id, k.accused_id "
                          "ORDER BY k.id", {"d": deed_id})
    row = _case_row()
    # an acquittal reopens its inquiry on demand (gate 7): the lord need not
    # wait for midnight to accuse a second suspect
    if row and row[1] == "settled" and je.reopen_inquiry(conn, row[0]):
        row = _case_row()
    # FR11c K4: an inquiry closed "no fault" (no one charged) is still the deed's one case - pressing
    # walks it on in place (the closure kept in detail.prior_closures), never a dead end
    if row and row[1] == "settled":
        _kn = je.case_of(conn, row[0])
        if je._no_fault_closed(_kn):
            _dn = dict(_kn.get("detail_obj") or {})
            je._archive_closure(_dn)
            je._set_case(conn, row[0], state="inquiry", detail=json.dumps(_dn))
            row = _case_row()
    inq = bool(row and not row[3] and row[1] in ("inquiry", "lapsed") and (
        (je.case_of(conn, row[0]) or {}).get("detail_obj") or {}).get("inquiry"))
    if row and not row[3] and row[1] == "inquiry" and not inq:
        # crime-flow C1: an inquiry case minted without detail.inquiry is still THE inquiry -
        # give it the record charge_from_inquiry reads, and charge from it (never a silent None)
        _k0 = je.case_of(conn, row[0]) or {}
        _d0 = dict(_k0.get("detail_obj") or {})
        _d0["inquiry"] = {"of": crime_key, "by": row[2] or "", "investigator": "",
                          "minute": int(minute), "investigators": []}
        je._set_case(conn, row[0], detail=json.dumps(_d0))
        inq = True
    joined = ""
    tale_case = ""
    if not inq and not per_doer and (not row or row[1] in ("grievance", "lapsed")
                                     or (row[1] == "moot" and by_face)):
        # FR11c N7: the re-trial bar reads this deed's own acquittals, tale and true deed alike
        if not new_evidence and je._deed_acquitted(conn, deed_id, actor, crime_key):
            return None
        joined = je.open_case_for(conn, actor, crime_key, county,
                                  exclude=row[0] if row else "")
        # FR11c N7: no `rumour` branch - the press folds into the standing charge whether either is
        # a tale or a true deed (which case survived would tell the lord which was true)
        if joined and row:
            je.fold_into(conn, row[0], joined, witnesses)   # no orphaned grievance
    if inq or joined:
        own = False          # the inquiry's own case was charged (not a standing one)
        if inq:
            res = je.charge_from_inquiry(conn, row[0], actor, crime_key,
                                         accuser_cid=knower,
                                         new_evidence=new_evidence, bound_by=bound_by)
            if not res.get("ok"):
                return None
            joined, own = res["case_id"], not res.get("existing")
        case_id = joined
        if (own and (by_face or is_rumour)) or witnesses:
            kase0 = je.case_of(conn, case_id)
            det = dict((kase0 or {}).get("detail_obj") or {})
            if own and by_face:
                det["by_face"] = True
                det["face_put_offs"] = 0
            if own and is_rumour:
                det["rumour_deed"] = True
            _merge_witnesses(det, witnesses)
            je._set_case(conn, case_id, detail=json.dumps(det))
    elif row:
        case_id, state, accuser, accused = row
        # an unidentified theft was minted against nobody ('moot'): the
        # face gives it an accused
        faceless = state == "moot" and not accused and by_face
        # crime-flow C1: an inquiry case that already names someone is charged from, not dropped
        if state not in ("grievance", "accused", "lapsed", "inquiry") and not faceless:
            return None
        props = {"state": "accused"}
        if not accuser:
            props["accuser_id"] = knower
        if by_face and not accused:
            props["accused_id"] = actor
        if faceless:
            props["court"] = "hall"
        elif _vamp_church:
            props["court"] = "church"
        if by_face or is_rumour or witnesses:
            kase0 = je.case_of(conn, case_id)
            det = dict((kase0 or {}).get("detail_obj") or {})
            if by_face:
                det["by_face"] = True
                det["face_put_offs"] = 0
            if is_rumour:
                det["rumour_deed"] = True
            if witnesses:
                _merge_witnesses(det, witnesses)
            props["detail"] = json.dumps(det)
        je._set_case(conn, case_id, **props)
        je.bind_over(conn, case_id, actor, knower, minute, bound_by=bound_by)
    else:
        det = {}
        if by_face:
            det["by_face"] = True
            det["face_put_offs"] = 0
        if is_rumour:
            det["rumour_deed"] = True
        if witnesses:
            _merge_witnesses(det, witnesses)
        tag = (f"press_{deed_id}_{actor}"
               if per_doer and actors and actor != actors[0]
               else f"press_{deed_id}")
        case_id = je.mint_case(
            conn, tag, crime_key, actor,
            accuser_id=knower, victim_id=deed.get("victim_id") or "",
            fort_id=deed.get("fort_id") or "",
            county_id=county or deed.get("county_id") or "",
            minted_minute=int(minute), state="accused", deed_id=deed_id,
            court="church" if _vamp_church else None,
            detail=det if det else None)
        je.bind_over(conn, case_id, actor, knower, minute, bound_by=bound_by)
    # The shire's docket is BOUND cases, the moot's the accused (the rule
    # every other promoting site keeps: mint_murder_case, _soke_defers,
    # seize) - a pressed noble's case would otherwise sit in 'accused'
    # forever, neither court reading it.
    kase = je.case_of(conn, case_id) if case_id else None
    if kase and kase["court"] == "shire" and kase["state"] == "accused":
        je._set_case(conn, case_id, state="bound_over")
    if tale_case and case_id:
        je.fold_into(conn, tale_case, case_id, charged=True)
    # A chained abettor's pact was never SEEN by the accuser: he learns of it
    # by being told, and it moves no heart here (review fix 5).
    if _chain or is_rumour:
        learn(conn, knower, deed_id, "told", minute, feel=False, queue=False)
    elif cur_via == "pieced_unknown":
        learn(conn, knower, deed_id, "pieced_unknown", minute, queue=False)
    elif by_face:
        # He pressed a case against a FACE: he still does not know the doer's
        # name. "saw" here would UPGRADE his saw_unknown edge (ff466e18: a soul
        # who later learns the doer reacts), so a lapsed case pressed afresh
        # found no by_face and kept its put-offs, and the real name leaked into
        # his prompt line. Keep the edge as it is (pressed is set below).
        learn(conn, knower, deed_id, "saw_unknown", minute, queue=True)
    elif cur_via == "saw_unknown":
        # he truly saw it and now knows the doer: first-hand, as before
        learn(conn, knower, deed_id, "saw", minute, queue=True)
    elif cur_via and cur_via != "told_unknown":
        # He already knows the deed: pressing it makes him no eyewitness.
        # Teaching 'saw' here fabricated one (and learn now upgrades a via),
        # so his own road stands (crime-flow A2 item 5).
        pass
    else:
        # A petition or a told_unknown: he was TOLD, by the soul whose word
        # reached him (the press's witnesses run closest-to-the-deed first).
        src = ""
        for w in reversed(list(witnesses or [])):
            cid = w.get("cid") if isinstance(w, dict) else w
            if cid and cid != knower:
                src = str(cid)
                break
        learn(conn, knower, deed_id, "told", minute, queue=True, source=src)
    set_pressed(conn, knower, deed_id)
    # Whoever kept the doers' secret answers with them (D5, R15): each
    # complicity deed of this affair is pressed through this same door.
    if not _chain and not is_rumour and deed.get("kind") != "complicity":
        try:
            for comp_id, abettor in abettors_of(conn, deed):
                if abettor != knower and via_of(conn, knower, comp_id):
                    press(conn, knower, comp_id, minute, _chain=True)
        except Exception as exc:
            print(f"[deeds] abettors of {deed_id} not charged: {exc}")
    # The accusation of the LORD (C7): a pressed deed of the player's goes to
    # his liege's court, and the law tells him so - the shire's summons, and
    # the word by mouth when the accuser is of his household.
    if kase and kase["court"] == "shire" and actor and not (inq or joined):
        try:                  # an inquiry's charge / a standing case told it already
            from db import shire_session
            shire_session.on_pressed(conn, case_id, knower)
        except Exception as exc:
            print(f"[deeds] the shire was not told of {case_id}: {exc}")
    if case_id and not is_rumour and kind in _PLOT_SECRET_KINDS:
        try:
            from db import plots
            plots.on_plot_deed_pressed(conn, deed_id, knower, actor, case_id,
                                       minute=int(minute))
        except Exception as exc:
            print(f"[deeds] plot press hook skipped: {exc}")
    return case_id


# ---------------------------------------------------------------------------
# What a soul knows of OTHERS' deeds — the prompt block (user, 2026-10-11)
# ---------------------------------------------------------------------------
# Its OWN secrets ride secret_store.read; this is the other half: the deeds
# it saw, was told, or heard read out. A few PRESSING ones always (anyone in
# the room first, then stake, severity, recency), and RECALL of a couple more
# by WHO is named in the talk (the game's RAG is lexical; a deed is
# structured, so it is recalled by its people, not its words). Every line is
# fixed narration rendered from the deed's fields — never model text — and
# rides the VOLATILE tail of the prompt (cache law).

KNOWN_PRESSING = 4
KNOWN_RECALL = 2

_VIA_LEAD = {
    "saw": "You saw",
    "saw_unknown": "You saw",
    "told": "You were told that",
    "told_unknown": "You were told that",
    "letter": "A letter told you that",
    "moot": "It was read out at the moot that",
    "confessed": "You heard it confessed that",
    "evidence": "You found signs that",
    "pieced": "You have pieced together that",
    # paternity P3: a suspicion, true or not - held at belief 'heard'
    "pieced_unknown": "You have come to believe that",
}
_CONCEAL_KEEP_LEAD = ("told", "letter", "moot", "confessed", "evidence")
_TOKEN_SECRET = {
    "adulterer": "keeps a lover, though wed",
    "incestuous": "lies with close kin",
    "against nature": "keeps a lover the faith forbids",
    "secret child": "has a child got outside the marriage",
    "vampire": "drinks blood, and is not what they seem",
    "witch": "works secret craft with herbs and charms",
    # the hidden traits past_dealer leaves as plain secrets (no deed kind means
    # them) and _deed_known_hidden reveals: said in the period's words, not
    # "holds a secret" (bf1104c W7, report 164903)
    "traitor": "keeps treasonous dealings",
    "spy": "carries word to another court",
    "schemer": "schemes in secret",
    "deviant": "keeps a vice the faith forbids",
    "sadistic": "takes a cruel pleasure in secret",
    "murderer": "has killed, and kept it hidden",
    "kinslayer": "has shed the blood of kin, and kept it hidden",
    "embezzler": "has taken what was held in trust",
}
# The quiet secrets' DOMAINS (population_engine._SECRET_DOMAINS keys) and the
# other trait tokens. Without them every such secret read "X holds a secret" in
# the intrigue book and the dossier - leverage that never said what it was
# (bug inbox 11-03).
_DOMAIN_SECRET = {
    "coin": "hides a matter of coin",
    "love": "hides a love never spoken",
    "kin": "hides an old wrong among kin",
    "pride": "hides a lie told for pride",
    "shame": "hides an old shame",
    "wrong": "hides an unkindness done",
    "the body": "hides a weakness of the body",
    "body": "hides a weakness of the body",
    "thief": "has stolen and kept it hidden",
    "sterile": "hides that they cannot get children",
    "manor": "hides a matter of the manor",
}


def _second_person(phrase):
    """A third-person-singular predicate ("takes a cruel pleasure", "drinks
    blood, and is not what they seem") re-conjugated for "you"."""
    words = phrase.split(" ")
    if not words or not words[0]:
        return phrase
    v = words[0]
    irregular = {"has": "have", "is": "are", "does": "do", "goes": "go"}
    if v in irregular:
        v = irregular[v]
    elif v.endswith("ies") and len(v) > 4:
        v = v[:-3] + "y"
    elif v.endswith(("sses", "shes", "ches", "xes", "zes")):
        v = v[:-2]
    elif v.endswith("s") and not v.endswith("ss"):
        v = v[:-1]
    out = " ".join([v] + words[1:])
    out = (out.replace(" and is ", " and are ")
              .replace(" and has ", " and have "))
    out = re.sub(r"\bthemselves\b", "yourself", out)
    out = re.sub(r"\btheir\b", "your", out)
    out = re.sub(r"\bthem\b", "you", out)
    return re.sub(r"\bthey\b", "you", out)


def _murder_bite_known(conn, knower, deed, via, actors, ctx):
    """Oracle-free check: may this viewer see that a bite-murder was drained dry?
    True ONLY when `"bite"` is in facts AND the viewer is an actor, saw/examined
    the killing directly, or holds corpse-trail knowledge revealing `"bite"`.
    Hearsay-only viewers still read `"killed {victim}"`."""
    if "bite" not in (deed.get("facts") or ()):
        return False
    if knower and knower in (actors or ()):
        return True
    if via in ("saw", "saw_unknown", "examined", "did"):
        return True
    try:
        from db import case_trail as _ct_mb
        tr = _ct_mb.trail_of(conn, deed.get("id") or "")
        if (tr.get("means") or {}).get("kind") == "bite":
            if via in ("evidence", "told_unknown"):
                return True
            kobj = ((ctx.get("case_obj") or {}).get(deed.get("id"))
                    if isinstance(ctx, dict) else None)
            if kobj is None and conn is not None and deed.get("id"):
                from db import justice_engine as _je_mb
                crow = _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                                  "RETURN k.id ORDER BY k.id LIMIT 1",
                            {"d": deed["id"]})
                kobj = _je_mb.case_of(conn, crow[0]) if crow else None
            if kobj and knower and (
                    kobj.get("accuser_id") == knower
                    or knower in _ct_mb._inquiry_circle(kobj.get("detail_obj") or {})):
                return True
    except Exception:
        pass
    return False


def _secret_own_words(conn, deed):
    """The holder's OWN sentence for a concealment (secret_store's first-person
    `text`, kept on the holder's INVOLVED_IN), or ''."""
    if conn is None or not deed.get("id"):
        return ""
    try:
        row = _one(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                         "WHERE r.text <> '' AND r.role = 'actor' "
                         "RETURN r.text ORDER BY c.id",
                   {"d": deed["id"]})
    except Exception:
        return ""
    return str((row or [""])[0] or "").strip()


def _ago(minute, now):
    if not minute:
        return ""
    days = max(0, int(now) - int(minute)) // 1440
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 60:
        return f"{days} days ago"
    then = date_of_abs_or_none(minute)
    here = date_of_abs_or_none(now)
    if not then or not here:
        return f"{days} days ago"
    if here.year - then.year >= 2:
        return f"in {then.year}"
    if then.year == here.year:
        return f"{max(2, here.month - then.month)} months ago"
    return f"in {then.strftime('%B')} last year"


def item_words(conn, deed):
    """What was taken, in plain words — so nobody has to invent it (the
    live test, 2026-10-11: with no object named, the court made one up and
    every speaker built on it). ref_id holds the item: a purse_<cid> purse,
    or an ItemNode. 'what was not theirs' when nothing is recorded."""
    ref = deed.get("ref_id") or ""
    if ref.startswith("purse_"):
        return "coin from a purse"
    if ref:
        row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name",
                   {"i": ref})
        name = (row[0] if row else "") or ""
        if name:
            low = name.strip()
            art = "an" if low[:1].lower() in "aeiou" else "a"
            return f"{art} {low[:1].lower() + low[1:]}"
    return "what was not theirs"


def viewer_namer(conn, viewer):
    """nm(cid) -> what `viewer` may call that soul in a deed line: the true
    name when the viewer knows it (KNOWS_NAME, themself, a standing mask
    aside), else the stranger descriptor lowercased for mid-sentence prose
    ('a girl'). Read-time only: the Deed keeps the true ids, so the line
    names the soul on the day the name is learned. nm.knows(cid) says
    whether the viewer can put a name to the soul. A falsy viewer (the
    court's own record) gets raw names. Fail-open to the true name."""
    cache = {}
    state = {}
    rowcache = {}

    def prefetch(cids):
        """Read many souls' name rows in ONE query (nm then makes none)."""
        ids = sorted({c for c in cids if c and c not in rowcache
                      and c not in cache})
        if not ids:
            return
        got = {r[0]: r[1:] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, "
                  "c.name, c.roles, c.gender, c.dob, "
                  "coalesce(c.is_noble, false)", {"ids": ids})}
        for c in ids:
            rowcache[c] = got.get(c)

    def _known():
        if "k" not in state:
            try:
                from db import name_knowledge as nk
                state["k"] = nk.named_set(conn, viewer)
            except Exception:
                state["k"] = None
        return state["k"]

    def _age(dob):
        if dob is None:
            return None
        if "d" not in state:
            try:
                row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
                state["d"] = row[0] if row else None
            except Exception:
                state["d"] = None
        g = state["d"]
        try:
            return g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))
        except Exception:
            return None

    def knows(cid):
        if not viewer or not cid or cid == viewer:
            return True
        k = _known()
        return True if k is None else cid in k

    def nm(cid):
        if not cid:
            return ""
        if cid in cache:
            return cache[cid]
        if cid in rowcache:
            row = rowcache[cid]
        else:
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, "
                             "c.roles, c.gender, c.dob, "
                             "coalesce(c.is_noble, false)", {"c": cid})
        name = (row[0] if row else "") or ""
        out = name or "someone"
        if row and name and viewer:
            try:
                from db import confession as _cf_nm, name_knowledge as nk
                _r_clean = list(dict.fromkeys(
                    (_cf_nm.clergy_rank_title(conn, cid, row[1]) if s.lower() == "church head" else _cf_nm.ENUM_LABELS.get(s.lower(), s))
                    for _rl in (row[1] or ()) if (s := str(_rl or "").strip())))
                got = nk.perceived_npc(
                    conn, viewer, cid, name, roles=_r_clean,
                    gender=row[2], age=_age(row[3]), known=knows(cid),
                    is_noble=bool(row[4]))
                out = got["name"]
                if not got["known"]:
                    out = out[:1].lower() + out[1:]
            except Exception:
                out = name
        cache[cid] = out
        return out

    nm.knows = knows
    nm.prefetch = prefetch
    return nm


def render_charge(conn, deed, now=None, viewer="", namer=None, inv=None,
                  ctx=None):
    """The deed as the court has it: neutral, past tense, the facts only
    (who, what, from whom, where, when) — the CHARGE a court speaker is
    given so that no one invents the particulars."""
    if now is None:
        now = _now(conn)
    line = render_known(conn, "", deed, "told", now, viewer=viewer,
                        namer=namer, inv=inv, ctx=ctx)
    lead = _VIA_LEAD["told"] + " "
    if line.startswith(lead):
        line = line[len(lead):]
    # the court's own record carries no 'it stands before the court' tail
    for tail in ("; it stands before the court.", "; it is bound over to the shire court."):
        if line.endswith(tail):
            line = line[:-len(tail)] + "."
    return line


def render_ctx(conn, deed_list):
    """What render_known reads per deed, for a whole list in a fixed handful
    of queries: {"inv": involved rows, "case": first case's state, "place":
    place names}. Pass as render_known(ctx=...); same lines as without."""
    deed_list = [d for d in deed_list if d]
    ids = sorted({d["id"] for d in deed_list})
    ctx = {"inv": cast_bulk(conn, ids), "case": {}, "case_id": {},
           "case_obj": {}, "place": {}}
    if ids:
        _ck = ("id", "state", "crime", "accused_id", "accuser_id", "victim_id",
               "fort_id", "county_id", "court", "event_id", "minted_minute",
               "detail")
        _state_rank = {"settled": 7, "tried": 6, "bound_over": 5, "accused": 4,
                       "moot": 3, "inquiry": 2, "grievance": 1, "lapsed": 0}
        _best_rank = {}
        for row in _rows(
                conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d "
                      "RETURN k.deed_id, k.id, k.state, k.crime, "
                      "k.accused_id, k.accuser_id, k.victim_id, k.fort_id, "
                      "k.county_id, k.court, k.event_id, k.minted_minute, "
                      "k.detail ORDER BY k.id",
                {"d": ids}):
            did, kid, st = row[0], row[1], row[2]
            rank = _state_rank.get(st, -1)
            if did not in ctx["case"] or rank > _best_rank.get(did, -2):
                _best_rank[did] = rank
                ctx["case"][did] = st
                ctx["case_id"][did] = kid
                case = dict(zip(_ck, row[1:]))
                try:
                    case["detail_obj"] = json.loads(case["detail"] or "{}") or {}
                except Exception:
                    case["detail_obj"] = {}
                ctx["case_obj"][did] = case
    places = sorted({p for d in deed_list
                     for p in (d.get("place_id"), d.get("county_id"))
                     if p})
    if places:
        from db import name_mentions as _nm_pl
        for lid, lname, ltype in _rows(
                conn, "MATCH (l:LocationNode) WHERE l.id IN $l "
                      "RETURN l.id, l.name, coalesce(l.type, '')", {"l": places}):
            qname, _ = _nm_pl.qualify_place_name(conn, lid, lname or "", ltype or "")
            ctx["place"][lid] = qname
            ctx.setdefault("place_type", {})[lid] = ltype or ""
        for lid in places:
            ctx["place"].setdefault(lid, None)
    return ctx


def render_known(conn, knower, deed, via, now, names=None, when=True,
                 viewer=None, namer=None, inv=None, ctx=None, pressed=None):
    """One line of what `knower` knows of a deed, third person, plain.
    when=False drops the 'N days ago' tail (a UI that shows its own date).
    Names are those the READER may use (viewer_namer): `viewer` defaults to
    `knower`; with neither (the court's record) names are raw. `namer`
    lets a loop share one."""
    names = names if names is not None else {}
    if namer is None:
        namer = viewer_namer(conn, knower if viewer is None else viewer)

    def nm(cid):
        if not cid:
            return ""
        if cid not in names:
            names[cid] = namer(cid) or "someone"
        return names[cid]

    if inv is None and ctx is not None:
        inv = ctx["inv"].get(deed["id"])
    if inv is None:
        inv = cast_of(conn, deed)
    actors = [c for c, r in inv if r == "actor"]
    partners = [c for c, r in inv if r == "partner"]
    actor = nm(actors[0] if actors else "")
    if via in ("saw_unknown", "told_unknown", "pieced_unknown"):
        # a face seen and not named reads "someone" - until the knower has
        # PRESSED it against the face, when it reads as the stranger they
        # saw (the viewer namer's descriptor; the name once it is learned)
        try:
            if not (knower and actors
                    and (pressed if pressed is not None
                         else is_pressed_by(conn, knower, deed["id"]))):
                actor = "someone"
        except Exception:
            actor = "someone"
    partner = nm(partners[0]) if partners else ""
    victim = ("you" if knower and deed.get("victim_id") == knower
              else nm(deed.get("victim_id")))
    kind = deed.get("kind") or ""
    facts = deed.get("facts") or []
    _conceal_quote = ""     # a domain secret's own words (concealment, below)
    _ty_tail = ""           # a testified deed's matter / story, appended after the tense pass
    room, room_type = "", ""
    if deed.get("place_id"):
        from db import name_mentions as _nm_rk
        if ctx is not None and deed["place_id"] in ctx["place"]:
            room = ctx["place"][deed["place_id"]] or ""
            room_type = (ctx.get("place_type") or {}).get(deed["place_id"], "")
        else:
            room, room_type = _nm_rk.qualify_place_name(conn, deed["place_id"])
        where = (" " + _nm_rk.format_in_place(room, loc_type=room_type)) if room else ""
    else:
        where = ""
    tail = []
    if "married_other" in facts:
        tail.append("one of them wed to another")
    if "kin" in facts:
        tail.append("and they are kin")
    tail_s = (", " + ", ".join(tail)) if tail else ""
    if deed.get("rumour") and actors:
        # W6a: a rumour with one ALLEGED_IN role falls back to "someone" when
        # the kind requires a second party (otherwise render_known returns "").
        if not partner:
            partner = "someone"
        if not victim:
            v_id = next((c for c, r in inv if r == "victim"), "")
            victim = ("you" if knower and v_id == knower else nm(v_id))
        if not victim and (
                kind in ("murder", "duel_slaying", "poison", "bite", "assault",
                         "plot_begun", "conspired", "pledged", "informed",
                         "sold_secret", "opened_gate")
                or "minor" in facts):
            victim = "someone"
    what = ""
    if kind in ("theft", "embezzlement"):
        if (deed.get("ref_id") or "").startswith("purse_") and victim:
            # "coin from your purse" — not "coin from a purse from you"
            whose = "your" if victim == "you" else f"{victim}'s"
            what = f"{actor} take coin from {whose} purse"
        else:
            what = (f"{actor} take {item_words(conn, deed)}"
                    + (f" from {victim}" if victim else ""))
    elif kind == "cheating":
        what = f"{actor} play at dice with loaded dice"
    elif kind == "debt_default":
        what = (f"{actor} let a pledged debt to {victim} go unpaid" if victim
                else f"{actor} let a pledged debt go unpaid")
    elif kind == "murder" and victim:
        if _murder_bite_known(conn, knower, deed, via, actors, ctx):
            if via == "saw_unknown":
                what = f"someone drain {victim} dry"
            elif actor and actor != "someone":
                what = f"{actor} drain {victim} dry"
            else:
                what = f"{victim} drained dry"
        else:
            what = (f"{actor} kill {victim}" if actor and actor != "someone"
                    else f"{victim} killed")
    elif kind == "duel_slaying" and victim:
        what = f"{actor} kill {victim} in a fight both had agreed to"
    elif kind == "poison" and victim:
        what = f"{actor} poison {victim}"
    elif kind == "bite":
        _b_tgt = victim or ("you" if (knower and partners and partners[0] == knower) else partner)
        if _b_tgt:
            _whose = "your" if _b_tgt == "you" else f"{_b_tgt}'s"
            _their = "your" if _b_tgt == "you" else "their"
            if "willing" in facts:
                what = f"{actor} drink from {_whose} throat, by {_their} leave"
            elif "turned" in facts:
                _obj = "you" if _b_tgt == "you" else "them"
                _as = "you are" if actor.casefold() == "you" else "they are"
                what = f"{actor} bite {_b_tgt} at the throat and make {_obj} as {_as}"
            else:
                what = f"{actor} drink from {_whose} throat against {_their} will"
    elif kind == "assault" and victim:
        what = f"{actor} strike {victim}"
    elif kind == "intimacy" and partner             and (deed.get("ref_id") or "") == "Secret Child":
        # THE SECRET CHILD (paternity epic): the truth is the CHILD's, not the
        # night's. Named when born ("the child she carries" before); the sire
        # masked to the unknown above when the knower only suspects. A state,
        # not a scene: the lead is fixed below, past the tense pass.
        _kid = next((c for c, r in inv if r == "child"), "")
        _kid_nm = nm(_kid) if _kid else ""
        _who = (f"{_kid_nm}, born to {partner}," if _kid_nm
                else f"the child {partner} carries")
        _sire = actor if actor and actor != "someone" else ""
        if "unwed" in facts:
            what = (f"{_who} was fathered by {_sire}" if _sire else
                    f"{_who} was fathered by a man whose name you do not know")
        else:
            _yours = False
            try:
                _pid = next((c for c, r in inv if r == "partner"), "")
                _yours = bool(knower and _pid and _one(
                    conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-"
                          "(b:Character {id: $b}) RETURN a.id "
                          "ORDER BY a.id LIMIT 1",
                    {"a": knower, "b": _pid}))
            except Exception:
                _yours = False
            _not = "is not yours" if _yours else "is not her husband's"
            what = (f"{_who} {_not}: {_sire} fathered it" if _sire
                    else f"{_who} {_not}, and by whom you cannot say")
    elif kind in ("intimacy", "tenderness") and partner and via == "pieced":
        # a second sighting tells you it is GOING ON - never since when
        what = f"{actor} and {partner} are carrying on an affair"
    elif kind == "self_pleasure":
        what = f"{actor} take a private pleasure"
    elif kind == "complicity":
        bens = [nm(c) for c, r in inv if r == "beneficiary"]
        what = (f"{actor} keep {_tidy(bens)}'s secret" if bens
                else f"{actor} keep a secret")
    elif kind in ("intimacy", "tenderness") and "minor" in facts and victim \
            and not partner:
        # the ATTEMPT on a child (crime_actions.record_child_wrong)
        what = f"{actor} try to lay hands on {victim}, a child"
    elif kind == "intimacy" and partner:
        what = f"{actor} lie with {partner}"
    elif kind == "tenderness" and partner:
        what = f"{actor} and {partner} together as lovers are"
    elif kind == "trespass":
        what = f"{actor} go{where or ' somewhere'} unbidden"
        where = ""
    elif kind == "housebreak":
        from db import name_mentions as _nm_hb
        what = f"{actor} break {_nm_hb.format_in_place(room, loc_type=room_type, preposition='into') if room else 'into a room'}"
        where = ""
    elif kind == "perjury":
        what = f"{actor} swear falsely before the court"
    elif kind == "slander":
        what = (f"{actor} spread a false tale against {victim}" if victim
                else f"{actor} spread a false tale")
    elif kind == "bound_over":
        # cases C5h: BASE form; the told/read leads re-cast "bound over" below. {matter} as the
        # `testified` branch reads it, from the case this deed is the mark of (ref_id)
        _bm = _bound_matter(conn, deed, facts)
        _bc = _bound_court(conn, deed, facts)
        what = (f"{actor} bound over to answer for {_bm}{_bc}" if _bm
                else f"{actor} bound over to answer{_bc}")
    elif kind == "testified":
        # cases C5c: a soul's answer to the lord's question about a matter. BASE form; the claim as
        # he CHOSE it (facts: topic / claim / refs), names through the knower's namer; a stranger
        # seen stays a descriptor, never the doer's name. No truth flag: read from the case later.
        _tf = {}
        for _f in facts:
            _k, _s, _v = str(_f).partition(":")
            if _s:
                _tf.setdefault(_k, []).append(_v)
        _tk = (_tf.get("claim") or [""])[0]

        def _tnames(k):
            return ", ".join(nm(c) for c in _tf.get(k) or ()) or "someone"
        _tplace = ""
        if _tf.get("at"):
            _trow = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": _tf["at"][0]})
            _tplace = (_trow[0] if _trow and _trow[0] else "") or "that place"
        _tclaim = {
            "at": f"say before the lord that they were at {_tplace} at that hour",
            "elsewhere": "say before the lord that they were not there at that hour",
            "with": f"say before the lord that they were with {_tnames('who')}",
            "saw": f"say before the lord that they saw {_tnames('doer')} at it",
            "saw_unknown": "say before the lord that they saw someone at it: "
                           + ((_tf.get("descriptor") or ["a stranger"])[0]),
            "told": f"say before the lord that they had it from {nm((_tf.get('source') or [''])[0])}",
            "keys": f"name the keyholders: {_tnames('who')}",
            "record": "cite the roll",
            "cover": "tell it so",
            "dont_know": "say they did not know",
            "deny": "deny any part in it",
            "refuse": "refuse to answer",
            "confess": "own that they did it",
        }.get(_tk, "give his word before the lord")      # a claim kind this wording does not know
        if _tclaim:
            what = f"{actor} {_tclaim}"
            _ty_tail = ""
            try:
                from db import justice_engine as _je_tf
                import justice_api as _ja_tf
                _tcase = _je_tf.case_of(conn, deed.get("ref_id") or "")
                if _tcase:
                    _ty_tail = f", in the matter of {_ja_tf.matter_of(_tcase.get('crime') or '')}"
            except Exception:
                _ty_tail = ""
            if _tk in ("cover", "record"):
                _tx = (_tf.get("story") or _tf.get("record") or [""])[0].strip().rstrip(".")
                if _tx:
                    _ty_tail += f": {_tx}"
        where = ""
    elif kind == "false_witness" and "lord" in facts:
        # cases C5d: he lied to the LORD in a private questioning and took it back when pressed
        what = (f"{actor} lie to {victim} when questioned and take it back when pressed"
                if victim else f"{actor} lie when questioned and take it back when pressed")
    elif kind == "false_witness":
        # cases C5g-1: a witness who swore against a man and broke on the oath before the court
        # BASE form ("You saw X swear ..."); the told/read leads re-cast swear / take to the past below
        what = (f"{actor} swear falsely against {victim} and take it back before the court"
                if victim else f"{actor} swear falsely and take it back before the court")
    elif kind == "bribery":
        what = f"{actor} offer coin to an officer to look away"
    elif kind == "suborned" and "refused" in facts:
        # cases C5g-2a: a LOST ask - the witness would not be bought; he saw the attempt (no partner)
        what = f"{actor} try to buy a false oath"
    elif kind == "suborned":
        what = (f"{actor} buy {partner}'s word" if partner else f"{actor} buy a word")
    elif kind == "concealment":
        tok = (deed.get("ref_id") or "").strip().casefold()
        if tok.startswith("rel_"):
            what = f"{actor} keeps a hidden faith"
        elif tok == "against nature" and against_nature_exempt_soul(conn, knower):
            # the viewer's faith sees no sin in it (user, 2026-11-04)
            what = f"{actor} keeps a lover of their own sex"
        elif tok in _TOKEN_SECRET:
            what = f"{actor} {_TOKEN_SECRET[tok]}"
        else:
            what = f"{actor} {_DOMAIN_SECRET.get(tok, 'holds a secret')}"
            # What the secret IS: the holder's own sentence, quoted AS hers
            # (it is first person; unquoted, its "I" would read as the knower).
            # (appended after the tense pass below, which would turn her "keep"
            # into "kept" inside the quotation marks; and only when he knows
            # whose secret it is - an unknown holder's own words name them)
            if actor != "someone":
                _conceal_quote = _secret_own_words(conn, deed).rstrip(".")
        if actor.casefold() == "you":
            # the lord's own secret: "You keep...", never "You takes..."
            # (crime-flow A2 item 6)
            what = "you " + _second_person(what[len(actor):].strip())
        where = ""
    elif kind in ("open_granary", "hoard_in_dearth", "claim_wreck",
                  "return_wreck", "ravage_lands"):
        county = _deed_county_name(conn, deed, ctx)
        if kind == "open_granary":
            what = (f"{actor} open the barns to the hungry of {county}"
                    if county else f"{actor} open the barns to the hungry")
        elif kind == "hoard_in_dearth":
            what = (f"{actor} hoard grain behind locked barns while {county} went hungry"
                    if county else f"{actor} hoard grain behind locked barns in time of dearth")
        elif kind == "claim_wreck":
            what = (f"{actor} claim the goods of a ship wrecked on the coast of {county}"
                    if county else f"{actor} claim the goods of a wrecked ship")
        elif kind == "return_wreck":
            what = (f"{actor} restore the goods of a ship wrecked on the coast of {county}"
                    if county else f"{actor} restore the goods of a wrecked ship")
        elif kind == "ravage_lands":
            what = (f"{actor} ravage the lands of {county}"
                    if county else f"{actor} ravage the countryside")
        where = ""
    elif kind == "overrule_choice":
        # the reeve's yearly choosing (db/reeve_choosing.py): the lord named another
        what = (f"{actor} overrule {room}'s choice of {victim} as its head"
                if room and victim else
                f"{actor} overrule a town's choice of {victim} as its head" if victim
                else f"{actor} overrule a town's choice of its head")
        where = ""
    elif kind in ("forestalling", "false_measure", "smuggling"):
        county = _deed_county_name(conn, deed, ctx)
        if kind == "forestalling":
            what = (f"{actor} buy up grain before market in {county} to sell it dear"
                    if county else f"{actor} buy up grain before market to sell it dear")
        elif kind == "false_measure":
            what = (f"{actor} give short weight at the measure in {county}"
                    if county else f"{actor} give short weight at the measure")
        elif kind == "smuggling":
            what = (f"{actor} land cargo past the customs in {county}"
                    if county else f"{actor} land cargo past the customs")
        where = ""
    elif kind == "refused_fealty":
        lord_id = next((c for c, r in inv if r in ("lord", "partner", "victim")), "")
        lord_nm = "you" if knower and lord_id == knower else nm(lord_id)
        what = (f"{actor} refuse fealty to {lord_nm}" if lord_nm
                else f"{actor} refuse fealty")
    elif kind == "alms" and actor:
        what = f"{actor} give alms to the poor"
    elif kind == "public_punishment" and actor:
        # PROMPT TEXT - orchestrator owns wording (Living Towns P6, db/public_justice.py)
        _pv = deed.get("victim_id") or next((c for c, r in inv if r == "victim"), "")
        _pv_nm = ("you" if (knower and _pv == knower) else nm(_pv)) or "a soul"
        _pf = set(deed.get("facts") or ())
        _pdo = ("hanged" if "doom:hang" in _pf else "flogged" if "doom:flog" in _pf
                else "set in the stocks")
        what = f"{actor} have {_pv_nm} {_pdo} on the green"
    elif kind == "rite_attended" and actor:
        # Living Towns (db/town_rites.py): the rite's kind rides in the facts, its people in the cast
        _rk = next((f.split(":", 1)[1] for f in facts if str(f).startswith("rite:")), "")
        _subs = [nm(c) for c, r in inv if r == "subject"]
        _subs = [s_ for s_ in dict.fromkeys(_subs) if s_]
        _noun = {"wedding": "wedding", "baptism": "baptism", "funeral": "funeral"}.get(_rk, "rite")
        what = (f"{actor} attend the {_noun} of {' and '.join(_subs)}" if _subs
                else f"{actor} attend a {_noun}")
    elif kind == "godparent" and actor:
        _kids = [nm(c) for c, r in inv if r == "subject"]
        what = (f"{actor} stand godfather to {_kids[0]}" if _kids and _kids[0]
                else f"{actor} stand godfather to a child")
    elif kind == "judgement" and actor:
        if "court:npc_moot" in facts:       # another lord's moot (stamped court:keep too)
            what = f"{actor} sit in judgement at the moot"
        elif "court:keep" in facts:
            _jh = room[4:] if room.lower().startswith("the ") else room
            what = (f"{actor} sit in judgement in the {_jh}" if _jh
                    else f"{actor} sit in judgement in the hall")
        elif "court:shire" in facts:
            what = f"{actor} sit in judgement at the shire court"
        elif "court:church" in facts:
            what = f"{actor} sit in judgement in the church court"
        else:
            what = f"{actor} sit in judgement in the town's hall"
        where = ""
    elif kind == "hallmote_ruling" and actor:
        # PROMPT TEXT - orchestrator owns wording (Living Towns P8, db/village_life.py): the facts
        # carry the matter's kind and the ruling
        _hv = deed.get("victim_id") or next((c for c, r in inv if r == "victim"), "")
        _hv_nm = ("you" if (knower and _hv == knower) else nm(_hv)) or "a neighbour"
        _hf = set(deed.get("facts") or ())
        _hm = ("a boundary" if "matter:boundary" in _hf else "a stray beast" if "matter:stray" in _hf
               else "a debt" if "matter:debt" in _hf else "a wrong")
        what = f"{actor} rule against {_hv_nm} at the manor court, on {_hm}"
    elif kind in ("plot_begun", "conspired", "pledged", "informed",
                  "sold_secret", "opened_gate"):
        v_id = deed.get("victim_id") or next(
            (c for c, r in inv if r == "victim"), "")
        victim_nm = ("you" if (knower and v_id == knower)
                     else (nm(v_id) if v_id else victim))
        p_id = partners[0] if partners else ""
        partner_nm = ("you" if (knower and p_id == knower)
                      else (nm(p_id) if p_id else partner))
        b_id = next((c for c, r in inv if r == "beneficiary"), "")
        beneficiary_nm = "you" if (knower and b_id == knower) else nm(b_id)
        if kind == "plot_begun" and actor and victim_nm:
            what = f"{actor} plot against {victim_nm}"
        elif kind == "conspired" and actor and partner_nm and victim_nm:
            what = f"{actor} and {partner_nm} plot together against {victim_nm}"
        elif kind == "pledged" and actor and victim_nm:
            what = f"{actor} pledge support to a plot against {victim_nm}"
        elif kind == "informed" and actor and victim_nm:
            whose_plot = ("your plot" if victim_nm == "you"
                          else f"{victim_nm}'s plot")
            what = f"{actor} inform on {whose_plot}"
            if beneficiary_nm:
                what += f" to {beneficiary_nm}"
        elif kind == "sold_secret" and actor and victim_nm:
            what = f"{actor} sell what they knew of {victim_nm}'s house"
            if beneficiary_nm:
                what += f" to {beneficiary_nm}"
        elif kind == "opened_gate" and actor and victim_nm:
            what = f"{actor} unbar {victim_nm}'s gate to the besiegers"
            if beneficiary_nm:
                what += f" - to {beneficiary_nm}'s host"
    elif kind in ("informer_service", "spy_defected", "kin_informant",
                  "envoy_defected", "office_handed_off", "extorted",
                  "unjust_arrest", "unlawful_search", "defied_summons"):
        # Epic C (C6a/C6b/C7): spy-staff, kin-abroad, envoy, handoff and
        # extortion deeds - fixed third-person narration, present stem.
        def _who(role):
            c_ = next((c for c, r in inv if r == role), "")
            if not c_:
                return ""
            return "you" if (knower and c_ == knower) else (nm(c_) or "someone")
        victim_nm = _who("victim") or "someone"
        beneficiary_nm = _who("beneficiary")
        if kind == "informer_service" and actor:
            whose_hall = ("your hall" if victim_nm == "you"
                          else f"{victim_nm}'s hall")
            what = f"{actor} sell word out of {whose_hall}"
        elif kind == "spy_defected" and actor:
            what = f"{actor} turn coat against {victim_nm}"
            if beneficiary_nm:
                what += f" for {beneficiary_nm}"
        elif kind == "kin_informant" and actor:
            whose_house = ("your house" if victim_nm == "you"
                           else f"{victim_nm}'s house")
            what = f"{actor} carry word out of {whose_house}"
            if beneficiary_nm:
                what += f" to {beneficiary_nm}"
        elif kind == "envoy_defected" and actor:
            what = f"{actor} turn coat from {victim_nm}'s embassy"
            if beneficiary_nm:
                what += f" for {beneficiary_nm}"
        elif kind == "office_handed_off" and actor:
            out_nm = _who("outgoing")
            in_nm = _who("incoming")
            what = f"{actor} hand {out_nm}'s office to {in_nm}" \
                if (out_nm and in_nm) else f"{actor} hand an office to another"
        elif kind == "extorted" and actor:
            what = f"{actor} hold a secret over {victim_nm} to press a demand"
        elif kind == "unjust_arrest" and actor:     # cases C6c
            what = f"{actor} seize {victim_nm} without lawful cause"
        elif kind == "unlawful_search" and actor:
            what = (f"{actor} search your chamber without cause" if victim_nm == "you"
                    else f"{actor} search {victim_nm}'s chamber without cause")
        elif kind == "defied_summons" and actor:
            what = f"{actor} refuse the lord's summons"
    elif kind in _WITCH_DEED_KINDS and actor:
        v_id = deed.get("victim_id") or next((c for c, r in inv if r == "victim"), "")
        v_nm = ("you" if (knower and v_id == knower) else (nm(v_id) if v_id else victim))
        p_id = partners[0] if partners else ""
        p_nm = ("you" if (knower and p_id == knower) else (nm(p_id) if p_id else partner))
        if kind == "witch_craft":
            what = (f"{actor} brew an herbal remedy"
                    if "white" in facts and "dark" not in facts
                    else f"{actor} work secret witch-craft")
        elif kind == "witch_initiation":
            what = (f"{actor} swear into the hidden craft with {p_nm}" if p_nm
                    else f"{actor} take up the hidden craft")
        elif kind == "witch_patronage":
            what = (f"{actor} work secret craft for {p_nm}" if p_nm
                    else f"{actor} work secret craft for a secret patron")
        elif kind == "witch_hex":
            what = (f"{actor} lay a dark hex upon {v_nm}" if v_nm
                    else f"{actor} lay a dark hex")
        elif kind == "witch_coven":
            what = (f"{actor} keep a witches' circle with {p_nm}" if p_nm
                    else f"{actor} gather in a witches' circle")
    elif kind == "declared_war" and actor:
        def _war_side_title(side_key, cid_fallback):
            try:
                _ref = str(deed.get("ref_id") or "")
                if _ref:
                    from db import war_deeds as _wd_rk
                    _w = _wd_rk._war(conn, _ref)
                    if _w and _w.get(side_key):
                        _tr = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name",
                                   {"t": _w[side_key]})
                        if _tr and _tr[0]:
                            return str(_tr[0]).strip()
                if cid_fallback:
                    _tr = _one(conn,
                               "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                               "RETURN t.name ORDER BY t.id LIMIT 1",
                               {"c": cid_fallback})
                    if _tr and _tr[0]:
                        return str(_tr[0]).strip()
            except Exception:
                pass
            return ""
        _a_low = (actor or "").strip().lower()
        _a_masked = (_a_low == "someone" or _a_low.startswith(("a ", "an ")))
        _actor_lbl = ((_war_side_title("atk", actors[0] if actors else "") or actor)
                      if _a_masked else actor)
        _v_low = (victim or "").strip().lower()
        _v_masked = (not victim or _v_low == "someone"
                     or _v_low.startswith(("a ", "an ")))
        _v_cid = deed.get("victim_id") or next((c for c, r in inv if r == "victim"), "")
        _target = ((_war_side_title("def", _v_cid) or victim or "another realm")
                   if _v_masked else victim)
        what = f"{_actor_lbl} declare war on {_target}"
        where = ""
    if not what:
        return ""
    lead = _VIA_LEAD.get(via, "You know that")
    # "You saw X take ..." reads as a bare verb; the told/read leads want the
    # past tense, so the verb phrase is re-cast for them. A concealment is a
    # timeless present state ("You drink blood, and are not what you seem") and
    # is never rewritten into past tense.
    if lead != "You saw" and via != "pieced" and kind != "concealment":
        what = (what.replace(" keep ", " kept ")
                .replace(" declare war on ", " declared war on ")
                .replace(" take ", " took ").replace(" play ", " played ")
                .replace(" kill ", " killed ").replace(" poison ", " poisoned ")
                .replace(" drink ", " drank ").replace(" strike ", " struck ")
                .replace(" lie with ", " lay with ").replace(" go ", " went ", 1)
                .replace(" break into ", " broke into ")
                .replace(" swear falsely ", " swore falsely ")
                .replace(" sit in judgement ", " sat in judgement ", 1)
                .replace(" offer coin ", " offered coin ")
                .replace(" try to lay hands ", " tried to lay hands ")
                .replace(" open the barns ", " opened the barns ")
                .replace(" hoard grain ", " hoarded grain ")
                .replace(" claim the goods ", " claimed the goods ")
                .replace(" restore the goods ", " restored the goods ")
                .replace(" ravage the ", " ravaged the ")
                .replace(" buy up grain ", " bought up grain ")
                .replace(" give short weight ", " gave short weight ")
                .replace(" land cargo ", " landed cargo ")
                .replace(" refuse fealty", " refused fealty")
                .replace(" overrule ", " overruled ")
                .replace(" give alms ", " gave alms ")
                .replace(" attend the ", " attended the ")
                .replace(" attend a ", " attended a ")
                .replace(" stand godfather ", " stood godfather "))
        if kind == "plot_begun":
            what = what.replace(" plot against ", " plotted against ", 1)
        elif kind == "conspired":
            what = what.replace(" plot together against ",
                                " plotted together against ", 1)
        elif kind == "pledged":
            what = what.replace(" pledge support ", " pledged support ", 1)
        elif kind == "informed":
            what = what.replace(" inform on ", " informed on ", 1)
        elif kind == "sold_secret":
            what = what.replace(" sell what ", " sold what ", 1)
        elif kind == "opened_gate":
            what = what.replace(" unbar ", " unbarred ", 1)
        elif kind == "informer_service":
            what = what.replace(" sell word ", " sold word ", 1)
        elif kind in ("spy_defected", "envoy_defected"):
            what = what.replace(" turn coat ", " turned coat ", 1)
        elif kind == "kin_informant":
            what = what.replace(" carry word ", " carried word ", 1)
        elif kind == "office_handed_off":
            what = what.replace(" hand ", " handed ", 1)
        elif kind == "extorted":
            what = what.replace(" hold a secret ", " held a secret ", 1)
        elif kind == "unjust_arrest":
            what = what.replace(" seize ", " seized ", 1)
        elif kind == "unlawful_search":
            what = what.replace(" search ", " searched ", 1)
        elif kind == "defied_summons":
            what = what.replace(" refuse ", " refused ", 1)
        elif kind == "suborned" and "refused" in facts:
            what = what.replace(" try ", " tried ", 1)
        elif kind == "suborned":
            what = what.replace(" buy ", " bought ", 1)
        elif kind == "false_witness" and "lord" in facts:
            what = what.replace(" lie ", " lied ", 1)
        elif kind == "public_punishment":
            what = what.replace(" have ", " had ", 1)
        elif kind == "hallmote_ruling":
            what = what.replace(" rule against ", " ruled against ", 1)
        elif kind == "bite":
            what = what.replace(" bite ", " bit ", 1).replace(" and make ", " and made ", 1)
        elif kind in _WITCH_DEED_KINDS:
            what = (what.replace(" brew ", " brewed ", 1)
                    .replace(" work ", " worked ", 1)
                    .replace(" swear into ", " swore into ", 1)
                    .replace(" take up ", " took up ", 1)
                    .replace(" lay a dark hex", " laid a dark hex", 1)
                    .replace(" keep ", " kept ", 1)
                    .replace(" gather ", " gathered ", 1))
        if kind == "murder":
            what = what.replace(" drain ", " drained ", 1)
            if what.endswith(" killed"):
                what = what[:-len(" killed")] + " was killed"
            elif victim and what == f"{victim} drained dry":
                what = f"{victim} was drained dry"
        if kind == "debt_default" and " went unpaid" in what:
            what = what.replace(" went unpaid", " go unpaid")
        if kind == "bound_over":
            what = what.replace(" bound over ", " was bound over ", 1)
        if kind == "testified":
            what = (what.replace(" say ", " said ", 1).replace(" name the keyholders", " named the keyholders")
                    .replace(" cite the roll", " cited the roll").replace(" tell it so", " told it so")
                    .replace(" deny any part", " denied any part")
                    .replace(" refuse to answer", " refused to answer").replace(" own that", " owned that"))
    elif kind == "bound_over" and via == "pieced":
        what = what.replace(" bound over ", " was bound over ", 1)
    if kind == "testified":
        what += _ty_tail
    if kind == "intimacy" and (deed.get("ref_id") or "") == "Secret Child"             and via in ("saw", "saw_unknown", "did"):
        lead = "You know that"   # a standing truth, not a scene one saw
    if kind == "concealment" and via not in _CONCEAL_KEEP_LEAD:
        # A concealment is a standing STATE, not a scene: "You saw X keeps a
        # lover" is not a sentence, so a sighting (or a pieced-together, or an
        # unknown channel) reads "You know that". A told / letter / moot /
        # confessed / evidence channel keeps its own lead - how the lord came
        # to know is the point (bf1104c W7).
        lead = "You know that"
        if _conceal_quote:
            what += f' (in their own words: "{_conceal_quote}")'
    when = _ago(deed.get("minute"), now) if when and via != "pieced" else ""
    status = ""
    if ctx is not None and deed["id"] in ctx["case"]:
        case = (ctx["case"][deed["id"]],)
    elif ctx is not None and deed["id"] in ctx["inv"]:
        case = None             # ctx was built over this deed: no case
    else:
        case = _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                          "RETURN k.state ORDER BY k.id", {"d": deed["id"]})
    if deed.get("absolved"):
        status = "; it has been answered for"
    elif deed.get("punishment"):
        from db import confession as _cf_dm
        status = f"; the doom spoken on it: {_cf_dm.humanize_enum(deed['punishment'])}"
    elif case and case[0] == "accused":
        status = "; it stands before the court"
    elif case and case[0] == "bound_over":
        status = "; it is bound over to the shire court"
    # the facts of the pair (wed to another, kin) after the place
    pair_tail = (tail_s if kind in ("intimacy", "tenderness")
                 and (deed.get("ref_id") or "") != "Secret Child" else "")
    return (f"{lead} {what}{where}{pair_tail}" + (f", {when}" if when else "")
            + status + ".")


def known_block(conn, knower, present_ids=(), transcript="", now=None):
    """The dialogue prompt's block: known_lines under its header ('' when
    the soul knows of none)."""
    import dialogue_dynamic_ext as ddx
    lines = known_lines(conn, knower, present_ids, transcript, now)
    if not lines:
        return ""
    return (ddx.DYN_DEEDS_KNOWN_HEADER + "\n"
            + "\n".join(f"  - {ln}" for ln in lines)
            + "\n\n")


CHARGES_MAX = 2
CHARGES_SCAN = 6     # the freshest few of each source get the knower check (hot path)
CHARGES_TABLE = 3    # others (besides the lord) who must hold it for it to be "out"


def charges_lines(conn, cid, now=None, exclude_deed_ids=()):
    """WHAT IS LAID AT HIS DOOR (bug 11-22): the wrongs others know of HIM,
    each with the truth only he holds - he did it, or he did not.

    known_lines leaves a soul's own deed out ("that is a secret, not news")
    and the Own Profile's secret line drops it once more than
    SECRET_MAX_KNOWERS outsiders know - so the MORE public a charge grew, the
    less its subject knew of it. The opening's skim was taught to the lord
    and ten councillors; the steward's prompt then held nothing, and he told
    the lord "I do not know where it went" of a deed the game says he did.

    Two sources, at most CHARGES_MAX lines, the freshest first:
      - a real deed he is a party to (actor / partner / turner) that is no
        longer little-known (a household talks; a covert report to the lord
        alone is not enough): true;
      - a rumour that names him as its actor and that he has HEARD (he holds
        it): false - the rumour's cast is ALLEGED_IN, never INVOLVED_IN.
    Shameful or criminal kinds only; never a blameless or absolved deed, never
    an occurrence of a larger deed.

    `exclude_deed_ids`: deeds the case block already tells (with their truth line) are skipped,
    so one deed is never told twice in one prompt."""
    out = []
    skip = {str(x) for x in (exclude_deed_ids or ())}
    try:
        from db import lieges as _lg
        lord = _lg.player_id(conn) or ""
        # PERCEPTION (Neon diff review 11-22): only what the soul can know is
        # out. A wrong of his is "laid at his door" once it is WIDELY known
        # (past little_known) - a household talks. One the lord alone learned
        # covertly (a spymaster's report, a read letter) stays his secret: the
        # Own Profile carries it, and nothing tells him the lord knows. "The
        # lord knows" is said only of a widely known wrong the lord holds.
        all_own = [d for d in deeds_of(conn, cid, roles=["actor", "partner", "turner"],
                                       limit=None, whole=True) if not d.get("rumour")]
        own_kinds = {d.get("kind") for d in all_own}
        own = sorted(
            (d for d in all_own
             if not blameless(d) and not d.get("absolved") and d["id"] not in skip
             and d.get("origin") != "worldgen"
             and (is_shameful(d) or d.get("crime_key"))),
            key=lambda d: (-int(d.get("minute") or 0), d["id"]))[:CHARGES_SCAN]
        # tales naming him as their actor that he has HEARD: two narrow
        # queries, not his whole knowledge (this runs every dialogue turn)
        alleged = [r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[a:ALLEGED_IN]->(d:Deed) "
                  "WHERE a.role IN ['actor', 'partner'] AND coalesce(d.part_of, '') = '' "
                  "RETURN d.id", {"c": cid})] if has_alleged_in(conn) else []
        heard = []
        if alleged:
            held = {r[0] for r in _rows(
                conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.id IN $ids RETURN d.id", {"c": cid, "ids": alleged})}
            # a tale of a kind he has REALLY done (a planted rumour that happens
            # to hit the mark) is never told to him as "false" (Carbon review)
            heard = sorted((d for d in (get(conn, i) for i in held if i not in skip) if d
                            and d.get("kind") not in own_kinds
                            and (is_shameful(d) or d.get("crime_key"))),
                           key=lambda d: (-int(d.get("minute") or 0), d["id"]))[:CHARGES_SCAN]
        casts = cast_bulk(conn, [d["id"] for d in own + heard])
        cand = []
        for d, true_ in [(d, True) for d in own] + [(d, False) for d in heard]:
            kn = knowers_all(conn, d["id"])
            inside = {c for c, _r in casts.get(d["id"], ())}
            ids = {k[0] for k in kn}
            if not true_:
                # a tale counts only while it is BELIEVED: one the court threw
                # out (disbelieved) is no longer "out" against him
                ids = {r[0] for r in _rows(
                    conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                          "WHERE coalesce(k.belief, '') <> 'disbelieved' RETURN c.id",
                    {"d": d["id"]})}
                kn = [k for k in kn if k[0] in ids]
                if not (ids - inside - {cid}):
                    continue
            # OUT IN THE OPEN: widely known, or laid before the lord in company -
            # the lord holds it and at least CHARGES_TABLE others outside the deed
            # do (a council matter: the opening skim was taught to the lord and
            # four councillors). A covert report - the lord alone, or with the one
            # or two spies who brought it - is never "out" to the doer.
            others = len(ids - inside - {lord})
            lord_knows = lord in ids
            open_ = (not little_known(inside, kn)
                     or (lord_knows and others >= CHARGES_TABLE))
            if true_ and not open_:
                continue        # still his secret: the Own Profile carries it
            cand.append((d, true_, open_ and lord_knows))
        if not cand:
            return []
        cand.sort(key=lambda t: (-int(t[0].get("minute") or 0), t[0]["id"]))
        namer = viewer_namer(conn, cid)
        import dialogue_dynamic_ext as ddx
        from db import deed_record
        for d, true_, lord_knows in cand[:CHARGES_MAX]:
            said = (d.get("text") or "").strip().rstrip(".")
            if not said:
                try:
                    said = deed_record.render(d, casts.get(d["id"], []), nm=namer,
                                              viewer=cid, secret_ok=True)
                except Exception:
                    said = ""
            if not said:
                continue
            who = ddx.DYN_CHARGES_LORD_KNOWS if lord_knows else ddx.DYN_CHARGES_OTHERS_KNOW
            truth = ddx.DYN_MENU_ACCUSED_TRUE if true_ else ddx.DYN_MENU_ACCUSED_FALSE
            out.append(f"{said}. {who} {truth}")
    except Exception as exc:
        print(f"[deeds] charges lines skipped: {exc}")
        return []
    return out


def charges_block(conn, cid, now=None, exclude_deed_ids=()):
    """The dialogue prompt's block: charges_lines under its header ('' when
    nothing is laid at his door)."""
    import dialogue_dynamic_ext as ddx
    lines = charges_lines(conn, cid, now, exclude_deed_ids)
    if not lines:
        return ""
    return (ddx.DYN_CHARGES_HEADER + "\n"
            + "\n".join(f"  - {ln}" for ln in lines) + "\n\n")


# Words in the talk that name a FAMILY of wrong (KINDS' first field), for
# known_lines' keyword recall. Word stems, matched at a word start.
_FAMILY_WORDS = {f: fs.words for f, fs in deed_catalog.FAMILIES.items()
                 if fs.words}


def _talk_families(talk):
    """The families of wrong the talk speaks of (lowercased text in)."""
    if not talk:
        return set()
    out = set()
    for fam, stems in _FAMILY_WORDS.items():
        for stem in stems:
            if re.search(r"\b" + re.escape(stem), talk):
                out.add(fam)
                break
    return out


def known_lines(conn, knower, present_ids=(), transcript="", now=None,
                exclude_ref_ids=()):
    """The pressing deeds the soul knows of others (anyone present first,
    then stake, severity, recency), plus recall by who is named in
    `transcript` — as plain lines. ONE implementation for the dialogue
    prompt (known_block) and the idle decision prompt.

    `exclude_ref_ids`: plot ids already rendered elsewhere in the prompt
    (YOUR PLOT / known plots) - the plot-membership deeds (plot_begun,
    conspired, pledged; never a rumour) whose ref_id is in it are skipped, so
    the same plot is not printed twice. Empty = no change for any caller."""
    try:
        if now is None:
            now = _now(conn)
        rows = known_by(conn, knower, limit=None)
        if exclude_ref_ids:
            skip = {str(x) for x in exclude_ref_ids}
            rows = [d for d in rows
                    if not ((d.get("kind") or "") in ("plot_begun", "conspired", "pledged")
                            and not d.get("rumour")
                            and str(d.get("ref_id") or "") in skip)]
        # the soul itself is no one "present" (callers pass the whole room,
        # speaker included) and no one "named": its own presence must never
        # lift a deed it lived over the deeds of others
        present = set(present_ids or ()) - {knower}
        talk = (transcript or "").lower()
        cand = []
        rest_only = []
        own_only = []       # its own lived deeds: only when another is named
        benign = set()      # deed ids carried by a stance alone
        # Deed reactions P1: ANY deed the soul holds a stance on may be
        # raised (a heard betrothal, a birth, a war), not only the shameful
        # ones - including one it lived ('did') as a subject (the bride).
        def _keep(d):
            return d.get("via") != "did" or bool(d.get("stance"))
        invs = cast_bulk(conn, [d["id"] for d in rows if _keep(d)])
        memo = warm_stake_memo(conn, knower, [
            (d, invs[d["id"]]) for d in rows if _keep(d)])
        held = {d["id"] for d in rows}
        for d in rows:
            stance = d.get("stance") or ""
            if not _keep(d):
                continue
            if d.get("part_of") and d["part_of"] in held:
                continue            # the affair is known: its acts add nothing
            inv = invs[d["id"]]
            if any(c == knower and r in ("actor", "partner", "turner")
                   for c, r in inv) and not stance:
                continue            # its own deed: that is a secret, not news
            shameful = bool(is_shameful(d) or d.get("crime_key"))
            if not shameful and not stance:
                continue
            souls = ({c for c, _r in inv} | ({d["victim_id"]}
                                             if d.get("victim_id") else set())) \
                - {knower}
            here = bool(souls & present)
            if not shameful:
                benign.add(d["id"])
            if shameful:
                _k, w = stake_of(conn, knower, d, inv, memo)
                w = abs(w)
            else:
                # carried by its stance alone: the stance is the stake, the
                # kind's salience stands in for a severity it does not have
                w = _STANCE_WEIGHT.get(stance, 0.15)
                _sp = deed_catalog.CATALOG.get(d.get("kind") or "")
                d = dict(d, severity=max(int(d.get("severity") or 0),
                                         int(_sp.salience if _sp else 0) // 2))
            # FADED, NOT ERASED (Past as Deeds R25). This was a linear
            # "minus one per day since learned", so a murder learned five
            # years ago scored -1,825 and no soul ever spoke of it again.
            # db/recall's logarithmic fade keeps an old grievance in the
            # running while last week's still outweighs it. Age runs from
            # when it was learned or done, whichever is later.
            _since = max(int(d.get("learned") or 0), int(d.get("minute") or 0))
            _days = max(0, (int(now) - _since) // 1440) if _since else 0
            from db import recall as _recall
            score = (((100 if here else 0) + 50 * w
                      + 5 * int(d.get("severity") or 0))
                     * _recall.age_factor(_days))
            # a deed the soul takes NO side in (a neighbour's birth) is never
            # pressing: it comes up only when its people are named
            if not shameful and stance == "neutral":
                rest_only.append((score, d, souls, inv))
                continue
            # a deed it LIVED (its own betrothal, its child's birth) is its
            # own life, not news of others: it comes up only when another of
            # its people is in the room - or is named in the talk
            if d.get("via") == "did" and not here:
                own_only.append((score, d, souls, inv))
                continue
            cand.append((score, d, souls, inv))
        # THE WRONGS OF OTHERS FIRST: a shameful or criminal deed always
        # outranks one carried by a stance alone (the four pressing slots are
        # what the idle prompt shows), so the benign widening never crowds a
        # crime out; among each kind, by score as before.
        rank = lambda t: (t[1]["id"] in benign, -t[0], t[1]["id"])  # noqa: E731
        cand.sort(key=rank)
        chosen = [t for t in cand[:KNOWN_PRESSING]]
        cand = cand[:KNOWN_PRESSING] + sorted(
            cand[KNOWN_PRESSING:] + rest_only, key=rank)
        own_only.sort(key=rank)
        names = {}
        namer = viewer_namer(conn, knower)
        if talk:
            for score, d, souls, _inv in cand[KNOWN_PRESSING:] + own_only:
                if len(chosen) >= KNOWN_PRESSING + KNOWN_RECALL:
                    break
                for cid in souls:
                    if not namer.knows(cid):
                        continue    # a name the soul never learned
                    first = (_name(conn, cid) or "").split(" ")[0].lower()
                    if len(first) >= 3 and first in talk:
                        chosen.append((score, d, souls, _inv))
                        break
            # ...then by the WRONG named: talk of a theft or a killing recalls
            # the soul's best-ranked known deed of that family even when no
            # name is said (the plan's keyword fallback, same overlap idea as
            # the long-term memory recall). Same cap.
            fams = _talk_families(talk)
            if fams:
                have = {t[1]["id"] for t in chosen}
                for score, d, souls, _inv in cand[KNOWN_PRESSING:]:
                    if len(chosen) >= KNOWN_PRESSING + KNOWN_RECALL:
                        break
                    if d["id"] in have:
                        continue
                    if KINDS.get(d.get("kind") or "", ("", ""))[0] in fams:
                        chosen.append((score, d, souls, _inv))
                        have.add(d["id"])
        # A HUSHED KNOWER (cases C4): a hush still holding rides after the deed's line.
        # One narrow query for the chosen deeds, only on a world with the Word columns.
        hushes = {}
        if chosen and has_word_cols(conn):
            try:
                for hid, hby, hhow in _rows(
                        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                              "WHERE d.id IN $ids AND coalesce(r.hushed_by, '') <> '' "
                              "RETURN d.id, r.hushed_by, coalesce(r.hush_how, '')",
                        {"c": knower, "ids": [t[1]["id"] for t in chosen]}):
                    if hhow in ("threatened", "asked", "paid", "seal"):
                        hushes[hid] = (hby, hhow)
            except Exception as exc:
                print(f"[deeds] hush tail skipped: {exc}")
        lines = []
        for _s, d, _souls, dinv in chosen:
            stance = d.get("stance") or ""
            line = render_known(conn, knower, d, d.get("via") or "", now,
                                names, namer=namer, inv=dinv)
            if not line and stance:
                # render_known speaks only the crime and shame kinds: any
                # other deed is told by its record line (deed_record), the
                # names the soul may use, "you" for itself
                try:
                    from db import deed_record
                    rec = deed_record.render(d, dinv, nm=namer, viewer=knower,
                                             secret_ok=True)
                except Exception:
                    rec = ""
                if rec:
                    line = f"You know of it: {rec}."
            if line and stance in STANCE_WORDS:
                line = f"{line} {STANCE_WORDS[stance]}"
            if line and d["id"] in hushes:
                try:
                    import dialogue_dynamic_ext as ddx
                    hby, hhow = hushes[d["id"]]
                    tmpl = getattr(ddx, "DYN_DEED_HUSH_" + hhow.upper())
                    line = f"{line} " + ddx.fill(tmpl, who=namer(hby) or "someone")
                except Exception as exc:
                    print(f"[deeds] hush line skipped: {exc}")
            if line:
                lines.append(line)
        return lines
    except Exception as exc:
        print(f"[deeds] known lines skipped: {exc}")
        return []
