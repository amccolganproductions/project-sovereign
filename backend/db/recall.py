"""recall.py - the ONE ranker for what a soul remembers.

Pure functions, no DB access, so a probe can check them without a world.

WHY THIS EXISTS. Every reader used to rank memories by its own copy of
`importance / (1 + 0.05 * days)`. That decay is linear in the age: a memory
1060 days old scored 1/54 of its weight (1/195 once resonance is folded in),
so the death of a child ten years ago never beat a quarrel from last week and
a soul's long past simply fell out of her head. Remembering is not like that:
the sharp things stay and the dull ones fade. So:

  age_factor(days) = 1 / (1 + 0.35 * ln(1 + days))

a LOGARITHMIC fade - yesterday is 0.74, a year 0.29, ten years 0.20 - and
CORE memories (importance >= CORE_IMPORTANCE) do not fade at all: they always
sort first. A ten-year-old importance-7 memory (score 1.4) still outranks a
three-day-old importance-2 one (score 1.2), and nothing said this morning
vanishes because its age factor is near 1.

`edge_history` records (the per-pair history written by edge_memory_engine)
are NEVER ranked here: they are shown elsewhere, once per person, and used to
leak into "You recall:" lines as if they were events.

Records are dicts with at least `importance`, `resonance` (optional),
`date` (datetime.date or None), `about` (set/list of ids, optional) and
`memory_type`.
"""
import math

CORE_IMPORTANCE = 8
_CORE_BONUS = 100.0
EXCLUDED_TYPES = ("edge_history",)


def age_factor(days):
    return 1.0 / (1.0 + 0.35 * math.log(1.0 + max(0, days or 0)))


def is_core(importance):
    return importance is not None and importance >= CORE_IMPORTANCE


def score(importance, days, resonance=0):
    imp = 5 if importance is None else importance
    res = 0 if resonance is None else resonance
    if is_core(imp):
        return imp + res + _CORE_BONUS
    return (imp + res) * age_factor(days)


def _days(rec, today):
    d = rec.get("date")
    if d is None or today is None:
        return 0
    return max(0, (today - d).days)


def record_score(rec, today):
    return score(rec.get("importance"), _days(rec, today),
                 rec.get("resonance") or 0)


def rank(records, today, *, core_cap, rest_cap, present_ids=(), key=None):
    """-> (core, relevant, rest). `key(rec)` may replace the default score.

    core: importance >= CORE_IMPORTANCE, highest importance then newest first,
    capped at core_cap. relevant: non-core records ABOUT someone present, by
    score (uncapped - the caller's own cap applies). rest: the remainder by
    score, capped at rest_cap. edge_history records appear in none."""
    key = key or (lambda r: record_score(r, today))
    present = set(present_ids or ())
    core, relevant, rest = [], [], []
    for r in records:
        if r.get("memory_type") in EXCLUDED_TYPES:
            continue
        if is_core(r.get("importance")):
            core.append(r)
        elif present and (set(r.get("about") or ()) & present):
            relevant.append(r)
        else:
            rest.append(r)

    def newest(r):
        d = r.get("date")
        return d.toordinal() if d else 0

    core.sort(key=lambda r: (-(r.get("importance") or 0), -newest(r)))
    relevant.sort(key=lambda r: -key(r))
    rest.sort(key=lambda r: -key(r))
    return core[:core_cap], relevant, rest[:rest_cap]
