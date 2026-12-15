"""The Span's AUTHORED tables — every number, every fixed line and the one
prompt of plans/the-span-texts.md §B, §C, §E, §F, as data.

ONE SOURCE. span_pursuits reads everything here and defines none of it; a
builder never edits this file (Opus owns it: the user's rule that prompt text
and tuned numbers are authored, 2026-10-14). Pure data — no imports, no I/O.

Directions in `success` / `failure` / `disaster`:
  to_actor  — the TARGET's regard of the ACTOR moves (opinion of the one who
              befriended them, and so on). Applied with drama_engine._bump_edge.
  of_actor  — the ACTOR's own regard of the TARGET moves (an NPC flirting at
              the lord: the lord has no attraction edges; her edges move).
  self      — the actor's own sheet (stress, health, piety; skills by name).
Every edge delta is per beat and passes the per-pair, per-stat, per-span
EDGE_SPAN_CAP.
"""

# ---------------------------------------------------------------- bands (§B)
BAND_TRIUMPH, BAND_SUCCESS, BAND_MIXED, BAND_FAILURE, BAND_DISASTER = (
    "triumph", "success", "mixed", "failure", "disaster")
BANDS = (BAND_TRIUMPH, BAND_SUCCESS, BAND_MIXED, BAND_FAILURE, BAND_DISASTER)

# margin = p - die.  triumph >= 0.35; success >= 0; mixed >= -0.15; failure
# below that; disaster below -0.50 for RISKY pursuits only (else failure).
TRIUMPH_MARGIN = 0.35
MIXED_MARGIN = -0.15
DISASTER_MARGIN = -0.50
TRIUMPH_MULT = 1.5      # triumph = success x 1.5, rounded
MIXED_MULT = 0.4        # mixed = success x 0.4, rounded

EDGE_SPAN_CAP = 25      # net, per pair, per stat, per span (all beats, all pursuits)

# Contest regard weights (target's regard of the actor; officer_missions.contest_terms)
REGARD_WEIGHTS = {"opinion": 0.15, "trust": 0.10, "esteem": 0.10, "fear": 0.05}
# added for flirt and court only. 0.35, not 0.15 (user 11-03): at 0.15 a woman at -90 attraction
# still gave a ~38% flirt; desire must dominate the roll - at 0.35 she is 'unlikely' (~21%),
# indifference stays near even, +60 is 'all but certain'.
ATTRACTION_WEIGHT = 0.35
NO_COUNTERPART_SKILL = 8  # "diplomacy vs —": the ordinary counterpart sits at the new skill mean


def band_of(margin, risky):
    """The band for one beat. margin = p - die."""
    if margin >= TRIUMPH_MARGIN:
        return BAND_TRIUMPH
    if margin >= 0:
        return BAND_SUCCESS
    if margin >= MIXED_MARGIN:
        return BAND_MIXED
    if risky and margin < DISASTER_MARGIN:
        return BAND_DISASTER
    return BAND_FAILURE


def beat_days(days):
    """1-based span days on which beats fall (§B): day 7, 14, 21 ... and the
    last day when at least 3 days have passed since the previous beat; a span
    under 7 days has ONE beat, on its last day."""
    d = int(days or 0)
    if d <= 0:
        return []
    if d < 7:
        return [d]
    out = list(range(7, d + 1, 7))
    if d - out[-1] >= 3:
        out.append(d)
    return out


def beat_scale(days):
    """Amount multiplier for a span under 7 days (amounts x days/7, rounded,
    at least 1 where the amount is non-zero). 1.0 otherwise."""
    d = int(days or 0)
    return (d / 7.0) if 0 < d < 7 else 1.0


def scaled(amount, band, days):
    """One stat's delta for a band, before the span cap."""
    if not amount:
        return 0
    a = amount
    if band == BAND_TRIUMPH:
        a = round(amount * TRIUMPH_MULT)
    elif band == BAND_MIXED:
        a = round(amount * MIXED_MULT)
    s = beat_scale(days)
    if s != 1.0:
        v = round(a * s)
        a = v if v != 0 else (1 if a > 0 else -1)
    return int(a)


