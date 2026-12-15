"""Headless probe: KIN AGES — the wizard's chosen ages for every relative (2026-09-28).

In the "forge your own" family the player may pick the age of every relative
(plans/kin-ages.md). db/kin_ages.py is the law (R1-R7; the wizard's kinAges.ts
mirrors it), world_params.validate() enforces it, and
population_engine.generate_family honours every chosen age to the year.

Asserts, offline (no LLM, no world — the family builder runs in memory):
  a. Chosen ages come out exact: father, mother, brothers, sisters, children,
     further wives, concubines; `_age_on_start(dob)` equals the chosen age.
  b. Same-age siblings share one dob and each lists every other in twin_ids;
     a sibling chosen at the player's age is the player's twin (with the twin
     chip: triplets, all three knowing each other); chosen triplets allowed.
     Same-age children likewise, and share one co-parent.
  c. A random mother satisfies R2 (and a random father R3) for a chosen older
     sister, over many seeds.
  d. Every rule R1-R7 rejects its bad case through validate(), a good draft
     passes, and the clean dicts carry the new fields (D1: trimmed/padded).
  e. D9: non-custom presets, the liege's family and a courtier household
     forge EXACTLY as before — a digest of ages, dobs, relations and twins
     over fixed seeds matches the golden taken from HEAD 832db7f.
  f. A dead parent still dies after the latest birth, even beside a chosen
     newborn sibling.
  g. Who each child is by (the wizard book, plans/wizard-book.md): R8-R10,
     E1-E3 accept and refuse through validate(); child_parents and
     lover_child_known ride the clean dict; each chosen child hangs off the
     woman it names, twins share her, a concubine's child is concubine_born
     (and stands aside in worldgen's succession), concubines minted first
     still honour every chosen age, a Random-age woman (and a female lord's
     husband) is fitted; the lover's child is left to db/lover_child.py.
  h. POST /api/worlds' body (worlds_api.NewWorldBody) keeps kin_marriages and
     world_faith_mix through model_dump() into from_json; absent = defaults.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe kin_ages_probe
"""
import datetime
import hashlib
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import population_engine as pe  # noqa: E402
from db import world_params  # noqa: E402
from db import kin_ages  # noqa: E402
from db.generator import generate_character  # noqa: E402

PASS = 0
FAIL = 0
FAILED = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        print(f"FAIL {label}" + (f" -- {detail}" if detail else ""))


def age_on_start(dob):
    s = pe.START_DATE
    return s.year - dob.year - ((s.month, s.day) < (dob.month, dob.day))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def params_of(player):
    base = {"world_name": "KinAgesProbe", "player": dict(player)}
    return world_params.WorldGenParams.from_json(base)


def rejects(player):
    """The error text validate() raised, or None when it passed."""
    try:
        params_of(player)
    except ValueError as e:
        return str(e)
    return None


def forge(player, seed):
    """The wizard's path: validate the draft, then build the family exactly as
    population_engine's player path does."""
    pp = params_of(player).player
    random.seed(seed)
    realm = pe.Realm()
    realm.default_religion_id = pp.religion_id
    lord = generate_character("Probe Lord", pp.age, pp.gender, "Count",
                              is_noble=True, current_date=pe.START_DATE)
    lord.religion_id = pp.religion_id
    realm.add(lord, role="Player")
    pe.generate_family(realm, lord, is_liege_family=False,
                       preset=pp.family_preset,
                       marital_status=None if pp.marital_status == "random" else pp.marital_status,
                       custom=pp.family_custom or None,
                       spouse_custom=pp.spouse or None,
                       household=pp.household or None)
    kin = {e["char"].name: e["char"] for e in realm.characters}
    return realm, lord, kin


def twins(c):
    return set(getattr(c, "twin_ids", []) or [])


def custom_player(age=25, gender="Male", marital="single", fc=None, spouse=None,
                  household=None, religion="rel_catholic"):
    base_fc = {"father": True, "mother": True, "brothers": 0, "sisters": 0,
               "children": 0, "twin": "none"}
    base_fc.update(fc or {})
    pl = {"age": age, "gender": gender, "marital_status": marital,
          "family_preset": "custom", "family_custom": base_fc,
          "religion_id": religion}
    if spouse is not None:
        pl["spouse"] = spouse
    if household is not None:
        pl["household"] = household
    return pl


# ---------------------------------------------------------------------------
# a / b — chosen ages are exact; same-age births are twins
# ---------------------------------------------------------------------------

def check_exact_ages():
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=25, marital="married", spouse={"age": 24},
            fc={"father_age": 60, "mother_age": 50,
                "brothers": 2, "brother_ages": [30, None],
                "sisters": 2, "sister_ages": [28, 28],
                "children": 3, "child_ages": [6, 6, None]}), 4100 + seed)
        f, m = kin["Player's Father"], kin["Player's Mother"]
        b1, b2 = kin["Player's Sibling 1"], kin["Player's Sibling 2"]
        s1, s2 = kin["Player's Sibling 3"], kin["Player's Sibling 4"]
        c1, c2, c3 = (kin["Player's Child 1"], kin["Player's Child 2"],
                      kin["Player's Child 3"])
        spouse = kin["Player's Spouse"]
        want = [(f.age, 60), (m.age, 50), (b1.age, 30), (age_on_start(b1.dob), 30),
                (s1.age, 28), (s2.age, 28), (age_on_start(s1.dob), 28),
                (c1.age, 6), (c2.age, 6), (age_on_start(c1.dob), 6),
                (spouse.age, 24), (b1.gender, "Male"), (s1.gender, "Female")]
        for got, exp in want:
            if got != exp:
                bad.append((seed, got, exp))
        if s1.dob != s2.dob or s2.id not in twins(s1) or s1.id not in twins(s2):
            bad.append((seed, "sisters 28/28 are not twins"))
        if lord.id in twins(s1) or s1.id in twins(lord):
            bad.append((seed, "the lord was twinned with a sister at 28"))
        if c1.dob != c2.dob or c2.id not in twins(c1) or c1.id not in twins(c2):
            bad.append((seed, "children 6/6 are not twins"))
        if c1.gen_coparent_id != spouse.id or c2.gen_coparent_id != spouse.id:
            bad.append((seed, "the twin children do not share the wife"))
        if b2.age is None or c3.age is None:
            bad.append((seed, "a Random sibling/child was dropped"))
        # every birth in the womb sits apart, save the shared ones
        womb = [lord, b1, b2, s1, s2]
        dobs = sorted({x.dob for x in womb})
        if any((b - a).days < 60 for a, b in zip(dobs, dobs[1:])):
            bad.append((seed, "two births in the womb squeezed under 60 days",
                        [d.isoformat() for d in dobs]))
    check("a: chosen father/mother/brother/sisters/children/spouse ages are exact "
          "(20 seeds)", not bad, str(bad[:4]))
    check("b: two sisters at one age share a dob and know each other as twins",
          not any("sisters" in str(x) for x in bad))


