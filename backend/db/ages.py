"""The ages the mechanics turn on — ONE place.

Before this module the thresholds were scattered and disagreed: the portrait
lane said an infant was under 3, the memory writer under 5, the trait roller
gated at 13, the challenge referee at 15, the council at 16. A newborn was
rolled three traits, three goals and a mischief secret, walked the halls,
took idle turns and was dealt a parley card.

INFANT_AGE is the one that was missing: below it a soul is a babe in arms —
no personality, no soul sheet, no goals or secret, no idle turns, no place in
the castle pass or the parley roster, and a cradle instead of a figure. On
the day they turn INFANT_AGE the lifecycle pass levels them up into a child
(traits rolled, sheet written, re-dressed, repainted).

The older thresholds are recorded here as names so new code reaches for a
name instead of a number; changing one of them is a design decision, not a
tidy-up.
"""

# A babe in arms until this birthday. The user's rule (2026-09-02): "remove
# them from the idle engine list and dialogue list until they are 2 ... they
# shouldn't get personality traits until they hit 2."
INFANT_AGE = 2

# Under this a soul has no long-term memories of their own and no day to be
# remembered by (population_engine.memory_when_of refuses a date). Kept
# above INFANT_AGE on purpose: a child of three has a nature and no memory.
NO_MEMORY_AGE = 5

# A castle keeps a NURSEMAID while its household holds a child under this age
# (the user's line, 2026-09-29): household_generator.ensure_nursemaids turns a
# chambermaid into one, and schedule_model sends her after the children.
NURSE_AGE = 7

# The trait roller's child/adult line and the enrichment prompt's.
CHILD_AGE = 13

# Hidden traits, council seats, knights, non-romantic drama casting. NOT
# romance or marriage: that is ROMANCE_MIN.
ADULT_AGE = 16

# The floor for every romantic or marital bond, in every edition (user,
# 2026-11-21: 18 everywhere, local play included): weddings (and the day a
# promised child is wed), lovers, intimacy, attraction, flirting, courtship,
# seduction, concubines, consorts, conception, bearing and siring children,
# and a marriage offer answered by the soul's own mouth (under it a GUARDIAN
# answers - db/contracts). Council seats, squires and the rest of the adult
# line stay on ADULT_AGE.
ROMANCE_MIN = 18


def is_infant(age):
    """True for a babe in arms. None (no date of birth) is never an infant:
    an unknown age must not silence a soul."""
    return age is not None and age < INFANT_AGE


def is_small_child(age):
    """True for a babe in arms or a child too small to be sent to the door —
    under NO_MEMORY_AGE, the line below which a soul has a nature and no
    memory of their own. Such a child never answers a knock (db/door_answer).
    None answers False, like is_infant: an unknown age must not silence a
    soul."""
    return age is not None and age < NO_MEMORY_AGE


def in_nurse_care(age):
    """True for a child the castle's nursemaid minds — under NURSE_AGE, a
    babe in arms included (she counts toward the house's need for a nurse,
    though she stays in her mother's chamber). None answers False."""
    return age is not None and age < NURSE_AGE


def is_romance_minor(age):
    """True for a soul under ROMANCE_MIN: too young for any romantic or
    marital bond. None answers False, like is_minor; romance fences that must
    never open on a missing number test None themselves."""
    return age is not None and age < ROMANCE_MIN


def is_minor(age):
    """True for a soul under ADULT_AGE — a child in the eyes of every social
    system (the challenge's child guard draws the same line: age <= 15).
    None answers False; a caller fencing something that must NEVER reach a
    child (db/deed_menu: seduction) treats an unknown age as not grown."""
    return age is not None and age < ADULT_AGE