# ------------------------------------------------------------ pursuits (§B)
# who: "lord" | "npc" | "both".  skill: the actor's; vs: None (counterpart 10)
# | "target" (the target's same skill) | "lord_regard" (no skill contest; the
# target lord's regard terms only).  risky: may roll disaster.
PURSUITS = {
    "befriend": dict(who="both", skill="diplomacy", vs=None, base=0.55, risky=False,
                     attraction=False,
                     success=dict(to_actor=dict(opinion=6, trust=3)),
                     failure=dict(to_actor=dict(opinion=-2))),
    "win_favour": dict(who="both", skill="diplomacy", vs="target", base=0.45, risky=False,
                       attraction=False,
                       success=dict(to_actor=dict(opinion=8, esteem=4)),
                       failure=dict(),
                       # lord: gifts from his purse, at most this many pence a beat;
                       # an NPC: this percent of their coin a beat
                       lord_gift_pence_per_beat=240, npc_gold_pct=1),
    "flirt": dict(who="both", skill="diplomacy", vs=None, base=0.45, risky=False,
                  attraction=True,
                  success=dict(to_actor=dict(attraction=6)),
                  failure=dict(to_actor=dict(attraction=-4))),
    # An NPC flirting at the LORD: the lord has no attraction edges, so HER
    # edges toward him move; a triumph queues one live approach after the span.
    "flirt_at_lord": dict(who="npc", skill="diplomacy", vs=None, base=0.45, risky=False,
                          attraction=False,
                          success=dict(of_actor=dict(attraction=4, opinion=2)),
                          failure=dict(of_actor=dict(attraction=-3)),
                          triumph_queues_approach=True),
    "court": dict(who="npc", skill="diplomacy", vs=None, base=0.40, risky=False,
                  attraction=True,
                  success=dict(arc_advance=1), failure=dict()),
    "undermine": dict(who="both", skill="intrigue", vs="target", base=0.40, risky=True,
                      attraction=False,
                      # up to 3 of the target's acquaintances: their opinion OF THE TARGET
                      success=dict(acquaintances_of_target=dict(opinion=-5), acquaintances_max=3),
                      failure=dict(),
                      disaster=dict(deed="slander", to_actor=dict(opinion=-25, trust=-15),
                                    witnesses_told=True)),
    "train": dict(who="both", skill="martial", vs=None, base=0.40, risky=True,
                  attraction=False, exert=True,
                  success=dict(self=dict(martial=1, stress=2), skill_once_per_span=True),
                  failure=dict(self=dict(stress=2)),
                  disaster=dict(temp_trait="Wounded")),
    "study": dict(who="both", skill="learning", vs=None, base=0.40, risky=False,
                  attraction=False,
                  # +1 to learning, or to stewardship for a steward/clerk; once per span
                  success=dict(self=dict(learning=1, stress=-2), skill_once_per_span=True,
                               stewardship_for_roles=("steward", "clerk")),
                  failure=dict()),
    "devotion": dict(who="both", skill="learning", vs=None, base=0.60, risky=False,
                     attraction=False,
                     success=dict(self=dict(piety=4, stress=-6), chaplain_opinion=3,
                                  penance=True),
                     failure=dict(self=dict(piety=1))),
    "rest": dict(who="both", skill=None, vs=None, base=1.0, risky=False,
                 attraction=False,
                 success=dict(self=dict(stress=-8, health=3), bed_min=360), failure=dict()),
    "work_trade": dict(who="both", skill="stewardship", vs=None, base=0.55, risky=False,
                       attraction=False,
                       success=dict(work_trade=True, self=dict(stress=1)),
                       failure=dict(work_trade_minor=True, self=dict(stress=2))),
    # Conversion V4b (C4): a zealous soul or a cleric of a proselytizing faith seeks a soul of another
    # faith and asks them to take theirs; success = the ask is made (faith_spread.make_ask), the asked
    # soul answers in its own turn. Offered only by faith_spread (span_targets / span_ready).
    "proselytise": dict(who="npc", skill="learning", vs=None, base=0.40, risky=False,
                        attraction=False,
                        success=dict(preach=True, self=dict(piety=2)),
                        failure=dict()),
    "seek_advancement": dict(who="npc", skill="diplomacy", vs="lord_regard", base=0.50,
                             risky=False, attraction=False,
                             success=dict(petition=True, of_actor_lord=dict(opinion=2)),
                             failure=dict()),
    "petition": dict(who="npc", skill="diplomacy", vs="lord_regard", base=0.50,
                     risky=False, attraction=False,
                     success=dict(petition=True, of_actor_lord=dict(opinion=2)),
                     failure=dict()),
    "scheme": dict(who="npc", skill=None, vs=None, base=None, risky=True,
                   attraction=False, opens_thread=True),
    # ---- the lord's alone
    "feast": dict(who="lord", skill="stewardship", vs=None, base=0.60, risky=True,
                  attraction=False,
                  success=dict(league_opinion_of_lord=4, self=dict(stress=-6)),
                  failure=dict(league_opinion_of_lord=1),
                  disaster=dict(deed="brawl"),
                  # scarcity P4: the beat is a MODEST feast of db/feasts.py - its coin
                  # (feasts.TIER_COIN["modest"], this figure) and its food; the league's
                  # opinion above is scaled by the diminishing returns
                  gold_pence_per_beat=120),
    "family": dict(who="lord", skill=None, vs=None, base=0.70, risky=False,
                   attraction=False,
                   success=dict(kin_opinion_of_lord=6),
                   triumph=dict(child_skill_plus_one=True),
                   failure=dict()),
    "hold_court": dict(who="lord", skill="stewardship", vs=None, base=0.50, risky=False,
                       attraction=False,
                       success=dict(county_unrest=-3, vassals_opinion_of_lord=4,
                                    justice_cases_heard=1),
                       failure=dict()),
    "oversee_works": dict(who="lord", skill="stewardship", vs=None, base=0.45, risky=False,
                          attraction=False,
                          success=dict(work_weeks=1, self=dict(stewardship=1),
                                       skill_once_per_span=True),
                          failure=dict(),
                          triumph=dict(work_months_left=-1, once_per_span=True)),
    "drill": dict(who="lord", skill="martial", vs=None, base=0.50, risky=False,
                  attraction=False,
                  success=dict(drill_until_days=90, host_strength_pct=5),
                  failure=dict()),
    "hunt": dict(who="lord", skill="martial", vs=None, base=0.55, risky=True,
                 attraction=False, exert=True,
                 success=dict(self=dict(stress=-8), companions_opinion_of_lord=4),
                 failure=dict(),
                 disaster=dict(temp_trait="Wounded")),
    # (user 11-05) The lord lies with a spouse, lover or concubine through the days. No skill contest
    # and no regard effect: the act always 'succeeds'. What it risks is a child: ONE conception roll
    # per beat through lifecycle_engine.attempt_conception, `first` on the span's first beat and
    # `later` on every other, times `factor` (be_intimate: lifecycle_engine.WITHDRAW_CONCEPTION_FACTOR).
    # resolve_beat's baby branch reads `baby`; a conception ends the rolling for that pair.
    "try_for_baby": dict(who="lord", skill=None, vs=None, base=1.0, risky=False,
                         attraction=False, success=dict(), failure=dict(),
                         baby=dict(first=0.20, later=0.15, factor=1.0, opposite_sex=True)),
    "be_intimate": dict(who="lord", skill=None, vs=None, base=1.0, risky=False,
                        attraction=False, success=dict(), failure=dict(),
                        baby=dict(first=0.20, later=0.15, factor=1 / 6, opposite_sex=False)),
}