def check_player_twin_and_triplets():
    bad = []
    for seed in range(15):
        _, lord, kin = forge(custom_player(
            age=30, fc={"brothers": 1, "brother_ages": [30], "twin": "sister",
                        "sisters": 3, "sister_ages": [22, 22, 22]}), 5200 + seed)
        b = kin["Player's Sibling 1"]
        tw = kin["Player's Twin"]
        t1, t2, t3 = (kin["Player's Sibling 2"], kin["Player's Sibling 3"],
                      kin["Player's Sibling 4"])
        if not (b.dob == lord.dob == tw.dob):
            bad.append((seed, "the brother at 30 / the twin chip did not share the lord's birth"))
        trio = [lord, b, tw]
        for x in trio:
            others = {y.id for y in trio if y is not x}
            if twins(x) != others:
                bad.append((seed, "lord's triplets do not each know the other two",
                            x.name, len(twins(x))))
        tri = [t1, t2, t3]
        if len({x.dob for x in tri}) != 1 or any(x.age != 22 for x in tri):
            bad.append((seed, "sisters 22/22/22 are not one birth at 22"))
        for x in tri:
            others = {y.id for y in tri if y is not x}
            if twins(x) != others:
                bad.append((seed, "chosen triplets do not each know the other two"))
    check("b: a brother chosen at the player's age is the player's twin; with the "
          "twin chip all three are triplets who know each other", not
          any("lord" in str(x) or "brother" in str(x) for x in bad), str(bad[:3]))
    check("b: three sisters chosen at one age are triplets", not
          any("sisters 22" in str(x) or "chosen triplets" in str(x) for x in bad),
          str(bad[:3]))


def check_random_parents_fit():
    bad = []
    for seed in range(40):
        _, lord, kin = forge(custom_player(
            age=18, fc={"sisters": 1, "sister_ages": [45]}), 6300 + seed)
        m, f = kin["Player's Mother"], kin["Player's Father"]
        s = kin["Player's Sibling 1"]
        for b in (lord.age, s.age):
            if not (m.age - 45 <= b <= m.age - 18):
                bad.append((seed, "mother", m.age, b))
            if b > f.age - 18:
                bad.append((seed, "father", f.age, b))
        if s.age != 45:
            bad.append((seed, "sister", s.age))
    check("c: a random mother satisfies R2 (and a random father R3) for a chosen "
          "sister 27 years older (40 seeds)", not bad, str(bad[:4]))


def check_household_ages():
    bad = []
    for seed in range(6):
        _, lord, kin = forge({
            "age": 40, "gender": "Male", "marital_status": "married",
            "family_preset": "random", "religion_id": "rel_sunni",
            "spouse": {"age": 38},
            "household": {"extra_wives": 2, "wife_ages": [22, None],
                          "concubines": 2, "concubine_ages": [None, 19]}},
            7400 + seed)
        if kin["Player's Spouse 2"].age != 22:
            bad.append((seed, "wife 2", kin["Player's Spouse 2"].age))
        if kin["Player's Concubine 2"].age != 19:
            bad.append((seed, "concubine 2", kin["Player's Concubine 2"].age))
        if "Player's Spouse 3" not in kin or "Player's Concubine 1" not in kin:
            bad.append((seed, "a Random wife/concubine was dropped"))
    check("a: a chosen further-wife and concubine age is exact (any preset)",
          not bad, str(bad[:4]))


def check_chosen_child_by_second_wife():
    """R5: a child only an extra wife could have borne is placed at its age
    and hangs off that wife."""
    bad = []
    for seed in range(6):
        _, lord, kin = forge(custom_player(
            age=50, marital="married", religion="rel_sunni",
            spouse={"age": 20}, household={"extra_wives": 1, "wife_ages": [45]},
            fc={"children": 1, "child_ages": [25]}), 8500 + seed)
        c = kin["Player's Child 1"]
        w2 = kin["Player's Spouse 2"]
        if c.age != 25 or c.gen_coparent_id != w2.id:
            bad.append((seed, c.age, c.gen_coparent_id == w2.id))
    check("a: a chosen child only the second wife could have borne is hers",
          not bad, str(bad[:3]))


def check_female_anchor_husband():
    """D5: a husband too young to have sired a chosen child is not its father."""
    bad = []
    for seed in range(6):
        _, lord, kin = forge(custom_player(
            age=40, gender="Female", marital="married", spouse={"age": 30},
            fc={"children": 2, "child_ages": [20, 10]}), 9600 + seed)
        h = kin["Player's Spouse"]
        c1, c2 = kin["Player's Child 1"], kin["Player's Child 2"]
        if c1.age != 20 or c1.gen_coparent_id is not None:
            bad.append((seed, "child 20 fathered by a husband of 30"))
        if c2.age != 10 or c2.gen_coparent_id != h.id:
            bad.append((seed, "child 10 lost its father"))
    check("a/D5: a female player's husband sires only a child he was 18 for",
          not bad, str(bad[:3]))


