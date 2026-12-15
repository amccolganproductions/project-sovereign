"""The secret past, dealt at the forge (drama arcs, Stage S).

plans/drama-arcs-and-secrets.md, v3 ("STAGE S"). SECRETS COME FROM DEEDS, NOT
DEEDS FROM SECRETS: the dice deal the dark past as real deeds with real
parties and years, and a soul's secret is then CHOSEN from them, so the model
only tells a deed that exists.

WHEN. population_engine.run_pipeline, right after assign_secret_partners and
before the opening hook and enrichment: realm.characters then holds the ~55-80
souls of the two courts (the player's and the liege's) and nothing else
(Argon review 2026-10-20, finding 1). The thin residents, servants and other
houses do not exist yet, so every party dealt here is one of those souls.

WHAT, for NPC souls only (the player's two-way traits, deal_lord_incest_first,
the lord's lover's child and the opening hook are never touched):
  a. an Adulterer assign_secret_partners found no LIVE second soul for
     (`realm.adulterer_pending`) gets a PAST adultery — an ended affair or a
     single night, in a year when he or the other was wed — or loses the trait
     as before;
  a2. an Against Nature holder assign_secret_partners found no same-sex
     soul for (`realm.against_nature_pending`, round 6) gets a PAST same-sex
     affair or night with a realm soul of his sex -- made Bisexual if needed
     and given the trait -- or loses the trait; where either was wed to a
     third soul at the time, both hold Adulterer (the law);
  b. Thief / Embezzler / Murderer / Kinslayer get one past crime each, of an
     EXISTING deed kind (Argon finding 7: no invented kinds);
  c. from each dealt past adultery and each live NPC Adulterer pair, a 15%
     roll (decision round 4) for a bastard, minted as a soul the way
     db/lover_child.py mints the lord's;
  then the secret CHOICE (secret_deed / no_secret) and the ADULTERY LAW check.

RNG LAW. Every draw is on its own random.Random(f"past:<kind>:<ids>") stream.
The global stream is touched only by the bastard's generate_character, inside
a getstate/setstate (lover_child's pattern), so kin_ages_probe's GOLDEN_D9 and
insert_into_db's random.sample hold. NEVER touched here (Argon finding 3):
char.attractions, char.opinions, realm.gen_met, realm.secret_pairs — a past
item leaves no IS_LOVER edge and no regard floor. A bastard's own settling
(the caller's _settle_late_soul) is the lover's child's, unchanged.

THE ITEM. A plain JSON-able dict, the same object on both parties'
`char.past_secrets`:
  id        the deed id (deeds._secret_deed_id's own shape, so a later
            read -> write round trip lands on the same deed)
  token     the secret's kind token: "Adulterer", "Thief", "Embezzler",
            "Murderer", "Kinslayer" ("Secret Child" for a conception)
  shape     "affair" | "one_night" | "theft" | "embezzlement" | "poison" |
            "murder" | "conception"
  deed      the deed kind written: "intimacy" | "theft" | "embezzlement" |
            "poison" | "murder"
  parties   [holder id, partner id] (romance) or [doer id]
  names     {cid: full name}
  victim    a victim id or ""; victim_is_your: the kin word to the doer
  year, minute, end_year, end_minute
  married   the parties who were wed to a third soul at `minute`
  spans     the marriage years of every party, as deeds.intimacy_facts reads
            them ({cid: [[wed_ordinal, end_ordinal_or_0, spouse_id], ...]})
  cause     a killing's recorded cause of death (what the world believes)
"""

import datetime
import random

from db import deeds as _deeds
from db import lover_child as _lc

ADULTERER = "Adulterer"
AGAINST_NATURE = "Against Nature"
SECRET_CHILD = _lc.SECRET_CHILD
STERILE = _lc.STERILE
FECUND = "Fecund"
INCESTUOUS = "Incestuous"
TWO_WAY = ("Incestuous", "Adulterer", "Against Nature")

ROMANCE_MIN_AGE = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN  # db.ages.ROMANCE_MIN / bond_rules.LOVER_MIN_AGE
CRIME_MIN_AGE = 16
AFFAIR_SHARE = 0.60           # a past adultery: affair (ended) vs one night
AFFAIR_MAX_YEARS = 3
CRIME_LOOKBACK = 15           # a theft or embezzlement within this many years
BASTARD_RATE = 0.15           # decision round 4
FECUND_MULT = 1.5
BEAR_MIN, BEAR_MAX = _lc.BEAR_MIN, _lc.BEAR_MAX
NO_SECRET_RATE = 0.20         # decision round 2: 1 in 5 full souls
# ensure_noble_matches (inside insert_into_db, after this pass) marries the
# player's and liege's grown unwed siblings and children with MARRIED_TO.wed
# backdated 0-5 years (generate_rulers ~1182). A romance item naming one of
# them is dated before START-6, so no later wedding can fall around it (Argon
# finding 2a).
LATE_MATCH_YEARS = 6

# Trait -> the shape of its crime. Only an EXISTING deed kind (Argon finding
# 7). Traitor and Spy are absent on purpose: no existing kind means what they
# mean (perjury is a false oath before a court, bribery an officer bought to
# look away), and a deed that contradicts the trait is worse than none — they
# keep today's secret path. A killing is `poison` or `murder` by the victim's
# RECORDED cause of death (a fever was a poisoning, a fall from horseback a
# killing passed off as one), so the record and the secret agree.
CRIME_TRAITS = {"Thief": "theft", "Embezzler": "embezzlement",
                "Murderer": "kill", "Kinslayer": "kill"}
_SICK_WORDS = ("fever", "flux", "wasting", "sickness")

# The secret CHOICE: the most shameful item wins (lower is worse).
_SHAME_RANK = {"affair": 0, "one_night": 0, "poison": 1, "murder": 1,
               "embezzlement": 2, "theft": 3}
ROMANCE_SHAPES = ("affair", "one_night", "conception")

_WORLD_END_MIN = _deeds.WORLD_START_ORD * 1440 - 1


def _log(msg):
    print(f"[past] {msg}")


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------

def _as_date(d):
    if isinstance(d, datetime.datetime):
        return d.date()
    return d if isinstance(d, datetime.date) else None