# What a bad result costs, in one plain sentence per LORD pursuit (fixed UI text, read from the
# PURSUITS effects above: keep each line true to its failure/disaster branch). Shown in the Span
# book BEFORE the player confirms (user 11-03: 'what does it risk?').
_NOTHING_LOST = "Nothing is lost if it goes badly but the days."
RISK_LINES = {
    "befriend": "If it goes badly, they think a little less of you.",
    "win_favour": ("The gifts are spent whether or not it takes; "
                   "if it goes badly they are simply wasted."),
    "flirt": "If it goes badly, they cool toward you a little.",
    "undermine": ("If you are caught, it is slander: they turn hard against you, "
                  "and others hear of it."),
    "feast": ("The coin and the food are spent whether or not it goes well; "
              "if it goes badly, the feast ends in a brawl."),
    "family": _NOTHING_LOST,
    "hold_court": _NOTHING_LOST,
    "oversee_works": _NOTHING_LOST,
    "work_trade": "If it goes badly, the labour wears on you for little gain.",
    "drill": _NOTHING_LOST,
    "hunt": "If it goes badly, you may be hurt in the hunt.",
    # (user 11-05) a week is not every night of it: some night of the week, as it fell
    "try_for_baby": "Nothing is lost; in time, a child may come of it.",
    "be_intimate": ("Nothing is lost; you stop short of lying together, so a child is "
                    "unlikely, though not impossible."),
    "train": "If it goes badly, you come away strained, and may be wounded.",
    "study": _NOTHING_LOST,
    "devotion": _NOTHING_LOST,
    "rest": _NOTHING_LOST,
}

