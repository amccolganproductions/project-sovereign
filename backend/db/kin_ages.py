"""Kin ages — the one law for the ages a player picks in the wizard (2026-09-28).

In the "forge your own" family the player may set the age of every relative:
father, mother, each brother and sister, each child — and, for any preset, each
further wife and concubine. A picked age is ABSOLUTE: the forge honours it to
the year (population_engine.generate_family). This module says which drafts are
possible at all.

ONE LAW, TWO MIRRORS. The wizard greys out every stepper value that would break
these rules; its copy lives in game/src/ui/menu/kinAges.ts. The two must agree
rule for rule — a value the wizard offers and the server refuses (or the other
way round) is a bug in one of them. Change both or neither. The rules are the
plan's R1-R7 (plans/kin-ages.md) exactly as written:

  P     = the player's age.
  BROOD = {P} + every CHOSEN sibling age + P again when the twin chip is
          brother/sister. A Random (None) age is not in the brood.

  R1  No age appears more than 3 times in BROOD (the player counts): two at one
      age are twins, three triplets, four are refused. Same cap for the chosen
      child ages.
  R2  Mother chosen (M): every b in BROOD has M-45 <= b <= M-16.
  R3  Father chosen (F): every b in BROOD has b <= F-16. No upper limit on F.
  R4  Mother NOT chosen: max(BROOD) - min(BROOD) <= 29, so that SOME mother
      could have borne them all (the forge's random mother then fits R2).
  R5  Each chosen child C: 0 <= C <= P-16. A female player also C >= P-45 (her
      husband's age does not gate the child). A MARRIED male player: some wife
      whose age is known — the consort's chosen spouse.age or a chosen
      extra-wife age — has w-45 <= C <= w-16; when NONE does and the
      consort's age is Random (None), the child is hers and the forge fits
      her to it, so it joins her children under R8's Random-age span rule
      (E2, 2026-09-30: the consort's age now starts on fate in the wizard, as
      a further wife's does — `unborne_for_random_consort`). An unmarried
      male: only C <= P-16.
  R6  Consort, further wives, concubines: 16..70 (the existing bound).
  R7  Ages are whole numbers. Siblings 0..100; children and parents as above.

WHO EACH CHILD IS BY (the wizard book, plans/wizard-book.md, 2026-09-29).
`family_custom.child_parents` names, per child, None (fate) | "spouse" |
"wife:K" (the K-th FURTHER wife, 1-based) | "concubine:K" (the K-th
concubine, 1-based) | "lover". A named woman must exist: "spouse" needs a
married lord, wife:K needs K <= extra_wives, concubine:K needs K <=
concubines (the CLEANED counts, after the faith's gate). A female lord names
only "spouse" (her husband), "lover" or None. At most ONE child is the
lover's.

  R8  A child by a named woman W. Her age A is known (the consort's
      spouse.age, household.wife_ages[K-1], household.concubine_ages[K-1]):
      a chosen age C needs A-45 <= C <= A-16, and a child whose age is left
      to fate needs SOME age to fit (max(0, A-45) <= min(P-16, A-16)). Her
      age is Random: no window, but the chosen ages of ALL her children span
      at most 29 years — the forge fits her age to them. E2: a null
      spouse.age is RANDOM, on both mirrors. (Until 2026-09-30 the wizard
      committed the lord's own age for an untouched consort — D4 — and both
      mirrors read null as P; the user asked for the consort's age to start
      on fate "like the others", so the wizard now sends null for fate.)
      E3: a female lord's named husband H is honoured — a known H needs
      H-16 >= C (and some age to fit for a fate-age child); a Random husband
      is fitted older. The lord's own bounds (0 <= C <= P-16, and a woman's
      C >= P-45) still hold for every child: a named parent replaces only
      R5's "some wife could have borne it" search. D5 (a husband under 16 at
      the birth is not the father) applies to FATE-parent children only.
  R9  One womb: children who share a chosen age share a mother. They may not
      name different women; a None among them joins the named one.
  R10 The lover's child: its age is fate's (in the lover's window), so its
      child_ages entry must be None.
R5 keeps for FATE-parent children (the pool is the consort and the further
wives — concubines never take a fate child).

R1-R5 and R8-R10 (and R7 for the family) apply only when family_preset ==
"custom"; R6 applies to the household under any preset.

`check(player)` takes the raw player params dict (family_custom, household,
spouse, age, gender, marital_status, family_preset) and returns human-readable
error strings — empty means the draft is possible. It never raises on bad data;
a malformed value becomes an error line.
"""
from collections import Counter

