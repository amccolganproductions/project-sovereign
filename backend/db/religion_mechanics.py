"""
religion_mechanics.py — doctrine-gated playstyle mechanics (religion epic).

Marriage capacity, concubinage, divorce, kinship bans (M7); piety spends,
petitions and sin hooks (M10); sacrifice and conversion (M11). Everything
dispatches on religion_catalog.doctrine() and writes through small,
idempotent helpers.

DATA MODEL DECISION (binding): concubines and betrothals are SEPARATE rel
tables, never a rank property on MARRIED_TO — 30+ live consumers match bare
MARRIED_TO (dossiers, parley checks, travel kin, drama jealousy, conception,
kill, audit) and a rank property would make every one of them silently
treat concubines as wives. Separate tables are default-safe; consumers opt
IN (the conception pass, the jealousy checks, door locks).

  CONCUBINE_OF       concubine -> patron, ONE direction, {since}
  BETROTHED_TO       both directions, {wed_day} — matchmaking's promise
  FORMER_SPOUSE_OF   both directions, {since, reason} — divorce's residue

birth_status on Character: 'legitimate' (default) | 'concubine_born' |
'bastard' (the lover's child, forged by the wizard book) | 'legitimized'.
The succession filter (M9, death_engine.BASEBORN_STATUSES) reads it: a
bastard stands aside exactly as the concubine-born do, and the legitimize
petition raises either up to 'legitimized'.

The new tables are ALSO registered in death_engine._REL_CREATES — kill()
severs them INSIDE its transaction, and a missing table there would abort
the whole death (the journeys/noble_visits precedent).
"""
import datetime
import json
import zlib

from db import ages
from db import pass_memo
from db import purse
from db import religion
from db import religion_catalog as catalog

# --- Marriage & matchmaking knobs (matchmaking pass lands in M8) -----------
MATCH_INTERVAL_D = 7          # weekly pass, day_ord % 7 == 3
MATCH_ACCEPT_P = 0.55         # per candidate pair, keyed dice
MATCH_MAX_PER_SETTLEMENT = 2  # per pass
AGE_GAP_MAX = 20              # AI-only preference now (user, 2026-10-19): can_marry has no cap
GROOM_AGE = (ages.ROMANCE_MIN, 60)
BRIDE_AGE = (ages.ROMANCE_MIN, 45)
BETROTHAL_D = 14              # + keyed 0..13 jitter to the wedding day
MOURNING_DEFAULT_D = 270      # doctrine mourning_days overrides
CONCUBINE_MATCH_P = 0.15      # per eligible noble per month
# A concubine's bed and a lover's bed are as fertile as a wife's (user,
# 2026-10-07): the daily conception pass rolls all three at the same odds.
CONCUBINE_FERTILITY_MULT = 1.0
LOVER_CONCEIVE_MULT = 1.0
# --- Divorce ----------------------------------------------------------------
DIVORCE_GOLD_FRAC = 0.25      # pagan 'easy' divorce: 0.10
DIVORCE_OPINION_HIT = -40     # spouse -> initiator; in-laws take -15
# --- Piety (economy lands in M10; coin values are SILVER PENCE, finance M0) --
RITE_ATTEND_PIETY = 2
ALMS_PER_GOLD = (1, 12)       # +1 piety per whole shilling of the DAY'S alms (WP-S2: summed, not per gift)
ALMS_DAY_CAP = 10
SIN_EXPOSED_PIETY = -15
RECANT_PIETY = -20
BLESS_COST, ABSOLVE_COST = 10, 15
LEGITIMIZE_COST, ANNUL_COST, ADOPT_LAW_COST = 30, 40, 25
SHRIVE_HOST_COST, BLESS_HOST_COST = 15, 10   # war epic M6
# War epic M10: the pulpits and the peace.
CALL_HOLY_WAR_COST = 40       # fervor >= 70; the reserved slot's key
PEACE_OF_GOD_COST = 25        # the church stills same-faith swords
CALL_HOLY_WAR_DAYS = 90       # the preaching's heat, in days
PEACE_OF_GOD_DAYS = 60
ANNUL_GOLD = 1200             # £5 — Rome's paperwork is not cheap
CONVERT_PIETY_RESET = 25
# --- Sacrifice (mechanics land in M11) --------------------------------------
BLOT_GOLD, BLOT_PIETY, BLOT_COOLDOWN_D = 24, 8, 30   # 2s of beasts and ale
HSAC_PIETY, HSAC_FEAR, HSAC_WITNESS_OPINION, HSAC_COOLDOWN_D = 25, 20, -20, 90
HSAC_SAME_FAITH_NOBLE_KIN_OPINION, HSAC_SAME_FAITH_NOBLE_KIN_TRUST = -40, -25
HSAC_SAME_FAITH_NOBLE_VASSAL_OPINION, HSAC_SAME_FAITH_NOBLE_VASSAL_TRUST = -25, -15
HSAC_SAME_FAITH_NOBLE_VASSAL_FEAR = 12
COMPASSIONATE_WITNESS_STRESS = 15
# --- Conversion (lands in M11) ----------------------------------------------
DRIFT_P_MONTH = 0.004
REVEAL_P_MONTH = 0.01


# Marriage-law REL tables (CONCUBINE_OF/BETROTHED_TO/FORMER_SPOUSE_OF) are
# defined once in schema.POST_BIRTH_MIGRATIONS; ensure_schema applies them.
_ALTERS = [
    "ALTER TABLE Character ADD birth_status STRING DEFAULT 'legitimate'",
    "ALTER TABLE Character ADD last_sacrifice_day INT64 DEFAULT 0",
    "ALTER TABLE Character ADD last_wed_day INT64 DEFAULT 0",
    "ALTER TABLE Character ADD excommunicated BOOLEAN DEFAULT false",
    "ALTER TABLE Character ADD excommunicated_day INT64 DEFAULT 0",
    "ALTER TABLE GameState ADD religion_state STRING DEFAULT ''",
]
PENANCE_GOLD = 2400           # £10 — lifting excommunication beggars a lord


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_religion_mechanics"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_religion_mechanics"] = True


def excommunicate(conn, cid, day_ord):
    """Cast a soul out of the church (the flag the ceremonies, the war
    casus belli and the petition 'penance' all read). The ONE writer for the
    church court (db/church_court.py); religion_conflict.apply_verdict's
    noble branch sets the same two columns. Lifted only by the petition
    'penance' (PENANCE_GOLD). Returns True when the flag was written."""
    q = ("MATCH (c:Character {id: $c}) SET c.excommunicated = true, "
         "c.excommunicated_day = $d")
    params = {"c": cid, "d": int(day_ord)}
    try:
        conn.execute(q, params)
    except Exception:
        ensure_schema(conn)          # a world that predates the columns
        try:
            conn.execute(q, params)
        except Exception:
            return False
    return True


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

_rows = religion._rows
_one = religion._one
h01 = religion.h01


def _bump_edge(conn, frm, to, table, delta):
    row = _one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                     f"(b:Character {{id: $b}}) RETURN r.score",
               {"a": frm, "b": to})
    if row:
        conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                     f"(b:Character {{id: $b}}) SET r.score = $s",
                     {"a": frm, "b": to,
                      "s": max(-100, min(100, int(row[0] or 0) + delta))})
    else:
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                     f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
                     {"a": frm, "b": to, "s": delta})


@pass_memo.memo("rm.char", r"Character\s*\{|\bname\b|\bgender\b|\bdob\b|is_dead|is_noble|\bgold\b")
def _char(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id, c.name, "
                     "c.gender, c.dob, coalesce(c.is_dead, false), "
                     "coalesce(c.is_noble, false), coalesce(c.gold, 0)",
               {"id": cid})
    if not row:
        return None
    return {"cid": row[0], "name": row[1], "gender": row[2], "dob": row[3],
            "dead": bool(row[4]), "noble": bool(row[5]), "gold": int(row[6])}


def _today(conn):
    from db import drama_engine as _de
    d, _m = _de.game_clock(conn)
    return d if d else datetime.date(1066, 1, 1)


def _age(char, today):
    dob = char.get("dob")
    if not dob:
        return 30
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _parents_of(conn, cid):
    from db import paternity
    return (paternity.legal_parents_of(conn, cid)
            | paternity.sired_by(conn, cid))


def _grandparents_of(conn, cid, parents=None):
    out = set()
    for p in (_parents_of(conn, cid) if parents is None else parents):
        out |= _parents_of(conn, p)
    return out


def _spouses_of_q(conn, cid):
    return sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
              "WHERE coalesce(s.is_dead, false) = false RETURN s.id",
        {"id": cid})})


def spouses_of(conn, cid):
    from db import kin
    return kin.answer(conn, "rm.spouses_of", cid,
                      lambda g, c: sorted(kin.g_spouses(g, c)),
                      _spouses_of_q)


def concubines_of(conn, cid):
    """Concubines kept BY cid (cid is the patron)."""
    return sorted({r[0] for r in _rows(
        conn, "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character {id: $id}) "
              "WHERE coalesce(k.is_dead, false) = false RETURN k.id",
        {"id": cid})})


def patron_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:CONCUBINE_OF]->"
                     "(p:Character) WHERE coalesce(p.is_dead, false) = false "
                     "RETURN p.id", {"id": cid})
    return row[0] if row else None


@pass_memo.snapshot("rm.betrothed_all", r"BETROTHED_TO|is_dead")
def _betrothed_all(conn):
    out = {}
    for a, b, da, db_ in _rows(
            conn,
            "MATCH (a:Character)-[:BETROTHED_TO]->(b:Character) "
            "RETURN a.id, b.id, coalesce(a.is_dead, false), coalesce(b.is_dead, false)"):
        if a and b:
            if not db_:
                prev = out.get(a)
                if prev is None or b < prev:
                    out[a] = b
            if not da:
                prev = out.get(b)
                if prev is None or a < prev:
                    out[b] = a
    return out


def betrothed_of(conn, cid):
    if not cid:
        return None
    snap = _betrothed_all(conn)
    if snap is not None:
        return snap.get(cid)
    row = _one(conn, "MATCH (c:Character {id: $id})-[:BETROTHED_TO]-"
                     "(b:Character) WHERE coalesce(b.is_dead, false) = false "
                     "RETURN b.id ORDER BY b.id LIMIT 1", {"id": cid})
    return row[0] if row else None


@pass_memo.snapshot("rm.widows", r"WIDOW_OF|died_on")
def _widows_all(conn):
    out = {}
    for cid, died_on in _rows(
            conn, "MATCH (c:Character)-[:WIDOW_OF]->(d:Character) RETURN c.id, d.died_on"):
        if cid:
            out.setdefault(cid, []).append(died_on)
    return out


def _in_mourning(conn, cid, today, rid=None):
    """A widow(er) waits out their faith's mourning term before rewedding."""
    snap = _widows_all(conn)
    if snap is not None:
        dates = snap.get(cid)
        if not dates:
            return False
        if rid is None:
            rid, _ = religion.religion_of(conn, cid)
        term = catalog.doctrine(rid or "rel_catholic", "mourning_days",
                                MOURNING_DEFAULT_D)
        return any(d and (today - d).days < term for d in dates)
    rows = _rows(conn, "MATCH (c:Character {id: $id})-[:WIDOW_OF]->"
                       "(d:Character) RETURN d.died_on", {"id": cid})
    if not rows:
        return False
    if rid is None:
        rid, _ = religion.religion_of(conn, cid)
    term = catalog.doctrine(rid or "rel_catholic", "mourning_days",
                            MOURNING_DEFAULT_D)
    for (died_on,) in rows:
        if died_on and (today - died_on).days < term:
            return True
    return False