# The lord's menu, in the book's order (the court pursuit is NOT his: the user,
# 2026-10-14 — the lord flirts; his courtship is live).
LORD_PURSUITS = ("befriend", "win_favour", "flirt", "undermine", "feast", "family",
                 "try_for_baby", "be_intimate", "hold_court", "oversee_works", "work_trade",
                 "drill", "hunt", "train", "study", "devotion", "rest")
# The household's menu ids (span_choice builds the menu; texts §A/§D).
NPC_PURSUITS = ("befriend", "win_favour", "flirt", "court", "undermine", "train",
                "study", "devotion", "rest", "work_trade", "seek_advancement",
                "petition", "scheme", "proselytise")
# The family each lord pursuit sits under in the book (§2 page II pills).
LORD_FAMILY = {"befriend": "People", "win_favour": "People", "flirt": "People",
               "undermine": "People", "feast": "House", "family": "House",
               "try_for_baby": "People", "be_intimate": "People",
               "hold_court": "Realm", "oversee_works": "Realm", "work_trade": "Realm",
               "drill": "Realm", "hunt": "Realm", "train": "Self", "study": "Self",
               "devotion": "Self", "rest": "Self"}
LORD_LABELS = {"befriend": "Befriend or mend", "win_favour": "Win the favour of",
               "flirt": "Flirt", "undermine": "Undermine", "feast": "Feast the household",
               "family": "Time with the family", "hold_court": "Hold court",
               "oversee_works": "Oversee the works", "work_trade": "Tend estate and trade",
               "drill": "Drill the levies", "hunt": "Hunt",
               "try_for_baby": "Try for a child with",
               "be_intimate": "Be intimate with",
               "train": "Train at arms", "study": "Study",
               "devotion": "Devotion", "rest": "Rest and mend"}
# Slots by span length (plan §2): 1 for a day to three days, 2 for a week or
# fortnight, 3 for a month or season.
def slots_for(days):
    d = int(days or 0)
    return 1 if d <= 3 else (2 if d <= 14 else 3)