# A woman bears between these ages (inclusive); a man sires from BEAR_MIN on.
BEAR_MIN = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
BEAR_MAX = 45
# R1: at most this many souls share one birth (triplets yes, quadruplets no).
MAX_PER_BIRTH = 3
# R4: with no mother chosen, the whole brood must fit one woman's fertile span.
MAX_BROOD_SPREAD = BEAR_MAX - BEAR_MIN  # 29
# R7: the sibling stepper's range.
SIBLING_MIN, SIBLING_MAX = 0, 100
# R6: consort / further wife / concubine.
CONSORT_MIN, CONSORT_MAX = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN, 70
# Not a rule — a data-sanity ceiling for a parent's age so an absurd request
# (a father of 5000) is refused with a sentence instead of crashing the forge's
# date arithmetic. Far above anything the wizard's steppers can produce.
PARENT_SANITY_MAX = 150

_MISSING = object()


def parse_age(v):
    """(ok, age): None / "" -> (True, None) = Random; a whole number (int, an
    integral float, or a digit string) -> (True, int); anything else ->
    (False, None). A bool is not an age."""
    if v is None or v == "":
        return True, None
    if isinstance(v, bool):
        return False, None
    if isinstance(v, int):
        return True, v
    if isinstance(v, float):
        return (True, int(v)) if v.is_integer() else (False, None)
    if isinstance(v, str):
        s = v.strip()
        if s.lstrip("-").isdigit():
            return True, int(s)
        return False, None
    return False, None


SPOUSE = "spouse"
LOVER = "lover"
_WOMAN_KINDS = ("wife", "concubine")


def parse_parent(v):
    """(ok, value) for one `child_parents` entry: None / "" -> (True, None) =
    fate; "spouse" / "lover" -> itself; "wife:K" / "concubine:K" with K a
    whole number >= 1 -> (True, "wife:K") normalised; anything else ->
    (False, None)."""
    if v is None or v == "":
        return True, None
    if not isinstance(v, str):
        return False, None
    s = v.strip().lower()
    if s == "":
        return True, None
    if s in (SPOUSE, LOVER):
        return True, s
    kind, sep, k = s.partition(":")
    if sep and kind in _WOMAN_KINDS and k.strip().isdigit() and int(k) >= 1:
        return True, f"{kind}:{int(k)}"
    return False, None


def split_parent(w):
    """("wife", K) / ("concubine", K) for a named further wife or concubine;
    (w, 0) for "spouse" / "lover"."""
    kind, sep, k = (w or "").partition(":")
    return (kind, int(k)) if sep else (w, 0)


def _parent_list(d, key, count, errors):
    """The list at d[key] as normalised parent names / None — the _age_list
    shape: missing = all fate; a wrong length or a bad entry is an error."""
    raw = (d or {}).get(key, _MISSING)
    if raw is _MISSING or raw is None:
        return [None] * count
    if not isinstance(raw, (list, tuple)):
        errors.append("The children's parents must be a list.")
        return [None] * count
    if len(raw) != count:
        errors.append(f"There must be one parent entry for each child "
                      f"({count}), not {len(raw)}.")
    out = []
    for i, v in enumerate(list(raw)[:count]):
        ok, w = parse_parent(v)
        if not ok:
            errors.append(f"Child {i + 1}'s parent must be the consort, a "
                          f"further wife, a concubine, the lover, or fate.")
            w = None
        out.append(w)
    return out + [None] * (count - len(out))


def _count(d, key):
    try:
        return max(0, int((d or {}).get(key, 0) or 0))
    except (TypeError, ValueError):
        return 0


def _age_list(d, key, count, noun, errors):
    """The list at d[key] as ints/None. Missing = all Random. A list whose
    length does not match the count, or a non-whole entry, is an error."""
    raw = (d or {}).get(key, _MISSING)
    if raw is _MISSING or raw is None:
        return [None] * count
    if not isinstance(raw, (list, tuple)):
        errors.append(f"The {noun} ages must be a list.")
        return [None] * count
    if len(raw) != count:
        errors.append(f"There must be one {noun} age for each {noun} "
                      f"({count}), not {len(raw)}.")
    out = []
    for i, v in enumerate(list(raw)[:count]):
        ok, a = parse_age(v)
        if not ok:
            errors.append(f"{noun.capitalize()} {i + 1}'s age must be a whole number.")
            a = None
        out.append(a)
    return out + [None] * (count - len(out))