# ---------------------------------------------------------------------------
# capacity & eligibility
# ---------------------------------------------------------------------------

def marriage_capacity(conn, cid):
    """{'wives_max', 'concubines_max', 'wives', 'concubines'} under the
    character's own doctrine."""
    rid, _ = religion.religion_of(conn, cid)
    rid = rid or "rel_catholic"
    mtype = catalog.doctrine(rid, "marriage_type", "monogamy")
    wives_max = {"monogamy": 1, "polygyny_4": 4,
                 "polygyny_unlimited": 8}.get(mtype, 1)
    return {
        "wives_max": wives_max,
        "concubines_max": int(catalog.doctrine(rid, "concubine_cap", 0)),
        "wives": len(spouses_of(conn, cid)),
        "concubines": len(concubines_of(conn, cid)),
    }


def _man_first(a, b):
    """(groom, bride) by sex, whichever order the caller named them in (Argon
    F5: `can_marry(a, b)` assumed a = the groom, so a woman named first was
    judged by her husband's faith cap). None when they are not one man and
    one woman — the caller's "no rite joins them"."""
    if a["gender"] == "Male" and b["gender"] == "Female":
        return a, b
    if a["gender"] == "Female" and b["gender"] == "Male":
        return b, a
    return None


def _char_for(conn, cid, preloaded):
    p = preloaded.get(cid) if preloaded else None
    if p and "gender" in p and "dob" in p:
        return {"cid": cid, "name": p.get("name", ""), "gender": p["gender"],
                "dob": p["dob"], "dead": bool(p.get("dead", False)),
                "noble": bool(p.get("noble", False)), "gold": int(p.get("gold", 0))}
    return _char(conn, cid)


def _marry_rules(conn, a_cid, b_cid, as_concubine, own_promise_ok=False,
                 cross_faith_ok=False, *, preloaded=None, _pair=None, _today_d=None):
    """Every can_marry rule EXCEPT the age floor, shared by can_marry and
    can_betroth (one door, not a copy). Returns (ok, reason, groom, bride)
    with groom/bride the normalised char dicts (None before the sexes are
    known). `own_promise_ok`: the pair's own standing promise does not count
    as "a promise already stands" (the wedding scan's re-check)."""
    a, b = _pair if _pair is not None else (_char_for(conn, a_cid, preloaded),
                                            _char_for(conn, b_cid, preloaded))
    if not a or not b:
        return False, "unknown soul", None, None
    if a["dead"] or b["dead"]:
        return False, "the grave has a prior claim", None, None
    pair = _man_first(a, b)
    if not pair:
        return False, "no rite joins them", None, None
    a, b = pair
    a_cid, b_cid = a["cid"], b["cid"]
    today = _today(conn) if _today_d is None else _today_d
    return _marry_rules_rest(conn, a, b, a_cid, b_cid, today, as_concubine,
                             own_promise_ok, cross_faith_ok, preloaded=preloaded)


_MONASTIC_ROLES = frozenset({"monk", "nun", "abbot", "hegumen", "perfect", "perfecta", "hermit"})

def clergy_may_marry(conn, cid, faith_id=None, roles=None):
    """True unless celibacy-bound: celibate=True clergy or celibate in (True, 'monastic') vows (OI-4680)."""
    rid = faith_id or religion.religion_of(conn, cid)[0]
    cl = (catalog.get(rid) or {}).get("clergy") or {} if rid else {}
    cel = cl.get("celibate")
    if not cel: return True
    if roles is None:
        r = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
        roles = list(r[0] or []) if r else []
    rl = {str(x).lower() for x in roles}
    mon = _MONASTIC_ROLES | {str(cl.get(k) or "").lower() for k in ("monk", "nun", "monastic") if cl.get(k)}
    return not bool(rl & mon) if cel == "monastic" else not (bool(rl & mon) or is_faith_clergy(conn, cid, rid))

def _is_excommunicated(conn, cid):
    try: r = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.excommunicated, false)", {"id": cid}); return bool(r and r[0])
    except Exception: return False


def _marry_rules_rest(conn, a, b, a_cid, b_cid, today, as_concubine,
                      own_promise_ok, cross_faith_ok=False, *, preloaded=None):
    # No adult age-gap cap (user, 2026-10-19): arranged matches may join any
    # ages, CK3-style. The AI pickers keep AGE_GAP_MAX as their own preference.
    pa_pre = preloaded.get(a_cid) if preloaded else None
    pb_pre = preloaded.get(b_cid) if preloaded else None
    a_rid = (pa_pre["faith"] if (pa_pre and "faith" in pa_pre)
             else religion.religion_of(conn, a_cid)[0])
    b_rid = (pb_pre["faith"] if (pb_pre and "faith" in pb_pre)
             else religion.religion_of(conn, b_cid)[0])
    if not clergy_may_marry(conn, a_cid, a_rid) or not clergy_may_marry(conn, b_cid, b_rid):
        return False, "bound by holy vows", a, b
    if not as_concubine and (_is_excommunicated(conn, a_cid) or _is_excommunicated(conn, b_cid)):
        return False, "cast out of the church", a, b
    a_rid_eff = a_rid or "rel_catholic"
    if as_concubine:
        cmax = int(catalog.doctrine(a_rid_eff, "concubine_cap", 0))
        if cmax <= 0:
            return False, "their faith keeps no concubines", a, b
        if len(concubines_of(conn, a_cid)) >= cmax:
            return False, "their house is full", a, b
        b_wives = (pb_pre["wives_count"] if (pb_pre and "wives_count" in pb_pre)
                   else len(spouses_of(conn, b_cid)))
        if patron_of(conn, b_cid) or b_wives:
            return False, "she is already bound", a, b
    else:
        mtype = catalog.doctrine(a_rid_eff, "marriage_type", "monogamy")
        wmax = {"monogamy": 1, "polygyny_4": 4, "polygyny_unlimited": 8}.get(mtype, 1)
        a_wives = (pa_pre["wives_count"] if (pa_pre and "wives_count" in pa_pre)
                   else len(spouses_of(conn, a_cid)))
        if a_wives >= wmax:
            return False, "their faith permits no further marriage", a, b
        b_wives = (pb_pre["wives_count"] if (pb_pre and "wives_count" in pb_pre)
                   else len(spouses_of(conn, b_cid)))
        if b_wives:
            return False, "already wed", a, b
        if b_rid is None and not (pb_pre and "faith" in pb_pre):
            b_rid = religion.religion_of(conn, b_cid)[0]
        # (bug inbox 10-21 eve: a betrothal across faiths is never blocked
        # from being PROPOSED - the other ruler decides, knowing it is against
        # their religion (matches.acceptance weighs it). A wedding honours the
        # pair's OWN accepted promise; every other cross-faith wedding -
        # the AI pickers, a bare can_marry - still has no altar.)
        honoured = own_promise_ok and betrothed_of(conn, a_cid) == b_cid
        if (a_rid and b_rid and not cross_faith_ok and not honoured
                and catalog.resolve_id(a_rid) != catalog.resolve_id(b_rid)):
            return False, "no altar would have them both", a, b

    # kinship: lineal (parent/grandparent), shared parent, or avuncular always;
    # shared grandparent unless the faith allows cousin marriage
    pa, pb = _parents_of(conn, a_cid), _parents_of(conn, b_cid)
    ga, gb = _grandparents_of(conn, a_cid, pa), _grandparents_of(conn, b_cid, pb)
    if (pa & pb or a_cid in (pb | gb) or b_cid in (pa | ga)
            or ga & pb or gb & pa):
        return False, "they share blood too close", a, b
    if not catalog.doctrine(a_rid_eff, "cousin_marriage", False):
        if ga & gb:
            return False, "cousins, and their faith forbids it", a, b

    if _one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]-"
                  "(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": a_cid, "b": b_cid}):
        return False, "that bridge is burned", a, b
    pa, pb = betrothed_of(conn, a_cid), betrothed_of(conn, b_cid)
    if own_promise_ok:
        if pa == b_cid:
            pa = None
        if pb == a_cid:
            pb = None
    if pa or pb:
        return False, "a promise already stands", a, b
    if _in_mourning(conn, a_cid, today, rid=a_rid) or _in_mourning(conn, b_cid, today, rid=b_rid):
        return False, "the mourning is not done", a, b
    return True, "", a, b


# Refusal reason -> (code, plain-language text) for the client (bug inbox 10-21
# eve: "both are men" etc. reach the player as a sentence beside a stable code).
# The texts are UI narration, not a soul's voice.
REASON_TEXTS = {
    "unknown soul": ("unknown_soul", "One of them is not known."),
    "no one knows their years": ("years_unknown", "No one knows the age of one of them."),
    "the grave has a prior claim": ("dead", "One of them is dead."),
    "too young to be promised": ("infant", "One of them is too young to be promised."),
    "no rite joins them": ("same_sex", "Both are of one sex, and no rite joins them."),
    "their faith permits no further marriage": ("faith_no_more_wives", "Their faith permits no further marriage."),
    "already wed": ("already_wed", "One of them is already married."),
    "they share blood too close": ("kin_too_close", "They are too close in blood."),
    "cousins, and their faith forbids it": ("cousins_forbidden", "They are cousins, and their faith forbids it."),
    "that bridge is burned": ("former_spouse", "They were wed before, and that bridge is burned."),
    "a promise already stands": ("promise_stands", "One of them is already promised."),
    "the mourning is not done": ("in_mourning", "One of them is still in mourning."),
    "no altar would have them both": ("no_altar", "No altar would have them both."),
    "bound by holy vows": ("vows_celibate", "Holy vows forbid marriage."),
    "cast out of the church": ("excommunicated", "An excommunicated soul cannot be wed at the altar."),
    "a house does not propose to itself": ("same_house", "A house does not propose to itself."),
    "name two souls": ("name_two", "Two different people must be named."),
    "that one is no longer of the sender's house": ("not_sender_kin", "That one is no longer of the sender's house."),
    "that one is no longer of their house": ("not_receiver_kin", "That one is no longer of their house."),
    "the two houses are at war": ("at_war", "The two houses are at war."),
}


def reason_text(why):
    """(code, text) for a refusal reason from can_betroth / matches.check;
    an unlisted reason keeps its own words under the code 'other'."""
    if not why:
        return "", ""
    return REASON_TEXTS.get(why, ("other", str(why)))


def can_marry(conn, a_cid, b_cid, as_concubine=False, own_promise_ok=False, *,
              preloaded=None):
    """(ok, reason). Either order: the pair is normalised by sex (one man and
    one woman — v1 keeps church weddings opposite-gender). The age floor (16)
    is this function's own; can_betroth shares every other rule. `preloaded`:
    optional {cid: {dob, gender, faith, wives_count, ...}} from a census."""
    a, b = _char_for(conn, a_cid, preloaded), _char_for(conn, b_cid, preloaded)
    today = None
    if a and b and not (a["dead"] or b["dead"]) and _man_first(a, b):
        today = _today(conn)
        if _age(a, today) < ages.ROMANCE_MIN or _age(b, today) < ages.ROMANCE_MIN:
            return False, "too young"
    ok, why, _a, _b = _marry_rules(conn, a_cid, b_cid, as_concubine,
                                   own_promise_ok, preloaded=preloaded,
                                   _pair=(a, b), _today_d=today)
    return ok, why


MINOR_GAP_MAX = 6      # AI-only preference now (user, 2026-10-19); can_betroth has no cap