def check_dead_parent_after_newborn():
    bad = []
    late = 0  # seeds whose newborn fell inside the last 60 days (the old lo > hi case)
    for seed in range(30):
        _, lord, kin = forge(custom_player(
            age=20, fc={"father": False, "mother": False, "mother_age": 40,
                        "sisters": 1, "sister_ages": [0]}), 10700 + seed)
        s = kin["Player's Sibling 1"]
        if (pe.START_DATE - s.dob).days < 60:
            late += 1
        for par in (kin["Player's Mother"], kin["Player's Father"]):
            died = getattr(par, "gen_died_on", None)
            if not getattr(par, "gen_dead", False) or died is None:
                bad.append((seed, par.name, "not dead"))
            elif not (s.dob <= died <= pe.START_DATE):
                bad.append((seed, par.name, died.isoformat(), s.dob.isoformat()))
        if s.age != 0:
            bad.append((seed, "sister", s.age))
    check("f: a dead parent dies after a chosen newborn's birth and before the start",
          not bad, str(bad[:4]))
    check("f: the sample holds a newborn from the last 60 days", late > 0, str(late))


# ---------------------------------------------------------------------------
# d — the law, through validate()
# ---------------------------------------------------------------------------

def check_rules():
    def rej(label, player, needle=None):
        err = rejects(player)
        ok = err is not None and (needle is None or needle in err)
        check(f"d: {label} is refused", ok, repr(err))

    def acc(label, player):
        err = rejects(player)
        check(f"d: {label} passes", err is None, repr(err))

    # R1
    rej("R1 — two brothers at the player's age plus the twin chip (quadruplets)",
        custom_player(age=30, fc={"brothers": 2, "brother_ages": [30, 30],
                                  "twin": "brother"}), "share one birth")
    rej("R1 — four sisters at one age",
        custom_player(age=30, fc={"sisters": 4, "sister_ages": [25, 25, 25, 25]}),
        "share one birth")
    acc("R1 — three sisters at one age (triplets)",
        custom_player(age=30, fc={"sisters": 3, "sister_ages": [25, 25, 25]}))
    acc("R1 — two brothers at the player's age (triplets with the player)",
        custom_player(age=30, fc={"brothers": 2, "brother_ages": [30, 30]}))
    rej("R1 — four children at one age",
        custom_player(age=40, fc={"children": 4, "child_ages": [5, 5, 5, 5]}),
        "share one birth")
    # R2
    rej("R2 — a mother of 40 with a sister of 30",
        custom_player(age=20, fc={"mother_age": 40, "sisters": 1, "sister_ages": [30]}),
        "cannot have borne")
    rej("R2 — a mother of 80 with a player of 25",
        custom_player(age=25, fc={"mother_age": 80}), "cannot have borne")
    rej("R2 — a mother of 36 with a brother over 18",
        custom_player(age=18, fc={"mother_age": 36, "brothers": 1, "brother_ages": [19]}),
        "cannot have borne")
    acc("R2 — a mother of 36 with a brother of 18",
        custom_player(age=18, fc={"mother_age": 36, "brothers": 1, "brother_ages": [18]}))
    # R3
    rej("R3 — a father of 40 with a brother of 30",
        custom_player(age=20, fc={"father_age": 40, "brothers": 1, "brother_ages": [30]}),
        "cannot have sired")
    acc("R3 — a father of 100 (no upper limit)",
        custom_player(age=20, fc={"father_age": 100}))
    # R4
    rej("R4 — no mother chosen, siblings 32 years apart",
        custom_player(age=18, fc={"sisters": 1, "sister_ages": [50]}), "years apart")
    acc("R4 — no mother chosen, siblings 27 years apart",
        custom_player(age=18, fc={"sisters": 1, "sister_ages": [45]}))
    # R5
    rej("R5 — a child the player was under 18 for",
        custom_player(age=30, fc={"children": 1, "child_ages": [13]}), "too old")
    rej("R5 — a woman's child born after she was 45",
        custom_player(age=50, gender="Female", fc={"children": 1, "child_ages": [2]}),
        "too young")
    acc("R5 — a woman's child regardless of her husband's age",
        custom_player(age=40, gender="Female", marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [20]}))
    rej("R5 — a married man's child no wife could have borne",
        custom_player(age=40, marital="married", spouse={"age": 20},
                      fc={"children": 1, "child_ages": [10]}), "No wife")
    acc("R5 — ...unless a further wife could have",
        custom_player(age=40, marital="married", spouse={"age": 20},
                      religion="rel_sunni",
                      household={"extra_wives": 1, "wife_ages": [40]},
                      fc={"children": 1, "child_ages": [10]}))
    acc("R5/E2 — an unset (Random) consort is fitted to a child no known wife bore",
        custom_player(age=40, marital="married",
                      fc={"children": 1, "child_ages": [22]}))
    rej("R5/D4 — ...but a consort of 30 cannot have borne a child of 22",
        custom_player(age=40, marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [22]}), "No wife")
    acc("R5 — an unmarried man's child of any age up to P-18",
        custom_player(age=70, fc={"children": 1, "child_ages": [52]}))
    # R6
    rej("R6 — a further wife of 80",
        {"age": 40, "gender": "Male", "marital_status": "married",
         "family_preset": "random", "religion_id": "rel_sunni",
         "household": {"extra_wives": 1, "wife_ages": [80]}}, "between 18 and 70")
    rej("R6 — a concubine of 17",
        {"age": 40, "gender": "Male", "marital_status": "single",
         "family_preset": "random", "religion_id": "rel_norse",
         "household": {"concubines": 1, "concubine_ages": [17]}}, "between 18 and 70")
    # R7
    rej("R7 — a brother's age that is not a number",
        custom_player(fc={"brothers": 1, "brother_ages": ["abc"]}), "whole number")
    rej("R7 — a sister of 3.5",
        custom_player(fc={"sisters": 1, "sister_ages": [3.5]}), "whole number")
    rej("R7 — a brother of 101",
        custom_player(age=70, fc={"brothers": 1, "brother_ages": [101]}),
        "between 0 and 100")
    # a draft with no custom preset never reads the family ages
    acc("non-custom preset ignores family_custom ages",
        {"age": 25, "gender": "Male", "family_preset": "random",
         "family_custom": {"sister_ages": [99]}})

    # D1: the new fields ride the clean dicts, trimmed / padded to the counts
    pp = params_of(custom_player(
        age=25, marital="married", religion="rel_sunni",
        household={"extra_wives": 2, "wife_ages": [30],
                   "concubines": 1, "concubine_ages": [20, 21, 22]},
        fc={"father_age": 55, "brothers": 2, "brother_ages": [27],
            "sisters": 1, "sister_ages": [20, 19], "children": 0,
            "child_ages": [3]})).player
    fc, hh = pp.family_custom, pp.household
    check("d/D1: family_custom keeps father_age / mother_age",
          fc.get("father_age") == 55 and "mother_age" in fc and fc["mother_age"] is None,
          str(fc))
    check("d/D1: sibling / child age lists are padded and trimmed to the counts",
          fc.get("brother_ages") == [27, None] and fc.get("sister_ages") == [20]
          and fc.get("child_ages") == [], str(fc))
    check("d/D1: household keeps wife_ages / concubine_ages, fitted to the counts",
          hh.get("wife_ages") == [30, None] and hh.get("concubine_ages") == [20],
          str(hh))