# ------------------------------------------------------- the Chronicle (§C)
# (good, middling, bad) — narration, second person for the lord, third for the
# house. None = no line for that band. {t} target as the lord knows them, {a} actor.
CHRONICLE_LORD = {
    "befriend": ("You and {t} grew easier together.",
                 "{t} took your company civilly enough.",
                 "Your attentions sat ill with {t}."),
    "win_favour": ("You rose in {t}'s esteem.",
                   "{t} marked your service, and little more.",
                   "{t} was not to be won."),
    "flirt": ("{t} warmed to your attentions.",
              "{t} let your attentions pass without answer.",
              "{t} cooled toward you."),
    "feast": ("Your hall feasted, and your house was glad of it.",
              "The feasting was pleasant and soon forgotten.",
              "The feast ended in a quarrel between {a} and {t}."),
    "family": ("Your family had your company, and were glad of it.",
               "You kept your family's company.", None),
    "hold_court": ("You held court, and the county was the quieter for it.",
                   "You held court; little changed.", None),
    "oversee_works": ("Your eye on the works hurried them on.",
                      "You watched the works rise at their own pace.", None),
    "work_trade": ("Your accounts and workshops prospered through the days.",
                   "You kept the estate and its trade ticking along.",
                   "Your labour at the accounts wore on you for little return."),
    "drill": ("Your levies drilled until they moved as one.",
              "Your levies drilled.", None),
    "hunt": ("The hunt was good.", "The hunt came home with little.",
             "You were hurt in the hunt."),
    # (user 11-05) the act, never its outcome: whether a child came of it nobody knows yet
    "try_for_baby": ("You lay with {t}.", "You lay with {t}.", "You lay with {t}."),
    "be_intimate": ("You and {t} were intimate, though you stopped short of lying together.",
                    "You and {t} were intimate, though you stopped short of lying together.",
                    "You and {t} were intimate, though you stopped short of lying together."),
    "train": ("The days at arms did you good.", None, None),
    "study": ("The days at your books did you good.", None, None),
    "devotion": ("The days at prayer did you good.", None, None),
    "rest": ("The days of rest did you good.", None, None),
}
CHRONICLE_HOUSE = {
    "befriend": ("{a} spent the days winning {t}'s regard.", None, None),
    "win_favour": ("{a} spent the days winning {t}'s regard.", None, None),
    "flirt_at_lord": ("{a} sought your company through the days.", None, None),
    "court": ("{a} courted {t}.", None, None),
    "undermine_found_out": (None, None, "{a} was found sowing tales against {t}."),
    "seek_advancement": ("{a} waits on you with a petition.", None, None),
    "petition": ("{a} waits on you with a petition.", None, None),
    "proselytise": ("{a} spent the days preaching their faith to {t}.", None, None),
    "work_trade": ("{a} kept busy at their craft and accounts.", None, None),
    # When the TARGET is the lord himself the line speaks to him ("@lord"),
    # never "{t}'s" with {t} = "you" (seen on the UI bench: "winning you's regard").
    "befriend@lord": ("{a} spent the days winning your regard.", None, None),
    "win_favour@lord": ("{a} spent the days winning your regard.", None, None),
    "undermine_found_out@lord": (None, None, "{a} was found sowing tales against you."),
}
# bands -> column: triumph/success = good, mixed = middling, failure/disaster = bad
BAND_COLUMN = {BAND_TRIUMPH: 0, BAND_SUCCESS: 0, BAND_MIXED: 1,
               BAND_FAILURE: 2, BAND_DISASTER: 2}

CHRONICLE_SYS = (
    'You write the opening of a household\'s chronicle for a span of days just past, in a grounded medieval world (1066). You are given the facts of those days as the lord of the house knows them; nothing else happened. Write one paragraph of four to six plain sentences, in the past tense, speaking to the lord as "you": what he set himself to and how it went, what stirred in his house, and the weightiest news from beyond his walls. Use only the facts given: invent no event, no person and no outcome, and name people exactly as they are written. Write what a person standing there could see, hear or count; no speech, no quotation. If the days were quiet, say so plainly. Reply STRICT JSON: {"paragraph": "<the paragraph>"}'
)
CHRONICLE_CALL = dict(temperature=0.7, max_tokens=400)