def _known_age(char, today):
    """Whole years, or None when nobody knows the soul's birth (can_betroth
    never treats such a soul as thirty)."""
    if not char.get("dob"):
        return None
    return _age(char, today)


def can_betroth(conn, a_cid, b_cid):
    """(ok, why, wed_day) — may these two be PROMISED? Every can_marry rule but
    the age floor, plus: both dobs known, neither a babe in arms (INFANT_AGE),
    (no age-gap cap, user 2026-10-19: a child may be promised to a grown soul;
    the wedding waits for ADULT_AGE).
    wed_day: the day the younger turns ADULT_AGE if either is a minor, else
    today + 14..27 (keyed, as the old /api/player/propose did)."""
    from db import ages
    a, b = _char(conn, a_cid), _char(conn, b_cid)
    if not a or not b:
        return False, "unknown soul", None
    today = _today(conn)
    aa, ab = _known_age(a, today), _known_age(b, today)
    if aa is None or ab is None:
        return False, "no one knows their years", None
    if a["dead"] or b["dead"]:
        return False, "the grave has a prior claim", None
    if min(aa, ab) < ages.INFANT_AGE:
        return False, "too young to be promised", None
    ok, why, gm, br = _marry_rules(conn, a_cid, b_cid, False,
                                   cross_faith_ok=True, _pair=(a, b), _today_d=today)
    if not ok:
        return False, why, None
    minor = min(aa, ab) < ages.ROMANCE_MIN
    if minor:
        younger = a if aa <= ab else b
        dob = younger["dob"]
        try:
            wed = dob.replace(year=dob.year + ages.ROMANCE_MIN)
        except ValueError:                 # a 29 February birthday
            wed = dob.replace(year=dob.year + ages.ROMANCE_MIN, day=28)
        if wed <= today:
            wed = today + datetime.timedelta(days=14)
    else:
        wed = today + datetime.timedelta(
            days=BETROTHAL_D + int(h01(f"wed|{gm['cid']}|{br['cid']}") * 14))
    return True, "", wed


# ---------------------------------------------------------------------------
# the edges (matchmaking M8 and the player endpoints call these)
# ---------------------------------------------------------------------------

def betroth(conn, a_cid, b_cid, wed_day, matrilineal=False, deed=False,
            arrangers=(), present=None, stances=None, deed_out=None,
            withhold=None):
    """Write the promise (both directed edges). Returns False and writes
    nothing when either is under INFANT_AGE or has no known birth (the edge
    guard behind can_betroth: no caller may promise a babe), else True.
    `matrilineal`: the groom is to join the bride's house (rides to the
    wedding through promise_matrilineal).
    `deed` (Past as Deeds D3, R8): mint the `betrothal` deed. LIVE callers
    only (matchmaking, the match instrument) - world-gen's betrothals are
    the Annals' to record, so the default is False. No transaction is open
    at any live caller; the deed is minted last, after the edges stand.
    `arrangers` (deed reactions P1): the rulers who sealed it (the match
    instrument) - recorded on the deed as 'arranger'; () for a self-match.
    present / stances / deed_out (deed reactions P3, a sealed CONTRACT -
    db/contracts.py): only the souls of the couple in `present` learn the
    deed at once (None = both, as before); `stances` {cid: (stance, why)} are
    the views they already took of the contract; deed_out (a dict) receives
    the deed id; `withhold` the souls of the match not yet told of it, kept
    out of the deed's first knowers (they hear it later, or are told)."""
    from db import ages
    today = _today(conn)
    for cid in (a_cid, b_cid):
        c = _char(conn, cid)
        if not c or not c.get("dob") or _age(c, today) < ages.INFANT_AGE:
            return False
    have_b = {(r[0], r[1]) for r in _rows(
        conn, "MATCH (a:Character)-[:BETROTHED_TO]->(b:Character) "
              "WHERE a.id IN $ids AND b.id IN $ids RETURN a.id, b.id",
        {"ids": [a_cid, b_cid]})}
    todo_b = [{"a": x, "b": y} for x, y in ((a_cid, b_cid), (b_cid, a_cid))
              if (x, y) not in have_b]
    if todo_b:
        try:
            conn.execute("UNWIND $rows AS p MATCH (a:Character {id: p.a}), (b:Character {id: p.b}) "
                         "CREATE (a)-[:BETROTHED_TO {wed_day: $d, matrilineal: $m}]->(b)",
                         {"rows": todo_b, "d": wed_day, "m": bool(matrilineal)})
        except Exception as exc:
            if "matrilineal" not in str(exc):
                raise
            # a world that missed POST_BIRTH_MIGRATIONS (boot runs them)
            conn.execute("UNWIND $rows AS p MATCH (a:Character {id: p.a}), (b:Character {id: p.b}) "
                         "CREATE (a)-[:BETROTHED_TO {wed_day: $d}]->(b)",
                         {"rows": todo_b, "d": wed_day})
    if deed:
        try:
            from db import life_deeds
            did = life_deeds.betrothal(conn, a_cid, b_cid, wed_day, today=today,
                                       arrangers=arrangers, present=present,
                                       stances=stances, withhold=withhold)
            if isinstance(deed_out, dict):
                deed_out["deed_id"] = did or ""
        except Exception as exc:
            print(f"[religion] betrothal deed skipped: {exc}")
    return True


def break_betrothal(conn, a_cid, b_cid, jilter, day=None, freed="",
                    deed=True, jilted=""):
    """A standing promise BROKEN (deed reactions P3: a ruler who relents on
    an appeal after the match was sealed - db/contracts.py; only a partner's
    RULER may break a match). Both directed BETROTHED_TO edges go (two
    directed deletes - Kuzu refuses an undirected DELETE). With `deed` the
    live `betrothal_broken` deed is minted: jilter = the ruler who broke it,
    jilted = the one whose promise was broken off - `jilted` when the caller
    names it, else the other of the pair from `freed` (the soul it was
    broken FOR), else whichever of the pair is not the jilter (never the
    jilter himself: that once dropped the deed silently). Returns the deed
    id ('' with no deed), or None when no promise stood. Post-commit only."""
    if not a_cid or not b_cid:
        return None
    stood = False
    for x, y in ((a_cid, b_cid), (b_cid, a_cid)):
        got = _one(conn, "MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->"
                         "(b:Character {id: $b}) RETURN count(r)",
                   {"a": x, "b": y})
        if got and int(got[0] or 0) > 0:
            stood = True
            conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->"
                         "(b:Character {id: $b}) DELETE r", {"a": x, "b": y})
    if not stood:
        return None
    if not deed:
        return ""
    if jilted not in (a_cid, b_cid) or jilted == jilter:
        if freed in (a_cid, b_cid):
            jilted = a_cid if freed == b_cid else b_cid
        else:
            jilted = a_cid if b_cid == jilter else b_cid
    try:
        from db import life_deeds
        return life_deeds.betrothal_broken(
            conn, jilter, jilted, day if day is not None else _today(conn),
            freed=freed or "") or ""
    except Exception as exc:
        print(f"[religion] betrothal_broken deed skipped: {exc}")
        return ""


def promise_matrilineal(conn, a_cid, b_cid):
    """Does the standing promise between these two carry the matrilineal flag?
    False on a world without the column or without the promise."""
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:BETROTHED_TO]-"
                         "(b:Character {id: $b}) "
                         "RETURN coalesce(r.matrilineal, false) AS m "
                         "ORDER BY m DESC LIMIT 1",
                   {"a": a_cid, "b": b_cid})
    except Exception:
        return False
    return bool(row[0]) if row else False


def wed(conn, a_cid, b_cid, day, matrilineal=False, deed=False):
    """Betrothal becomes marriage: MARRIED_TO both directions, the promise
    dissolves, last_wed_day stamps the cooldown anchor.

    `matrilineal` marks the contract where the GROOM joins the bride's house:
    her children take her house name and her dynasty. It is written on both
    directed rows so a reader walking the edge from either end agrees. The
    default path is byte-identical to the one every existing caller uses —
    the property is only ever named when the flag is set, so a world whose
    MARRIED_TO has no `matrilineal` column still weds normally.

    `deed` (Past as Deeds D3, R8): mint the ONE `wedding` deed for the pair
    and close their open affair (no affair_ended: the affair became the
    marriage). LIVE callers only (matchmaking); world-gen's marriages are the
    Annals'. The wedding_rite beat resolving later adds the congregation and
    the end minute to THIS deed - it never mints a second.

    Returns False and writes nothing when either is under ADULT_AGE (the edge
    guard: a promised child is never wed early), else True."""
    from db import ages
    today = _today(conn)
    for cid in (a_cid, b_cid):
        c = _char(conn, cid)
        if c and c.get("dob") and _age(c, today) < ages.ROMANCE_MIN:
            return False
    have_m = {(r[0], r[1]) for r in _rows(
        conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
              "WHERE a.id IN $ids AND b.id IN $ids RETURN a.id, b.id",
        {"ids": [a_cid, b_cid]})}
    _fresh_bond = (a_cid, b_cid) not in have_m
    conn.execute("UNWIND $rows AS p MATCH (a:Character {id: p.a})-[r:BETROTHED_TO]->"
                 "(b:Character {id: p.b}) DELETE r",
                 {"rows": [{"a": a_cid, "b": b_cid}, {"a": b_cid, "b": a_cid}]})
    todo_m = [{"a": x, "b": y} for x, y in ((a_cid, b_cid), (b_cid, a_cid))
              if (x, y) not in have_m]
    if todo_m:
        if matrilineal:
            for p in todo_m:
                _create_matrilineal(conn, p["a"], p["b"])
                try:
                    conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                                 "SET r.wed = $d", {"a": p["a"], "b": p["b"], "d": day})
                except Exception:
                    pass
        else:
            # JEALOUSY J2: THIS bond's own date, written inline with CREATE (fallback if `wed` col absent).
            try:
                conn.execute("UNWIND $rows AS p MATCH (a:Character {id: p.a}), (b:Character {id: p.b}) "
                             "CREATE (a)-[:MARRIED_TO {wed: $d}]->(b)",
                             {"rows": todo_m, "d": day})
            except Exception:
                conn.execute("UNWIND $rows AS p MATCH (a:Character {id: p.a}), (b:Character {id: p.b}) "
                             "CREATE (a)-[:MARRIED_TO]->(b)", {"rows": todo_m})
    conn.execute("UNWIND $ids AS cid MATCH (c:Character {id: cid}) SET c.last_wed_day = $d",
                 {"ids": [a_cid, b_cid], "d": day.toordinal()})
    if deed:
        try:
            from db import life_deeds
            life_deeds.wedding(conn, a_cid, b_cid, day)
        except Exception as exc:
            print(f"[religion] wedding deed skipped: {exc}")
    if _fresh_bond:
        # JEALOUSY J2: a co-wife taken scars the souls already bound to either party (a plural marriage).
        try:
            from db import jealousy_heat
            jealousy_heat.on_bond_taken(conn, a_cid, b_cid)
            jealousy_heat.on_bond_taken(conn, b_cid, a_cid)
        except Exception as exc:
            print(f"[religion] jealousy scar skipped: {exc}")
    # PATERNITY P5b: legitimation by subsequent marriage (canon law, Alexander III 1172).
    # Common bastard children of the couple are raised to 'legitimized', EXCEPT those
    # conceived in adultery ('married_other' on the Secret Child deed).
    try:
        from db import paternity
        ca, cb = _char(conn, a_cid), _char(conn, b_cid)
        pair = _man_first(ca, cb) if (ca and cb) else None
        pairs = ([(pair[0]["cid"], pair[1]["cid"])] if pair
                 else [(a_cid, b_cid), (b_cid, a_cid)])
        has_sired = paternity._has_table(conn, "SIRED")
        has_deed = paternity._has_table(conn, "Deed")
        candidates = []
        seen_kids = set()
        for groom, bride in pairs:
            if has_sired:
                for (cid,) in _rows(
                    conn,
                    "MATCH (b:Character {id: $b})-[:IS_PARENT_OF]->(c:Character)"
                    "<-[:SIRED]-(g:Character {id: $g}) "
                    "WHERE coalesce(c.birth_status, '') = 'bastard' "
                    "RETURN DISTINCT c.id ORDER BY c.id",
                    {"b": bride, "g": groom},
                ):
                    if cid and cid not in seen_kids:
                        seen_kids.add(cid)
                        candidates.append((cid, groom, True))
            for (cid,) in _rows(
                conn,
                "MATCH (b:Character {id: $b})-[:IS_PARENT_OF]->(c:Character)"
                "<-[:IS_PARENT_OF]-(g:Character {id: $g}) "
                "WHERE coalesce(c.birth_status, '') = 'bastard' "
                "RETURN DISTINCT c.id ORDER BY c.id",
                {"b": bride, "g": groom},
            ):
                if cid and cid not in seen_kids:
                    seen_kids.add(cid)
                    candidates.append((cid, groom, False))
        if candidates:
            day_ord = day.toordinal() if hasattr(day, "toordinal") else int(day or 0)
            minute = day_ord * 1440 + 11 * 60
            raised_names = []
            for child, groom, via_sired in candidates:
                did = paternity._deed_of_child(conn, child)
                if did and has_deed:
                    drow = _one(
                        conn,
                        "MATCH (d:Deed {id: $id}) RETURN coalesce(d.facts, '')",
                        {"id": did},
                    )
                    facts = {
                        f.strip()
                        for f in ((drow[0] if drow else "") or "").split(",")
                        if f.strip()
                    }
                    if "married_other" in facts:
                        continue
                if via_sired:
                    paternity.acknowledge(conn, groom, child, did, minute)
                conn.execute(
                    "MATCH (k:Character {id: $k}) SET k.birth_status = 'legitimized'",
                    {"k": child},
                )
                nrow = _one(
                    conn,
                    "MATCH (k:Character {id: $k}) RETURN coalesce(k.name, '')",
                    {"k": child},
                )
                raised_names.append((nrow[0] if nrow and nrow[0] else "") or child)
            if raised_names:
                try:
                    from db.death_engine import refresh_heirs
                    for (tid,) in _rows(
                        conn,
                        "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                        "WHERE p.id IN [$a, $b] RETURN DISTINCT t.id ORDER BY t.id",
                        {"a": a_cid, "b": b_cid},
                    ):
                        refresh_heirs(conn, tid)
                except Exception:
                    pass
                try:
                    from db import matters as _matters
                    _matters.bump_epoch()
                except Exception as exc:
                    print(f"[religion] matters epoch not bumped: {exc}")
                print(f"[wed] legitimised by marriage: {', '.join(raised_names)}")
    except Exception as exc:
        print(f"[religion] wed legitimation skipped: {exc}")
    return True