# ---------------------------------------------------------------------------
# e — D9: every other family forges exactly as before
# ---------------------------------------------------------------------------

# sha1 of family_digest() taken with population_engine at HEAD 832db7f, before
# kin ages existed. A change here means a non-custom family no longer forges
# as it did.
# Re-pinned 2026-10-20 for the esteem-flags epic (user: fix what the suite
# turns up): adults now roll FOUR visible traits and FIVE values, so
# generate_character draws more from the global stream and every later roll
# in a seeded forge shifts. The family code paths are unchanged; the old
# value (cd788c77...) was exactly reproduced on the main checkout before the
# epic, and this one is deterministic (check "e" above).
# Re-pinned 2026-11-04 for bf1104c (user): the new one-off trait Witty joins
# the independent list and the independent pick is weighted (Lunatic and
# Possessed rarer, generator.pick_independent), so a seeded forge's later
# rolls shift. The old value was reproduced exactly with the pre-change
# generator.py + traits.json; family code paths are unchanged.
# Re-pinned 2026-11-21 for the romance floor (user: 18 everywhere): the parents' siring/bearing
# ages now roll from 18 (population_engine), so the family rolls shift. The family
# code paths are otherwise unchanged; the digest is deterministic (check "e").
# Re-pinned 2026-12-02 (BF, the motherless children): fate's one-in-ten spouse
# miss with children is now a BURIED spouse (gen_dead), so those families gain
# her, and her children's births fit her fertile years — their rolls shift.
# The 0.90 draw itself is kept; a family that never missed is unchanged.
# Re-pinned 2026-12-06 (#9 Deaf removal): removing "Deaf" from traits.json
# physical.independent (9 -> 8) shifts random.choice draws in
# generator.generate_character(); check "e" confirms determinism (d1 == d2).
GOLDEN_D9 = "5899c4972873d944f1135766c0b4878b78beb15c"


def family_digest(engine):
    h = hashlib.sha1()
    cases = []
    for preset in ("random", "both_parents_alive", "orphan",
                   "widowed_with_heir", "large_family"):
        for age, gender in ((18, "Male"), (34, "Female"), (52, "Male")):
            for marital in (None, "married", "single"):
                cases.append(dict(preset=preset, age=age, gender=gender,
                                  marital_status=marital))
    for seed_i, case in enumerate(cases):
        for rep in range(4):
            random.seed(20000 + seed_i * 10 + rep)
            _digest_one(engine, h, **case)
    # the player's household under a polygynous faith, every age left Random
    # (validate() now always writes the age lists; all-None must change nothing)
    for rep in range(12):
        random.seed(31000 + rep)
        _digest_one(engine, h, preset="random", age=40, gender="Male",
                    marital_status="married", religion="rel_sunni",
                    household={"extra_wives": 2, "concubines": 3,
                               "wife_ages": [None, None],
                               "concubine_ages": [None, None, None]})
    # the liege's family and a courtier household
    for rep in range(30):
        random.seed(32000 + rep)
        _digest_one(engine, h, preset="random", age=50, gender="Male",
                    is_liege_family=True)
        random.seed(33000 + rep)
        _digest_one(engine, h, preset="orphan", age=20 + rep, gender=("Male", "Female")[rep % 2],
                    child_cap=(0 if 20 + rep < 22 else (1 if 20 + rep < 30 else 2)))
    return h.hexdigest()


def _digest_one(engine, h, preset, age, gender, marital_status=None,
                religion="rel_catholic", household=None, is_liege_family=False,
                child_cap=None):
    realm = engine.Realm()
    realm.default_religion_id = religion
    lord = generate_character("Probe Lord", age, gender, "Count", is_noble=True,
                              current_date=engine.START_DATE)
    lord.religion_id = religion
    realm.add(lord, role="Player")
    kw = {}
    if child_cap is not None:
        kw["child_cap"] = child_cap
    engine.generate_family(realm, lord, is_liege_family=is_liege_family,
                           preset=preset, marital_status=marital_status,
                           household=household, **kw)
    names = {e["char"].id: e["char"].name for e in realm.characters}
    for e in realm.characters:
        c = e["char"]
        died = getattr(c, "gen_died_on", None)
        row = (e["relation"], e["role"], c.name, c.age, c.dob.isoformat(),
               c.gender, sorted(names.get(t, "?") for t in (getattr(c, "twin_ids", []) or [])),
               names.get(getattr(c, "gen_coparent_id", None)),
               bool(getattr(c, "gen_dead", False)),
               died.isoformat() if died else None)
        h.update(repr(row).encode())


def check_d9():
    d1 = family_digest(pe)
    d2 = family_digest(pe)
    check("e: the D9 digest is deterministic", d1 == d2)
    if GOLDEN_D9 == "__FILL__":
        print(f"GOLDEN_D9 candidate: {d1}")
        check("e: the D9 golden is recorded", False, d1)
        return
    check("e/D9: non-custom presets, the liege's family and courtier households "
          "forge exactly as pinned (esteem-flags, 10-20)", d1 == GOLDEN_D9,
          d1)


# ---------------------------------------------------------------------------
# g — who each child is by (the wizard book, plans/wizard-book.md: R8-R10,
#     E1-E6): the law through validate(), then the forge's plumbing
# ---------------------------------------------------------------------------