# ------------------------------------------------------ the home deed roll (§E)
HOME_LAMBDA_MAX = 0.35
HOME_BASE_RATE = 0.0105
HOME_MAX_PER_NIGHT = 1
HOME_LORD_KINDS = {             # deeds toward the lord: (weight, gate)
    "gift": (0.6, "opinion_of_lord >= 50"),
    "slight": (0.6, "opinion_of_lord <= -20"),
    "chamber_theft": (0.5, "trait Thief or Greedy"),
}
HOME_PURSUIT_BIAS = 1.0         # +weight to a deed kind a household pursuit points at

# ------------------------------------------------------------- memories (§F)
# FIRST PERSON, in the owner's voice, as a soul plainly remembers it (user 11-03: "X was flirting
# with you this week and you didn't mind it ... or first person"). Every pursuit says WHAT was done
# and how the owner TOOK it - the old one line ('the lord's attentions') served befriend, favour
# and flirt alike and only on success. Names, never pronouns (the lord may be a lady).
# {a}: the actor's name, {t}: the target's, as the owner knows them. {stretch}: 'for a few days',
# 'for a week', 'for a fortnight', 'for a month', 'through the {season}' (span_pursuits).
# {season}/{year}: the span's middle day (kept for old callers). {when}: 'between 15 and 22 January 1066' - dates the model can lay against THE MOMENT (user 11-04). The OUTCOME of the span for that pair is the net of its
# beats: "good" (it landed), "mixed" (it came to nothing either way), "bad" (it went against him).
# whose: who keeps it - "target", "actor", "league", "kin", "companion".
_ANY = lambda s: {"good": s, "mixed": s, "bad": s}   # noqa: E731 - the outcome does not colour it

MEMORIES = {
    ("lord", "befriend"): ("target", {
        "good": "{a} sought my company {stretch} {when}, and I was glad of it.",
        "mixed": "{a} sought my company {stretch} {when}; it was well enough.",
        "bad": "{a} sought my company {stretch} {when}, and I could have done without it."}),
    ("lord", "win_favour"): ("target", {
        "good": "{a} courted my favour with gifts {stretch} {when}, and it won me over.",
        "mixed": "{a} courted my favour with gifts {stretch} {when}; I took them and gave little back.",
        "bad": "{a} courted my favour with gifts {stretch} {when}, and the gifts did not buy me."}),
    ("lord", "flirt"): ("target", {
        "good": "{a} was flirting with me {stretch} {when}, and I did not mind it.",
        "mixed": "{a} was flirting with me {stretch} {when}; I let it pass.",
        "bad": "{a} was flirting with me {stretch} {when}, and I did not welcome it."}),
    ("lord", "feast"): ("league", _ANY("I sat at {a}'s feast {when}.")),
    ("lord", "hunt"): ("companion", _ANY("I rode out on {a}'s hunt {when}.")),
    # (user 11-05) texts EMPTY until Opus writes them: an empty text writes no memory
    # {when}, not {stretch}: some night of that week, not every night (user 11-05)
    ("lord", "try_for_baby"): ("target", _ANY("{a} and I lay together {when}.")),
    ("lord", "be_intimate"): ("target", _ANY(
        "{a} and I were intimate {when}, though we stopped short of lying together.")),
    ("lord", "family"): ("kin", _ANY("{a} kept to the family {stretch} {when}, and spent the days with us.")),
    ("npc", "befriend"): ("target", {
        "good": "{a} sought my company {stretch} {when}, and I was glad of it.",
        "mixed": "{a} sought my company {stretch} {when}; it was well enough.",
        "bad": "{a} sought my company {stretch} {when}, and I could have done without it."}),
    ("npc", "win_favour"): ("target", {
        "good": "{a} sought my favour {stretch} {when}, and won it.",
        "mixed": "{a} sought my favour {stretch} {when}; I made no promises.",
        "bad": "{a} sought my favour {stretch} {when}, and I was not moved."}),
    ("npc", "flirt"): ("target", {
        "good": "{a} was casting glances at me {stretch} {when}, and I did not mind it.",
        "mixed": "{a} was casting glances at me {stretch} {when}; I let it pass.",
        "bad": "{a} was casting glances at me {stretch} {when}, and I did not welcome it."}),
    ("npc", "undermine_found_out"): ("target", _ANY("{a} was spreading tales against me {when}, and I know it.")),
    ("npc", "train"): ("actor", _ANY("I spent {stretch} at arms {when}.")),
    ("npc", "study"): ("actor", _ANY("I spent {stretch} at my books {when}.")),
    ("npc", "devotion"): ("actor", _ANY("I gave {stretch} to prayer {when}.")),
    ("npc", "rest"): ("actor", _ANY("I took {stretch} to rest and mend {when}.")),
    ("npc", "work_trade"): ("actor", _ANY("I kept hard at my trade and work {stretch} {when}.")),
    ("npc", "proselytise"): ("target", {
        "good": "{a} was preaching to me {stretch} {when}, and the words stayed with me.",
        "mixed": "{a} was preaching to me {stretch} {when}; I listened, and little more.",
        "bad": "{a} was preaching to me {stretch} {when}, and I would not hear it."}),
}
# Which (role, pursuit) keep a memory whatever came of it: the targeted and the any-band ones now
# all do (a cold week is remembered as surely as a warm one); "mixed" and "bad" were never written.
# undermine_found_out is written only on a disaster (the tales were found out).