def _create_matrilineal(conn, x, y):
    """CREATE the marriage with the flag, adding the column on a world that
    predates it (the lazy-column fallback: one ALTER, then retry once).

    The ALTER is DDL and Kuzu DDL auto-commits — so this branch must never
    run inside a caller's explicit transaction. It only fires on a world that
    missed schema.POST_BIRTH_MIGRATIONS, which boot and the forge both run
    before any wedding."""
    stmt = ("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO {matrilineal: true}]->(b)")
    try:
        conn.execute(stmt, {"a": x, "b": y})
        return
    except Exception as exc:
        if "matrilineal" not in str(exc):
            raise
    try:
        conn.execute("ALTER TABLE MARRIED_TO ADD matrilineal BOOLEAN DEFAULT false")
    except Exception:
        pass  # a racing boot already added it
    conn.execute(stmt, {"a": x, "b": y})


def marriage_is_matrilineal(conn, a_cid, b_cid):
    """Does the marriage between these two put the children in HER house?
    False on a world whose MARRIED_TO has no such column (every marriage
    written before the flag existed was patrilineal)."""
    try:
        # Both directed rows carry the flag; ORDER BY DESC so either one
        # saying "yes" answers yes, and the answer never depends on which
        # row Kuzu happens to hand back first.
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-"
                         "(b:Character {id: $b}) "
                         "RETURN coalesce(r.matrilineal, false) AS m "
                         "ORDER BY m DESC LIMIT 1",
                   {"a": a_cid, "b": b_cid})
    except Exception:
        return False
    if row:
        return bool(row[0])
    # No live marriage: one that ENDED keeps its house law (marriage_end.dissolve stamps `matrilineal`
    # on FORMER_SPOUSE_OF), so a child conceived under a matrilineal match and born after the divorce
    # is still seated in HER house (lifecycle _give_birth).
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]-"
                         "(b:Character {id: $b}) "
                         "RETURN coalesce(r.matrilineal, false) AS m ORDER BY m DESC LIMIT 1",
                   {"a": a_cid, "b": b_cid})
    except Exception:
        return False
    return bool(row[0]) if row else False


def take_concubine(conn, patron_cid, concubine_cid, day):
    if not patron_cid or not concubine_cid:
        return False
    if isinstance(day, int) and not isinstance(day, bool):
        import datetime as _dt
        day = _dt.date.fromordinal(int(day))
    # The romance floor binds a concubinage as it binds wed().
    today = _today(conn)
    for cid in (patron_cid, concubine_cid):
        c = _char(conn, cid)
        if c and c.get("dob") and _age(c, today) < ages.ROMANCE_MIN:
            return False
    if not _one(conn, "MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->"
                      "(p:Character {id: $p}) RETURN 1 AS x ORDER BY x LIMIT 1",
                {"k": concubine_cid, "p": patron_cid}):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                     "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)",
                     {"k": concubine_cid, "p": patron_cid, "d": day})
        # JEALOUSY J2: a concubine taken scars the patron's wives and earlier concubines.
        try:
            from db import jealousy_heat
            jealousy_heat.on_bond_taken(conn, patron_cid, concubine_cid)
        except Exception as exc:
            print(f"[religion] jealousy scar skipped: {exc}")
    return True


def divorce(conn, initiator_cid, spouse_cid, at_day=None, via_annulment=False):
    """(ok, reason). Severs the marriage under the initiator's doctrine:
    talaq (male only), the get / pagan declaration (either), annulment
    (clergy petition, M10 gates the piety/gold price). No divorce doctrine
    -> refused. Opinion and gold consequences land here; the news layer's
    event is M10's."""
    if spouse_cid not in spouses_of(conn, initiator_cid):
        return False, "they are not wed"
    rid, _ = religion.religion_of(conn, initiator_cid)
    kind = catalog.doctrine(rid or "rel_catholic", "divorce", "none")
    if kind == "none" and not via_annulment:
        return False, "their faith holds marriage indissoluble"
    if kind == "clergy_annulment" and not via_annulment:
        return False, f"only {holy_house(rid)} may unmake this"
    ini = _char(conn, initiator_cid)
    if kind == "male_repudiation" and ini["gender"] != "Male" \
            and not via_annulment:
        return False, "the word of repudiation is not hers to speak"

    # The doctrine above is this faith's; the ENDING itself is db/marriage_end.dissolve, the one door
    # (marriage under strain P1): the bond swap, the dowry back, the settlement by the money law, the
    # alliance, the move home, the deed. This stays the facade with its old (ok, reason) contract.
    from db import marriage_end
    how = "annulment" if via_annulment else ("repudiation" if kind == "male_repudiation" else "divorce")
    res = marriage_end.dissolve(
        conn, initiator_cid, spouse_cid, how, day=at_day,
        reason="annulment" if via_annulment else kind,
        settle_frac=0.10 if kind == "easy" else DIVORCE_GOLD_FRAC)
    return bool(res.get("ok")), res.get("reason") or ""


# ---------------------------------------------------------------------------
# the piety economy (M10) — every mechanical grant goes through
# religion.grant_piety; the LLM referee's deltas stack on top, both clamped
# ---------------------------------------------------------------------------

def on_sin_exposed(conn, ev):
    """Called from drama's scandal choke-point: an exposed event whose
    template is a sin under a participant's faith costs them piety."""
    from db import religion as _religion
    for cid in (ev.get("subject_id"), ev.get("target_id")):
        if not cid:
            continue
        rid, _ = _religion.religion_of(conn, cid)
        if not rid:
            continue
        if ev.get("template_key") in catalog.doctrine(rid, "sin_templates", []):
            _religion.grant_piety(conn, cid, SIN_EXPOSED_PIETY, "sin_exposed")


def _religion_state(conn):
    import json as _json
    row = _one(conn, "MATCH (g:GameState) RETURN g.religion_state")
    try:
        return _json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


def _save_religion_state(conn, state):
    import json as _json
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s",
                 {"s": _json.dumps(state)})


def _pay_county(conn, pid, gold, why, kind=None):
    """Take `gold` from soul `pid` and hand it to the county he stands in (scarcity v2.15 B): the
    church's purse for a petition's fee or a sacrifice (`purse.CHURCH`, the default), the common
    folk's for alms (`purse.FOLK`). The caller has checked he can afford it. When the soul stands
    in no econ county (or the world keeps no econ state yet) the coin leaves as it always did,
    never a debit that lands nowhere twice. Returns the pence taken."""
    gold = int(gold)
    if gold <= 0:
        return 0
    kind = kind or purse.CHURCH
    row = _one(conn, "MATCH (k:LocationNode {type: 'County'})-[:CONTAINS*1..4]->"
                     "(l:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $c}) "
                     "RETURN k.id ORDER BY k.id LIMIT 1", {"c": pid})
    if not (row and row[0]):
        # standing on the road (no live anchor under a county): the fee goes to the church of his home's
        # county, so a travelling soul's annulment fee is not burned (marriage under strain review)
        row = _one(conn, "MATCH (k:LocationNode {type: 'County'})-[:CONTAINS*1..4]->"
                         "(l:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $c}) "
                         "RETURN k.id ORDER BY k.id LIMIT 1", {"c": pid})
    moved = 0
    if row and row[0]:
        moved = purse.transfer(conn, (purse.CHAR, pid), (kind, row[0]), gold, why)
    if moved <= 0:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = c.gold - $g",
                     {"c": pid, "g": gold})
        moved = gold
    return moved