def check_parent_rules():
    def rej(label, player, needle=None):
        err = rejects(player)
        ok = err is not None and (needle is None or needle in err)
        check(f"g: {label} is refused", ok, repr(err))

    def acc(label, player):
        err = rejects(player)
        check(f"g: {label} passes", err is None, repr(err))

    sunni = dict(religion="rel_sunni", marital="married")
    # R8 — a named woman of known age
    acc("R8 — a child of 10 by a consort of 30",
        custom_player(age=40, marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [10], "child_parents": ["spouse"]}))
    rej("R8 — a child of 15 by a consort of 30",
        custom_player(age=40, marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [15], "child_parents": ["spouse"]}),
        "could not have been borne by your consort")
    acc("R8 — a child of 25 by a second wife of 45",
        custom_player(age=50, spouse={"age": 20}, household={"extra_wives": 1, "wife_ages": [45]},
                      fc={"children": 1, "child_ages": [25], "child_parents": ["wife:1"]}, **sunni))
    rej("R8 — ...but not named the consort's (20)",
        custom_player(age=50, spouse={"age": 20}, household={"extra_wives": 1, "wife_ages": [45]},
                      fc={"children": 1, "child_ages": [25], "child_parents": ["spouse"]}, **sunni),
        "could not have been borne")
    rej("R8 — a child of 10 by a concubine of 20",
        custom_player(age=40, religion="rel_norse", household={"concubines": 1, "concubine_ages": [20]},
                      fc={"children": 1, "child_ages": [10], "child_parents": ["concubine:1"]}),
        "Concubine 1 (aged 20)")
    acc("R8 — a child of 3 by a concubine of 22",
        custom_player(age=40, religion="rel_norse", household={"concubines": 1, "concubine_ages": [22]},
                      fc={"children": 1, "child_ages": [3], "child_parents": ["concubine:1"]}))
    # R8 — a Random-age woman: her children span at most 29 years
    rej("R8 — a Random-age concubine's children 34 years apart",
        custom_player(age=60, religion="rel_norse", household={"concubines": 1},
                      fc={"children": 2, "child_ages": [1, 35],
                          "child_parents": ["concubine:1", "concubine:1"]}), "years apart")
    acc("R8 — a Random-age concubine's children 25 years apart",
        custom_player(age=60, religion="rel_norse", household={"concubines": 1},
                      fc={"children": 2, "child_ages": [5, 30],
                          "child_parents": ["concubine:1", "concubine:1"]}))
    # R8 — a fate-age child by a known woman: some age must fit
    rej("R8 — a fate-age child by a concubine of 60 for a lord of 20",
        custom_player(age=20, religion="rel_norse", household={"concubines": 1, "concubine_ages": [60]},
                      fc={"children": 1, "child_ages": [None], "child_parents": ["concubine:1"]}),
        "no age fits")
    # a named woman must exist (the CLEANED counts)
    rej("R8 — a child named a second further wife's when there is one",
        custom_player(age=40, spouse={"age": 38}, household={"extra_wives": 1},
                      fc={"children": 1, "child_parents": ["wife:2"]}, **sunni), "Wife 3's")
    rej("R8 — a child named a concubine's when there is none",
        custom_player(age=40, fc={"children": 1, "child_parents": ["concubine:1"]}),
        "keep no concubines")
    rej("R8 — a child named the consort's by an unwed lord",
        custom_player(age=40, fc={"children": 1, "child_parents": ["spouse"]}),
        "no living consort")
    rej("R8 — a female lord naming a concubine",
        custom_player(age=40, gender="Female", religion="rel_norse",
                      household={"concubines": 1},
                      fc={"children": 1, "child_parents": ["concubine:1"]}),
        "cannot be by a wife or a concubine")
    acc("R8 — a legacy family_custom concubine count (folded into the household) may be named",
        custom_player(age=40, religion="rel_norse",
                      fc={"concubines": 1, "children": 1, "child_ages": [5],
                          "child_parents": ["concubine:1"]}))
    # R9 — one womb
    rej("R9 — twins named to the consort and a second wife",
        custom_player(age=40, spouse={"age": 38}, household={"extra_wives": 1, "wife_ages": [36]},
                      fc={"children": 2, "child_ages": [5, 5],
                          "child_parents": ["spouse", "wife:1"]}, **sunni),
        "different mothers")
    acc("R9 — twins, one named the consort's and one left to fate",
        custom_player(age=40, marital="married", spouse={"age": 38},
                      fc={"children": 2, "child_ages": [5, 5],
                          "child_parents": ["spouse", None]}))
    # R10 — the lover's child
    rej("R10 — the lover's child with a chosen age",
        custom_player(age=40, fc={"children": 1, "child_ages": [5], "child_parents": ["lover"]}),
        "fate sets its age")
    rej("R10 — two lover's children",
        custom_player(age=40, fc={"children": 2, "child_parents": ["lover", "lover"]}),
        "Only one child")
    acc("R10 — one lover's child, its age left to fate",
        custom_player(age=40, fc={"children": 2, "child_ages": [10, None],
                                  "child_parents": [None, "lover"],
                                  "lover_child_known": "secret"}))
    # E2 — a null consort age is Random on the server (the fit rule)
    acc("E2 — a child of 5 by an unset consort (fitted) for a lord of 60",
        custom_player(age=60, marital="married",
                      fc={"children": 1, "child_ages": [5], "child_parents": ["spouse"]}))
    # E2 (2026-09-30): the wizard's consort age starts on fate, so an unset
    # consort is Random for FATE-parent children too (D4 read her as P).
    acc("E2 — ...and a fate-parent child of 5 (the Random consort bears it)",
        custom_player(age=60, marital="married", fc={"children": 1, "child_ages": [5]}))
    rej("E2 — an unset consort's unborne fate-parent children 40 years apart",
        custom_player(age=60, marital="married", fc={"children": 2, "child_ages": [0, 40]}),
        "years apart")
    acc("E2 — ...unless a chosen further wife could have borne one of them",
        custom_player(age=60, marital="married", religion="rel_sunni",
                      household={"extra_wives": 1, "wife_ages": [58]},
                      fc={"children": 2, "child_ages": [0, 40]}))
    rej("E2 — an unset consort's named child and an unborne one 35 years apart",
        custom_player(age=60, marital="married",
                      fc={"children": 2, "child_ages": [2, 37], "child_parents": ["spouse", None]}),
        "years apart")
    rej("E2 — an unset consort's children 40 years apart",
        custom_player(age=60, marital="married",
                      fc={"children": 2, "child_ages": [0, 40],
                          "child_parents": ["spouse", "spouse"]}), "years apart")
    # E3 — a female lord's named husband
    rej("E3 — a female lord's child of 20 by her named husband of 30",
        custom_player(age=40, gender="Female", marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [20], "child_parents": ["spouse"]}),
        "could not have been sired")
    acc("E3 — ...a child of 10 by him",
        custom_player(age=40, gender="Female", marital="married", spouse={"age": 30},
                      fc={"children": 1, "child_ages": [10], "child_parents": ["spouse"]}))
    acc("E3 — a child of 20 by an unset husband (fitted older)",
        custom_player(age=40, gender="Female", marital="married",
                      fc={"children": 1, "child_ages": [20], "child_parents": ["spouse"]}))
    # shape
    rej("E1 — a parent entry that is no woman",
        custom_player(age=40, fc={"children": 1, "child_parents": ["the miller"]}), "child 1's parent")
    rej("E1 — lover_child_known outside public / secret",
        custom_player(age=40, fc={"children": 1, "child_parents": ["lover"],
                                  "lover_child_known": "whispered"}), "lover_child_known")

    # E1 — carried through the whitelist, trimmed / padded, normalised
    pp = params_of(custom_player(
        age=40, spouse={"age": 38}, household={"extra_wives": 1},
        fc={"children": 3, "child_parents": ["Wife:1", "lover"],
            "lover_child_known": "Public"}, **sunni)).player
    fc = pp.family_custom
    check("g/E1: child_parents rides the clean dict, padded and normalised",
          fc.get("child_parents") == ["wife:1", "lover", None], str(fc))
    check("g/E1: lover_child_known rides the clean dict",
          fc.get("lover_child_known") == "public", str(fc))
    fc = params_of(custom_player(age=40, fc={"children": 1, "child_parents": [None, "lover"]})).player.family_custom
    check("g/E1: a child_parents list longer than the children is trimmed",
          fc.get("child_parents") == [None] and fc.get("lover_child_known") is None, str(fc))