def _plus_years(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return d.replace(year=d.year + n, day=28)


def _date_of(minute):
    return datetime.date.fromordinal(max(1, int(minute) // 1440))


def _of_age_on(c, day, age=ROMANCE_MIN_AGE):
    dob = _as_date(getattr(c, "dob", None))
    return bool(dob) and _plus_years(dob, age) <= day


def _alive_on(c, day):
    """Born by `day` and not yet dead on it."""
    dob = _as_date(getattr(c, "dob", None))
    if not dob or dob > day:
        return False
    if getattr(c, "gen_dead", False):
        died = _as_date(getattr(c, "gen_died_on", None))
        return bool(died) and day <= died
    return True


# ---------------------------------------------------------------------------
# MARRIAGE YEARS, IN MEMORY (Argon finding 2)
# ---------------------------------------------------------------------------

def marriage_spans(realm, start, parent_links):
    """{cid: [(wed_date, end_date_or_None, spouse_id)]} for every marriage the
    graph will hold, reckoned as the graph will reckon it.

      * Spouse entries — every wife of a polygynous anchor is her own
        marriage, with her own life_facts.wedding_day (finding 2, case D);
      * the Player's and the Liege's Father + Mother: insert_into_db writes
        their MARRIED_TO and spouse_pairs never held them (case B). Other
        anchors' parents are given none by the graph, so none here either;
      * a marriage ends at the first spouse's gen_died_on (case C): a widow
        is unwed after it — the graph keeps MARRIED_TO until boot's WIDOW_OF.
    Concubines and betrothals are not marriage. The day is
    life_facts.wedding_day over the pair's first SHARED child, exactly what
    stamp_weddings deals from IS_PARENT_OF later."""
    from db import life_facts as _lf
    ents = realm.characters
    pairs = []
    for e in ents:
        if e.get("relation") == "Spouse" and e.get("relative_to") is not None:
            pairs.append((e["char"], e["relative_to"]))
    for e in ents:
        if e.get("role") in ("Player", "Liege"):
            anchor = e["char"]
            par = [x["char"] for x in ents
                   if x.get("relative_to") is anchor
                   and x.get("relation") in ("Father", "Mother")]
            if len(par) == 2:
                pairs.append((par[0], par[1]))
    dob_of = {e["char"].id: _as_date(getattr(e["char"], "dob", None)) for e in ents}
    spans = {}
    seen = set()
    for a, b in pairs:
        key = frozenset((a.id, b.id))
        if key in seen or a.id == b.id:
            continue
        seen.add(key)
        kids = [dob_of.get(k) for k, ps in (parent_links or {}).items()
                if a.id in (ps or []) and b.id in (ps or []) and dob_of.get(k)]
        first = min(kids) if kids else None
        try:
            wed = _lf.wedding_day(a.id, getattr(a, "dob", None), b.id,
                                  getattr(b, "dob", None), first, start)
        except Exception as exc:
            _log(f"wedding day of {a.name} and {b.name} not reckoned: {exc}")
            continue
        wed = _as_date(wed)
        if wed is None:
            continue
        ends = [_as_date(getattr(c, "gen_died_on", None)) for c in (a, b)
                if getattr(c, "gen_dead", False)]
        ends = [d for d in ends if d]
        end = min(ends) if ends else None
        spans.setdefault(a.id, []).append((wed, end, b.id))
        spans.setdefault(b.id, []).append((wed, end, a.id))
    for v in spans.values():
        v.sort(key=lambda t: (t[0], t[2]))
    return spans


def wed_on(spans, cid, day, exclude=None):
    """The souls `cid` was married to on `day` (never `exclude`)."""
    return {sp for w, e, sp in spans.get(cid, ())
            if w <= day and (e is None or day <= e) and sp != exclude}


def ever_wed_to(spans, a, b):
    return any(sp == b for _w, _e, sp in spans.get(a, ()))


def spans_json(spans, ids):
    """The parties' marriage years, as deeds.intimacy_facts(spans=) reads them."""
    out = {}
    for cid in ids:
        rows = [[w.toordinal(), e.toordinal() if e else 0, sp]
                for w, e, sp in spans.get(cid, ())]
        out[cid] = rows
    return out


def _marriage_end(spans, cid, day, exclude):
    """The end day (None = still standing) of the marriage `cid` was in on
    `day` that makes a deed with `exclude` adultery."""
    for w, e, sp in spans.get(cid, ()):
        if sp != exclude and w <= day and (e is None or day <= e):
            return e
    return None


def _next_wedding(spans, ids, after, until):
    """The first day a marriage of any of `ids` BEGINS strictly after `after`
    and on or before `until`, else None (Argon finding 4b: an affair dealt
    while one party was wed must not run on past the day either of them —
    the then-unwed one most of all — married somebody)."""
    days = [w for cid in ids for w, _e, _sp in spans.get(cid, ())
            if after < w <= until]
    return min(days) if days else None


def _wed_during(spans, cid, d0, d1, exclude=None):
    """The souls `cid` was married to on ANY day of [d0, d1] (never
    `exclude`)."""
    return {sp for w, e, sp in spans.get(cid, ())
            if sp != exclude and w <= d1 and (e is None or d0 <= e)}


def late_match_ids(realm):
    """The grown, unwed-in-memory siblings and children of the player and the
    liege: ensure_noble_matches may wed them later, backdated 0-5 years."""
    ents = realm.characters
    heads = {e["char"].id for e in ents if e.get("role") in ("Player", "Liege")}
    out = set()
    for e in ents:
        rt = e.get("relative_to")
        if e.get("relation") in ("Sibling", "Child") and rt is not None \
                and rt.id in heads:
            out.add(e["char"].id)
    return out


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _hidden(c):
    return list(getattr(c, "hidden_traits", None) or [])


def _fem(c):
    return str(getattr(c, "gender", "") or "").lower().startswith("f")


def _pron(c):
    return "she" if _fem(c) else "he"


def _live_adulterer(c):
    sp = getattr(c, "secret_partner", None)
    return isinstance(sp, dict) and sp.get("trait") == ADULTERER


def _deed_id(cid, token, other=None):
    return _deeds._secret_deed_id(cid, {"kind": token, "with": other or None}, 0)


def _kin_word(me, other, parent_links, realm):
    try:
        w = _lc.kin_word(me, other, parent_links, realm)
    except Exception:
        w = None
    if not w:
        return ""
    return w[5:] if w.startswith("your ") else w


def _add_item(chars, item):
    for c in chars:
        lst = list(getattr(c, "past_secrets", None) or [])
        lst.append(item)
        c.past_secrets = lst


def _remove_item(by_id, item):
    for cid in item.get("parties") or ():
        c = by_id.get(cid)
        if c is None:
            continue
        c.past_secrets = [i for i in (getattr(c, "past_secrets", None) or [])
                          if i is not item]


# ---------------------------------------------------------------------------
# a. THE PAST ADULTERY
# ---------------------------------------------------------------------------

def _deal_past_adultery(holder, pool, spans, related, mutual, late, start,
                        taken):
    """One past adultery for `holder`, or None. The partner is a living NPC
    of the realm, of age at the time, mutually inclined (_partner_candidates'
    rule), not close kin and never the holder's own spouse; the year is one in
    which the holder or the partner was wed to a third soul, both 16 or over
    on the very day of the deed."""
    rng = random.Random(f"past:adultery:{holder.id}")
    cands = []
    for p in pool:
        if p.id == holder.id or p.id in taken or getattr(p, "gen_dead", False):
            continue
        if (getattr(p, "age", 0) or 0) < ROMANCE_MIN_AGE:
            continue
        if not mutual(holder, p) or related(holder.id, p.id):
            continue
        if ever_wed_to(spans, holder.id, p.id):
            continue
        if getattr(p, "secret_partner", None):
            continue      # a soul is in one live scandal and no more here
        cands.append(p)
    if not cands:
        return None
    # READ, never written: the warmest near-age soul first (the attraction
    # the live pass reads too), the id breaking ties.
    def _rank(p):
        gap = abs((getattr(holder, "age", 0) or 0) - (getattr(p, "age", 0) or 0))
        warm = (getattr(holder, "attractions", None) or {}).get(p.id, 0)
        return (gap > 15, -warm, p.id)
    cands.sort(key=_rank)
    short = cands[:4]
    rng.shuffle(short)
    for p in short + cands[4:]:
        did = _deed_id(holder.id, ADULTERER, p.id)
        lo = max(holder.dob.year, p.dob.year) + ROMANCE_MIN_AGE
        hi = start.year - 1
        if holder.id in late or p.id in late:
            hi = min(hi, start.year - LATE_MATCH_YEARS - 1)
        good = []
        for y in range(lo, hi + 1):
            minute = _deeds.gen_deed_minute(did, y)
            day = _date_of(minute)
            if not (_of_age_on(holder, day) and _of_age_on(p, day)):
                continue
            if not (_alive_on(holder, day) and _alive_on(p, day)):
                continue
            wed = set()
            if wed_on(spans, holder.id, day, exclude=p.id):
                wed.add(holder.id)
            if wed_on(spans, p.id, day, exclude=holder.id):
                wed.add(p.id)
            if wed:
                good.append((y, minute, sorted(wed)))
        if not good:
            continue
        y, minute, married = rng.choice(good)
        day = _date_of(minute)
        shape = "affair" if rng.random() < AFFAIR_SHARE else "one_night"
        end_min = minute + 1440
        end_year = 0
        if shape == "affair":
            # The affair lasts while the marriage that made it adultery
            # stood: a widow's old affair falls inside her marriage.
            limit = _WORLD_END_MIN
            for cid in married:
                e = _marriage_end(spans, cid,
                                  day, p.id if cid == holder.id else holder.id)
                if e is not None:
                    limit = min(limit, e.toordinal() * 1440 + 1439)
            years = rng.randint(0, AFFAIR_MAX_YEARS)
            want = min(y + years, start.year - 1)
            end_min = _deeds.gen_deed_minute(f"{did}:end", want)
            if end_min <= minute + 30 * 1440:
                # same-year safe (Argon finding 9): an end strictly after
                # the start, a season at the least
                end_min = minute + rng.randint(30, 150) * 1440
            end_min = min(end_min, limit, _WORLD_END_MIN)
            # ...and never on past the day either party wed (anyone): the
            # unwed party's wedding inside the span would make the rest of
            # it an adultery the law check never saw (Argon finding 4b).
            nxt = _next_wedding(spans, (holder.id, p.id), day,
                                _date_of(end_min))
            if nxt is not None:
                end_min = min(end_min, (nxt.toordinal() - 1) * 1440 + 1439)
            if end_min <= minute + 1440:
                shape, end_min = "one_night", minute + 1440
            else:
                end_year = _date_of(end_min).year
        if end_min > _WORLD_END_MIN:
            end_min = _WORLD_END_MIN
        if end_min <= minute:
            continue
        return {
            "id": did, "token": ADULTERER, "shape": shape, "deed": "intimacy",
            "parties": [holder.id, p.id],
            "names": {holder.id: holder.name, p.id: p.name},
            "victim": "", "victim_is_your": "",
            "year": y, "minute": int(minute),
            "end_year": int(end_year), "end_minute": int(end_min),
            "married": married,
            "spans": spans_json(spans, [holder.id, p.id]),
            "cause": "",
        }
    return None


# ---------------------------------------------------------------------------
# a2. THE PAST SAME-SEX AFFAIR (Against Nature, round 6)
# ---------------------------------------------------------------------------

def _inclined(c):
    return (getattr(c, "sexuality", "") or "") in ("Homosexual", "Bisexual")


def _deal_past_same_sex(holder, pool, spans, related, late, start, taken):
    """One past affair or night for an Against Nature holder, or None -- the
    past adultery's shape (_deal_past_adultery), with the same-sex partner
    rule assign_secret_partners uses: a living soul of his own sex, of age,
    never asexual, not close kin, never his spouse, in no live scandal; those
    already Homosexual or Bisexual first. The year is one where both were 16
    and alive; a year when NEITHER was wed to a third soul is preferred (no
    adultery); only when there is none is a wed year taken, and then the
    caller gives both Adulterer (the law). An affair never runs on past a
    wedding of either, nor past the end of the marriage that made it
    adultery."""
    rng = random.Random(f"past:againstnature:{holder.id}")
    cands = []
    for p in pool:
        if p.id == holder.id or p.id in taken or getattr(p, "gen_dead", False):
            continue
        if (getattr(p, "age", 0) or 0) < ROMANCE_MIN_AGE:
            continue
        if getattr(p, "gender", None) != getattr(holder, "gender", None):
            continue
        if (getattr(p, "sexuality", "") or "").startswith("Asexual"):
            continue
        if related(holder.id, p.id) or ever_wed_to(spans, holder.id, p.id):
            continue
        if getattr(p, "secret_partner", None):
            continue
        cands.append(p)
    if not cands:
        return None

    def _rank(p):
        gap = abs((getattr(holder, "age", 0) or 0) - (getattr(p, "age", 0) or 0))
        warm = (getattr(holder, "attractions", None) or {}).get(p.id, 0)
        return (not _inclined(p), gap > 15, -warm, p.id)
    cands.sort(key=_rank)
    head = [p for p in cands if _inclined(p) == _inclined(cands[0])]
    short = head[:4]
    rng.shuffle(short)
    return _deal_free_first(holder, short + [c for c in cands if c not in short],
                            spans, late, start, AGAINST_NATURE, rng)


def _deal_free_first(holder, ordered, spans, late, start, token, rng):
    """The first of `ordered` a past affair or night can be dated with: a
    year when both were 16 and alive, one when NEITHER was wed to a third
    soul preferred (no adultery); only when there is none a wed year, and
    then the caller gives both Adulterer (the law). The draws are
    _deal_past_same_sex's own, in its own order (split out for the lone
    two-way pass, round 7: Incestuous and the graph's Against Nature use it
    too)."""
    for p in ordered:
        did = _deed_id(holder.id, token, p.id)
        lo = max(holder.dob.year, p.dob.year) + ROMANCE_MIN_AGE
        hi = start.year - 1
        if holder.id in late or p.id in late:
            hi = min(hi, start.year - LATE_MATCH_YEARS - 1)
        free, wedy = [], []
        for y in range(lo, hi + 1):
            minute = _deeds.gen_deed_minute(did, y)
            day = _date_of(minute)
            if not (_of_age_on(holder, day) and _of_age_on(p, day)):
                continue
            if not (_alive_on(holder, day) and _alive_on(p, day)):
                continue
            wed = set()
            if wed_on(spans, holder.id, day, exclude=p.id):
                wed.add(holder.id)
            if wed_on(spans, p.id, day, exclude=holder.id):
                wed.add(p.id)
            (wedy if wed else free).append((y, minute, sorted(wed)))
        good = free or wedy
        if not good:
            continue
        y, minute, married = rng.choice(good)
        day = _date_of(minute)
        shape = "affair" if rng.random() < AFFAIR_SHARE else "one_night"
        end_min = minute + 1440
        end_year = 0
        if shape == "affair":
            limit = _WORLD_END_MIN
            for cid in married:
                e = _marriage_end(spans, cid,
                                  day, p.id if cid == holder.id else holder.id)
                if e is not None:
                    limit = min(limit, e.toordinal() * 1440 + 1439)
            years = rng.randint(0, AFFAIR_MAX_YEARS)
            want = min(y + years, start.year - 1)
            end_min = _deeds.gen_deed_minute(f"{did}:end", want)
            if end_min <= minute + 30 * 1440:
                end_min = minute + rng.randint(30, 150) * 1440
            end_min = min(end_min, limit, _WORLD_END_MIN)
            # never on past a wedding of either: an unwed affair would turn
            # into an adultery the law check never saw (Argon finding 4b)
            nxt = _next_wedding(spans, (holder.id, p.id), day,
                                _date_of(end_min))
            if nxt is not None:
                end_min = min(end_min, (nxt.toordinal() - 1) * 1440 + 1439)
            if end_min <= minute + 1440:
                shape, end_min = "one_night", minute + 1440
            else:
                end_year = _date_of(end_min).year
        if end_min > _WORLD_END_MIN:
            end_min = _WORLD_END_MIN
        if end_min <= minute:
            continue
        return {
            "id": did, "token": token, "shape": shape, "deed": "intimacy",
            "parties": [holder.id, p.id],
            "names": {holder.id: holder.name, p.id: p.name},
            "victim": "", "victim_is_your": "",
            "year": y, "minute": int(minute),
            "end_year": int(end_year), "end_minute": int(end_min),
            "married": married,
            "spans": spans_json(spans, [holder.id, p.id]),
            "cause": "",
        }
    return None


# ---------------------------------------------------------------------------
# b. THE CRIME
# ---------------------------------------------------------------------------

def _deal_crime(doer, trait, living, dead, by_id, court_of, related, start,
                parent_links, realm, killed):
    kind = CRIME_TRAITS[trait]
    rng = random.Random(f"past:crime:{trait}:{doer.id}")
    did = _deed_id(doer.id, trait)
    base = {"id": did, "token": trait, "parties": [doer.id],
            "names": {doer.id: doer.name}, "victim": "", "victim_is_your": "",
            "end_year": 0, "end_minute": 0, "married": [], "spans": {},
            "cause": ""}
    if kind == "kill":
        # A killing needs a soul the record has dead: a gen-dead parent or
        # spouse, dead after the doer came of age. Kinslayer: close kin;
        # Murderer: no kin, of the doer's own court. Nobody fits = no deed
        # (today's path), never an invented victim.
        vics = []
        for v in dead:
            if v.id == doer.id or v.id in killed:
                continue
            died = _as_date(getattr(v, "gen_died_on", None))
            if not died or not _of_age_on(doer, died, CRIME_MIN_AGE):
                continue
            kin = related(doer.id, v.id)
            if trait == "Kinslayer" and not kin:
                continue
            if trait == "Murderer" and (kin or court_of.get(v.id) != court_of.get(doer.id)):
                continue
            vics.append(v)
        if not vics:
            return None
        vics.sort(key=lambda v: v.id)
        v = rng.choice(vics)
        died = _as_date(v.gen_died_on)
        cause = str(getattr(v, "gen_death_cause", "") or "")
        shape = "poison" if any(w in cause for w in _SICK_WORDS) else "murder"
        killed.add(v.id)
        minute = died.toordinal() * 1440 + 600
        item = dict(base, shape=shape, deed=shape, year=died.year,
                    minute=int(min(minute, _WORLD_END_MIN)), cause=cause)
        item["victim"] = v.id
        item["names"][v.id] = v.name
        item["victim_is_your"] = _kin_word(doer, v, parent_links, realm)
        return item
    # theft / embezzlement: a year of the doer's adult life, recent.
    lo = max(doer.dob.year + CRIME_MIN_AGE, start.year - CRIME_LOOKBACK)
    years = list(range(lo, start.year))
    if not years:
        return None
    rng.shuffle(years)
    if kind == "embezzlement":
        # From the purse he keeps: the lord he serves, else the head of his
        # house's court. A head of court himself has no one to rob but the
        # realm: no victim, rather than an implausible one.
        lord = by_id.get(getattr(doer, "council_of", None) or "") \
            or by_id.get(court_of.get(doer.id) or "")
        vic_pool = [lord] if lord is not None and lord.id != doer.id else []
    else:
        vic_pool = sorted((c for c in living
                           if c.id != doer.id
                           and court_of.get(c.id) == court_of.get(doer.id)),
                          key=lambda c: c.id)
        rng.shuffle(vic_pool)
    for y in years:
        minute = _deeds.gen_deed_minute(did, y)
        day = _date_of(minute)
        if not (_of_age_on(doer, day, CRIME_MIN_AGE) and _alive_on(doer, day)):
            continue
        vic = next((v for v in vic_pool
                    if _alive_on(v, day) and _of_age_on(v, day, CRIME_MIN_AGE)),
                   None)
        item = dict(base, shape=kind, deed=kind, year=y, minute=int(minute))
        if vic is not None:
            item["victim"] = vic.id
            item["names"][vic.id] = vic.name
            item["victim_is_your"] = _kin_word(doer, vic, parent_links, realm)
        return item
    return None


# ---------------------------------------------------------------------------
# c. THE BASTARD
# ---------------------------------------------------------------------------

def _conception_window(src, start):
    """[lo, hi] minutes a child of this affair could be got in, so it is born
    before the world's first morning."""
    last = (start.toordinal() - 283) * 1440
    if src["shape"] == "one_night":
        lo = hi = src["minute"]
    elif src["shape"] == "affair":
        lo, hi = src["minute"], src["end_minute"]
    else:                                   # a live affair: since -> now
        lo, hi = src["minute"], last
    return lo, min(hi, last)


def _deal_bastard(src, by_id, spans, parent_links, start, gap_days):
    """(mother, father, dob, conception minute) or None, all on the source
    deed's own stream."""
    a, b = (by_id.get(x) for x in src["parties"][:2])
    if a is None or b is None:
        return None
    roles = _lc.pair_roles(a, b)
    if roles is None:
        return None
    mother, father = roles
    if getattr(mother, "secret_child", None) or getattr(father, "secret_child", None):
        # One staged child secret per soul: lover_child.mark_secret keeps a
        # single dict, and the lord's own lover's child must never be
        # overwritten by this one.
        return None
    if _lc.is_sterile(mother) or _lc.is_sterile(father):
        return None
    rate = BASTARD_RATE
    if FECUND in _hidden(mother) or FECUND in _hidden(father):
        rate *= FECUND_MULT
    rng = random.Random(f"past:bastard:{src['id']}")
    if rng.random() >= rate:
        return None
    lo, hi = _conception_window(src, start)
    if hi < lo:
        return None
    dob_of = {c.id: _as_date(getattr(c, "dob", None)) for c in by_id.values()}
    births = [dob_of[k] for k, ps in (parent_links or {}).items()
              if mother.id in (ps or []) and dob_of.get(k)]
    for _ in range(16):
        cm = rng.randint(lo, hi) if hi > lo else lo
        conceived = _date_of(cm)
        dob = conceived + datetime.timedelta(days=rng.randint(262, 282))
        if dob >= start:
            continue
        m_age = _lc.age_on(dob, _as_date(mother.dob))
        if m_age < BEAR_MIN or m_age > BEAR_MAX:
            continue
        if not (_alive_on(mother, dob) and _alive_on(father, conceived)):
            continue
        if not (_of_age_on(mother, conceived) and _of_age_on(father, conceived)):
            continue
        if any(abs((dob - x).days) < gap_days for x in births):
            continue
        return mother, father, dob, cm
    return None


def _mint_bastard(realm, src, mother, father, dob, start):
    """The child as a soul, the way lover_child.assign_lover_child mints the
    lord's: its own seeded draws inside a saved-and-restored global stream,
    a Child of the mother (raised in her household) with the father as its
    `gen_coparent_id`, gen_birth_status 'bastard', her faith."""
    from db.generator import generate_character
    rng = random.Random(f"past:bastard:soul:{src['id']}")
    gender = rng.choice(["Male", "Female"])
    age = _lc.age_on(start, dob)
    _state = random.getstate()
    try:
        random.seed(f"past:bastard:mint:{src['id']}")
        child = generate_character("A Bastard", age, gender, None,
                                   is_noble=bool(getattr(mother, "is_noble", False)),
                                   current_date=start)
    finally:
        random.setstate(_state)
    child.dob = dob
    child.gen_coparent_id = father.id
    child.gen_birth_status = "bastard"
    child.religion_id = getattr(mother, "religion_id", None) or child.religion_id
    # A paired scandal needs a dealt second soul, and the partner pass has
    # already run: the child keeps no two-way trait it could never be given.
    _h = [t for t in _hidden(child) if t not in TWO_WAY]
    if _h != _hidden(child):
        child.hidden_traits = _h
    child.gen_past_bastard = True
    realm.add(child, relation="Child", relative_to=mother)
    return child


# ---------------------------------------------------------------------------
# S4. THE ADULTERY LAW
# ---------------------------------------------------------------------------

def adultery_law_violations(realm, items, spans):
    """Every romance item that breaks the law (user, round 3): a party wed to
    a third soul at the deed's minute while the two do not BOTH hold
    Adulterer; or a party under 16 on that day. Returns [(item, why)]."""
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    out = []
    for it in items:
        if it.get("shape") not in ROMANCE_SHAPES:
            continue
        a, b = (by_id.get(x) for x in it["parties"][:2])
        if a is None or b is None:
            out.append((it, "a party is missing from the realm"))
            continue
        day = _date_of(it["minute"])
        if not (_of_age_on(a, day) and _of_age_on(b, day)):
            out.append((it, "a party was under 16"))
            continue
        # THE WHOLE SPAN, not only its first day (Argon finding 4b): an
        # affair runs start..end_minute; a one night or a conception is a
        # single night.
        end = day
        if it.get("shape") == "affair" and int(it.get("end_minute") or 0) > int(it["minute"]):
            end = max(day, _date_of(it["end_minute"]))
        wed = wed_on(spans, a.id, day, exclude=b.id) | wed_on(spans, b.id, day, exclude=a.id)
        wed_any = (_wed_during(spans, a.id, day, end, exclude=b.id)
                   | _wed_during(spans, b.id, day, end, exclude=a.id))
        if wed_any and not (ADULTERER in _hidden(a) and ADULTERER in _hidden(b)):
            out.append((it, "a party was wed during it and the two do not both hold Adulterer"))
            continue
        if end > day and _next_wedding(spans, (a.id, b.id), day, end) is not None:
            out.append((it, "it runs on past a wedding of one of the two"))
            continue
        if not wed and it.get("shape") != "conception" \
                and it.get("token", ADULTERER) == ADULTERER:
            out.append((it, "dealt as adultery but neither was wed that day"))
    return out


# ---------------------------------------------------------------------------
# THE PASS
# ---------------------------------------------------------------------------

def deal(realm, player_id, *, related, mutual, parent_links, court_of,
         start, gap_days=300, settle=None, unsettle=None):
    """Stage S, over realm.characters. Returns a summary dict. Never raises
    past one item: each step is guarded, and a half-made bastard is taken
    back out (`unsettle`)."""
    summary = {"adultery": 0, "dropped": 0, "crimes": 0, "bastards": 0,
               "violations": 0, "no_secret": 0, "chosen": 0}
    ents = realm.characters
    by_id = {e["char"].id: e["char"] for e in ents}
    living = [e["char"] for e in ents if not getattr(e["char"], "gen_dead", False)]
    pool = [c for c in living if c.id != player_id]
    dead = [e["char"] for e in ents if getattr(e["char"], "gen_dead", False)]
    links = parent_links() if callable(parent_links) else (parent_links or {})
    spans = marriage_spans(realm, start, links)
    late = late_match_ids(realm)
    items = []
    taken = set()

    # a. the past adultery
    for cid in list(getattr(realm, "adulterer_pending", None) or []):
        h = by_id.get(cid)
        if h is None or cid == player_id or ADULTERER not in _hidden(h):
            continue
        if h.id in taken:
            continue          # already the other party of a dealt past adultery
        if _live_adulterer(h):
            continue          # taken as somebody's live partner meanwhile
        if h.id in (getattr(realm, "law_adulterers", None) or {}):
            # HIS ADULTERY IS A LIVE PAIR ALREADY (the adultery law marked it
            # in assign_secret_partners: a married Against Nature or
            # Incestuous pair): he keeps the trait, and no second is dealt.
            continue
        if getattr(h, "secret_partner", None):
            # He went on to a live scandal of another trait in the same pass:
            # one live secret per soul, and today's pass had already dropped
            # this Adulterer before dealing it — so it goes, as it did.
            h.hidden_traits = [t for t in _hidden(h) if t != ADULTERER]
            summary["dropped"] += 1
            _log(f"Adulterer dropped from {h.name}: already in a live "
                 f"{h.secret_partner.get('trait')} secret")
            continue
        it = None
        try:
            it = _deal_past_adultery(h, pool, spans, related, mutual, late,
                                     start, taken | {player_id})
        except Exception as exc:
            _log(f"past adultery for {h.name} failed: {exc}")
        if it is None:
            h.hidden_traits = [t for t in _hidden(h) if t != ADULTERER]
            summary["dropped"] += 1
            _log(f"Adulterer dropped from {h.name}: no live or past second soul")
            continue
        p = by_id[it["parties"][1]]
        if ADULTERER not in _hidden(p):
            p.hidden_traits = _hidden(p) + [ADULTERER]
            it["added_trait"] = p.id
        taken |= {h.id, p.id}
        _add_item((h, p), it)
        items.append(it)
        summary["adultery"] += 1
        _log(f"{it['shape']}: {h.name} <-> {p.name} {it['year']}"
             f"{'-' + str(it['end_year']) if it['end_year'] else ''}"
             f" (wed then: {', '.join(by_id[x].name for x in it['married'])})")
    realm.adulterer_pending = []

    # a2. the past same-sex affair (round 6)
    for cid in list(getattr(realm, "against_nature_pending", None) or []):
        h = by_id.get(cid)
        if h is None or cid == player_id or AGAINST_NATURE not in _hidden(h):
            continue
        if h.id in taken:
            continue          # already the other party of a dealt past item
        if (getattr(h, "secret_partner", None) or {}).get("trait") == AGAINST_NATURE:
            continue          # taken as somebody's live partner meanwhile
        if getattr(h, "secret_partner", None):
            # A live scandal of another trait in the same pass: one live
            # secret per soul, as the past adultery keeps it.
            h.hidden_traits = [t for t in _hidden(h) if t != AGAINST_NATURE]
            summary["an_dropped"] = summary.get("an_dropped", 0) + 1
            _log(f"Against Nature dropped from {h.name}: already in a live "
                 f"{h.secret_partner.get('trait')} secret")
            continue
        it = None
        try:
            it = _deal_past_same_sex(h, pool, spans, related, late, start,
                                     taken | {player_id})
        except Exception as exc:
            _log(f"past same-sex affair for {h.name} failed: {exc}")
        if it is None:
            h.hidden_traits = [t for t in _hidden(h) if t != AGAINST_NATURE]
            summary["an_dropped"] = summary.get("an_dropped", 0) + 1
            _log(f"Against Nature dropped from {h.name}: no live or past "
                 f"same-sex soul")
            continue
        p = by_id[it["parties"][1]]
        if not _inclined(p):
            _log(f"{p.name} ({p.sexuality}) is made Bisexual: {h.name}'s past "
                 f"Against Nature partner")
            p.sexuality = "Bisexual"
            it["made_bisexual"] = p.id
            realm.made_bisexual = list(getattr(realm, "made_bisexual", None) or []) + [p.id]
        if AGAINST_NATURE not in _hidden(p):
            p.hidden_traits = _hidden(p) + [AGAINST_NATURE]
            it["added_trait"] = p.id
        if it["married"]:
            # THE ADULTERY LAW: a party wed to a third soul at the time ->
            # both hold Adulterer, satisfied by this item (law_adulterers).
            added = []
            for x in (h, p):
                if ADULTERER not in _hidden(x):
                    x.hidden_traits = _hidden(x) + [ADULTERER]
                    added.append(x.id)
                law = dict(getattr(realm, "law_adulterers", None) or {})
                law.setdefault(x.id, (p if x is h else h).id)
                realm.law_adulterers = law
            if added:
                it["law_adulterer"] = added
                realm.law_added_adulterer = list(
                    getattr(realm, "law_added_adulterer", None) or []) + added
        taken |= {h.id, p.id}
        _add_item((h, p), it)
        items.append(it)
        summary["against_nature"] = summary.get("against_nature", 0) + 1
        _wn = ", ".join(by_id[x].name for x in it["married"])
        _log(f"Against Nature {it['shape']}: {h.name} <-> {p.name} {it['year']}"
             f"{'-' + str(it['end_year']) if it['end_year'] else ''}"
             f"{' (wed then: ' + _wn + ')' if _wn else ''}")
    realm.against_nature_pending = []

    # b. the crimes
    killed = set()
    for c in pool:
        for trait in _hidden(c):
            if trait not in CRIME_TRAITS:
                continue
            try:
                it = _deal_crime(c, trait, living, dead, by_id, court_of,
                                 related, start, links, realm, killed)
            except Exception as exc:
                _log(f"{trait} crime for {c.name} failed: {exc}")
                it = None
            if it is None:
                continue
            _add_item((c,), it)
            items.append(it)
            summary["crimes"] += 1
            _v = it["names"].get(it["victim"], "") if it["victim"] else ""
            _log(f"{trait}: {c.name} — {it['shape']} {it['year']}"
                 f"{' of ' + _v if _v else ''}")

    # S4 before any child is got of an item: an item breaking the law goes.
    for it, why in adultery_law_violations(realm, items, spans):
        _log(f"!!! ADULTERY LAW: {it['shape']} {it['id']} dropped — {why}")
        summary["violations"] += 1
        _remove_item(by_id, it)
        items.remove(it)

    # c. the bastards: every dealt past adultery, then every live NPC pair
    sources = [it for it in items if it["shape"] in ("affair", "one_night")
               and it.get("token", ADULTERER) == ADULTERER]
    for a_id, b_id, trait in list(getattr(realm, "secret_pairs", None) or []):
        if trait != ADULTERER or player_id in (a_id, b_id):
            continue
        a = by_id.get(a_id)
        sp = getattr(a, "secret_partner", None) or {}
        since = int(sp.get("since") or (start.year - 1))
        did = _deed_id(a_id, ADULTERER, b_id)
        sources.append({"id": did, "shape": "live", "parties": [a_id, b_id],
                        "minute": _deeds.gen_deed_minute(did, since),
                        "end_minute": 0})
    for src in sources:
        got = None
        try:
            got = _deal_bastard(src, by_id, spans, links, start, gap_days)
        except Exception as exc:
            _log(f"bastard roll for {src['id']} failed: {exc}")
        if got is None:
            continue
        mother, father, dob, cm = got
        child = None
        try:
            child = _mint_bastard(realm, src, mother, father, dob, start)
            if settle is not None:
                settle(child, f"past:bastard:web:{src['id']}")
            by_id[child.id] = child
            links = parent_links() if callable(parent_links) else links
            conc = {
                "id": _deed_id(mother.id, SECRET_CHILD, father.id),
                "token": SECRET_CHILD, "shape": "conception", "deed": "intimacy",
                "parties": [mother.id, father.id],
                "names": {mother.id: mother.name, father.id: father.name,
                          child.id: child.name},
                "victim": "", "victim_is_your": "", "child": child.id,
                "of": src["id"],
                "year": _date_of(cm).year, "minute": int(cm),
                "end_year": 0, "end_minute": int(cm) + 1440,
                "married": sorted(
                    ({mother.id} if wed_on(spans, mother.id, _date_of(cm), father.id) else set())
                    | ({father.id} if wed_on(spans, father.id, _date_of(cm), mother.id) else set())),
                "spans": spans_json(spans, [mother.id, father.id]),
                "cause": "",
            }
            # Both parents keep the secret, staged as lover_child stages the
            # lord's (a dict no prompt reads; the "Secret Child" token and the
            # entry come after enrichment, lover_child.write_secret_entries).
            # The entry's deed is the CONCEIVING night, dated and ended.
            _lc.mark_secret(mother, father, child, parent_links=links, realm=realm)
            _past = {"deed": "intimacy", "minute": conc["minute"],
                     "end_minute": conc["end_minute"], "victim": "",
                     "spans": conc["spans"]}
            for parent in (mother, father):
                parent.secret_child["past"] = dict(_past)
            _add_item((mother, father), conc)
            items.append(conc)
            summary["bastards"] += 1
            _log(f"bastard: {child.name}, born {dob}, to {mother.name} by "
                 f"{father.name} (of {src['shape']} {src['id']})")
        except Exception as exc:
            import traceback as _tb
            _tb.print_exc()
            _log(f"bastard of {src['id']} not made: {exc}")
            if child is not None:
                if unsettle is not None:
                    try:
                        unsettle(child)
                    except Exception:
                        pass
                else:
                    realm.characters[:] = [e for e in realm.characters
                                           if e["char"] is not child]
                for parent in (mother, father):
                    if getattr(parent, "secret_child", None) and \
                            parent.secret_child.get("child_id") == child.id:
                        del parent.secret_child

    # S4 again, over everything the pass made (log loudly; drop the item).
    for it, why in adultery_law_violations(realm, items, spans):
        _log(f"!!! ADULTERY LAW: {it['shape']} {it['id']} dropped — {why}")
        summary["violations"] += 1
        _remove_item(by_id, it)
        items.remove(it)

    summary.update(choose_secrets(realm, player_id))
    realm.past_items = items
    return summary


# ---------------------------------------------------------------------------
# S3. THE SECRET CHOICE
# ---------------------------------------------------------------------------

def choose_secrets(realm, player_id):
    """char.secret_deed = the soul's most shameful dealt item; a live
    secret_partner affair stays exactly as today and wins (secret_deed None).
    A conception is never chosen: it is always got of an adultery the same
    soul holds, which outranks it, and its words are lover_child's own entry.
    Then 1 in 5 of the souls with no secret_deed, no secret_partner, no hidden
    trait, no secret faith and no staged child secret keep NO secret
    (`char.no_secret`): their enrichment secret is discarded in code
    (_apply_enrichment), never asked of the model (LLM prompt law 3)."""
    chosen = no_secret = 0
    for e in realm.characters:
        c = e["char"]
        if c.id == player_id or getattr(c, "gen_dead", False):
            continue
        c.secret_deed = None
        c.no_secret = False
        if getattr(c, "secret_partner", None):
            continue
        cands = [i for i in (getattr(c, "past_secrets", None) or [])
                 if i.get("shape") in _SHAME_RANK]
        if cands:
            cands.sort(key=lambda i: (_SHAME_RANK[i["shape"]], -int(i["minute"]), i["id"]))
            c.secret_deed = cands[0]
            chosen += 1
            continue
        if (_hidden(c) or getattr(c, "secret_religion_id", None)
                or getattr(c, "secret_child", None)
                or (getattr(c, "age", 0) or 0) < 13):
            continue
        if random.Random(f"past:nosecret:{c.id}").random() < NO_SECRET_RATE:
            c.no_secret = True
            no_secret += 1
    return {"chosen": chosen, "no_secret": no_secret}


# ---------------------------------------------------------------------------
# what the model is shown, and what the store is handed
# ---------------------------------------------------------------------------

def _other(item, me_id):
    return next((x for x in item.get("parties") or () if x != me_id), "")


def profile_field(item, me_id):
    """The enrichment profile's `secret_deed` for `me_id`. Every value is a
    string or an int; a field with nothing to say is absent, never None."""
    if not item:
        return None
    out = {"kind": item["shape"], "year": int(item["year"])}
    names = item.get("names") or {}
    if item["shape"] in ROMANCE_SHAPES:
        o = _other(item, me_id)
        if o and names.get(o):
            out["with"] = names[o]
        wed = set(item.get("married") or ())
        if wed:
            out["married"] = ("both" if wed >= {me_id, o} else
                              "you" if me_id in wed else "them")
        if item["shape"] == "affair" and item.get("end_year"):
            out["ended"] = int(item["end_year"])
    else:
        v = item.get("victim") or ""
        if v and names.get(v):
            out["victim"] = names[v]
            if item.get("victim_is_your"):
                out["is_your"] = item["victim_is_your"]
        if item.get("cause"):
            out["recorded_as"] = item["cause"]
    return out


def _tail(item, me_id, by_id):
    wed = set(item.get("married") or ())
    o = _other(item, me_id)
    if not wed:
        return ""
    if wed >= {me_id, o}:
        return ", while we were each wed to another"
    if me_id in wed:
        return ", while I was wed to another"
    oc = by_id.get(o)
    return f", while {_pron(oc) if oc is not None else 'they'} was wed to another"


def narration(item, me_id, by_id):
    """A plain first-person sentence of the deed's facts — fixed NARRATION, as
    deeds.render_secret's lines are (context the soul knows, never a spoken
    line). The entry's text when no model wrote one: a thin soul, a forge
    without the model, or an item that is not the soul's chosen secret."""
    names = item.get("names") or {}
    y, shape = item["year"], item["shape"]
    if shape in ("affair", "one_night"):
        o = names.get(_other(item, me_id), "") or "another"
        tail = _tail(item, me_id, by_id)
        if shape == "one_night":
            return f"I lay one night with {o} in {y}{tail}."
        e = item.get("end_year") or y
        span = f"in {y}" if e == y else f"from {y} until {e}"
        return f"I lay with {o} in secret {span}{tail}."
    v = names.get(item.get("victim") or "", "")
    if shape == "theft":
        return f"I stole from {v} in {y}." if v else f"I stole what was not mine in {y}."
    if shape == "embezzlement":
        return (f"I took coin from {v}'s coffers in {y}." if v
                else f"I took coin that was not mine to take in {y}.")
    if shape in ("poison", "murder"):
        verb = "poisoned" if shape == "poison" else "killed"
        cause = item.get("cause") or ""
        return (f"I {verb} {v} in {y}"
                + (f"; it was taken for {cause}" if cause else "") + ".")
    return ""


def entry_of(item, me_id, text):
    """The secret_store entry for `me_id`'s side of a dealt item."""
    o = _other(item, me_id) if item["shape"] in ROMANCE_SHAPES else ""
    return {
        "text": text, "kind": item["token"], "with": o or None,
        "since": str(item["year"]), "deed_id": item["id"],
        "past": {"deed": item["deed"], "minute": int(item["minute"]),
                 "end_minute": int(item.get("end_minute") or 0),
                 "victim": item.get("victim") or "",
                 "spans": item.get("spans") or {}},
    }


def write_secret_entries(realm):
    """AFTER enrichment (and after lover_child.write_secret_entries): every
    dealt item a soul holds that its secret list does not already carry (the
    chosen one carries it when the model wrote it — _apply_enrichment) is
    appended with its plain narration. Conceptions are lover_child's entry.
    Appends only; never replaces or reorders. Returns entries added."""
    from db import secret_store as _secrets
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    n = 0
    for e in realm.characters:
        c = e["char"]
        items = [i for i in (getattr(c, "past_secrets", None) or [])
                 if i.get("shape") != "conception"]
        if not items:
            continue
        have = {x.get("deed_id") for x in _secrets.load(getattr(c, "secret", None))}
        ents = _secrets.load(getattr(c, "secret", None))
        for it in items:
            if it["id"] in have:
                continue
            text = narration(it, c.id, by_id)
            if not text:
                continue
            ents.append(entry_of(it, c.id, text))
            have.add(it["id"])
            n += 1
        c.secret = _secrets.dump(ents)
    return n


# ---------------------------------------------------------------------------
# THIN SOULS ENRICHED LATER (plan v3; Argon findings 2 and 13)
# ---------------------------------------------------------------------------
# A thin soul (TIER_APPROACH, a servant, a resident) may already be a party to
# recorded deeds when it is first written in play: a Stage S affair, night,
# crime or conceiving night (origin 'worldgen'), a Stage C ex or one-night
# stand (origin 'annals'). main._ondemand_context reads them here, so the sheet
# it writes AGREES with the record: a sexuality that fits each romance
# partner, the traits the deeds imply, and the soul's own chosen past deed as
# the secret (profile['secret_deed'], the forge's own shape). PURE READS.

THIN_ROMANCE_KINDS = ("intimacy", "one_night", "courtship_ended")
# A doer's roles: the forge's secret deeds name 'actor' and 'partner'; the
# Annals' ex and one-night stand name the second soul 'other'
# (annals._Drama, the romance write).
# the deed kind -> the trait its doer holds (CRIME_TRAITS read backwards);
# a killing's trait is the deed's own token (Murderer or Kinslayer)
_CRIME_OF_KIND = {"theft": "Thief", "embezzlement": "Embezzler"}
_KILL_KINDS = ("poison", "murder")
_PAST_TOKENS = (ADULTERER, AGAINST_NATURE, INCESTUOUS, "Thief", "Embezzler",
                "Murderer", "Kinslayer")


def _q(conn, q, p):
    res = conn.execute(q, p)
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _shape_of(kind, minute, end_minute):
    if kind == "intimacy":
        return ("affair" if int(end_minute or 0) - int(minute or 0) > 2 * 1440
                else "one_night")
    return kind if kind in _SHAME_RANK else None


def _graph_wed_then(conn, x, other, day):
    """Was `x` married to a third soul (never `other`) on `day`, by the graph:
    MARRIED_TO and WIDOW_OF, wed by that day (a missing stamp counts, as
    deeds.intimacy_facts reads it) and the spouse not yet dead."""
    rows = []
    for q in ("MATCH (a:Character {id: $x})-[m:MARRIED_TO]-(y:Character) "
              "RETURN y.id, m.wed, y.died_on ORDER BY y.id",
              "MATCH (a:Character {id: $x})-[m:WIDOW_OF]-(y:Character) "
              "RETURN y.id, m.wed, y.died_on ORDER BY y.id"):
        try:
            rows += _q(conn, q, {"x": x})
        except Exception:
            pass          # a world with no WIDOW_OF table yet
    for sp, wed, died in rows:
        if sp == other:
            continue
        wd, dd = _as_date(wed), _as_date(died)
        if wd is not None and wd > day:
            continue
        if dd is not None and dd < day:
            continue
        return True
    return False


def _graph_kin_word(conn, me, other_id, other_gender):
    """What `other` is to `me` by blood (parent, child, sibling), else '' —
    lover_child.kin_word's words, read from IS_PARENT_OF."""
    fem = str(other_gender or "").lower().startswith("f")
    q = ("MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
         "RETURN p.id ORDER BY p.id")
    try:
        par_me = {r[0] for r in _q(conn, q, {"c": me})}
        par_ot = {r[0] for r in _q(conn, q, {"c": other_id})}
    except Exception:
        return ""
    if other_id in par_me:
        return "mother" if fem else "father"
    if me in par_ot:
        return "daughter" if fem else "son"
    shared = par_me & par_ot
    if shared:
        half = "half-" if (shared != par_me or shared != par_ot) else ""
        return f"{half}{'sister' if fem else 'brother'}"
    return ""


def thin_binding(conn, cid):
    """What the record already says of `cid`, for its on-demand sheet.

    -> {"partners": {partner_id: gender} of every romance deed it is a doer
        of, "traits": [the hidden traits its deeds imply], "item": the
        past_dealer-shaped item of its chosen past deed (or None),
        "why": [short reasons, for the log]}.
    The chosen deed is choose_secrets' own pick over the same set (an ended
    deed of a secret token, never a conceiving night; a live scandal wins,
    so a live pair gets none), so a re-enriched forge soul lands on the deed
    the forge chose. Never raises (an empty binding on any failure)."""
    out = {"partners": {}, "traits": [], "item": None, "why": [], "live": None}
    try:
        rows = _q(conn,
                  "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.origin IN ['worldgen', 'annals'] "
                  "AND r.role IN ['actor', 'partner', 'other'] "
                  "RETURN d.id, d.kind, d.minute, coalesce(d.end_minute, 0), "
                  "coalesce(d.ongoing, true), d.facts, d.ref_id, d.since_text, "
                  "d.victim_id, r.role, d.origin ORDER BY d.minute, d.id",
                  {"c": cid})
    except Exception as exc:
        _log(f"thin binding for {cid} not read: {exc}")
        return out
    traits = []
    live_pair = False
    cands = []

    def _want(t, why):
        if t not in traits:
            traits.append(t)
            out["why"].append(why)

    for (did, kind, minute, end_minute, ongoing, facts, ref, since, victim,
         role, origin) in rows:
        facts = [f for f in str(facts or "").split(",") if f]
        try:
            others = _q(conn,
                        "MATCH (x:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                        "WHERE x.id <> $c AND r.role IN ['actor', 'partner', 'other'] "
                        "RETURN x.id, x.name, x.gender ORDER BY x.id",
                        {"d": did, "c": cid})
        except Exception:
            others = []
        if kind in THIN_ROMANCE_KINDS:
            for oid, _on, og in others:
                out["partners"][oid] = og or ""
        if kind == "intimacy" and others:
            # P7: a DATED deed binds Adulterer to the soul's OWN marriage only
            # (the deed's married_other fact is the pair's, and gave the unwed
            # partner the trait); an undated one keeps the fact.
            if int(minute or 0) >= 1440:
                adulterous = _graph_wed_then(conn, cid, others[0][0], _date_of(minute))
            else:
                adulterous = ("married_other" in facts or ref == ADULTERER)
            if adulterous:
                _want(ADULTERER, f"adulterous intimacy {did}")
            _pt = _deeds.implied_traits(
                _deeds._one_sex(conn, [cid, others[0][0]]),
                bool(_deeds._pair_kin(conn, cid, others[0][0])), False)
            if ref == AGAINST_NATURE or AGAINST_NATURE in _pt:
                _want(AGAINST_NATURE, f"same-sex intimacy {did}")
            if ref == INCESTUOUS or INCESTUOUS in _pt:
                _want(INCESTUOUS, f"incest {did}")
            if ref in TWO_WAY and ongoing:
                live_pair = True     # a live scandal wins, as at the forge
                if out.get("live") is None:
                    # THE LIVE PAIR ITSELF (round 7): its own entry lands on
                    # this deed, and the profile names the other as the
                    # forge's secret_partner, so the secret tells THIS pair.
                    oid, oname, og = others[0]
                    out["live"] = {"id": did, "token": ref, "with": oid,
                                   "name": oname or "", "gender": og or "",
                                   "since": (int(since) if str(since or "").isdigit()
                                             else _date_of(minute).year
                                             if int(minute or 0) >= 1440 else 0)}
        if ref == SECRET_CHILD and origin == "worldgen":
            _want(SECRET_CHILD, f"a child's conceiving night {did}")
        if role == "actor" and kind in _CRIME_OF_KIND:
            _want(_CRIME_OF_KIND[kind], f"{kind} {did}")
        if role == "actor" and kind in _KILL_KINDS:
            _want(ref if ref in ("Murderer", "Kinslayer") else "Murderer",
                  f"{kind} {did}")
        shape = _shape_of(kind, minute, end_minute)
        if (origin == "worldgen" and not ongoing and ref in _PAST_TOKENS
                and shape in _SHAME_RANK
                and (kind != "intimacy" or others)):
            cands.append((did, kind, int(minute or 0), int(end_minute or 0),
                          facts, ref, since, victim, shape, others))
    out["traits"] = traits
    if live_pair or not cands:
        return out
    cands.sort(key=lambda t: (_SHAME_RANK[t[8]], -t[2], t[0]))
    try:
        out["item"] = _item_from_graph(conn, cid, *cands[0])
    except Exception as exc:
        _log(f"secret deed {cands[0][0]} of {cid} not rebuilt: {exc}")
    return out


def _item_from_graph(conn, cid, did, kind, minute, end_minute, facts, ref,
                     since, victim, shape, others):
    """The forge's item dict, rebuilt from the deed, so profile_field and
    entry_of give what they gave at the forge."""
    nm = _q(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    names = {cid: (nm[0][0] if nm else "") or ""}
    year = int(since) if str(since or "").isdigit() else _date_of(minute).year
    item = {"id": did, "token": ref, "shape": shape, "deed": kind,
            "parties": [cid], "names": names, "victim": "",
            "victim_is_your": "", "year": year, "minute": int(minute),
            "end_year": 0, "end_minute": int(end_minute or 0),
            "married": [], "spans": {}, "cause": ""}
    if kind == "intimacy":
        oid, oname, _og = others[0]
        item["parties"] = [cid, oid]
        names[oid] = oname or ""
        day = _date_of(minute)
        item["married"] = sorted(x for x, y in ((cid, oid), (oid, cid))
                                 if _graph_wed_then(conn, x, y, day))
        if shape == "affair" and end_minute:
            item["end_year"] = _date_of(end_minute).year
    elif victim:
        vr = _q(conn, "MATCH (v:Character {id: $v}) RETURN v.name, v.gender",
                {"v": victim})
        if vr:
            item["victim"] = victim
            names[victim] = vr[0][0] or ""
            item["victim_is_your"] = _graph_kin_word(conn, cid, victim, vr[0][1])
            if shape in _KILL_KINDS:
                try:
                    cr = _q(conn, "MATCH (v:Character {id: $v}) "
                                  "RETURN coalesce(v.death_cause, '')",
                            {"v": victim})
                    item["cause"] = str(cr[0][0] or "") if cr else ""
                except Exception:
                    item["cause"] = ""
    return item


def bind_sexuality(sexuality, gender, partner_genders):
    """`sexuality`, or the least change that fits every romance partner of
    the record: their sex sets it (partners of both sexes -> Bisexual)."""
    from db import virtues as _v
    gs = [g for g in partner_genders if g]
    if not gs or all(_v.orientation_ok(sexuality, gender, g) for g in gs):
        return sexuality
    same = any(g == gender for g in gs)
    opp = any(g != gender for g in gs)
    if same and opp:
        return "Bisexual"
    return "Homosexual" if same else "Heterosexual"


# ---------------------------------------------------------------------------
# NO LONE TWO-WAY TRAIT (user, drama arcs round 7, 2026-10-20)
# ---------------------------------------------------------------------------
# The Against Nature roll (35%) and the general scandal roll (Adulterer,
# Incestuous) live in generate_character, so they also reach souls the forge's
# partner pass never sees: the households' servants and the rulers the realm
# doctors mint inside insert_into_db, and the souls written on demand in play.
# User: "what about if one can be found, and if not, a random thin character
# from the town?" So every soul holding a two-way trait ends with at least
# one deed for it:
#   * a LIVE lover edge that already is the trait's pair (an Adulterer's lover
#     while either is wed, an Incestuous one's kin lover, an Against Nature
#     one's same-sex lover) is written as that pair's deed when it has none
#     (a soul the forge left thin, or a forge without the model);
#   * else a PAST deed (an ended affair or a single night) with a fitting
#     partner, by the partner rules of assign_secret_partners / Stage S for
#     the trait: Against Nature a same-sex adult (inclined first, a
#     Heterosexual partner made Bisexual), Incestuous close kin, Adulterer the
#     ADULTERY LAW (a party wed to a third soul that day; both hold
#     Adulterer). A soul with a written sheet of the holder's own county
#     first; then a thin townsperson of the holder's settlement, else county,
#     of the right sex and within fifteen years of age. Written through the
#     one secret door (secret_store.write -> deeds.write_entries, origin
#     worldgen), the same `past` entry Stage S writes, with its plain
#     narration; no IS_LOVER, no regard edge;
#   * else the trait goes (logged with the reason).
# Every draw is on a stream seeded on the holder's id (the Stage S streams);
# the global stream is never touched. The player is never a holder here and
# never given a trait: his own wizard path is his own.

_GRAPH_ROMANCE = ("intimacy", "one_night")
_SETTLE_TYPES = ("Settlement", "Village")
THIN_MAX_GAP = 15


def _qq(conn, q, p=None):
    try:
        return _q(conn, q, p or {})
    except Exception:
        return None


def _years_on(dob, day):
    if not dob:
        return 0
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


class GraphWorld:
    """What the lone two-way pass reads of the graph, in a fixed handful of
    queries: every soul as a Stage S-shaped namespace (id, name, gender, dob,
    age, sexuality, hidden_traits, gen_dead, gen_died_on, attractions={},
    secret_partner=None, full), the parent links, the marriage years
    (marriage_spans' shape), each soul's settlement and county, the romance
    deeds and the live lover edges."""

    def __init__(self, conn, start):
        import types
        self.start = _as_date(start) or datetime.date(1066, 1, 1)
        self.souls = {}
        rows = _qq(conn,
                   "MATCH (c:Character) RETURN c.id, c.name, c.gender, c.dob, "
                   "c.sexuality, c.hidden_traits, c.visible_traits, "
                   "coalesce(c.is_placeholder, false), c.died_on, "
                   "coalesce(c.is_dead, false) ORDER BY c.id")
        if rows is None:
            rows = [list(r) + [None, False] for r in (_qq(
                conn,
                "MATCH (c:Character) RETURN c.id, c.name, c.gender, c.dob, "
                "c.sexuality, c.hidden_traits, c.visible_traits, "
                "coalesce(c.is_placeholder, false) ORDER BY c.id") or [])]
        for cid, nm, g, dob, sx, hid, vis, ph, died, dead in rows:
            dob = _as_date(dob)
            died = _as_date(died)
            vis = [t for t in (vis or []) if str(t).strip()]
            self.souls[cid] = types.SimpleNamespace(
                id=cid, name=nm or "", gender=g or "", dob=dob,
                age=_years_on(dob, self.start), sexuality=sx or "",
                hidden_traits=[t for t in (hid or []) if str(t).strip()],
                gen_dead=bool(dead) or died is not None, gen_died_on=died,
                attractions={}, secret_partner=None,
                full=(not ph) or len(vis) >= 2)
        self.parents = {}
        for p, c in (_qq(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                               "RETURN p.id, c.id ORDER BY p.id, c.id") or []):
            self.parents.setdefault(c, set()).add(p)
        self.spans = {}
        mrows = _qq(conn, "MATCH (a:Character)-[m:MARRIED_TO]->(b:Character) "
                          "RETURN a.id, b.id, m.wed ORDER BY a.id, b.id")
        if mrows is None:
            mrows = [list(r) + [None] for r in (_qq(
                conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                      "RETURN a.id, b.id ORDER BY a.id, b.id") or [])]
        wrows = _qq(conn, "MATCH (a:Character)-[:WIDOW_OF]->(b:Character) "
                          "RETURN a.id, b.id ORDER BY a.id, b.id") or []
        seen = set()
        for a, b, wed in list(mrows) + [list(r) + [None] for r in wrows]:
            key = frozenset((a, b))
            if a == b or key in seen or a not in self.souls or b not in self.souls:
                continue
            seen.add(key)
            ends = [self.souls[x].gen_died_on for x in (a, b)
                    if self.souls[x].gen_died_on]
            # A missing wedding day counts as wed from the first (the way
            # deeds.intimacy_facts reads a missing stamp): the law errs on
            # the side of adultery, never of a lawless affair.
            w = _as_date(wed) or datetime.date.min
            end = min(ends) if ends else None
            self.spans.setdefault(a, []).append((w, end, b))
            self.spans.setdefault(b, []).append((w, end, a))
        for v in self.spans.values():
            v.sort(key=lambda t: (t[0], t[2]))
        # where each soul lives: its settlement and county (CONTAINS nests;
        # LOCATED_IN does not)
        ltype, up = {}, {}
        for lid, ty in (_qq(conn, "MATCH (l:LocationNode) RETURN l.id, l.type "
                                  "ORDER BY l.id") or []):
            ltype[lid] = ty or ""
        for a, b in (_qq(conn, "MATCH (a:LocationNode)-[:CONTAINS]->"
                               "(b:LocationNode) RETURN a.id, b.id "
                               "ORDER BY a.id, b.id") or []):
            up.setdefault(b, a)
        place = {}
        for rel in ("SLEEPS_AT", "LOCATED_IN"):
            for cid, lid in (_qq(conn, f"MATCH (c:Character)-[:{rel}]->"
                                       "(l:LocationNode) RETURN c.id, l.id "
                                       "ORDER BY c.id, l.id") or []):
                place.setdefault(cid, lid)
        memo = {}

        def _climb(lid):
            if lid in memo:
                return memo[lid]
            settle = county = None
            cur, n = lid, 0
            while cur and n < 10:
                ty = ltype.get(cur, "")
                if settle is None and ty in _SETTLE_TYPES:
                    settle = cur
                if ty == "County":
                    county = cur
                    break
                cur, n = up.get(cur), n + 1
            memo[lid] = (settle, county)
            return memo[lid]
        self.settle, self.county = {}, {}
        for cid, lid in place.items():
            s, c = _climb(lid)
            self.settle[cid], self.county[cid] = s, c
        # the romance deeds
        self.deeds, self.by_soul = {}, {}
        for (did, cid, kind, ref, facts, minute, end, ongoing) in (_qq(
                conn,
                "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE d.kind IN ['intimacy', 'one_night', 'courtship_ended'] "
                "AND r.role IN ['actor', 'partner', 'other'] "
                "RETURN d.id, c.id, d.kind, coalesce(d.ref_id, ''), "
                "coalesce(d.facts, ''), coalesce(d.minute, 0), "
                "coalesce(d.end_minute, 0), coalesce(d.ongoing, false) "
                "ORDER BY d.id, c.id") or []):
            d = self.deeds.setdefault(did, {
                "kind": kind, "ref": ref or "",
                "facts": {f for f in str(facts or "").split(",") if f},
                "minute": int(minute or 0), "end": int(end or 0),
                "ongoing": bool(ongoing), "parties": []})
            if cid not in d["parties"]:
                d["parties"].append(cid)
                self.by_soul.setdefault(cid, []).append(did)
        self.lovers = {}
        for a, b in (_qq(conn, "MATCH (a:Character)-[:IS_LOVER]->(b:Character) "
                               "RETURN a.id, b.id ORDER BY a.id, b.id") or []):
            self.lovers.setdefault(a, set()).add(b)
            self.lovers.setdefault(b, set()).add(a)

    # -- reads -------------------------------------------------------------
    def kin(self, a, b):
        pa, pb = self.parents.get(a, set()), self.parents.get(b, set())
        return a in pb or b in pa or bool(pa & pb)

    def backed(self, cid, trait):
        """Does a romance deed of the record already stand behind `trait`?"""
        me = self.souls.get(cid)
        for did in self.by_soul.get(cid, ()):
            d = self.deeds[did]
            if d["kind"] not in _GRAPH_ROMANCE:
                continue
            others = [x for x in d["parties"] if x != cid]
            if not others:
                continue
            if d["ref"] == trait:
                return True
            if trait == ADULTERER:
                if "married_other" in d["facts"] and d["minute"] < 1440:
                    return True
                if d["minute"] >= 1440:
                    d0 = _date_of(d["minute"])
                    d1 = (_date_of(d["end"]) if d["end"] > d["minute"]
                          else (self.start if d["ongoing"] else d0))
                    o = others[0]
                    if _wed_during(self.spans, cid, d0, max(d0, d1), exclude=o):
                        return True     # P7: the soul's OWN marriage (8771c0e5)
            if trait == INCESTUOUS and ("kin" in d["facts"]
                                        or any(self.kin(cid, o) for o in others)):
                return True
            if trait == AGAINST_NATURE and me is not None and any(
                    self.souls.get(o) is not None
                    and self.souls[o].gender == me.gender for o in others):
                return True
        return False

    def in_scandal(self, cid):
        """Already a party to a two-way deed or a live affair: a soul is in
        one scandal here and no more (assign_secret_partners' `taken`)."""
        for did in self.by_soul.get(cid, ()):
            d = self.deeds[did]
            if d["kind"] in _GRAPH_ROMANCE and (d["ref"] in TWO_WAY or d["ongoing"]):
                return True
        return False

    def fits_live(self, cid, other, trait):
        """Is the live lover edge cid-other this trait's own pair?"""
        a, b = self.souls.get(cid), self.souls.get(other)
        if a is None or b is None or b.gen_dead:
            return False
        if trait == ADULTERER:
            return bool(wed_on(self.spans, cid, self.start, exclude=other))   # the soul's OWN marriage (8771c0e5)
        if trait == INCESTUOUS:
            return self.kin(cid, other)
        if trait == AGAINST_NATURE:
            return a.gender == b.gender
        return False

    def add_item(self, item, ongoing=False):
        self.deeds[item["id"]] = {
            "kind": "intimacy", "ref": item["token"],
            "facts": {"married_other"} if item.get("married") else set(),
            "minute": int(item["minute"]),
            "end": int(item.get("end_minute") or 0),
            "ongoing": bool(ongoing), "parties": list(item["parties"])}
        for x in item["parties"]:
            if item["id"] not in self.by_soul.setdefault(x, []):
                self.by_soul[x].append(item["id"])


def _mutual(a, b):
    from db import lovers as _lv
    return _lv.is_sexuality_compatible(a, b) and _lv.is_sexuality_compatible(b, a)


def _gap(a, b):
    return abs((a.age or 0) - (b.age or 0))


def _deal_lone(W, h, trait, blocked):
    """(item, pool) for one lone trait of `h` — pool "full" | "thin" | "kin"
    — or (None, the reason nobody fits)."""
    start = W.start
    taken = set(blocked) | {x for x in W.souls if W.in_scandal(x)}
    if not h.dob:
        return None, "the holder has no birth day on record"
    base = [p for p in W.souls.values()
            if p.id != h.id and p.id not in taken and not p.gen_dead
            and p.dob and (p.age or 0) >= ROMANCE_MIN_AGE
            and not ever_wed_to(W.spans, h.id, p.id)]
    county, settle = W.county.get(h.id), W.settle.get(h.id)

    def _near(p, where):
        if where == "settle":
            return settle is not None and W.settle.get(p.id) == settle
        return county is None or W.county.get(p.id) == county

    if trait == INCESTUOUS:
        cands = [p for p in base if W.kin(h.id, p.id) and _mutual(h, p)]
        if not cands:
            return None, "no living close kin of age and inclination"
        rng = random.Random(f"past:twoway:{INCESTUOUS}:{h.id}")
        cands.sort(key=lambda p: (_gap(h, p) > 15, _gap(h, p), p.id))
        short = cands[:4]
        rng.shuffle(short)
        it = _deal_free_first(h, short + [c for c in cands if c not in short],
                              W.spans, set(), start, INCESTUOUS, rng)
        return (it, "kin") if it else (None, "no year both kin were 16 and alive")
    if trait == AGAINST_NATURE:
        def fit(p):
            return (p.gender == h.gender
                    and not (p.sexuality or "").startswith("Asexual")
                    and not W.kin(h.id, p.id))

        def deal(pool):
            return _deal_past_same_sex(h, pool, W.spans, W.kin, set(), start,
                                       taken)
    else:
        def fit(p):
            return _mutual(h, p) and not W.kin(h.id, p.id)

        def deal(pool):
            return _deal_past_adultery(h, pool, W.spans, W.kin, _mutual, set(),
                                       start, taken)
    full = [p for p in base if p.full and fit(p) and _near(p, "county")]
    it = deal(full) if full else None
    if it:
        return it, "full"
    thin_all = [p for p in base if not p.full and fit(p)
                and _gap(h, p) <= THIN_MAX_GAP]
    tried = set()
    for where in ("settle", "county"):
        pool = [p for p in thin_all if _near(p, where) and p.id not in tried]
        tried |= {p.id for p in pool}
        if pool:
            it = deal(pool)
            if it:
                return it, "thin"
    return None, ("no soul of his sex, age and inclination nearby"
                  if trait == AGAINST_NATURE else
                  "no fitting partner in a year when either was wed")


def _law_items(W, item):
    """The trait changes `item` makes: ({cid: [traits to add]}, the partner
    made Bisexual or None). The partner takes the token; a deed while either
    was wed to a third soul gives both Adulterer (the law)."""
    h_id, p_id = item["parties"][:2]
    h, p = W.souls[h_id], W.souls[p_id]
    add = {h_id: [], p_id: []}
    if item["token"] not in p.hidden_traits:
        add[p_id].append(item["token"])
    if item.get("married"):
        for x in (h, p):
            if ADULTERER not in x.hidden_traits and ADULTERER not in add[x.id]:
                add[x.id].append(ADULTERER)
    bi = None
    if item["token"] == AGAINST_NATURE and not _inclined(p):
        bi = p_id
    return add, bi


def _write_row(conn, s):
    conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $h, "
                 "c.sexuality = $s",
                 {"c": s.id, "h": list(s.hidden_traits), "s": s.sexuality or ""})


def _append_entry(conn, cid, entry):
    """One more entry on the soul's own list, through the one door
    (secret_store.write); the list it already holds is kept."""
    from db import secret_store as _secrets
    ents = _secrets.read(conn, cid)
    if any(e.get("deed_id") == entry["deed_id"] for e in ents):
        return False
    if len(ents) >= _secrets.MAX_SECRETS:
        ents = ents[:_secrets.MAX_SECRETS - 1]
    _secrets.write(conn, cid, ents + [entry])
    return True


def live_narration(name, since, tail=""):
    """The plain first-person line of a live affair (fixed NARRATION, as
    narration() is)."""
    return f"I have lain with {name} in secret since {since}{tail}."


def settle_lone_two_way(conn, start, player_id, *, exclude=(), since_of=None,
                        on_drop=None, on_change=None):
    """THE FORGE PASS: inside insert_into_db, after every soul exists (the
    doctors' households and rulers, ensure_noble_matches' weddings, the
    wedding stamps) and after the Annals. `exclude`: souls never made a new
    partner (the lord's spouses and concubines, the opening hook's cast).
    `since_of(cid, other)`: the year a live pair began, where the forge knows
    it (secret_partner.since). `on_drop(cid, trait)` / `on_change(soul)`: the
    in-memory realm follows the graph. Never raises past one soul. Returns a
    summary dict."""
    W = GraphWorld(conn, start)
    S = {"holders": 0, "traits": 0, "backed": 0, "live": 0, "dealt": 0,
         "full": 0, "thin": 0, "kin": 0, "made_bisexual": 0,
         "law_adulterer": 0, "dropped": [], "pairs": []}
    blocked = set(exclude or ()) | ({player_id} if player_id else set())
    holders = [cid for cid, s in sorted(W.souls.items())
               if cid != player_id and not s.gen_dead
               and any(t in TWO_WAY for t in s.hidden_traits)]
    S["holders"] = len(holders)
    player = W.souls.get(player_id)
    for cid in holders:
        h = W.souls[cid]
        for trait in [t for t in TWO_WAY if t in h.hidden_traits]:
            if trait not in h.hidden_traits:
                continue          # dropped meanwhile
            S["traits"] += 1
            try:
                if W.backed(cid, trait):
                    S["backed"] += 1
                    continue
                # 1. THE LIVE PAIR ALREADY IN THE GRAPH, with no deed yet
                lov = sorted(o for o in W.lovers.get(cid, ())
                             if W.fits_live(cid, o, trait))
                if player_id in lov and not (
                        player is not None and trait in player.hidden_traits):
                    lov.remove(player_id)   # the lord's traits are his own
                if lov:
                    o = W.souls[lov[0]]
                    since = None
                    if since_of is not None:
                        try:
                            since = since_of(cid, o.id)
                        except Exception:
                            since = None
                    since = int(since or (W.start.year - 1))
                    did = _deeds._secret_deed_id(cid, {"kind": trait, "with": o.id}, 0)
                    wed = sorted(x for x, y in ((cid, o.id), (o.id, cid))
                                 if wed_on(W.spans, x, W.start, exclude=y))
                    item = {"id": did, "token": trait, "parties": [cid, o.id],
                            "married": wed,
                            "minute": _deeds.gen_deed_minute(did, since),
                            "end_minute": 0}
                    add, _bi = _law_items(W, item)
                    for x, ts in add.items():
                        if x == player_id or not ts:
                            continue
                        s = W.souls[x]
                        s.hidden_traits = s.hidden_traits + ts
                        _write_row(conn, s)
                        if on_change:
                            on_change(s)
                    for x, y in ((h, o), (o, h)):
                        if x.id == player_id:
                            continue
                        tail = _tail({"married": wed, "parties": [x.id, y.id]},
                                     x.id, W.souls) if wed else ""
                        _append_entry(conn, x.id, {
                            "text": live_narration(y.name, since, tail),
                            "kind": trait, "with": y.id, "since": str(since),
                            "deed_id": did})
                    W.add_item(item, ongoing=True)
                    S["live"] += 1
                    S["pairs"].append({"how": "live", "trait": trait,
                                       "holder": cid, "partner": o.id,
                                       "pool": "live", "married": wed})
                    _log(f"lone {trait}: {h.name}'s live lover {o.name} is the "
                         f"pair; its deed is written")
                    continue
                # 2. A PAST DEED
                item, pool = _deal_lone(W, h, trait, blocked)
                if item is None:
                    h.hidden_traits = [t for t in h.hidden_traits if t != trait]
                    _write_row(conn, h)
                    if on_drop:
                        on_drop(cid, trait)
                    S["dropped"].append((h.name, trait, pool))
                    _log(f"lone {trait} dropped from {h.name}: {pool}")
                    continue
                p = W.souls[item["parties"][1]]
                add, bi = _law_items(W, item)
                if bi:
                    _log(f"{p.name} ({p.sexuality}) is made Bisexual: "
                         f"{h.name}'s past {trait} partner")
                    p.sexuality = "Bisexual"
                    item["made_bisexual"] = p.id
                    S["made_bisexual"] += 1
                for x, ts in add.items():
                    s = W.souls[x]
                    if ts:
                        s.hidden_traits = s.hidden_traits + ts
                        if ADULTERER in ts and item["token"] != ADULTERER:
                            S["law_adulterer"] += 1
                    if ts or bi == x:
                        _write_row(conn, s)
                        if on_change:
                            on_change(s)
                for x in item["parties"]:
                    _append_entry(conn, x, entry_of(
                        item, x, narration(item, x, W.souls)))
                W.add_item(item)
                S["dealt"] += 1
                S[pool] += 1
                S["pairs"].append({"how": item["shape"], "trait": trait,
                                   "holder": cid, "partner": p.id, "pool": pool,
                                   "year": item["year"],
                                   "married": list(item.get("married") or ())})
                _wn = ", ".join(W.souls[x].name for x in item.get("married") or ())
                _log(f"lone {trait}: {item['shape']} {h.name} <-> {p.name} "
                     f"({pool}) {item['year']}"
                     f"{'-' + str(item['end_year']) if item.get('end_year') else ''}"
                     f"{' (wed then: ' + _wn + ')' if _wn else ''}")
            except Exception as exc:
                import traceback as _tb
                _tb.print_exc()
                _log(f"lone {trait} of {h.name} not settled: {exc}")
    return S


def lord_circle(conn):
    """The lord (the soul whose roles hold 'Player') and his spouses and
    concubines: never a new partner of a dealt deed, the lord never given a
    trait (his wizard choices are his own). Pure read; empty on failure."""
    out = set()
    rows = _qq(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id") or []
    for (pid,) in rows:
        out.add(pid)
        for q in ("MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) "
                  "RETURN b.id ORDER BY b.id",
                  "MATCH (b:Character)-[:CONCUBINE_OF]->(a:Character {id: $p}) "
                  "RETURN b.id ORDER BY b.id"):
            out |= {r[0] for r in (_qq(conn, q, {"p": pid}) or [])}
    return out


def ondemand_plan(conn, cid, *, gender, dob, sexuality, hidden, name=""):
    """THE ON-DEMAND DOOR (main._ondemand_context; PURE READS). A soul being
    written in play whose sheet holds a two-way trait the record does not
    back gets its past deed dealt NOW, before its secret is written, so the
    secret tells it. The deal is the forge pass's own (_deal_lone, the same
    seeded streams, dated before the world's first morning, as every forge
    deed is); nothing is written here — ondemand_apply writes the partner's
    side once the holder's sheet is written.
    -> {"items": [(trait, item, pool)], "drop": [(trait, reason)],
        "hidden": the holder's hidden traits after the deal,
        "partners": {cid: {hidden, sexuality, name, gender}}}, or None when
    there is nothing to do. Never raises."""
    two = [t for t in TWO_WAY if t in (hidden or [])]
    if not two:
        return None
    W = GraphWorld(conn, datetime.date.fromordinal(_deeds.WORLD_START_ORD))
    h = W.souls.get(cid)
    if h is None:
        return None
    h.gender = gender or h.gender
    h.dob = _as_date(dob) or h.dob
    h.age = _years_on(h.dob, W.start)
    h.sexuality = sexuality or h.sexuality
    h.hidden_traits = list(hidden or [])
    plan = {"items": [], "drop": [], "hidden": None, "partners": {}}
    blocked = lord_circle(conn)
    if cid in blocked:
        return None               # the lord's traits are his own
    for trait in two:
        if trait not in h.hidden_traits:
            continue
        if W.backed(cid, trait) or any(W.fits_live(cid, o, trait)
                                       for o in W.lovers.get(cid, ())):
            continue
        try:
            item, pool = _deal_lone(W, h, trait, blocked)
        except Exception as exc:
            item, pool = None, f"the deal failed: {exc}"
        if item is None:
            h.hidden_traits = [t for t in h.hidden_traits if t != trait]
            plan["drop"].append((trait, pool))
            _log(f"on demand: lone {trait} dropped from {name or cid}: {pool}")
            continue
        p = W.souls[item["parties"][1]]
        add, bi = _law_items(W, item)
        if bi:
            p.sexuality = "Bisexual"
            item["made_bisexual"] = p.id
        for x, ts in add.items():
            if ts:
                W.souls[x].hidden_traits = W.souls[x].hidden_traits + ts
        W.add_item(item)
        plan["items"].append((trait, item, pool))
        _log(f"on demand: lone {trait} of {name or cid}: {item['shape']} with "
             f"{p.name} ({pool}) {item['year']}")
    if not plan["items"] and not plan["drop"]:
        return None
    plan["hidden"] = list(h.hidden_traits)
    for _t, it, _p in plan["items"]:
        for x in it["parties"]:
            if x != cid:
                s = W.souls[x]
                plan["partners"][x] = {"hidden": list(s.hidden_traits),
                                       "sexuality": s.sexuality,
                                       "name": s.name, "gender": s.gender}
    return plan


def ondemand_choice(plan, current):
    """The item the soul's secret tells: a dealt romance outranks any other
    chosen past deed (choose_secrets' shame rank), else `current` stands."""
    best = current
    for _t, it, _p in (plan or {}).get("items") or ():
        if best is None or (_SHAME_RANK.get(it["shape"], 9)
                            < _SHAME_RANK.get(best.get("shape"), 9)):
            best = it
    return best


def ondemand_apply(conn, cid, plan):
    """AFTER the holder's own list is written (its entry recorded the deed):
    each partner's traits and sexuality, and its own plain sentence of the
    deed. Returns the sentences written. Never raises."""
    if not plan:
        return 0
    import types
    n = 0
    by = {}
    for x, info in (plan.get("partners") or {}).items():
        s = types.SimpleNamespace(id=x, hidden_traits=info["hidden"],
                                  sexuality=info["sexuality"],
                                  gender=info["gender"], name=info["name"])
        by[x] = s
        try:
            _write_row(conn, s)
        except Exception as exc:
            _log(f"partner {x} row not written: {exc}")
    for _t, item, _pool in plan.get("items") or ():
        for x in item["parties"]:
            if x == cid:
                continue
            try:
                if _append_entry(conn, x, entry_of(item, x,
                                                   narration(item, x, by))):
                    n += 1
            except Exception as exc:
                _log(f"partner {x}'s sentence of {item['id']} not written: {exc}")
    return n