def alms(conn, pid, gold, day_ord, deed_ctx=None):
    """Charity: gold to the poor, piety to the giver — capped per day so
    wealth cannot simply purchase sainthood.

    PIETY IS PER WHOLE SHILLING OF THE DAY'S TOTAL (WP-S2): `state["alms_pence"]` keeps the pence
    given today, and the piety earned is the day's total // ALMS_PER_GOLD[1], never above
    ALMS_DAY_CAP, less what `state["alms"]` says was already granted today - so twelve gifts of
    1d make 1 piety (a per-gift floor division gave 0 for every one of them), and a single
    large gift grants exactly what it always did.

    `deed_ctx` ({"loc_id", "locations", "now_min"}) is given by the player's door when the lord
    stands at a holy place: once the day's alms reach town_services.ALMS_DEED_FLOOR the public
    `alms` deed is recorded there, witnessed by the souls of the room (the state is saved once,
    here)."""
    from db import religion as _religion
    gold = max(0, int(gold))
    if gold <= 0:
        return False, "nothing given", 0
    me = _char(conn, pid)
    if not me or me["gold"] < gold:
        return False, "your purse is lighter than your conscience", 0
    state = _religion_state(conn)
    alms_led = state.setdefault("alms", {})
    pence_led = state.setdefault("alms_pence", {})
    given_today = int(alms_led.get(str(day_ord), 0))
    pence_today = int(pence_led.get(str(day_ord), 0)) + gold
    earned = min(ALMS_DAY_CAP, pence_today // ALMS_PER_GOLD[1] * ALMS_PER_GOLD[0])
    gain = max(0, earned - min(given_today, ALMS_DAY_CAP))
    # the alms go to the poor of the county he stands in: its common folk (was: burned)
    _pay_county(conn, pid, gold, "alms to the poor", purse.FOLK)
    new = _religion.grant_piety(conn, pid, max(0, gain), "alms")
    alms_led[str(day_ord)] = given_today + max(0, gain)
    pence_led[str(day_ord)] = pence_today
    # the ledger stays small: only today survives
    state["alms"] = {k: v for k, v in alms_led.items() if k == str(day_ord)}
    state["alms_pence"] = {k: v for k, v in pence_led.items() if k == str(day_ord)}
    if deed_ctx:
        try:
            from db import town_services
            town_services.record_alms_deed(
                conn, pid, pence_today, deed_ctx.get("loc_id"), deed_ctx.get("locations"),
                int(deed_ctx.get("now_min") or 0), state)
        except Exception as exc:
            print(f"[alms] the deed was not recorded: {exc}")
    _save_religion_state(conn, state)
    return True, "", new


# --- Endowments (scarcity P4, plan v2.6: a coin sink for piety) ----------------------
# A lord gives the church a bell, a chapel or a glebe: coin (a chapel also stone and
# timber from the seat county's store) for the host's piety and the clergy's opinion.
# One endowment per title a year, whatever the kind (state["endow"][title] = year).
ENDOWMENTS = {
    "bell": {"coin_d": 1200, "piety": 6, "clergy": 3},                          # a bell for the parish
    "chapel": {"coin_d": 3600, "stone": 30, "timber": 30, "piety": 14, "clergy": 6},   # a chapel raised
    "glebe": {"coin_d": 7200, "piety": 28, "clergy": 10},                       # land to the church for ever
}
ENDOW_KINDS = tuple(ENDOWMENTS)


def endowment_options(conn, cid, *, day, econ_st, fin_state):
    """The menu: each endowment with its cost, what the seat store holds toward it and
    whether the title may give this year. {kinds: [{kind, coin_d, stone, timber, piety,
    clergy, ok, reason}], chest_d, given_year}."""
    from db import feasts
    h = feasts.house_of(conn, cid)
    year = datetime.date.fromordinal(int(day)).year
    st = _religion_state(conn)
    given = int((st.get("endow") or {}).get(h["top"] or cid, 0))
    seat = feasts.seat_county(h, econ_st)
    stock = (econ_st.get("counties") or {}).get(seat, {}).get("stock", {}) if seat else {}
    out = []
    for kind, spec in ENDOWMENTS.items():
        row = dict(spec, kind=kind, ok=True, reason="")
        if given == year:
            row.update(ok=False, reason="given_this_year")
        elif h["chest_d"] < spec["coin_d"]:
            row.update(ok=False, reason="chest")
        elif spec.get("stone") and (not seat or float(stock.get("stone_load", 0) or 0) < spec["stone"]
                                    or float(stock.get("timber_load", 0) or 0) < spec["timber"]):
            row.update(ok=False, reason="store")
        out.append(row)
    return {"kinds": out, "chest_d": int(h["chest_d"]), "given_year": given}


def endow(conn, cid, kind, *, day, econ_st, fin_state, h=None):
    """Give the church an endowment. Coin leaves the chest for good (a sink); a chapel
    also draws stone and timber from the seat county's store. -> {ok, reason, coin_d,
    piety, clergy_n, lines}; reason 'given_this_year' | 'chest' | 'store' | 'unknown'.
    The caller saves econ_st and fin_state."""
    from db import feasts, drama_engine as de
    from db import religion as _religion
    spec = ENDOWMENTS.get(kind)
    if not spec:
        return {"ok": False, "reason": "unknown", "lines": []}
    h = h or feasts.house_of(conn, cid)
    day = int(day)
    year = datetime.date.fromordinal(day).year
    st = _religion_state(conn)
    endow_led = st.setdefault("endow", {})
    holder_key = h["top"] or cid
    if int(endow_led.get(holder_key, 0)) == year:
        return {"ok": False, "reason": "given_this_year", "lines": []}
    if feasts.chest_of(conn, h) < spec["coin_d"]:
        return {"ok": False, "reason": "chest", "lines": []}
    seat = feasts.seat_county(h, econ_st)
    if spec.get("stone"):
        stock = (econ_st.get("counties") or {}).get(seat, {}).get("stock", {}) if seat else {}
        if (float(stock.get("stone_load", 0) or 0) < spec["stone"]
                or float(stock.get("timber_load", 0) or 0) < spec["timber"]):
            return {"ok": False, "reason": "store", "lines": []}
    # The endowment is the church's: it lands in the seat county's church_d, the parish fabric
    # purse (scarcity v2.15 B; was: burned to nowhere). A landless host's still leaves.
    _own_faith, _n0 = _religion.religion_of(conn, cid)
    paid = feasts.pay_out(conn, h, spec["coin_d"], f"a {kind} for {holy_house(_own_faith)}",
                          f"endow|{cid}|{day}|{kind}", day,
                          to=((purse.CHURCH, seat) if seat else None), econ_st=econ_st)
    if paid < spec["coin_d"]:
        return {"ok": False, "reason": "chest", "lines": []}
    if spec.get("stone"):
        from db import econ
        econ.take(econ_st, seat, "stone_load", spec["stone"])
        econ.take(econ_st, seat, "timber_load", spec["timber"])
    endow_led[holder_key] = year
    _save_religion_state(conn, st)
    piety = _religion.grant_piety(conn, cid, spec["piety"], "endowment")
    # the clergy of the host's own faith under his roof think the better of him
    faith, _n = _religion.religion_of(conn, cid)
    n = 0
    if faith:
        pid = feasts._player_id(conn)
        for s in feasts.fort_souls(conn, feasts.seat_fort(conn, h), exclude=(cid, pid)):
            if is_faith_clergy(conn, s, faith):
                de._bump_edge(conn, s, cid, "OPINION_OF", spec["clergy"])
                n += 1
    return {"ok": True, "reason": "", "coin_d": paid, "piety": piety, "clergy_n": n,
            "kind": kind, "lines": [f"A {kind} was given to {holy_house(faith)}: {paid} pence"
                                    + (f", {spec['stone']} loads of stone and {spec['timber']} of timber"
                                       if spec.get("stone") else "") + "."]}


PETITION_KINDS = (
    "bless",
    "bless_host",
    "absolve",
    "legitimize",
    "adopt_law",
    "penance",
    "divorce",
    "annul",
    "shrive_host",
    "call_holy_war",
    "peace_of_god",
)


def clergy_titles_of_faith(faith_id):
    """All clergy role titles for `faith_id` across the five ranks."""
    if not faith_id:
        return []
    return sorted(t for t in (
        catalog.clergy_title(faith_id, r)
        for r in ("shrine", "parish", "prelate", "monastic", "court")) if t)


_CHURCH_FAITHS = ("rel_catholic", "rel_orthodox")


def holy_house(faith_id):
    """The faith's own holy house with its article, for fixed text ('the church' for the two
    churches that keep one, 'the Moon Temple', 'the mosque'...). Atheism keeps no house: 'your
    fellows'. bf1104c: the fixed lines used to say 'the church' to every soul of every faith."""
    rid = catalog.resolve_id(faith_id or "rel_catholic")
    if rid in _CHURCH_FAITHS:
        return "the church"
    name = (catalog.CATALOG[rid].get("buildings") or {}).get("Church")
    if not name:
        return "your fellows"
    return "the " + (name if name[:1].isupper() and " " in name else name.lower())


def clergy_word(faith_id, rank="parish"):
    """The faith's own title for its holy man at `rank`, lower-cased for running text
    ('priest', 'imam', 'godi'); 'holy man' where the faith names none. A proper title with
    several words keeps its capitals ('Moon Keeper')."""
    rid = catalog.resolve_id(faith_id or "rel_catholic")
    t = catalog.clergy_title(rid, rank) or catalog.clergy_title(rid, "parish")
    if not t:
        return "holy man"
    return t.lower() if " " not in t else t


def _cap(text):
    return text[:1].upper() + text[1:]


def peace_name(faith_id):
    """'the Peace of God' for the churches; the other faiths call the same truce the holy peace."""
    rid = catalog.resolve_id(faith_id or "rel_catholic")
    return "the Peace of God" if rid in _CHURCH_FAITHS else "the holy peace"


def is_faith_clergy(conn, cid, faith_id):
    """True when `cid` is a living cleric of `faith_id` able to hear petitions."""
    if not cid or not faith_id:
        return False
    ch = _char(conn, cid)
    if not ch or ch.get("dead"):
        return False
    from db import religion as _religion
    c_rid, _ = _religion.religion_of(conn, cid)
    if catalog.resolve_id(c_rid or "") != catalog.resolve_id(faith_id):
        return False
    titles = set(clergy_titles_of_faith(faith_id))
    # _char() carries no roles: read them here (without this every soul
    # read as no cleric and no faith petition could ever be offered).
    r_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    role_list = list((r_row[0] if r_row else None) or [])
    roles = set(role_list)
    if roles & titles:
        return True
    # A chaplain of the house hears petitions; household_roles._is_chaplain is
    # broader (any faith's clergy word, a monk included) - too broad to absolve.
    if roles & {"Ruler", "Count", "Duke", "King", "Emperor"}:
        return False
    from db.household_generator import role_key_of
    if role_key_of(role_list) == "chaplain":
        return True
    return any("chaplain" in str(r).lower() for r in role_list)


def clergy_near(conn, pid, faith_id):
    """A living clergy soul of faith_id under the player's roof (same fort,
    same structure including sibling rooms, or same node). None -> no ears."""
    titles = set(clergy_titles_of_faith(faith_id))
    row = _one(conn, "MATCH (p:Character {id: $pid})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id, coalesce(l.type, '') ORDER BY l.id LIMIT 1", {"pid": pid})
    if not row: return None
    loc, ltype = row[0], row[1]
    scope = {loc}
    sid = loc if ltype == "Structure" else None
    if ltype == "Room":
        up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"id": loc})
        sid = up[0] if up else None
    if sid:
        scope |= {sid} | {r[0] for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                                                    "WHERE r.type = 'Room' RETURN r.id", {"id": sid})}
    fid = loc if ltype == "Fortification" else None
    if not fid:
        fup = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) "
                         "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"id": sid or loc})
        fid = fup[0] if fup else None
    if fid:
        scope |= {fid} | {r[0] for r in _rows(conn, "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) RETURN s.id", {"id": fid})}
        scope |= {r[0] for r in _rows(conn, "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id", {"id": fid})}
    target_rid = catalog.resolve_id(faith_id or "rel_catholic")
    for cid, roles in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                                  "AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
                            {"ids": sorted(scope)}):
        if cid == pid: continue
        rset = set(roles or [])
        if rset & titles: return cid
        if "Hermit" in rset:
            from db import religion as _religion
            if catalog.resolve_id(_religion.religion_of(conn, cid)[0] or "") == target_rid: return cid
    return None