def check_parent_plumbing():
    """The forge: each chosen child hangs off the woman it names; twins share;
    a concubine's child is concubine_born; a Random-age woman is fitted."""
    bad = []
    for seed in range(12):
        _, lord, kin = forge(custom_player(
            age=45, marital="married", religion="rel_sunni", spouse={"age": 40},
            household={"extra_wives": 1, "wife_ages": [None], "concubines": 1,
                       "concubine_ages": [None]},
            fc={"children": 5, "child_ages": [10, 10, 3, None, 6],
                "child_parents": ["wife:1", None, "spouse", "concubine:1", "concubine:1"]}),
            12800 + seed)
        sp, w2 = kin["Player's Spouse"], kin["Player's Spouse 2"]
        k1 = kin["Player's Concubine 1"]
        c = [kin[f"Player's Child {i}"] for i in range(1, 6)]
        if [x.age for x in (c[0], c[1], c[2], c[4])] != [10, 10, 3, 6]:
            bad.append((seed, "a chosen age moved", [x.age for x in c]))
        if c[0].gen_coparent_id != w2.id or c[1].gen_coparent_id != w2.id:
            bad.append((seed, "the twins by wife 2 do not both hang off her"))
        if c[0].dob != c[1].dob or c[1].id not in twins(c[0]):
            bad.append((seed, "the twins by wife 2 are not one birth"))
        if c[2].gen_coparent_id != sp.id:
            bad.append((seed, "the child by the consort is not hers"))
        for x in (c[3], c[4]):
            if x.gen_coparent_id != k1.id:
                bad.append((seed, "a child by the concubine is not hers", x.name))
            if getattr(x, "gen_birth_status", "legitimate") != "concubine_born":
                bad.append((seed, "a concubine's child is not concubine_born", x.name))
            if not (max(0, k1.age - 45) <= x.age <= min(lord.age - 18, k1.age - 18)):
                bad.append((seed, "a child outside its concubine's window", k1.age, x.age))
        for x in c[:3]:
            if getattr(x, "gen_birth_status", "legitimate") != "legitimate":
                bad.append((seed, "a wife's child is marked", x.name))
        if not (10 + 18 <= w2.age <= 10 + 45):
            bad.append((seed, "the Random-age wife 2 was not fitted to her twins", w2.age))
    check("g: every chosen child hangs off the woman it names; twins share her; a "
          "concubine's child is concubine_born (12 seeds)", not bad, str(bad[:4]))

    # concubine-first: every chosen age honoured, a Random concubine fitted,
    # the fate twin joins the named birth (R9) and takes her mark too
    bad = []
    for seed in range(12):
        _, lord, kin = forge(custom_player(
            age=30, religion="rel_norse",
            household={"concubines": 2, "concubine_ages": [None, 30]},
            fc={"brothers": 1, "brother_ages": [27], "children": 3,
                "child_ages": [12, 12, 4],
                "child_parents": ["concubine:1", None, "concubine:2"]}), 13900 + seed)
        k1, k2 = kin["Player's Concubine 1"], kin["Player's Concubine 2"]
        c1, c2, c3 = (kin["Player's Child 1"], kin["Player's Child 2"],
                      kin["Player's Child 3"])
        if (c1.age, c2.age, c3.age, kin["Player's Sibling 1"].age, k2.age) != (12, 12, 4, 27, 30):
            bad.append((seed, "a chosen age moved", c1.age, c2.age, c3.age, k2.age))
        if c1.gen_coparent_id != k1.id or c2.gen_coparent_id != k1.id or c3.gen_coparent_id != k2.id:
            bad.append((seed, "a child does not hang off its concubine"))
        if any(getattr(x, "gen_birth_status", None) != "concubine_born" for x in (c1, c2, c3)):
            bad.append((seed, "a concubine's child is not concubine_born"))
        if not (12 + 18 <= k1.age <= 12 + 45):
            bad.append((seed, "the Random-age concubine was not fitted", k1.age))
    check("g: concubines minted first honour every chosen age, fit a Random-age "
          "concubine, and mark her twins (12 seeds)", not bad, str(bad[:4]))

    # E2 — an unset consort fitted to her named children
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=50, marital="married",
            fc={"children": 2, "child_ages": [30, 8], "child_parents": ["spouse", "spouse"]}),
            14100 + seed)
        sp = kin["Player's Spouse"]
        if not (46 <= sp.age <= 53):
            bad.append((seed, "consort not fitted to children 30 and 8", sp.age))
        if any(kin[f"Player's Child {i}"].gen_coparent_id != sp.id for i in (1, 2)):
            bad.append((seed, "a child by the consort is not hers"))
    check("g/E2: an unset consort's age is fitted to her named children (20 seeds)",
          not bad, str(bad[:4]))

    # E3 — a female lord's named husband, Random age: fitted older, and his
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=40, gender="Female", marital="married",
            fc={"children": 2, "child_ages": [20, None], "child_parents": ["spouse", "spouse"]}),
            14300 + seed)
        h = kin["Player's Spouse"]
        c1, c2 = kin["Player's Child 1"], kin["Player's Child 2"]
        if h.age < 36 or c1.gen_coparent_id != h.id or c2.gen_coparent_id != h.id:
            bad.append((seed, h.age, c1.gen_coparent_id == h.id, c2.gen_coparent_id == h.id))
        if not (0 <= c2.age <= min(24, h.age - 18)):
            bad.append((seed, "fate-age child outside both parents' window", c2.age))
    check("g/E3: a female lord's named husband is fitted to her child and fathers it "
          "(20 seeds)", not bad, str(bad[:4]))

    # the lover's child is not minted by generate_family (db/lover_child.py adds it)
    _, lord, kin = forge(custom_player(
        age=40, fc={"children": 2, "child_parents": [None, "lover"]}), 14500)
    check("g: generate_family does not mint the lover's child",
          "Player's Child 1" in kin and "Player's Child 2" not in kin, str(sorted(kin)))

    # E4 — worldgen's in-memory succession reads the forged birth status
    realm, lord, kin = forge(custom_player(
        age=45, religion="rel_norse", household={"concubines": 1, "concubine_ages": [44]},
        fc={"children": 2, "child_ages": [20, 10], "child_parents": ["concubine:1", None]}),
        14600)
    c1, c2 = kin["Player's Child 1"], kin["Player's Child 2"]
    cath = pe.calculate_line_of_succession(realm, lord.id, "Agnatic-Cognatic Primogeniture")
    norse = pe.calculate_line_of_succession(
        realm, lord.id, "Agnatic-Cognatic Primogeniture (concubine-born inherit)")
    check("g/E4: the concubine-born child stands aside in worldgen's succession, "
          "and inherits under a concubine-born law",
          c1.id not in cath and c2.id in cath and c1.id in norse, f"{cath} {norse}")