def _one_age(d, key, label, errors):
    ok, a = parse_age((d or {}).get(key))
    if not ok:
        errors.append(f"{label}'s age must be a whole number.")
        return None
    return a


def _births_over_cap(ages):
    """{age: n} for every age held by more than MAX_PER_BIRTH souls."""
    return {a: n for a, n in sorted(Counter(ages).items()) if n > MAX_PER_BIRTH}


def check(player):
    """Every rule R1-R10 against one draft. Returns a list of error sentences;
    empty = the draft is possible."""
    pl = player or {}
    errors = []
    try:
        P = int(pl.get("age", 25))
    except (TypeError, ValueError):
        return ["Age must be a number."]
    gender = str(pl.get("gender") or "Male").strip().capitalize()
    marital = str(pl.get("marital_status") or "random").strip()
    preset = str(pl.get("family_preset") or "random").strip()
    spouse = pl.get("spouse") if isinstance(pl.get("spouse"), dict) else {}
    household = pl.get("household") if isinstance(pl.get("household"), dict) else {}

    # ---- R6: the household, under any preset ----
    spouse_age = _one_age(spouse, "age", "The spouse", errors)
    if spouse_age is not None and not (CONSORT_MIN <= spouse_age <= CONSORT_MAX):
        errors.append(f"The spouse's age must be between {CONSORT_MIN} and {CONSORT_MAX}.")
    wife_ages = _age_list(household, "wife_ages", _count(household, "extra_wives"),
                          "wife", errors)
    for i, w in enumerate(wife_ages):
        if w is not None and not (CONSORT_MIN <= w <= CONSORT_MAX):
            errors.append(f"Wife {i + 2}'s age must be between "
                          f"{CONSORT_MIN} and {CONSORT_MAX}.")
    conc_ages = _age_list(household, "concubine_ages", _count(household, "concubines"),
                          "concubine", errors)
    for i, k in enumerate(conc_ages):
        if k is not None and not (CONSORT_MIN <= k <= CONSORT_MAX):
            errors.append(f"Concubine {i + 1}'s age must be between "
                          f"{CONSORT_MIN} and {CONSORT_MAX}.")

    if preset != "custom":
        return errors

    fc = pl.get("family_custom") if isinstance(pl.get("family_custom"), dict) else {}
    father_age = _one_age(fc, "father_age", "Your father", errors)
    mother_age = _one_age(fc, "mother_age", "Your mother", errors)
    brother_ages = _age_list(fc, "brother_ages", _count(fc, "brothers"), "brother", errors)
    sister_ages = _age_list(fc, "sister_ages", _count(fc, "sisters"), "sister", errors)
    child_ages = _age_list(fc, "child_ages", _count(fc, "children"), "child", errors)
    twin = str(fc.get("twin") or "none").strip().lower()

    # ---- R7: the sibling range ----
    sibs = []  # (label, age) of every CHOSEN sibling
    for noun, ages in (("Brother", brother_ages), ("Sister", sister_ages)):
        for i, a in enumerate(ages):
            if a is None:
                continue
            if not (SIBLING_MIN <= a <= SIBLING_MAX):
                errors.append(f"{noun} {i + 1}'s age must be between "
                              f"{SIBLING_MIN} and {SIBLING_MAX}.")
                continue
            sibs.append((f"{noun} {i + 1}", a))

    brood = [("you", P)] + sibs
    if twin in ("brother", "sister"):
        brood.append((f"your twin {twin}", P))
    brood_ages = [a for _, a in brood]

    # ---- R1: no quadruplets among the brood ----
    for a, n in _births_over_cap(brood_ages).items():
        who = "you and your siblings" if a == P else "your siblings"
        errors.append(f"{n} of {who} are aged {a}: no more than "
                      f"{MAX_PER_BIRTH} can share one birth.")

    # ---- R2 / R4: the mother ----
    if mother_age is not None:
        if mother_age > PARENT_SANITY_MAX:
            errors.append(f"Your mother's age must be at most {PARENT_SANITY_MAX}.")
        else:
            for label, b in brood:
                if not (mother_age - BEAR_MAX <= b <= mother_age - BEAR_MIN):
                    errors.append(
                        f"A mother of {mother_age} cannot have borne {label} "
                        f"(aged {b}): she must have been {BEAR_MIN} to "
                        f"{BEAR_MAX} at the birth.")
    else:
        spread = max(brood_ages) - min(brood_ages)
        if spread > MAX_BROOD_SPREAD:
            errors.append(
                f"Your eldest and youngest siblings are {spread} years apart: "
                f"one mother bears across at most {MAX_BROOD_SPREAD} years.")

    # ---- R3: the father ----
    if father_age is not None:
        if father_age > PARENT_SANITY_MAX:
            errors.append(f"Your father's age must be at most {PARENT_SANITY_MAX}.")
        else:
            for label, b in brood:
                if b > father_age - BEAR_MIN:
                    errors.append(
                        f"A father of {father_age} cannot have sired {label} "
                        f"(aged {b}): he must have been at least {BEAR_MIN} "
                        f"at the birth.")

    # ---- who each child is by: the named parent exists; one lover; R10 ----
    parents = _parent_list(fc, "child_parents", len(child_ages), errors)
    lovers = [i for i, w in enumerate(parents) if w == LOVER]
    if len(lovers) > 1:
        errors.append(f"Only one child may be your lover's: children "
                      f"{_and_list([str(i + 1) for i in lovers])} are all named so.")
    for i, w in enumerate(parents):
        if w is None:
            continue
        label = f"Child {i + 1}"
        kind, k = split_parent(w)
        bad = None
        if gender == "Female" and w not in (SPOUSE, LOVER):
            bad = (f"{label} cannot be by a wife or a concubine: your children "
                   f"are by your husband, your lover, or left to fate.")
        elif w == SPOUSE and marital != "married":
            bad = f"{label} is named your consort's, but you have no living consort."
        elif kind == "wife" and k > len(wife_ages):
            bad = (f"{label} is named Wife {k + 1}'s, but you have "
                   f"{_n_of(len(wife_ages), 'further wife', 'further wives')}.")
        elif kind == "concubine" and k > len(conc_ages):
            bad = (f"{label} is named Concubine {k}'s, but you keep "
                   f"{_n_of(len(conc_ages), 'concubine', 'concubines')}.")
        if bad:
            errors.append(bad)
            parents[i] = None  # judged below as a fate-parent child
        elif w == LOVER and child_ages[i] is not None:
            errors.append(f"{label} is your lover's child: fate sets its age, "
                          f"so it cannot be chosen.")

    # ---- R1 (children) + R9 ----
    chosen_children = [(i, c) for i, c in enumerate(child_ages) if c is not None]
    for a, n in _births_over_cap([c for _, c in chosen_children]).items():
        errors.append(f"{n} of your children are aged {a}: no more than "
                      f"{MAX_PER_BIRTH} can share one birth.")
    eff, clashes = effective_parents(child_ages, parents)
    for a, idx in clashes:
        errors.append(f"Children {_and_list([str(i + 1) for i in idx])} share one "
                      f"birth (aged {a}) but are named to different mothers: "
                      f"children born together have one mother.")

    def _woman(w):
        """(label, age or None) of a named parent."""
        if w == SPOUSE:
            return ("your husband" if gender == "Female" else "your consort"), spouse_age
        kind, k = split_parent(w)
        if kind == "wife":
            return f"Wife {k + 1}", wife_ages[k - 1]
        return f"Concubine {k}", conc_ages[k - 1]

    # ---- R5 (fate-parent children) + R8 (named) ----
    if gender == "Male" and marital == "married":
        # The wives of KNOWN age: a chosen consort age and the chosen further
        # wives. A Random consort (None) is not among them: E2 below.
        known_wives = ([spouse_age] if spouse_age is not None else []) + \
                      [w for w in wife_ages if w is not None]
    else:
        known_wives = None
    random_womb = {}  # a Random-age named woman -> her children's chosen ages
    for i, c in chosen_children:
        label = f"Child {i + 1}"
        if c < 0:
            errors.append(f"{label}'s age cannot be below 0.")
            continue
        if c > P - BEAR_MIN:
            errors.append(f"{label} (aged {c}) is too old: you must have been "
                          f"at least {BEAR_MIN} at the birth.")
            continue
        if gender == "Female" and c < P - BEAR_MAX:
            errors.append(f"{label} (aged {c}) is too young: you could bear "
                          f"no child past {BEAR_MAX}.")
            continue
        w = eff[i]
        if w is None or w == LOVER:
            # R5 — a fate-parent child: some known wife could have borne it.
            if gender != "Female" and known_wives is not None:
                if not any(k - BEAR_MAX <= c <= k - BEAR_MIN for k in known_wives):
                    if spouse_age is None:
                        # E2: the Random consort bears it; the forge fits her
                        # (population_engine, `unborne_for_random_consort`).
                        random_womb.setdefault(SPOUSE, []).append((i, c))
                        continue
                    errors.append(f"No wife of yours could have borne {label} "
                                  f"(aged {c}): a wife bears between {BEAR_MIN} "
                                  f"and {BEAR_MAX}.")
            continue
        who, A = _woman(w)
        if A is None:
            if gender != "Female":
                random_womb.setdefault(w, []).append((i, c))
            continue  # E3: a Random husband is fitted older by the forge
        if gender == "Female":
            if c > A - BEAR_MIN:
                errors.append(f"{label} (aged {c}) could not have been sired by "
                              f"{who} (aged {A}): he must have been at least "
                              f"{BEAR_MIN} at the birth.")
        elif not (A - BEAR_MAX <= c <= A - BEAR_MIN):
            errors.append(f"{label} (aged {c}) could not have been borne by "
                          f"{who} (aged {A}): a mother bears between "
                          f"{BEAR_MIN} and {BEAR_MAX}.")
    # R8 — a Random-age woman: her children fit one fertile span.
    for w, kids in random_womb.items():
        ages = [c for _, c in kids]
        spread = max(ages) - min(ages)
        if spread > MAX_BROOD_SPREAD:
            who, _ = _woman(w)
            errors.append(f"{who[0].upper() + who[1:]}'s children are {spread} "
                          f"years apart: one mother bears across at most "
                          f"{MAX_BROOD_SPREAD} years.")
    # R8 — a fate-age child by a named parent of known age: some age must fit.
    for i, w in enumerate(parents):
        if w is None or w == LOVER or child_ages[i] is not None:
            continue
        who, A = _woman(w)
        if A is None:
            continue  # the forge fits her (or him) to the lord's window
        lo, hi = child_window(P, gender, A)
        if lo > hi:
            errors.append(f"Child {i + 1} cannot be by {who} (aged {A}): no "
                          f"age fits both {'his' if gender == 'Female' else 'her'} "
                          f"years and yours.")
    return errors