def petition_why_not(conn, pid, kind, arg=None, require_clergy_near=True,
                     any_arg=False, via_letter=False, clergy_cid=None):
    """Pure eligibility check for `petition(conn, pid, kind, arg)`. Returns None
    when accepted, or the refusal reason string."""
    if isinstance(via_letter, str) and via_letter and not clergy_cid:
        clergy_cid = via_letter
    from db import religion as _religion
    rid, _rname = _religion.religion_of(conn, pid)
    rid = rid or "rel_catholic"
    me = _char(conn, pid)
    if not me or me.get("dead"):
        return "unknown soul"
    prow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.piety, 50), coalesce(c.stress, 0)",
                {"id": pid})
    piety = int(prow[0]) if prow else 50

    if kind == "convert":
        target = catalog.resolve_id(arg or "")
        if target == catalog.resolve_id(rid):
            return "you already keep that faith"
        if catalog.CATALOG.get(target, {}).get("secret_only"):
            return "no rite receives you into nothing"
        if via_letter:
            if clergy_cid and not is_faith_clergy(conn, clergy_cid, target):
                return "no clergy of that faith is near to receive you"
        elif require_clergy_near and not clergy_near(conn, pid, target):
            return "no clergy of that faith is near to receive you"
        return None

    if kind == "shrive_host":
        try:
            from db import war_field
        except Exception:
            return "no host stands to receive the rite"
        if not war_field.shrive_context(conn):
            return "no line is drawn up for the rite"
        if piety < SHRIVE_HOST_COST:
            return f"your standing with {holy_house(rid)} is too thin"
        return None

    if kind == "call_holy_war":
        from db import religion_engine as _re
        frow = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                          "RETURN coalesce(r.fervor, 50)", {"r": rid})
        fervor = int(frow[0]) if frow else 50
        if fervor < 70:
            return ("the holy houses are warm, not white — no one "
                    "would ride for it yet")
        state = _re._load_state(conn)
        if state.get("holy_war"):
            return ("a holy war already rages; one is enough "
                    "for any god")
        called = state.get("holy_war_called") or {}
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        if called.get("faith") == rid and \
                today - int(called.get("day") or -9999) \
                <= CALL_HOLY_WAR_DAYS:
            return "the preaching is already in every holy house"
        if piety < CALL_HOLY_WAR_COST:
            return f"your standing with {holy_house(rid)} is too thin"
        return None

    if kind == "peace_of_god":
        from db import religion_engine as _re
        state = _re._load_state(conn)
        pog = state.get("peace_of_god") or {}
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        if pog.get("faith") == rid and \
                int(pog.get("until_day") or 0) >= today:
            return f"{_cap(peace_name(rid))} already holds"
        if piety < PEACE_OF_GOD_COST:
            return f"your standing with {holy_house(rid)} is too thin"
        return None

    if via_letter:
        if clergy_cid and not is_faith_clergy(conn, clergy_cid, rid):
            return "not a cleric of your faith"
    elif require_clergy_near and not clergy_near(conn, pid, rid):
        return "no clergy of your faith is near"

    def _cost_err(cost_piety, cost_gold=0):
        if piety < cost_piety:
            return f"your standing with {holy_house(rid)} is too thin"
        if cost_gold and me["gold"] < cost_gold:
            return "your purse cannot carry it"
        return None

    if kind == "bless":
        return _cost_err(BLESS_COST)

    if kind == "bless_host":
        try:
            from db import war_field, war_engine
        except Exception:
            return "no host stands for the blessing"
        _war, host = war_field.bless_target_host(conn, pid)
        if not host:
            return "no host of yours is afield"
        hdet = war_engine._det(host.get("detail"))
        if hdet.get("blessed"):
            return "the banners are already blessed"
        return _cost_err(BLESS_HOST_COST)

    if kind == "absolve":
        return _cost_err(ABSOLVE_COST)

    if kind == "legitimize":
        try:
            from db.death_engine import BASEBORN_STATUSES
        except Exception:
            BASEBORN_STATUSES = frozenset({"concubine_born", "bastard"})
        if any_arg and arg is None:
            rows = _rows(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->"
                               "(k:Character) "
                               "WHERE coalesce(k.is_dead, false) = false "
                               "RETURN coalesce(k.birth_status, 'legitimate') "
                               "ORDER BY k.id",
                         {"p": pid})
            if not any(r[0] in BASEBORN_STATUSES for r in rows):
                return "that child is not yours to raise up"
        else:
            krow = _one(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->"
                              "(k:Character {id: $k}) "
                              "RETURN k.id, coalesce(k.birth_status, 'legitimate')",
                        {"p": pid, "k": arg})
            if not krow:
                return "that child is not yours to raise up"
            if krow[1] not in BASEBORN_STATUSES:
                return "the child is already legitimate"
        return _cost_err(LEGITIMIZE_COST)

    if kind == "adopt_law":
        if any_arg and arg is None:
            if not _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                              "(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                        {"c": pid}):
                return "that title is not yours"
        else:
            if not _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                              "(t:TitleNode {id: $t}) RETURN t",
                        {"c": pid, "t": arg}):
                return "that title is not yours"
        return _cost_err(ADOPT_LAW_COST)

    if kind == "penance":
        exrow = _one(conn, "MATCH (c:Character {id: $c}) "
                           "RETURN coalesce(c.excommunicated, false)",
                     {"c": pid})
        if not exrow or not exrow[0]:
            return "you stand in no need of penance"
        if me["gold"] < PENANCE_GOLD:
            return "penance is costly, and so are you"
        return None

    if kind in ("divorce", "annul"):
        spouses = spouses_of(conn, pid)
        if kind == "annul":
            err = _cost_err(ANNUL_COST, ANNUL_GOLD)
            if err:
                return err
            if any_arg and arg is None:
                return None if spouses else "they are not wed"
            return None if arg in spouses else "they are not wed"
        dkind = catalog.doctrine(rid, "divorce", "none")
        cost = {"male_repudiation": 5, "mutual_get": 10, "easy": 0}.get(dkind)
        if cost is None:
            return "their faith holds marriage indissoluble"
        err = _cost_err(cost)
        if err:
            return err
        if dkind == "male_repudiation" and me["gender"] != "Male":
            return "the word of repudiation is not hers to speak"
        if any_arg and arg is None:
            return None if spouses else "they are not wed"
        return None if arg in spouses else "they are not wed"

    return f"no such favor: {kind}"


def eligible_petition_kinds(conn, pid):
    """Which petition kinds `/api/player/faith/petition` would accept from `pid` now."""
    return [k for k in PETITION_KINDS
            if petition_why_not(conn, pid, k, require_clergy_near=False,
                                any_arg=True) is None]


def petition(conn, pid, kind, arg=None, via_letter=False, clergy_cid=None,
             immediate=False):
    """The clergy's favors, priced in piety (and sometimes gold). Returns
    a dict with ok/reason and whatever the favor changed. `petition_why_not`
    is the one rule store; `via_letter` skips `clergy_near` (checking
    `clergy_cid` when given)."""
    why = petition_why_not(conn, pid, kind, arg=arg,
                           require_clergy_near=not bool(via_letter),
                           via_letter=via_letter, clergy_cid=clergy_cid)
    if why is not None:
        return {"ok": False, "reason": why}
    from db import religion as _religion
    rid, rname = _religion.religion_of(conn, pid)
    rid = rid or "rel_catholic"
    prow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.piety, 50), coalesce(c.stress, 0)",
                {"id": pid})
    piety, stress = (int(prow[0]), int(prow[1])) if prow else (50, 0)

    def _spend(cost_piety, cost_gold=0):
        _religion.grant_piety(conn, pid, -cost_piety, f"petition_{kind}")
        if cost_gold:
            _pay_county(conn, pid, cost_gold, f"petition_{kind}")      # the church's fee (was: burned)

    if kind == "convert":
        target = catalog.resolve_id(arg or "")
        return _convert_player(conn, pid, rid, target)

    if kind == "shrive_host":
        # War epic M6: the shriving line at the front. Self-gated on the
        # live field context — the host marches with a camp chaplain by
        # abstraction, so the ordinary clergy_near gate does not apply.
        from db import war_field
        _religion.grant_piety(conn, pid, -SHRIVE_HOST_COST,
                              "petition_shrive_host")
        conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s",
                     {"c": pid, "s": max(0, stress - 10)})
        war_field.mark_shriven(conn)
        return {"ok": True, "stress": max(0, stress - 10)}

    if kind == "call_holy_war":
        # War epic M10: the reserved slot's key turns. Petitioned to the
        # CHURCH AS AN INSTITUTION (a letter to the bishops, not whoever
        # is in the room — the shrive_host precedent), so the clergy_near
        # gate does not apply. The pulpits must already be at white heat;
        # the preaching then multiplies every same-faith realm's appetite
        # for the holy cause for a season (war_engine reads the fact).
        from db import religion_engine as _re
        state = _re._load_state(conn)
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        _religion.grant_piety(conn, pid, -CALL_HOLY_WAR_COST,
                              "petition_call_holy_war")
        state["holy_war_called"] = {"faith": rid, "day": today,
                                    "by": pid}
        _re._save_state(conn, state)
        return {"ok": True,
                "line": "The word goes out to every holy house of the "
                        "faith: the sword is holy now, for those with "
                        "cause to draw it."}

    if kind == "peace_of_god":
        # War epic M10: the church stills same-faith swords for a season
        # — no new war between realms of this faith while it holds. An
        # institutional petition like call_holy_war: no clergy_near gate.
        from db import religion_engine as _re
        state = _re._load_state(conn)
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0].toordinal() if row and row[0] else 0
        _religion.grant_piety(conn, pid, -PEACE_OF_GOD_COST,
                              "petition_peace_of_god")
        state["peace_of_god"] = {"faith": rid,
                                 "until_day": today + PEACE_OF_GOD_DAYS,
                                 "by": pid}
        _re._save_state(conn, state)
        return {"ok": True,
                "line": f"{_cap(peace_name(rid))} is read from the steps: no "
                        "sword of the faith against the faith, on pain "
                        f"of the whole displeasure of {holy_house(rid)}."}

    if kind == "bless":
        _spend(BLESS_COST)
        conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s",
                     {"c": pid, "s": max(0, stress - 20)})
        return {"ok": True, "stress": max(0, stress - 20)}

    if kind == "bless_host":
        # War epic M6: the banners blessed at the gate — a morale fact on
        # the host the player's banners ride with (clergy at the seat).
        from db import war_field, war_engine
        _war, host = war_field.bless_target_host(conn, pid)
        hdet = war_engine._det(host.get("detail"))
        _spend(BLESS_HOST_COST)
        hdet["blessed"] = True
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.detail = $d",
                     {"id": host["id"], "d": json.dumps(hdet)})
        return {"ok": True, "host": host["id"]}

    if kind == "absolve":
        _spend(ABSOLVE_COST)
        conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s",
                     {"c": pid, "s": max(0, stress - 10)})
        return {"ok": True, "stress": max(0, stress - 10)}

    if kind == "legitimize":
        child = arg
        _spend(LEGITIMIZE_COST)
        conn.execute("MATCH (k:Character {id: $k}) "
                     "SET k.birth_status = 'legitimized'", {"k": child})
        try:
            from db.death_engine import refresh_heirs
            for (tid,) in _rows(conn,
                                "MATCH (p:Character {id: $p})"
                                "-[:HOLDS_TITLE|HEIR_TO]->(t:TitleNode) "
                                "RETURN DISTINCT t.id", {"p": pid}):
                refresh_heirs(conn, tid)
        except Exception:
            pass
        try:
            # a newly legitimised child is a docket matter (the succession
            # clause): the pulse's cached summary must see it
            from db import matters as _matters
            _matters.bump_epoch()
        except Exception as exc:
            print(f"[religion] matters epoch not bumped: {exc}")
        return {"ok": True, "child": child}

    if kind == "adopt_law":
        tid = arg
        _spend(ADOPT_LAW_COST)
        law = catalog.doctrine(rid, "succession_law",
                               "Agnatic-Cognatic Primogeniture")
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.succession_law = $l",
                     {"t": tid, "l": law})
        try:
            from db.death_engine import refresh_heirs
            refresh_heirs(conn, tid)
        except Exception:
            pass
        return {"ok": True, "law": law}

    if kind == "penance":
        _pay_county(conn, pid, PENANCE_GOLD, "penance")                # the church's (was: burned)
        conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false", {"c": pid})
        # the church court's deeds (C6): penance paid, the wrong is answered
        try:
            from db import church_court
            church_court.absolve_on_penance(conn, pid)
        except Exception:
            pass
        return {"ok": True, "lifted": True}

    if kind in ("divorce", "annul"):
        spouse = arg
        if kind == "annul":
            if not immediate and catalog.church_forum(rid):
                from db import wedding_ceremony as _wc
                res = _wc.press_annulment_petition(conn, pid, spouse, spend=False)
                if res.get("ok"):
                    _spend(ANNUL_COST, ANNUL_GOLD)
                    return res
                if res.get("case_id"):
                    return res
            _spend(ANNUL_COST, ANNUL_GOLD)
            ok, why = divorce(conn, pid, spouse, via_annulment=True)
            return {"ok": ok, "reason": why}
        dkind = catalog.doctrine(rid, "divorce", "none")
        cost = {"male_repudiation": 5, "mutual_get": 10, "easy": 0}[dkind]
        _spend(cost)
        ok, why = divorce(conn, pid, spouse)
        return {"ok": ok, "reason": why}

    return {"ok": False, "reason": f"no such favor: {kind}"}