# THE LORD'S OWN memory of his targeted pursuits (one per span, the first such slot): what he set
# himself to and how it went, as he saw it (the Chronicle's own outcome). {t}: the target.
LORD_SELF_MEMORIES = {
    "befriend": {
        "good": "I sought {t}'s company {stretch} {when}, and {t} was glad of it.",
        "mixed": "I sought {t}'s company {stretch} {when}; it came to little.",
        "bad": "I sought {t}'s company {stretch} {when}, and {t} would rather I had not."},
    "win_favour": {
        "good": "I courted {t}'s favour with gifts {stretch} {when}, and won it.",
        "mixed": "I courted {t}'s favour with gifts {stretch} {when}; {t} took them and gave little back.",
        "bad": "I courted {t}'s favour with gifts {stretch} {when}, and the gifts were wasted."},
    "flirt": {
        "good": "I flirted with {t} {stretch} {when}, and {t} warmed to it.",
        "mixed": "I flirted with {t} {stretch} {when}; {t} let it pass.",
        "bad": "I flirted with {t} {stretch} {when}, and {t} cooled toward me."},
    "undermine": {
        "good": "I worked against {t} {stretch} {when}, and the tales took hold.",
        "mixed": "I worked against {t} {stretch} {when}; the tales came to little.",
        "bad": "I worked against {t} {stretch} {when}, and it came to nothing.",
        # any beat of the span a disaster: the slander was found out
        "found_out": "I worked against {t} {stretch} {when}, and I was found out."},
}

# (user 11-05) the lord own memory of the baby pursuits - EMPTY until Opus writes them (an empty
# text writes no memory). {t}: the partner.
LORD_SELF_MEMORIES["try_for_baby"] = _ANY("I lay with {t} {when}.")
LORD_SELF_MEMORIES["be_intimate"] = _ANY(
    "{t} and I were intimate {when}, though we stopped short of lying together.")
LORD_SELF_MEMORIES["rest"] = _ANY("I took {stretch} to rest and mend {when}.")
LORD_SELF_MEMORIES["study"] = _ANY("I gave {stretch} to my books and reckoning {when}.")
LORD_SELF_MEMORIES["devotion"] = _ANY("I gave {stretch} to prayer and devotion {when}.")
LORD_SELF_MEMORIES["work_trade"] = {
    "good": "I tended my estate and trade {stretch} {when}, and it yielded well.",
    "mixed": "I tended my estate and trade {stretch} {when}, keeping things steady.",
    "bad": "I laboured at my estate and accounts {stretch} {when} for scant return."}