def check_random_consort():
    """i — THE CONSORT'S AGE STARTS ON FATE (user, 2026-09-30: "can you have
    it start on random like the others?"): the wizard sends spouse.age null
    for fate, and the forge rolls her a legal age — inside the window of the
    children she must have borne — while a set age is forged to the year."""
    def legal(a):
        return kin_ages.CONSORT_MIN <= a <= kin_ages.CONSORT_MAX

    # No children: rolled about the lord's age, custom and preset alike.
    bad = []
    for seed in range(20):
        for pl in (custom_player(age=30, marital="married", spouse={"first_name": "", "age": None}),
                   {"age": 30, "gender": "Male", "marital_status": "married",
                    "family_preset": "both_parents_alive", "religion_id": "rel_catholic",
                    "spouse": {"first_name": "", "age": None}}):
            _, lord, kin = forge(pl, 16000 + seed)
            sp = kin["Player's Spouse"]
            if not (legal(sp.age) and 25 <= sp.age <= 35):
                bad.append((seed, pl["family_preset"], sp.age))
    check("i: a null consort age is rolled, legal and about the lord's (custom and "
          "preset, 20 seeds)", not bad, str(bad[:4]))
    ages = {forge(custom_player(age=30, marital="married", spouse={"age": None}), 16100 + s)[2]
            ["Player's Spouse"].age for s in range(20)}
    check("i: fate's consort age varies (it is rolled, not the lord's age)", len(ages) > 1, str(ages))

    # A set age is forged to the year (custom and preset).
    bad = []
    for seed in range(10):
        for pl in (custom_player(age=30, marital="married", spouse={"age": 19}),
                   {"age": 30, "gender": "Male", "marital_status": "married",
                    "family_preset": "large_family", "religion_id": "rel_catholic",
                    "spouse": {"age": 19}}):
            sp = forge(pl, 16200 + seed)[2]["Player's Spouse"]
            if sp.age != 19:
                bad.append((seed, pl["family_preset"], sp.age))
    check("i: a set consort age is forged unchanged (custom and preset, 10 seeds)",
          not bad, str(bad[:4]))

    # A fate-parent child only the Random consort could have borne: she is
    # fitted to it and bears it.
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=60, marital="married", fc={"children": 2, "child_ages": [5, 20]}), 16300 + seed)
        sp = kin["Player's Spouse"]
        if not (legal(sp.age) and 36 <= sp.age <= 50):
            bad.append((seed, "consort not fitted to children 5 and 20", sp.age))
        for i in (1, 2):
            if kin[f"Player's Child {i}"].gen_coparent_id != sp.id:
                bad.append((seed, f"child {i} not the consort's"))
    check("i: a Random consort is fitted to the fate-parent children only she could "
          "bear, and bears them (20 seeds)", not bad, str(bad[:4]))

    # ...and with a child NAMED hers too.
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=50, marital="married",
            fc={"children": 2, "child_ages": [30, 8], "child_parents": ["spouse", None]}),
            16400 + seed)
        sp = kin["Player's Spouse"]
        if not (legal(sp.age) and 46 <= sp.age <= 53):
            bad.append((seed, sp.age))
        if any(kin[f"Player's Child {i}"].gen_coparent_id != sp.id for i in (1, 2)):
            bad.append((seed, "a child is not the consort's"))
    check("i: a Random consort with a child named hers and a fate-parent child: "
          "fitted to both (20 seeds)", not bad, str(bad[:4]))

    # A female lord's Random husband is fitted old enough to father her
    # fate-parent child (D5 would otherwise leave it fatherless).
    bad = []
    for seed in range(20):
        _, lord, kin = forge(custom_player(
            age=40, gender="Female", marital="married",
            fc={"children": 1, "child_ages": [22]}), 16500 + seed)
        h = kin["Player's Spouse"]
        if not (legal(h.age) and h.age >= 40) or kin["Player's Child 1"].gen_coparent_id != h.id:
            bad.append((seed, h.age))
    check("i: a female lord's Random husband is fitted to father her fate-parent "
          "child (20 seeds)", not bad, str(bad[:4]))