def legitimize_offer(conn, pid, child_id):
    """What the dossier's Legitimise button shows — read-only, nothing spent.
    None unless `child_id` is the player's own baseborn child; otherwise
    {cost, piety, reason} where reason is EXACTLY the refusal petition()
    would give, in petition()'s order (the clergy gate, then the piety
    spend), or None when the petition would go through. Must track
    petition()'s "legitimize" branch — change one, change both."""
    from db import religion as _religion
    # The dead are not offered: petition() itself would still take the
    # piety, but raising up a child already in the ground changes no heir.
    krow = _one(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->"
                      "(k:Character {id: $k}) "
                      "WHERE coalesce(k.is_dead, false) = false "
                      "RETURN k.id, coalesce(k.birth_status, 'legitimate')",
                {"p": pid, "k": child_id})
    if not krow:
        return None
    try:
        from db.death_engine import BASEBORN_STATUSES
    except Exception:
        BASEBORN_STATUSES = frozenset({"concubine_born", "bastard"})
    if krow[1] not in BASEBORN_STATUSES:
        return None
    rid, _rname = _religion.religion_of(conn, pid)
    rid = rid or "rel_catholic"
    prow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.piety, 50)", {"id": pid})
    piety = int(prow[0]) if prow else 50
    reason = None
    if not clergy_near(conn, pid, rid):
        reason = "no clergy of your faith is near"
    elif piety < LEGITIMIZE_COST:
        reason = f"your standing with {holy_house(rid)} is too thin"
    return {"cost": LEGITIMIZE_COST, "piety": piety, "reason": reason}


# ---------------------------------------------------------------------------
# sacrifice (M11) — the old gods take their share
# ---------------------------------------------------------------------------

def _last_sacrifice_day(conn, cid):
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.last_sacrifice_day, 0)",
                   {"id": cid})
        return int(row[0]) if row else 0
    except Exception:
        return 0


def _captive_status(conn, actor_cid, victim_cid):
    """(held_by_actor, is_war_captive) from PRISONER_OF and dungeon_state."""
    try:
        from db import dungeon as _dg
        edge = _dg.edge_of(conn, victim_cid)
        if not edge or not _dg._captor_ok(conn, actor_cid, victim_cid):
            return False, False
        rec = (_dg.load_state(conn).get("p") or {}).get(victim_cid) or {}
        is_war = bool(edge[1]) or rec.get("cause") == "war" or bool(rec.get("war"))
        return True, is_war
    except Exception:
        return False, False


def human_sacrifice_why_not(conn, actor_cid, victim_cid, day_ord=None):
    """Single eligibility door for human sacrifice (shared by sacrifice() and
    dungeon.fate_options). Returns '' when allowed, else the refusal reason."""
    from db import religion as _religion
    me = _char(conn, actor_cid)
    if not me or me["dead"]:
        return "the dead offer nothing"
    rid, _ = _religion.religion_of(conn, actor_cid)
    rid = rid or "rel_catholic"
    if not catalog.doctrine(rid, "human_sacrifice", False):
        return "their gods do not ask for that"
    today = _today(conn).toordinal() if day_ord is None else int(day_ord)
    last = _last_sacrifice_day(conn, actor_cid)
    if last > 0 and today - last < HSAC_COOLDOWN_D:
        return "the great offering is not owed again yet"
    if not victim_cid:
        return "no offering stands ready"
    v = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, "
                   "coalesce(c.is_dead, false), coalesce(c.is_noble, false), "
                   "c.dob", {"id": victim_cid})
    if not v or v[1]:
        return "the offering has already left this world"
    roles = set(v[0] or [])
    if "Player" in roles:
        return "the gods refuse that offering"
    if v[3] and ages.is_minor(_age({"dob": v[3]},
                                   datetime.date.fromordinal(max(1, today)))):
        return "a child may not be given to the gods"
    held_by_actor, is_war_captive = _captive_status(conn, actor_cid, victim_cid)
    in_gaol = bool(_one(
        conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
              "(l:LocationNode) WHERE l.blob CONTAINS 'gaol' "
              "RETURN l.id ORDER BY l.id LIMIT 1", {"id": victim_cid}))
    if not ({"Thrall", "Prisoner"} & roles) and not in_gaol and not held_by_actor:
        return "only a thrall or a prisoner may be given"
    if bool(v[2]) and not is_war_captive:
        v_rid, _ = _religion.religion_of(conn, victim_cid)
        same_faith = bool(v_rid and catalog.resolve_id(v_rid) == catalog.resolve_id(rid))
        if same_faith:
            return "noble blood of your own faith is ransomed, not offered"
    return ""


def prepare_same_faith_noble_sacrifice(conn, actor_cid, victim_cid):
    """Snapshot living kin of `victim_cid` and same-faith vassals/council of
    `actor_cid` BEFORE death_engine.kill() severs MARRIED_TO. Returns None
    unless `victim_cid` is a noble sharing `actor_cid`'s faith."""
    from db import religion as _religion
    v = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_noble, false)",
             {"id": victim_cid})
    if not v or not v[0]:
        return None
    a_rid, _ = _religion.religion_of(conn, actor_cid)
    v_rid, _ = _religion.religion_of(conn, victim_cid)
    if not a_rid or not v_rid or catalog.resolve_id(a_rid) != catalog.resolve_id(v_rid):
        return None
    a_canon = catalog.resolve_id(a_rid)
    kin = set()
    try:
        from db import dungeon as _dg
        kin = set(_dg._kin_ids(conn, victim_cid)) | set(_dg._spouses(conn, victim_cid))
    except Exception:
        kin = set()
    kin -= {actor_cid, victim_cid, ""}
    vassals = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.council_of = $a "
              "AND NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id",
        {"a": actor_cid})}
    try:
        from db import feudal_dues
        vassals |= {row[2] for row in feudal_dues._direct_vassal_titles(conn, actor_cid)
                    if row[2]}
    except Exception:
        pass
    vassals -= {actor_cid, victim_cid, ""}
    same_vassals = sorted(
        c for c in vassals
        if (vr := _religion.religion_of(conn, c)[0]) and catalog.resolve_id(vr) == a_canon)
    living_kin = sorted(
        r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "AND NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id",
            {"ids": sorted(kin)})) if kin else []
    return {"kin": living_kin, "vassals": [c for c in same_vassals if c not in set(living_kin)]}


def apply_same_faith_noble_sacrifice_penalty(conn, actor_cid, ctx):
    """Heavy opinion/trust/tyranny penalty from victim's kin and actor's
    same-faith vassals after sacrificing a same-faith noble captured in war.
    Esteem moves go strictly through virtues.judge()."""
    if not ctx:
        return
    from db import virtues
    for k in ctx.get("kin") or ():
        _bump_edge(conn, k, actor_cid, "OPINION_OF", HSAC_SAME_FAITH_NOBLE_KIN_OPINION)
        _bump_edge(conn, k, actor_cid, "TRUST_OF", HSAC_SAME_FAITH_NOBLE_KIN_TRUST)
        virtues.judge(conn, k, actor_cid, (), ("Compassionate", "Just"),
                      virtues.W_FIRSTHAND, "prisoner_sacrificed", wronged=True)
    for v in ctx.get("vassals") or ():
        _bump_edge(conn, v, actor_cid, "OPINION_OF", HSAC_SAME_FAITH_NOBLE_VASSAL_OPINION)
        _bump_edge(conn, v, actor_cid, "TRUST_OF", HSAC_SAME_FAITH_NOBLE_VASSAL_TRUST)
        _bump_edge(conn, v, actor_cid, "FEAR_OF", HSAC_SAME_FAITH_NOBLE_VASSAL_FEAR)
        virtues.judge(conn, v, actor_cid, (), ("Compassionate", "Just"),
                      virtues.W_SECONDHAND, "prisoner_sacrificed")