def child_window(P, gender, A):
    """(lo, hi): the ages a child of a lord aged P by a named parent aged A may
    have. A male lord's child by a woman A: max(0, A-45)..min(P-16, A-16). A
    female lord's child by her husband A: max(0, P-45)..min(P-16, A-16)."""
    if gender == "Female":
        return max(0, P - BEAR_MAX), min(P - BEAR_MIN, A - BEAR_MIN)
    return max(0, A - BEAR_MAX), min(P - BEAR_MIN, A - BEAR_MIN)


def unborne_for_random_consort(gender, spouse_age, wife_ages, child_ages, eff):
    """E2 (2026-09-30): the chosen ages of the FATE-parent children a consort
    whose age is Random (spouse_age None) must be fitted to, beyond the
    children named hers. [] when her age is known.

    A male lord: every fate-parent child that no wife of KNOWN age (the
    chosen further wives) could have borne — check() files these under the
    consort's Random-age span, and the forge fits her to them. A female lord:
    every fate-parent child — her husband is fitted old enough to have sired
    each (otherwise D5 would leave a child the wizard never flagged without a
    father). `eff` is effective_parents()'s list; the lover's child and a
    named child are not fate-parent children."""
    if spouse_age is not None:
        return []
    known = [w for w in (wife_ages or []) if w is not None]
    out = []
    for i, c in enumerate(child_ages or []):
        if c is None or (i < len(eff) and eff[i] is not None):
            continue
        if gender == "Female" or not any(k - BEAR_MAX <= c <= k - BEAR_MIN for k in known):
            out.append(c)
    return out


def effective_parents(child_ages, parents):
    """R9: (eff, clashes). eff[i] = parents[i], or — for a fate-parent child
    whose chosen age a named sibling shares — that sibling's named parent (a
    None joins the named one). clashes = [(age, [i, ...])] for each chosen
    age whose children name more than one parent."""
    eff = list(parents)
    groups = {}
    for i, c in enumerate(child_ages):
        if c is not None:
            groups.setdefault(c, []).append(i)
    clashes = []
    for a in sorted(groups):
        idx = groups[a]
        named = sorted({parents[i] for i in idx if parents[i] is not None})
        if len(named) > 1:
            clashes.append((a, [i for i in idx if parents[i] is not None]))
        elif named:
            for i in idx:
                eff[i] = named[0]
    return eff, clashes


def _and_list(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _n_of(n, one, many):
    if n == 0:
        return f"no {many}"
    return f"{n} {one if n == 1 else many}"