def check_custom_unnamed_unchanged():
    """A custom family that names no parent forges byte-identically whether
    child_parents is absent or all None."""
    def digest(parents):
        h = hashlib.sha1()
        for seed in range(10):
            fc = {"brothers": 1, "sisters": 1, "children": 4,
                  "child_ages": [12, None, 12, None]}
            if parents is not None:
                fc["child_parents"] = parents
            realm, lord, kin = forge(custom_player(
                age=40, marital="married", religion="rel_sunni", spouse={"age": 38},
                household={"extra_wives": 1, "concubines": 2}, fc=fc), 15000 + seed)
            for e in realm.characters:
                c = e["char"]
                h.update(repr((e["relation"], c.name, c.age, c.dob.isoformat(),
                               getattr(c, "gen_coparent_id", None) and
                               next(x.name for x in kin.values()
                                    if x.id == c.gen_coparent_id))).encode())
        return h.hexdigest()
    check("g: a custom family naming no parent forges as with no child_parents at all",
          digest(None) == digest([None, None, None, None]))


def check_rule_module_standalone():
    # kin_ages.check on a raw dict: length mismatches are errors (B7), and a
    # non-custom draft only sees R6.
    errs = kin_ages.check({"age": 25, "gender": "Male", "family_preset": "custom",
                           "family_custom": {"brothers": 2, "brother_ages": [30]}})
    check("d/B7: kin_ages.check refuses an age list whose length is not the count",
          any("one brother age" in e for e in errs), str(errs))
    errs = kin_ages.check({"age": 25, "gender": "Male", "family_preset": "random",
                           "family_custom": {"mother_age": 99}})
    check("d: kin_ages.check applies no family rule outside the custom preset",
          errs == [], str(errs))


def check_new_world_body():
    # The wizard book's integration test (2026-09-29): POST /api/worlds parses
    # into worlds_api.NewWorldBody, and pydantic's model_dump() DROPS every key
    # the body does not declare, so the Seal's "Kin married at the start" and
    # the Faith page's world mix never reached from_json. Both must survive.
    import worlds_api  # backend/ is on sys.path; fastapi + pydantic only
    payload = {"world_name": "KinAgesProbe", "kin_marriages": False,
               "world_faith_mix": "balanced"}
    p = world_params.WorldGenParams.from_json(
        worlds_api.NewWorldBody(**payload).model_dump())
    check("h: NewWorldBody carries kin_marriages=False through model_dump",
          p.kin_marriages is False, repr(p.kin_marriages))
    check("h: NewWorldBody carries world_faith_mix='balanced' through model_dump",
          p.world_faith_mix == "balanced", repr(p.world_faith_mix))
    p = world_params.WorldGenParams.from_json(
        worlds_api.NewWorldBody(world_name="KinAgesProbe").model_dump())
    d = world_params.WorldGenParams()
    check("h: an absent kin_marriages / world_faith_mix keeps today's defaults",
          p.kin_marriages == d.kin_marriages is True
          and p.world_faith_mix == d.world_faith_mix == "historical",
          f"{p.kin_marriages!r} {p.world_faith_mix!r}")


def main():
    check_new_world_body()
    check_rules()
    check_rule_module_standalone()
    check_exact_ages()
    check_player_twin_and_triplets()
    check_random_parents_fit()
    check_household_ages()
    check_chosen_child_by_second_wife()
    check_female_anchor_husband()
    check_dead_parent_after_newborn()
    check_no_motherless_children()
    check_no_secrets_param()
    check_parent_rules()
    check_parent_plumbing()
    check_random_consort()
    check_custom_unnamed_unchanged()
    check_d9()
    print()
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    print(f"{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


def check_no_motherless_children():
    """BF 12-02 (player: "He doesn't have a mother?"): fate's family never
    leaves a child without a co-parent — the one-in-ten spouse miss is now a
    BURIED spouse (gen_dead), never an absent one."""
    bad = []
    for seed in range(60):
        g = "Male" if seed % 2 else "Female"
        realm, lord, kin = forge({"age": 30 + seed % 30, "gender": g,
                                  "family_preset": "random",
                                  "marital_status": "random"}, 7100 + seed)
        for e in realm.characters:
            c = e["char"]
            if hasattr(c, "gen_coparent_id") and c.gen_coparent_id is None:
                bad.append((seed, c.name))
    check("BF: no fate-dealt child lacks a co-parent, living or dead (60 seeds)",
          not bad, str(bad[:4]))


def check_no_secrets_param():
    """BF 12-02: "None" in Buried truths — accepted alone, refused with picks."""
    pl = {"age": 30, "gender": "Male", "no_secrets": True}
    check("BF: no_secrets alone validates", rejects(pl) is None, str(rejects(pl)))
    check("BF: ...and reaches PlayerParams", params_of(pl).player.no_secrets is True)
    pl2 = dict(pl, hidden_traits=["Adulterer"])
    check("BF: no_secrets with picked secrets is refused", rejects(pl2) is not None)


if __name__ == "__main__":
    main()