def sacrifice(conn, actor_cid, kind, victim_cid=None, at_minute=None,
              events=None):
    """(ok, reason). kind='animal' (the blót: gold for piety) or 'thrall'
    (a gaoled soul, thrall, or dungeon captive goes to the gods: piety and
    FEAR, and the Compassionate never look at you the same way). Deterministic,
    cooldown via last_sacrifice_day."""
    from db import religion as _religion
    rid, _ = _religion.religion_of(conn, actor_cid)
    rid = rid or "rel_catholic"
    me = _char(conn, actor_cid)
    if not me or me["dead"]:
        return False, "the dead offer nothing"
    today = _today(conn).toordinal()
    last = _last_sacrifice_day(conn, actor_cid)

    if kind == "animal":
        if not catalog.doctrine(rid, "blot", False):
            return False, "their faith keeps no blót"
        if last > 0 and today - last < BLOT_COOLDOWN_D:
            return False, "the gods have had their share this season"
        if me["gold"] < BLOT_GOLD:
            return False, "no beast to give"
        _pay_county(conn, actor_cid, BLOT_GOLD, "blot")                # the shrine's (was: burned)
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_sacrifice_day = $d",
                     {"c": actor_cid, "d": today})
        _religion.grant_piety(conn, actor_cid, BLOT_PIETY, "blot")
        if events is not None:
            events.append("A blót was kept; the fire took its share.")
        return True, ""

    if kind == "thrall":
        why = human_sacrifice_why_not(conn, actor_cid, victim_cid, day_ord=today)
        if why:
            return False, why

        # snapshot witnesses and same-faith noble kin/vassals before kill severs edges
        same_faith_ctx = prepare_same_faith_noble_sacrifice(conn, actor_cid, victim_cid)
        witnesses = _rows(
            conn, "MATCH (c:Character {id: $v})-[:LOCATED_IN]->"
                  "(:LocationNode)<-[:CONTAINS]-(f:LocationNode)-[:CONTAINS]->"
                  "(s:LocationNode)<-[:LOCATED_IN]-(w:Character) "
                  "WHERE coalesce(w.is_dead, false) = false "
                  "AND w.id <> $v AND w.id <> $a "
                  "RETURN DISTINCT w.id, w.visible_traits, "
                  "coalesce(w.stress, 0)",
            {"v": victim_cid, "a": actor_cid})
        try:
            from db.death_engine import kill
            r = kill(conn, victim_cid, "sacrifice", at_minute=at_minute,
                     killer_cid=actor_cid)
        except Exception as exc:
            return False, f"the rite failed: {exc}"
        if r is None:
            return False, "the offering could not be taken today"
        conn.execute("MATCH (c:Character {id: $c}) "
                     "SET c.last_sacrifice_day = $d",
                     {"c": actor_cid, "d": today})
        _religion.grant_piety(conn, actor_cid, HSAC_PIETY, "human_sacrifice")
        for wid, traits, stress in witnesses[:30]:
            _bump_edge(conn, wid, actor_cid, "FEAR_OF", HSAC_FEAR)
            if "Compassionate" in (traits or []):
                conn.execute("MATCH (w:Character {id: $w}) SET w.stress = $s",
                             {"w": wid,
                              "s": min(100, int(stress)
                                       + COMPASSIONATE_WITNESS_STRESS)})
                _bump_edge(conn, wid, actor_cid, "OPINION_OF",
                           HSAC_WITNESS_OPINION)
        if same_faith_ctx:
            apply_same_faith_noble_sacrifice_penalty(conn, actor_cid, same_faith_ctx)
        if events is not None:
            events.append("A life was given to the old gods. "
                          "The courtyard still smells of smoke.")
        return True, ""

    return False, f"no such rite: {kind}"


def _convert_player(conn, pid, old_rid, new_rid):
    """The rite of reception (M10/M11): faith swaps, piety resets, the old
    congregation remembers."""
    from db import religion as _religion
    _religion.follow(conn, pid, new_rid)
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                 "(t:ReligionNode {id: $t}) DELETE r",
                 {"c": pid, "t": new_rid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = $p",
                 {"c": pid, "p": CONVERT_PIETY_RESET})
    # the old faith's kin and housemates take it poorly; the new clergy warmly
    old = catalog.resolve_id(old_rid)
    hits = 0
    for (cid,) in _rows(conn,
                        "MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                        "(:LocationNode)<-[:LOCATED_IN]-(n:Character), "
                        "(n)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                        "WHERE coalesce(n.is_dead, false) = false "
                        "AND r.id = $old RETURN n.id LIMIT 20",
                        {"p": pid, "old": old}):
        _bump_edge(conn, cid, pid, "OPINION_OF", -20)
        hits += 1
    clergy = clergy_near(conn, pid, new_rid)
    if clergy:
        _bump_edge(conn, clergy, pid, "OPINION_OF", 15)
    # P6: every soul who knows the lord re-prices him by the new faith's term (the faith ire)
    moved = _religion.reprice_faith(conn, pid, old, catalog.resolve_id(new_rid))
    _chaplain_seat_follows(conn, pid)       # conversion V2: his chaplain must be one his seat's faith allows
    return {"ok": True, "faith": new_rid, "piety": CONVERT_PIETY_RESET,
            "old_faith_opinions_hit": hits, "repriced": moved}


# ---------------------------------------------------------------------------
# CONVERSION V3: any soul takes a faith (the graph-level door; no clergy_near gate)
# ---------------------------------------------------------------------------

def convert_soul(conn, cid, new_rid, day=None, asker="", via="ask"):
    """A soul takes up the faith `new_rid` OPENLY, by an ask (conversion.py's contract), by the
    player's 'Take your people's faith', or by any later proselytiser. The graph-level twin of the
    player's rite of reception (`_convert_player`), with NO clergy_near gate (a priest is not needed
    for a man to be persuaded): religion.follow (the public FOLLOWS_RELIGION edge), a SECRETLY_FOLLOWS
    edge to the new faith dropped (he now professes what he hid), piety reset to the rite's value
    (CONVERT_PIETY_RESET), `excommunicated` cleared (the convert leaves the old church's ban behind),
    religion.reprice_faith (the world's faith term toward him moves by the delta - the ONE door of the
    faith ire, so the deed reacts nowhere else) and a `converted` deed so the word carries it.

    POST-COMMIT ONLY (the deed may run DDL, Kuzu law 4). Idempotent: a soul already of that faith
    refuses. -> {"ok", "faith", "old_faith", "moved", "piety", "deed"} or {"ok": False, "reason"}."""
    from db import religion as _religion
    me = _char(conn, cid)
    if not me or me.get("dead"):
        return {"ok": False, "reason": "unknown soul"}
    new = catalog.resolve_id(new_rid or "")
    if new not in catalog.CATALOG:
        return {"ok": False, "reason": "no such faith"}
    old_raw, _n = _religion.religion_of(conn, cid)
    old = catalog.resolve_id(old_raw or "")
    if old == new:
        return {"ok": False, "reason": "already of that faith"}
    _religion.follow(conn, cid, new)
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(t:ReligionNode {id: $t}) DELETE r",
                 {"c": cid, "t": new})
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = $p", {"c": cid, "p": CONVERT_PIETY_RESET})
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false", {"c": cid})
    except Exception:
        pass            # the column appears with ensure_schema; a world not yet opened by it has no ban
    moved = _religion.reprice_faith(conn, cid, old, new)
    today = day if day is not None else _today(conn)
    day_ord = today.toordinal() if hasattr(today, "toordinal") else int(today)
    deed = None
    try:
        from db import life_deeds
        knowers = [k for k in (life_deeds.kin_circle(conn, cid)
                               + life_deeds._fort_household(conn, cid)) if k and k != cid]
        if asker and asker != cid:
            knowers.append(asker)
        deed = life_deeds.mint(
            conn, "converted", cid, minute=day_ord * 1440 + 12 * 60,
            deed_id=f"deed_converted_{life_deeds._h(cid)}_{day_ord}",
            roles=({asker: "persuader"} if asker and asker != cid else {}), parties=[cid],
            knowers=sorted(set(knowers)),
            place_id=life_deeds.location_of(conn, cid), ref_id=new,
            facts=[f"how:{via}"], allow_player=(cid,))
    except Exception as exc:
        print(f"[religion] converted deed skipped: {exc}")
    return {"ok": True, "faith": new, "old_faith": old, "moved": moved,
            "piety": CONVERT_PIETY_RESET, "deed": deed}


# ---------------------------------------------------------------------------
# P6 (marriage under strain): a faith kept in secret is declared openly
# ---------------------------------------------------------------------------

def _chaplain_seat_follows(conn, cid):
    """A ruler's public faith (or his realm's) changed: his seated chaplain is checked against
    the seat's clergy restriction and vacated if the faith bars him (conversion V2). Guarded -
    a failure here never undoes the change. Own-state call: never from inside a daily_step
    (conversion_missions passes its state in there itself)."""
    try:
        from db import conversion_missions as _cm
        _cm.on_faith_changed(conn, cid)
    except Exception as exc:
        print(f"[religion] chaplain seat check for {cid} skipped: {exc}")


def declare_faith(conn, cid, day=None):
    """A soul professes OPENLY the faith he kept in secret: SECRETLY_FOLLOWS -> the public
    FOLLOWS_RELIGION edge (religion.follow), the world's faith term toward him re-priced
    (religion.reprice_faith), and a `faith_declared` deed minted so the word carries it.

    Lives here, beside the rite of reception, because it is the other door by which a public
    faith changes - and it is NOT a clergy conversion: petition_why_not's 'no rite receives you
    into nothing' refusal stands for petition('convert', ...); this path needs no clergy, only
    that the soul already holds the faith in secret (so atheism, secret_only, may be declared).
    The player's chip and a soul's own act both call it. Undo = the ordinary rite of reception
    (petition 'convert') back to a faith with clergy near.

    POST-COMMIT ONLY (the deed may run DDL, Kuzu law 4). Idempotent: a second call finds no
    secret faith and refuses. -> {"ok", "faith", "old_faith", "moved", "deed"} or
    {"ok": False, "reason"}."""
    from db import religion as _religion
    me = _char(conn, cid)
    if not me or me.get("dead"):
        return {"ok": False, "reason": "unknown soul"}
    secret = _religion.secret_religion_of(conn, cid)
    if not secret:
        return {"ok": False, "reason": "keeps no faith in secret"}
    new = catalog.resolve_id(secret)
    old, _n = _religion.religion_of(conn, cid)
    old = catalog.resolve_id(old or "rel_catholic")
    _religion.follow(conn, cid, new)
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r",
                 {"c": cid})
    moved = _religion.reprice_faith(conn, cid, old, new)
    _chaplain_seat_follows(conn, cid)       # conversion V2
    today = day if day is not None else _today(conn)
    day_ord = today.toordinal() if hasattr(today, "toordinal") else int(today)
    deed = None
    try:
        from db import life_deeds
        knowers = [k for k in (life_deeds.kin_circle(conn, cid)
                               + life_deeds._fort_household(conn, cid)) if k and k != cid]
        deed = life_deeds.mint(
            conn, "faith_declared", cid, minute=day_ord * 1440 + 12 * 60,
            deed_id=f"deed_faith_declared_{life_deeds._h(cid)}_{day_ord}",
            roles={}, parties=[cid], knowers=sorted(set(knowers)),
            place_id=life_deeds.location_of(conn, cid), ref_id=new,
            allow_player=(cid,))
    except Exception as exc:
        print(f"[religion] faith_declared deed skipped: {exc}")
    return {"ok": True, "faith": new, "old_faith": old, "moved": moved, "deed": deed}


def declare_realm_faith(conn, cid):
    """A ruler makes the faith he PUBLICLY professes his realm's official faith: every title he
    holds gets that STATE_RELIGION (religion.set_state_faith - atheism, secret_only, is allowed
    only here, on the holder's own public profession). The player's chip is the UI half.
    -> {"ok", "faith", "titles": [ids changed]} or {"ok": False, "reason"}."""
    from db import religion as _religion
    me = _char(conn, cid)
    if not me or me.get("dead"):
        return {"ok": False, "reason": "unknown soul"}
    rid, _n = _religion.religion_of(conn, cid)
    if not rid:
        return {"ok": False, "reason": "professes no faith"}
    rid = catalog.resolve_id(rid)
    held = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                      "(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": cid})]
    if not held:
        return {"ok": False, "reason": "holds no realm"}
    changed = []
    for tid in held:
        before = _religion.state_religion_of_title(conn, tid)
        if before == rid:
            continue
        if _religion.set_state_faith(conn, tid, rid):
            changed.append(tid)
            try:        # a county's policy record remembers the faith it kept (faith_policy.note_state_change)
                from db import faith_policy
                faith_policy.note_state_change(conn, tid, before)
            except Exception as exc:
                print(f"[religion] county old faith not noted for {tid}: {exc}")
    if changed:
        _chaplain_seat_follows(conn, cid)   # conversion V2: the realm's faith now governs the seat
    return {"ok": True, "faith": rid, "titles": changed}
