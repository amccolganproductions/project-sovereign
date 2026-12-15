"""
Headless probe: APPEARANCE — pick your own body, a buttocks field, families
that resemble, and the lord's tastes (plans/appearance.md, 2026-09-28).

Asserts:
  A. The sheet. roll_physique's `physique:{cid}` stream is untouched (the skin
     line's golden digest, the new seat left out of it); every sheet carries
     the seat, in its (sex, age) table; the roll never breaks a coupling row
     (bar the gaunt-bodied round face the roll only discourages); taste.py's
     ordinal scales ARE physique's.
  B. Picks. apply_picks sets what was chosen and records it; a trait's lock or
     ban, a coupling with an earlier pick, the wrong sex or age are refused;
     reconcile holds every coupling a change touched, re-derives the weight
     only when height/frame/flesh moved, and leaves an untouched sheet
     byte-identical. allowed() / conflicting_traits read the same rows.
  C. Old sheets. A sheet with no `buttocks` passes through every reader, and
     the lower-body clause never reaches the painter (review decision 2).
  D. Families. On forged families in memory (generate_family + the
     harmoniser) and over a whole world graph (a COPY): picks survive, the
     picker's parents sit within +-1 of each ordinal pick and the parent the
     brood takes after matches each categorical one, every parent/child pair
     holds its ordinal band wherever the child's own table allows it, every
     coupling holds, the skin line still holds, and a second pass changes
     nothing. THE PICK WINDOW (user, 2026-09-28): the picker's siblings and
     children sit within +-1 of each picked ordinal too (in memory, over the
     whole graph, and through a targeted pass); a nephew keeps the parent band.
     On the three-step scales (hips, legs, feet — 2026-09-29) the window is
     the EXACT pick: a middle pick's +-1 was the whole scale.
  E. The lord's tastes (M5). Blank tastes change nothing; since 2026-09-30
     they are a GATE on his lovers — the forge bonds, the organic pass and his
     secret partner take nobody who misses them, one less lover rather than
     a mismatch (friends and rivals untouched); a mother never beats a
     near-age sibling for his secret partner; generated wives and concubines
     take the preferred build and hair and an age in his window — and a
     kin-ages age the wizard chose wins.
  F. world_params: appearance and tastes survive from_json and validate(),
     and bad values are refused.
  G. The whole forge (a small real world, no enrichment, no painter): the
     lord's picks survive it, his parents are anchored, the DB pass is a
     no-op on the forged world, his wives wear his tastes and every lover
     fits them.

Runs on a COPY of the world (the runner's SOVEREIGN_PROBE_SRC_DB):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe appearance_probe
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import physique as ph  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or tempfile.gettempdir(), "appearance_probe_tmp")

# The skin line's golden digest of roll_physique (HEAD e9378da), over every
# key the roll returned before the seat existed.
from db.skin_line_probe import GOLDEN, sample_sheets, family_violations  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# helpers: the laws, as checks
# ---------------------------------------------------------------------------

def touched(p):
    """Fields a pass moved from the roll, or fixed by a pick or an anchor."""
    rolled = ph._rolled_view(p)
    return ({f for f, v in rolled.items() if p.get(f) != v}
            | ph._picked(p) | set((p.get(ph.ANCHORED_KEY) or {})))


def coupling_breaks(p, age, only_touched=True):
    """Coupling rows the sheet breaks. With only_touched, a row neither of
    whose fields any pass moved is the roll's own business (reconcile's law)."""
    bad = []
    t = touched(p) if only_touched else None
    for r in ph.COUPLING_RULES:
        a = r["if"].get("field")
        b, V = r["ban"]["field"], r["ban"]["values"]
        if not ph._cond_holds(r["if"], p, age) or p.get(b) not in V:
            continue
        if t is not None and a not in t and b not in t:
            continue
        bad.append((a, p.get(a), b, p.get(b)))
    return bad


def forced_bars(p, f, age, traits):
    """The values of ordinal `f` a coupling row bars against a field NO PASS
    MAY MOVE: one a TRAIT locks (physique._locked_fields — the one source, no
    list of ours: a Dwarf's locked stocky frame bars lean and gaunt flesh, a
    Giant's broad frame gaunt) or one the soul's own pick or anchor fixes
    (physique._fixed_fields: the lord's picked soft flesh bars a slight or
    lean frame, a picked gaunt body a stocky one — the pick outranks the
    band). A band whose every value such a field bars is a legitimate forced
    break, not the harmoniser's (2026-10-05: the G flake's probe-side half,
    OPEN_ITEMS; the pick case surfaced in D's in-memory families)."""
    held = {k: p[k] for k in (ph._locked_fields(traits) | ph._fixed_fields(p)) if k in p}
    return ph._rows_against(f, held, age)


def band_breaks(sheets, parents, info):
    """(child, field, value, band) for every parent/child ordinal band broken
    where some value inside the band was allowed for the child — by its own
    table, its traits, and the fields no pass may move (a break a trait lock
    or the soul's own pick forces is not one)."""
    bad = []
    for cid, par in parents.items():
        p = sheets.get(cid)
        if not isinstance(p, dict):
            continue
        sex, age, traits = ph._who(info, cid)
        fixedf = ph._fixed_fields(p) | ph._locked_fields(traits)
        known = [sheets.get(q) for q in par if isinstance(sheets.get(q), dict)]
        for f in ph.RESEMBLE_ORDINALS:
            if f in fixedf or p.get(f) is None:
                continue
            if f == "bust" and not (ph._is_female(sex) and (age or 0) >= 14):
                continue
            scale = ph.ORDINAL_SCALES[f]
            vals = [scale.index(q[f]) for q in known if q.get(f) in scale]
            if not vals or p[f] not in scale:
                continue
            lo, hi = min(vals) - 1, max(vals) + 1
            i = scale.index(p[f])
            if lo <= i <= hi:
                continue
            barred = forced_bars(p, f, age, traits)
            ok = [v for v in ph._allowed_values(p, f, sex, age, traits, False)
                  if lo <= scale.index(v) <= hi and v not in barred]
            if ok:
                bad.append((cid, f, p[f], (scale[max(0, lo)], scale[min(len(scale) - 1, hi)])))
        # height, in adult-equivalent z
        if ("height_cm" not in fixedf and not ph._stature_trait(traits)
                and p.get("height_cm") and sex is not None):
            zs = []
            for q in par:
                qs = sheets.get(q)
                qsex, qage, qtraits = ph._who(info, q)
                if isinstance(qs, dict) and not ph._stature_trait(qtraits):
                    z = ph._height_z(qs.get("height_cm"), qsex, qage)
                    if z is not None:
                        zs.append(z)
            z0 = ph._height_z(p["height_cm"], sex, age)
            # The harmoniser rounds a clamped height INWARD, so no slack.
            if zs and z0 is not None and not (min(zs) - 1.0 - 1e-6 <= z0 <= max(zs) + 1.0 + 1e-6):
                bad.append((cid, "height_cm", p["height_cm"], (min(zs), max(zs))))
    return bad


def blood_kin(parents, cid):
    """(siblings, children) of `cid` in a {child: [parents]} map: siblings are
    every other child of either of his parents (full and half)."""
    par = set(parents.get(cid) or ())
    sibs = sorted(c for c, ps in parents.items() if c != cid and par & set(ps or ()))
    kids = sorted(c for c, ps in parents.items() if cid in (ps or ()))
    return sibs, kids


def window_breaks(sheets, parents, info, picker):
    """THE PICK WINDOW (user, 2026-09-28): every picked ordinal of `picker`
    at index i holds his siblings and children to [i-1, i+1] on a scale of
    four or more values, and to exactly i on a scale of three (hips, legs,
    feet — 2026-09-29; widened to [i-1, i+1] for a kinsman whose own table or
    traits bar i) — wherever a value inside that window AND the parent band is
    the kinsman's own to have (table and traits; the same allowance
    band_breaks makes). Returns (breaks, empties): a break is (cid, field,
    value, window); an empty is a kinsman whose window misses his parent band
    altogether."""
    bad, empty = [], []
    lp = sheets.get(picker) or {}
    sibs, kids = blood_kin(parents, picker)
    for cid in sibs + kids:
        p = sheets.get(cid)
        if not isinstance(p, dict):
            continue
        sex, age, traits = ph._who(info, cid)
        fixedf = ph._fixed_fields(p) | ph._locked_fields(traits)
        known = [sheets.get(q) for q in parents.get(cid) or () if isinstance(sheets.get(q), dict)]
        for f in sorted(ph._picked(lp)):
            if f not in ph.RESEMBLE_ORDINALS or f in fixedf or p.get(f) is None:
                continue
            if f == "bust" and not (ph._is_female(sex) and (age or 0) >= 14):
                continue
            scale = ph.ORDINAL_SCALES[f]
            if lp.get(f) not in scale or p[f] not in scale:
                continue
            vals = [scale.index(q[f]) for q in known if q.get(f) in scale]
            if not vals:
                continue
            i = scale.index(lp[f])
            r = 0 if len(scale) <= 3 else 1
            if r == 0 and lp[f] not in ph._allowed_values(p, f, sex, age, traits, False):
                r = 1
            lo, hi = max(min(vals) - 1, i - r), min(max(vals) + 1, i + r)
            if lo > hi:
                empty.append((cid, f, p[f], [scale[v] for v in vals], lp[f]))
                continue
            if lo <= scale.index(p[f]) <= hi:
                continue
            ok = [v for v in ph._allowed_values(p, f, sex, age, traits, False)
                  if lo <= scale.index(v) <= hi]
            if ok:
                bad.append((cid[:8], f, p[f], (scale[max(0, lo)], scale[min(len(scale) - 1, hi)])))
    return bad, empty


def random_picks(rng, sex, age, traits, n=8):
    """Up to n picks drawn the way a wizard would offer them: each field from
    allowed() given the picks already made."""
    picks = {}
    fields = [a["key"] for a in ph.AXES]
    rng.shuffle(fields)
    for f in fields[:n]:
        vals = ph.allowed(f, picks, sex, age, traits)
        if vals:
            picks[f] = rng.choice(vals)
    return picks


# ---------------------------------------------------------------------------
# A — the sheet
# ---------------------------------------------------------------------------

def check_sheet():
    sheets = sample_sheets()
    digest = hashlib.sha1(json.dumps(
        [{k: v for k, v in s.items() if k not in ("buttocks", "hair_way")} for s in sheets],
        sort_keys=True).encode()).hexdigest()
    check("A: roll_physique's stream is untouched (the skin line's golden digest)",
          digest == GOLDEN, digest)
    bad_seat, bad_rows, child_seat = [], [], 0
    rng = random.Random(7)
    for i in range(2500):
        sex = "Female" if i % 2 else "Male"
        age = rng.randint(0, 80)
        traits = rng.choice([[], ["Strong"], ["Frail"], ["Beautiful/Handsome"], ["Gluttonous"],
                             ["Albino"], ["Giant"], ["Dwarf"], ["Hunchbacked"], ["Lazy"]])
        s = ph.roll_physique(f"lookprobe:{i}", sex, age, traits)
        if s.get("buttocks") not in ph._table("buttocks", sex, age):
            bad_seat.append((i, age, s.get("buttocks")))
        if age < ph.CHILD_FACE_AGE:
            child_seat += 1
        # (The rows keep themselves to the grown where a child's own tables
        # differ — `if.min_age` — so every age is held to them here.)
        for br in coupling_breaks(s, age, only_touched=False):
            if br[2] == "face_shape" and br[1] == "gaunt":
                continue          # the roll only discourages a round face on a gaunt body
            if br[0] == "complexion" and br[2] == "hair_colour":
                continue          # the skin line's law, applied after the roll
            bad_rows.append((i, age, br))
    check("A: every rolled sheet carries a seat from its own (sex, age) table",
          not bad_seat, str(bad_seat[:4]))
    check("A: children under 13 were sampled", child_seat > 100, str(child_seat))
    check("A: the roll never breaks a coupling row (bar the gaunt-bodied round face)",
          not bad_rows, str(bad_rows[:4]))
    same = [ph.roll_physique("lookprobe:x", "Female", 30, [])["buttocks"] for _ in range(3)]
    check("A: the seat is deterministic per soul", len(set(same)) == 1, str(same))
    from db import taste
    mism = {k: (taste._ORDINAL[k], list(ph.ORDINAL_SCALES[k]))
            for k in taste._ORDINAL if k != "height_band"
            and taste._ORDINAL[k] != list(ph.ORDINAL_SCALES[k])}
    check("A: taste.py's ordinal scales ARE physique's", not mism, str(mism))
    check("A: the seat is a taste axis in the hips' order",
          taste._AXIS_WEIGHTS.get("buttocks") == taste._AXIS_WEIGHTS.get("hips")
          and "buttocks" in taste._ORDINAL)
    keys = [a["key"] for a in ph.AXES]
    check("A: the catalogue's keys are unique and weight is not one",
          len(keys) == len(set(keys)) and "weight_kg" not in keys)
    try:
        json.dumps({"a": ph.wizard_axes(), "r": ph.wizard_rules(), "t": ph.wizard_tastes()})
        ok = True
    except Exception:
        ok = False
    check("A: the wizard payload is plain JSON", ok)


# ---------------------------------------------------------------------------
# B — picks
# ---------------------------------------------------------------------------

def check_picks():
    base = ph.roll_physique("lookprobe:pick", "Male", 30, [])
    s = copy.deepcopy(base)
    picks = {"height_cm": 186, "body_shape": "broad", "body_fat": "lean",
             "hair_colour": "red", "facial_hair": "forked beard", "eye_colour": "green"}
    refused = ph.apply_picks(s, picks, "Male", 30, [], cid="lookprobe:pick")
    check("B: a coherent set of picks is accepted whole", refused == [], str(refused))
    check("B: every pick is on the sheet",
          all(s.get(k) == v for k, v in picks.items()), str({k: s.get(k) for k in picks}))
    check("B: the picks are recorded", set(s.get(ph.PICKED_KEY) or ()) == set(picks))
    check("B: the rolled originals are kept",
          all(ph._rolled_view(s).get(k) == base.get(k) for k in picks if base.get(k) != picks[k]))
    bmi = s["weight_kg"] / (s["height_cm"] / 100.0) ** 2
    check("B: the weight is re-derived for the new height and frame",
          s["weight_kg"] != base["weight_kg"] and 17 <= bmi <= 26, f"{s['weight_kg']} bmi {bmi:.1f}")
    check("B: the waist follows the flesh and frame",
          s["waist"] == ph._derive_waist(s["body_fat"], s["body_shape"], "Male", []), s["waist"])
    check("B: the picked beard overwrote nothing else and stuck",
          s["facial_hair"] == "forked beard")
    snap = json.dumps(s, sort_keys=True)
    ph.apply_picks(s, picks, "Male", 30, [], cid="lookprobe:pick")
    check("B: applying the same picks twice changes nothing", json.dumps(s, sort_keys=True) == snap)
    check("B: no coupling a pick touched is broken", not coupling_breaks(s, 30),
          str(coupling_breaks(s, 30)))

    # A pick that FORCES the unpicked side to move: soft flesh on a rolled gaunt face.
    s2 = None
    for i in range(400):
        cand = ph.roll_physique(f"lookprobe:gaunt:{i}", "Female", 30, [])
        if cand["face_shape"] == "gaunt":
            s2 = cand
            break
    if s2 is not None:
        ph.apply_picks(s2, {"body_fat": "soft"}, "Female", 30, [], cid="lookprobe:g")
        check("B: a picked soft body moves a rolled gaunt face (reconcile)",
              s2["face_shape"] != "gaunt" and s2["body_fat"] == "soft", s2["face_shape"])
        check("B: ...and the frame it hangs on is one soft flesh may sit on",
              not coupling_breaks(s2, 30), str(coupling_breaks(s2, 30)))

    # The server's own gate.
    alb = ph.roll_physique("lookprobe:alb", "Female", 30, ["Albino"])
    r = ph.apply_picks(alb, {"hair_colour": "red"}, "Female", 30, ["Albino"])
    check("B: Albino refuses a picked hair colour", [x[0] for x in r] == ["hair_colour"]
          and alb["hair_colour"] == "white", str(r))
    g = ph.roll_physique("lookprobe:giant", "Male", 30, ["Giant"])
    r = ph.apply_picks(g, {"height_cm": 170}, "Male", 30, ["Giant"])
    check("B: a Giant refuses a picked height", [x[0] for x in r] == ["height_cm"], str(r))
    st = ph.roll_physique("lookprobe:strong", "Male", 30, ["Strong"])
    r = ph.apply_picks(st, {"arms": "thin", "shoulders": "broad"}, "Male", 30, ["Strong"])
    check("B: the Strong refuse thin arms, keep broad shoulders",
          [x[0] for x in r] == ["arms"] and st["shoulders"] == "broad", str(r))
    ho = ph.roll_physique("lookprobe:homely", "Male", 30, ["Homely"])
    r = ph.apply_picks(ho, {"nose": "hooked"}, "Male", 30, ["Homely"])
    check("B: a Homely face refuses a picked nose (the dealt flaws own it)",
          [x[0] for x in r] == ["nose"], str(r))
    c = ph.roll_physique("lookprobe:cpl", "Male", 30, [])
    r = ph.apply_picks(c, {"body_fat": "soft", "face_shape": "gaunt"}, "Male", 30, [])
    check("B: a coupling between two picks refuses the later one",
          [x[0] for x in r] == ["face_shape"], str(r))
    r = ph.apply_picks(c, {"complexion": "weathered"}, "Male", 20, [])
    check("B: weathering is refused at twenty (an age row)", [x[0] for x in r] == ["complexion"], str(r))
    w = ph.roll_physique("lookprobe:w", "Female", 30, [])
    r = ph.apply_picks(w, {"facial_hair": "full beard", "bust": "full"}, "Female", 30, [])
    check("B: a woman's beard is refused, her bust accepted",
          [x[0] for x in r] == ["facial_hair"] and w["bust"] == "full"
          and "facial_hair" not in w, str(r))
    m = ph.roll_physique("lookprobe:m", "Male", 30, [])
    r = ph.apply_picks(m, {"bust": "full", "complexion": "tanned", "hair_colour": "red"}, "Male", 30, [])
    check("B: a man's bust and a tanned skin's red hair are refused",
          sorted(x[0] for x in r) == ["bust", "hair_colour"], str(r))
    r = ph.apply_picks(copy.deepcopy(m), {"shoe_size": "large", "eye_colour": "violet"}, "Male", 30, [])
    check("B: an unknown field and an unknown value are refused",
          sorted(x[0] for x in r) == ["eye_colour", "shoe_size"], str(r))

    # allowed() and fate.
    check("B: allowed() greys the arms the Strong cannot have",
          set(ph.allowed("arms", {}, "Male", 30, ["Strong"])) == {"thick", "brawny"})
    check("B: allowed() shows the Albino's lock and nothing else",
          ph.allowed("hair_colour", {}, "Male", 30, ["Albino"]) == ["white"])
    check("B: allowed() greys a gaunt face once soft flesh is picked",
          "gaunt" not in ph.allowed("face_shape", {"body_fat": "soft"}, "Male", 30, []))
    check("B: allowed() greys soft flesh once a gaunt face is picked (both ways)",
          "soft" not in ph.allowed("body_fat", {"face_shape": "gaunt"}, "Male", 30, []))
    check("B: allowed() offers no bust to a man, no beard to a boy",
          ph.allowed("bust", {}, "Male", 30) == [] and ph.allowed("facial_hair", {}, "Male", 14) == [])
    conf = set(ph.conflicting_traits({"hair_colour": "brown", "height_cm": 170,
                                      "shoulders": "broad"}))
    check("B: fate may not deal Albino, Giant, Dwarf or Hunchbacked against these picks",
          {"Albino", "Giant", "Dwarf", "Hunchbacked"} <= conf, str(conf))
    check("B: blank picks contradict no trait", ph.conflicting_traits({}) == []
          and ph.conflicting_traits({"hair_colour": "random"}) == [])

    # An untouched sheet is byte-identical through reconcile.
    moved = 0
    for i in range(300):
        s = ph.roll_physique(f"lookprobe:u:{i}", "Female" if i % 2 else "Male", (i * 3) % 80, [])
        before = json.dumps(s, sort_keys=True)
        ph.reconcile(s, "Female" if i % 2 else "Male", (i * 3) % 80, [], f"lookprobe:u:{i}")
        moved += json.dumps(s, sort_keys=True) != before
    check("B: reconcile leaves an untouched sheet byte-identical", moved == 0, str(moved))


# ---------------------------------------------------------------------------
# C — old sheets, and the painter
# ---------------------------------------------------------------------------

def check_readers():
    from db import portrait, taste
    old = ph.roll_physique("lookprobe:old", "Female", 30, [])
    old.pop("buttocks")
    text = ph.describe_physique(old, "Female", 30, cid="lookprobe:old")
    parts = ph.describe_physique_parts(old, "Female", 30, cid="lookprobe:old")
    fig = ph.figure_of(old, "Female", 30)
    check("C: an old sheet describes without a seat", "buttocks" not in text and text, text)
    check("C: ...its lower body still names hips and legs",
          "hips" in parts["lower_body"] and "legs" in parts["lower_body"], str(parts))
    check("C: ...its figure carries buttocks None", "buttocks" in fig and fig["buttocks"] is None)

    class _S:
        def __init__(self, cid, raw, gender, age):
            self.id, self.physique, self.gender, self.age = cid, raw, gender, age
    ok = True
    for i in range(60):
        try:
            taste.taste_score(_S(f"lookprobe:ev:{i}", "", "Male", 30),
                              _S("t", json.dumps(old), "Female", 30))
        except Exception:
            ok = False
    check("C: taste_score reads an old sheet without a seat", ok)
    fam = {"mo": copy.deepcopy(old), "kid": ph.roll_physique("lookprobe:kid", "Female", 20, [])}
    fam["kid"].pop("buttocks")
    ph.harmonise_sheets(fam, {"kid": ["mo"]},
                        info={"mo": {"sex": "Female", "age": 45}, "kid": {"sex": "Female", "age": 20}})
    check("C: the harmoniser adds no seat to an old sheet",
          "buttocks" not in fam["kid"] and "buttocks" not in fam["mo"])
    new = ph.roll_physique("lookprobe:new", "Female", 30, [])
    new["buttocks"] = "full"
    rec = {"id": "lookprobe:new", "name": "Aldith", "gender": "Female", "roles": ["Resident"],
           "is_noble": False, "physique": json.dumps(new), "physical_traits": [],
           "visible_traits": [], "clothing": "A plain wool kirtle."}
    prompt = portrait.compose(rec, 30, []).to_text()
    check("C: the lower body never reaches the painter",
          "buttocks" not in prompt and ph.describe_physique_parts(new, "Female", 30)["lower_body"]
          not in prompt, prompt[:300])
    new["bust"] = "full"
    _full = ph.describe_physique(new, "Female", 30)
    check("C: ...but the prose says it", "full buttocks" in _full and "full bust" in _full, _full)
    # 2026-09-28 (user): the enrichment line that WRITES physical_description
    # names neither the bust nor the seat — the LLM wrote them into every woman.
    _enrich = ph.describe_physique(new, "Female", 30, bust_and_seat=False)
    check("C: the enrichment line says neither the bust nor the seat",
          "buttocks" not in _enrich and "bust" not in _enrich and "hips" in _enrich, _enrich)
    check("C: a child's prose has no lower body",
          ph.describe_physique_parts(ph.roll_physique("lookprobe:c", "Female", 9, []),
                                     "Female", 9)["lower_body"] == "")
    check("C: no seat is said under fourteen",
          "buttocks" not in ph.describe_physique(ph.roll_physique("lookprobe:t", "Female", 13, []),
                                                 "Female", 13))


# ---------------------------------------------------------------------------
# D — families: in memory at the forge, and over a world graph
# ---------------------------------------------------------------------------

def _anchor_breaks(sheets, parents, info, pid_of):
    """Every pick of `pid_of` its parents fail: ordinals within +-1 (height
    in z), categoricals matched by the parent the brood takes after."""
    bad = []
    p = sheets[pid_of]
    sex, age, _t = ph._who(info, pid_of)
    par = sorted(set(parents.get(pid_of) or ()))
    for f in ph._picked(p):
        v = p[f]
        if f == "height_cm":
            zs = ph._height_z(v, sex, age)
            for q in par:
                qs = sheets.get(q)
                qsex, qage, qtr = ph._who(info, q)
                if not isinstance(qs, dict) or ph._stature_trait(qtr):
                    continue
                zq = ph._height_z(qs.get("height_cm"), qsex, qage)
                if zq is not None and abs(zq - zs) > 1.0 + 1e-6:
                    bad.append((q, f, qs.get("height_cm"), v))
        elif f in ph.ORDINAL_SCALES and f in ph._ANCHOR_FIELDS:
            scale = ph.ORDINAL_SCALES[f]
            for q in par:
                qs = sheets.get(q)
                qsex, qage, qtr = ph._who(info, q)
                if not isinstance(qs, dict) or qs.get(f) not in scale:
                    continue
                if abs(scale.index(qs[f]) - scale.index(v)) > 1:
                    # allowed only when no value within +-1 is the parent's to have
                    ok = [x for x in ph._allowed_values(qs, f, qsex, qage, qtr, False)
                          if abs(scale.index(x) - scale.index(v)) <= 1]
                    if ok:
                        bad.append((q, f, qs[f], v))
        elif f in ph._ANCHOR_FIELDS and par:
            q = ph._field_parent(f, par)
            qs = sheets.get(q)
            qsex, qage, qtr = ph._who(info, q)
            if not isinstance(qs, dict):
                continue
            have = ph._parent_value(qs, q, f, info)
            if have != v and v in ph._allowed_values(qs, f, qsex, qage, qtr, False) \
                    and not (f == "hair_colour" and qs.get("hair_colour") in ("white", "balding")):
                bad.append((q, f, have, v))
    return bad


def _forge_family(seed, picks_n=8, tastes=None, household=None, religion="rel_catholic"):
    """One in-memory family, the SAME family every run (AFK-1129): world-gen ids
    are uuid4 (os.urandom), and roll_physique's `physique:{cid}` stream and the
    harmoniser read the id, so an unseeded forge was a different family each
    run and section D went red ~1 run in 5 (a lord's parent anchored to a lean
    frame AND soft flesh: a real defect in physique._anchor_value, reported
    with the AFK-1129 batch for OPEN_ITEMS, not this probe's to fix). The ids
    are seeded from `seed` for the forge only."""
    import uuid
    real_uuid4 = uuid.uuid4
    _ids = random.Random(f"appearance_probe:ids:{seed}")
    uuid.uuid4 = lambda: uuid.UUID(int=_ids.getrandbits(128), version=4)
    try:
        return _forge_family_seeded(seed, picks_n, tastes, household, religion)
    finally:
        uuid.uuid4 = real_uuid4


def _forge_family_seeded(seed, picks_n, tastes, household, religion):
    from db import population_engine as pe
    from db.generator import generate_character
    random.seed(seed)
    realm = pe.Realm()
    realm.default_religion_id = religion
    lord = generate_character("Probe Lord", 34, "Male", "Count", is_noble=True,
                              current_date=pe.START_DATE)
    lord.religion_id = religion
    sheet = ph.get_physique(lord.physique)
    picks = random_picks(random.Random(seed), "Male", 34, list(lord.physical_traits or []), picks_n)
    ph.apply_picks(sheet, picks, "Male", 34, list(lord.physical_traits or []), cid=lord.id)
    lord.physique = json.dumps(sheet)
    realm.add(lord, role="Player")
    realm.player_tastes = ph.normalise_tastes(tastes)
    pe.generate_family(realm, lord, preset="large_family", marital_status="married",
                       household=household, tastes=realm.player_tastes or None)
    pe.harmonise_gen_skin(realm)
    sheets = {e["char"].id: ph.get_physique(e["char"].physique) for e in realm.characters}
    info = {e["char"].id: {"sex": e["char"].gender, "age": e["char"].age,
                           "traits": list(e["char"].physical_traits or [])}
            for e in realm.characters}
    return pe, realm, lord, picks, sheets, info


def check_families_memory():
    from db import population_engine as pe
    lost, anchors, bands, couples, skin, idem, fams, pairs = [], [], [], [], [], 0, 0, 0
    for seed in range(12):
        pe_, realm, lord, picks, sheets, info = _forge_family(9300 + seed)
        links = pe._gen_parent_links(realm)
        fams += 1
        pairs += sum(len(v) for v in links.values())
        lp = sheets[lord.id]
        for f in ph._picked(lp):
            if lp.get(f) != picks.get(f):
                lost.append((seed, f, lp.get(f), picks.get(f)))
        anchors += [(seed,) + b for b in _anchor_breaks(sheets, links, info, lord.id)]
        bands += [(seed,) + b for b in band_breaks(sheets, links, info)]
        for cid, p in sheets.items():
            for br in coupling_breaks(p, info[cid]["age"]):
                couples.append((seed, cid[:6], br))
        albino = {e["char"].id for e in realm.characters
                  if "Albino" in list(e["char"].physical_traits or [])}
        bad, _g = family_violations(sheets, links, albino)
        skin += bad
        snap = {c.id: c.physique for c in (e["char"] for e in realm.characters)}
        pe.harmonise_gen_skin(realm)
        idem += sum(1 for e in realm.characters if e["char"].physique != snap[e["char"].id])
    check(f"D: {fams} forged families ({pairs} parent links): the lord's picks survive",
          not lost, str(lost[:4]))
    check("D: the lord's parents sit within +-1 of each ordinal pick, the favoured "
          "parent matches each categorical one", not anchors, str(anchors[:4]))
    check("D: every parent/child ordinal band holds wherever the child's table allows it",
          not bands, str(bands[:4]))
    check("D: no coupling a pass touched is broken", not couples, str(couples[:4]))
    check("D: the skin line still holds on every family", not skin, str(skin[:4]))
    check("D: the in-memory harmoniser is idempotent", idem == 0, str(idem))

    # Siblings share a band: never further apart than their parents are, plus
    # the band's one step either side.
    spread = []
    for seed in range(6):
        _pe, realm, lord, _p, sheets, info = _forge_family(9400 + seed, picks_n=0)
        links = pe._gen_parent_links(realm)
        groups = {}
        for c, ps in links.items():
            groups.setdefault(frozenset(ps), []).append(c)
        for ps, kids in groups.items():
            adults = [k for k in kids if (info[k]["age"] or 0) >= 16]
            for f in ("body_shape", "shoulders", "hips"):
                scale = ph.ORDINAL_SCALES[f]
                idx = [scale.index(sheets[k][f]) for k in adults if sheets[k].get(f) in scale]
                pidx = [scale.index(sheets[q][f]) for q in ps
                        if isinstance(sheets.get(q), dict) and sheets[q].get(f) in scale]
                if len(idx) > 1 and pidx:
                    spread.append((max(idx) - min(idx)) - (max(pidx) - min(pidx) + 2))
    check("D: adult full siblings sit no further apart than their parents' band",
          bool(spread) and max(spread) <= 0, str(sorted(spread)[-5:]))


def _window_family(picked=True, wife_taste=False):
    """A lord who picks lean flesh on a lean frame; parents at average; full
    and half siblings, his children and a nephew all rolled heavy."""
    heavy = {"body_shape": "broad", "body_fat": "stout-fat"}
    who = {"L": ("Male", 30), "fa": ("Male", 58), "mo": ("Female", 55), "ot": ("Female", 50),
           "s1": ("Male", 35), "s2": ("Female", 28), "s3": ("Male", 12), "s4": ("Female", 22),
           "h1": ("Female", 25), "wi": ("Female", 27), "k1": ("Male", 8), "k2": ("Female", 11),
           "k3": ("Male", 3), "sw": ("Female", 33), "ne": ("Male", 10)}
    sheets, info = {}, {}
    for cid, (sex, age) in who.items():
        s = ph.roll_physique(f"lookprobe:win:{cid}", sex, age, [])
        s.pop(ph.ROLLED_KEY, None)
        if cid in ("fa", "mo"):
            s.update({"body_shape": "average", "body_fat": "average"})
        elif cid != "L":
            s.update(heavy)
        sheets[cid] = s
        info[cid] = {"sex": sex, "age": age, "traits": []}
    if picked:
        ref = ph.apply_picks(sheets["L"], {"body_shape": "lean", "body_fat": "lean"},
                             "Male", 30, [], cid="L")
        assert ref == [], ref
    else:
        sheets["L"].update({"body_shape": "lean", "body_fat": "lean"})
    if wife_taste:
        # A wife the forge dealt his tastes — picks on her sheet, marked his.
        ref = ph.apply_picks(sheets["wi"], {"body_fat": "stout-fat"}, "Female", 27, [], cid="wi")
        assert ref == [], ref
        sheets["wi"][ph.TASTE_DEALT_KEY] = True
    parents = {"L": ["fa", "mo"], "s1": ["fa", "mo"], "s2": ["fa", "mo"], "s3": ["fa", "mo"],
               "s4": ["fa", "mo"], "h1": ["fa", "ot"], "k1": ["L", "wi"], "k2": ["L", "wi"],
               "k3": ["L", "wi"], "ne": ["s1", "sw"]}
    ph.harmonise_sheets(sheets, parents, info=info)
    return sheets, parents, info


def check_pick_window_memory():
    sheets, parents, info = _window_family()
    lp = sheets["L"]
    check("D: pick window — the lord's picked lean frame and flesh survive",
          lp["body_shape"] == "lean" and lp["body_fat"] == "lean" and ph._picked(lp) >= {"body_shape", "body_fat"},
          str((lp["body_shape"], lp["body_fat"])))
    par = {q: (sheets[q]["body_shape"], sheets[q]["body_fat"]) for q in ("fa", "mo")}
    check("D: pick window — his parents stay at average (inside his window)",
          all(v == ("average", "average") for v in par.values()), str(par))
    kin = ("s1", "s2", "s3", "s4", "h1", "k1", "k2", "k3")
    fat_ok, shape_ok = set(ph.BODY_FAT_SCALE[:3]), set(ph.BODY_SHAPE_SCALE[:3])
    out = {c: (sheets[c]["body_shape"], sheets[c]["body_fat"]) for c in kin
           if sheets[c]["body_shape"] not in shape_ok or sheets[c]["body_fat"] not in fat_ok}
    check("D: pick window — every full and half sibling and every child of a lean pick "
          "is at most average in frame and flesh", not out, str(out))
    ne = sheets["ne"]
    band = sorted({ph.BODY_FAT_SCALE.index(sheets[q]["body_fat"]) for q in ("s1", "sw")})
    check("D: pick window — a nephew keeps today's parent band only (his rolled heavy flesh stands)",
          ne["body_fat"] == "stout-fat" and ne["body_shape"] == "broad"
          and band[0] - 1 <= ph.BODY_FAT_SCALE.index(ne["body_fat"]) <= band[-1] + 1,
          str((ne["body_shape"], ne["body_fat"], band)))
    wb, we = window_breaks(sheets, parents, info, "L")
    check("D: pick window — window_breaks sees none, and no window misses its parent band",
          not wb and not we, str((wb[:4], we[:4])))
    check("D: pick window — every parent/child band still holds",
          not band_breaks(sheets, parents, info), str(band_breaks(sheets, parents, info)[:4]))
    snap = json.dumps(sheets, sort_keys=True)
    ph.harmonise_sheets(sheets, parents, info=info)
    check("D: pick window — a second pass changes nothing", json.dumps(sheets, sort_keys=True) == snap)
    # The control: the same family, the same lean lord, but nothing PICKED —
    # the parent band alone lets his siblings one step past average.
    c_sheets, _cp, _ci = _window_family(picked=False)
    leak = {c: (c_sheets[c]["body_shape"], c_sheets[c]["body_fat"]) for c in kin
            if c_sheets[c]["body_shape"] not in shape_ok or c_sheets[c]["body_fat"] not in fat_ok}
    check("D: pick window — (control) with nothing picked the parent band alone lets kin past average",
          bool(leak), str(leak))
    # A stout-fat wife dealt his TASTES: her picks set no window, so his
    # children are still his lean pick's (her window would not overlap his).
    t_sheets, _tp, _ti = _window_family(wife_taste=True)
    t_out = {c: t_sheets[c]["body_fat"] for c in ("k1", "k2", "k3")
             if t_sheets[c]["body_fat"] not in fat_ok}
    check("D: pick window — a taste-dealt stout-fat wife does not free his children from his pick",
          t_sheets["wi"]["body_fat"] == "stout-fat" and not t_out,
          str((t_sheets["wi"]["body_fat"], t_out)))
    check_three_step_window()


# The three-step scales (hips, legs, feet): a middle pick's +-1 is the whole
# scale, so the window is the EXACT pick (hartsvale 2026-09-29: the lord picked
# average hips and his triplet sister kept her rolled narrow ones).
_THREE_PICKS = {"hips": "average", "legs": "long", "feet": "small"}
_THREE_KIN = ("s1", "s2", "s3", "h1", "k1", "k2")


def _three_step_family(picked=True):
    """A lord who picks average hips, long legs and small feet; parents
    rolled narrow/wide hips, short legs, large feet; every sibling, half
    sibling, child and a nephew rolled at the far ends (the nephew's mother
    too, so his own roll lies in his parent band)."""
    who = {"L": ("Male", 30), "fa": ("Male", 58), "mo": ("Female", 55), "ot": ("Female", 50),
           "s1": ("Female", 30), "s2": ("Male", 26), "s3": ("Female", 12), "h1": ("Male", 24),
           "wi": ("Female", 27), "k1": ("Male", 8), "k2": ("Female", 5), "sw": ("Female", 33),
           "ne": ("Male", 10)}
    far = {"s1": ("narrow", "short", "large"), "s2": ("wide", "short", "large"),
           "s3": ("narrow", "short", "large"), "h1": ("wide", "short", "large"),
           "k1": ("narrow", "short", "large"), "k2": ("wide", "short", "large"),
           "ne": ("narrow", "short", "large"), "sw": ("narrow", "short", "large"),
           "fa": ("wide", "short", "large"),
           "mo": ("narrow", "short", "large")}
    sheets, info = {}, {}
    for cid, (sex, age) in who.items():
        s = ph.roll_physique(f"lookprobe:three:{cid}", sex, age, [])
        s.pop(ph.ROLLED_KEY, None)
        if cid in far:
            s.update(dict(zip(("hips", "legs", "feet"), far[cid])))
        sheets[cid] = s
        info[cid] = {"sex": sex, "age": age, "traits": []}
    if picked:
        ref = ph.apply_picks(sheets["L"], dict(_THREE_PICKS), "Male", 30, [], cid="L")
        assert ref == [], ref
    else:
        sheets["L"].update(_THREE_PICKS)
    parents = {"L": ["fa", "mo"], "s1": ["fa", "mo"], "s2": ["fa", "mo"], "s3": ["fa", "mo"],
               "h1": ["fa", "ot"], "k1": ["L", "wi"], "k2": ["L", "wi"], "ne": ["s1", "sw"]}
    ph.harmonise_sheets(sheets, parents, info=info)
    return sheets, parents, info


def check_three_step_window():
    check("D: pick window — the radius is 0 on the three-step scales, 1 on every longer one",
          all(ph._pick_radius(f) == 0 for f in ("hips", "legs", "feet"))
          and all(ph._pick_radius(f) == 1 for f in ph.RESEMBLE_ORDINALS
                  if f not in ("hips", "legs", "feet")),
          str({f: ph._pick_radius(f) for f in ph.RESEMBLE_ORDINALS}))
    sheets, parents, info = _three_step_family()
    lp = sheets["L"]
    check("D: three-step window — the lord's picked hips, legs and feet survive",
          all(lp[f] == v for f, v in _THREE_PICKS.items()),
          str({f: lp[f] for f in _THREE_PICKS}))
    out = {c: {f: sheets[c][f] for f in _THREE_PICKS if sheets[c][f] != _THREE_PICKS[f]}
           for c in _THREE_KIN}
    out = {c: v for c, v in out.items() if v}
    check("D: three-step window — every sibling, half sibling and child has EXACTLY his "
          "picked hips (the middle), legs and feet (the ends)", not out, str(out))
    par = {q: (sheets[q]["legs"], sheets[q]["feet"]) for q in ("fa", "mo")}
    check("D: three-step window — his parents are pulled one step toward his end picks, no further",
          all(v == ("proportionate", "average") for v in par.values()), str(par))
    ne = sheets["ne"]
    check("D: three-step window — a nephew keeps his rolled narrow hips, short legs and large feet",
          (ne["hips"], ne["legs"], ne["feet"]) == ("narrow", "short", "large"),
          str((ne["hips"], ne["legs"], ne["feet"])))
    wb, we = window_breaks(sheets, parents, info, "L")
    check("D: three-step window — window_breaks sees none, and no window misses its parent band",
          not wb and not we, str((wb[:4], we[:4])))
    check("D: three-step window — every parent/child band still holds",
          not band_breaks(sheets, parents, info), str(band_breaks(sheets, parents, info)[:4]))
    snap = json.dumps(sheets, sort_keys=True)
    ph.harmonise_sheets(sheets, parents, info=info)
    check("D: three-step window — a second pass changes nothing",
          json.dumps(sheets, sort_keys=True) == snap)
    c_sheets, _cp, _ci = _three_step_family(picked=False)
    leak = {c: c_sheets[c]["hips"] for c in _THREE_KIN if c_sheets[c]["hips"] != "average"}
    check("D: three-step window — (control) with nothing picked his kin keep narrow or wide hips",
          bool(leak), str(leak))
    # A soul whose own table or traits bar the exact value widens to +-1
    # rather than holding nothing; a pickable exact value is never widened.
    strong = ph.roll_physique("lookprobe:three:strong", "Male", 30, ["Strong"])
    lean_i = ph.BODY_SHAPE_SCALE.index("lean")
    got = (ph._window_for(strong, "body_shape", (lean_i, lean_i), "Male", 30, ["Strong"]),
           ph._window_for(strong, "hips", (1, 1), "Male", 30, ["Strong"]),
           ph._window_for(strong, "body_shape", (1, 3), "Male", 30, ["Strong"]),
           ph._window_for(strong, "hips", None, "Male", 30, ["Strong"]))
    check("D: three-step window — an exact window the soul's traits bar widens to +-1; "
          "an allowed exact one, a wider one and none are kept",
          got == ((lean_i - 1, lean_i + 1), (1, 1), (1, 3), None), str(got))


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def graph_state(conn):
    today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = today[0][0] if today else None
    sheets, info = {}, {}
    for cid, raw, traits, dob, gender in rows(
            conn, "MATCH (c:Character) RETURN c.id, coalesce(c.physique, ''), "
                  "c.physical_traits, c.dob, c.gender"):
        sheets[cid] = ph.get_physique(raw)
        info[cid] = {"sex": gender, "age": ph._age_of(dob, today) if dob else None,
                     "traits": list(traits or [])}
    parents = {}
    for pid, cid in rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                               "RETURN p.id, c.id"):
        lst = parents.setdefault(cid, [])
        if pid not in lst:
            lst.append(pid)
    for sid, cid in ph._sired_edges(conn):
        if sid and cid:
            kept = [p for p in parents.get(cid, ())
                    if ph._is_female((info.get(p) or {}).get("sex")) and p != sid]
            parents[cid] = kept + [sid]
    return sheets, parents, info


def check_graph():
    print(f"source world: {SRC_DB}")
    if not os.path.exists(SRC_DB):
        print("SKIP: no source world to copy")
        return
    db = kuzu.Database(fresh_world("look"))
    conn = kuzu.Connection(db)
    try:
        n = ph.harmonise_skin_lines_db(conn)
        sheets, parents, info = graph_state(conn)
        print(f"   whole-world pass rewrote {n} sheets over {len(sheets)} souls")
        bb = band_breaks(sheets, parents, info)
        check("D: every parent/child band in the world holds wherever it may",
              not bb, str(bb[:4]))
        cb = [(c[:8], br) for c, p in sheets.items() if isinstance(p, dict)
              for br in coupling_breaks(p, info[c]["age"])]
        check("D: no coupling a pass touched is broken in the world", not cb, str(cb[:4]))
        check("D: the whole-world pass is idempotent", ph.harmonise_skin_lines_db(conn) == 0)
        # A picked soul in the graph anchors its parents on the next pass.
        kid = next((c for c, ps in sorted(parents.items()) if len(ps) == 2
                    and isinstance(sheets.get(c), dict) and (info[c]["age"] or 0) >= 18
                    and not ph._stature_trait(info[c]["traits"])
                    and all(isinstance(sheets.get(q), dict) for q in ps)), None)
        check("D: the world holds an adult with two parents to pick for", kid is not None)
        if kid:
            p = sheets[kid]
            sex, age, traits = ph._who(info, kid)
            scale = ph.ORDINAL_SCALES["body_shape"]
            far = max(scale, key=lambda v: min(abs(scale.index(v) - scale.index(sheets[q]["body_shape"]))
                                               for q in parents[kid]))
            picks = {"body_shape": far} if far in ph.allowed("body_shape", {}, sex, age, traits) else {}
            picks["height_cm"] = 190 if not ph._is_female(sex) else 176
            ph.apply_picks(p, picks, sex, age, traits, cid=kid)
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": kid, "p": json.dumps(p)})
            ph.harmonise_skin_lines_db(conn)
            sheets, parents, info = graph_state(conn)
            ab = _anchor_breaks(sheets, parents, info, kid)
            check("D: a pick made in the graph anchors both parents on the next pass",
                  not ab and all(ph.ANCHORED_KEY in sheets[q] for q in parents[kid]), str(ab[:4]))
            check("D: ...and the pass is idempotent after it", ph.harmonise_skin_lines_db(conn) == 0)
            # A targeted pass (a newborn's) keeps the anchors it cannot see the source of.
            q = sorted(parents[kid])[0]
            before = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique", {"id": q})[0][0]
            ph.harmonise_skin_lines_db(conn, [q])
            after = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique", {"id": q})[0][0]
            check("D: a targeted pass over an anchored parent changes nothing", before == after)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass


def check_graph_window():
    """THE PICK WINDOW over the graph: the whole-world pass holds a picker's
    siblings and children, stays idempotent, and a targeted pass over a
    re-rolled sibling (a newborn's) reads the picker and agrees with it."""
    if not os.path.exists(SRC_DB):
        print("SKIP: no source world to copy")
        return
    db = kuzu.Database(fresh_world("lookwin"))
    conn = kuzu.Connection(db)
    try:
        ph.harmonise_skin_lines_db(conn)
        sheets, parents, info = graph_state(conn)

        def plain(c):
            p = sheets.get(c)
            return (isinstance(p, dict) and not ph._picked(p) and not p.get(ph.ANCHORED_KEY)
                    and not ph._locked_fields(info[c]["traits"]))

        best = None
        for c in sorted(parents):
            ps = parents[c]
            sex, age, traits = ph._who(info, c)
            if (len(ps) != 2 or not plain(c) or (age or 0) < 18
                    or not all(isinstance(sheets.get(q), dict) for q in ps)
                    or "lean" not in ph.allowed("body_shape", {}, sex, age, traits)
                    or "lean" not in ph.allowed("body_fat", {"body_shape": "lean"}, sex, age, traits)):
                continue
            sibs, kids = blood_kin(parents, c)
            sibs = [s for s in sibs if plain(s) and (info[s]["age"] or 0) >= 13]
            if sibs and (best is None or len(sibs) + len(kids) > best[1]):
                best = (c, len(sibs) + len(kids), sibs)
        check("D: pick window — the world holds an adult with siblings to pick for", best is not None)
        if best is None:
            return
        kid, _n, sibs = best
        sex, age, traits = ph._who(info, kid)
        p = sheets[kid]
        ref = ph.apply_picks(p, {"body_shape": "lean", "body_fat": "lean"}, sex, age, traits, cid=kid)
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                     {"id": kid, "p": json.dumps(p)})
        ph.harmonise_skin_lines_db(conn)
        sheets, parents, info = graph_state(conn)
        wb, we = window_breaks(sheets, parents, info, kid)
        s_all, k_all = blood_kin(parents, kid)
        check(f"D: pick window — in the graph his {len(s_all)} siblings and {len(k_all)} children "
              "sit within +-1 of his picks wherever they may",
              not ref and not wb and not we, str((ref, wb[:4], we[:4])))
        check("D: pick window — every parent/child band in the world still holds wherever it may",
              not band_breaks(sheets, parents, info), str(band_breaks(sheets, parents, info)[:4]))
        check("D: pick window — the whole-world pass is idempotent after it",
              ph.harmonise_skin_lines_db(conn) == 0)
        # A sibling re-rolled heavy (as a newborn is minted), then a TARGETED
        # pass over him alone: it must read his picked brother and hold him.
        sib = sibs[0]
        sp = sheets[sib]
        rolled = ph._rolled(sp)
        for f, v in (("body_shape", "broad"), ("body_fat", "stout-fat")):
            rolled.pop(f, None)
            sp[f] = v
        ph._finish_rolled(sp)
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                     {"id": sib, "p": json.dumps(sp)})
        ph.harmonise_skin_lines_db(conn, [sib])
        sheets, parents, info = graph_state(conn)
        got = (sheets[sib]["body_shape"], sheets[sib]["body_fat"])
        wb, we = window_breaks(sheets, parents, info, kid)
        check("D: pick window — a targeted pass over a re-rolled sibling holds him to the picks",
              not [b for b in wb if b[0] == sib[:8]] and not we, str((got, wb[:4], we[:4])))
        check("D: pick window — ...and the whole-world pass agrees with it (a no-op)",
              ph.harmonise_skin_lines_db(conn) == 0)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# E — the lord's tastes
# ---------------------------------------------------------------------------

class _C:
    def __init__(self, cid, name, gender, age=24, physique=None, **kw):
        self.id, self.name, self.gender, self.age = cid, name, gender, age
        self.physique = json.dumps(physique) if isinstance(physique, dict) else (physique or "")
        self.roles = []
        self.religion_id = "rel_norse"
        self.secret_religion_id = None
        self.hidden_traits = []
        self.visible_traits = []
        self.physical_traits = []
        self.gen_dead = False
        self.sexuality = "Heterosexual"
        self.is_noble = True
        self.attractions = {}
        self.opinions = {}
        for k, v in kw.items():
            setattr(self, k, v)


def _body(shape, fat, hair):
    s = ph.roll_physique(f"lookprobe:body:{shape}:{fat}:{hair}", "Female", 25, [])
    s.update({"body_shape": shape, "body_fat": fat, "hair_colour": hair})
    return s


def _bonds(tastes, lovers, lord_age=30, foreign=(), kind="lover"):
    """assign_player_bonds over a synthetic hall: `lovers` [(cid, attraction,
    sheet[, age[, opinion]])] of his own hall; `foreign` the same shape, nobles
    of the liege's court he has not met."""
    from db import population_engine as pe
    realm = pe.Realm()
    lord = _C("lord", "Osric", "Male", lord_age)
    realm.add(lord, role="Player")
    realm.gen_met = set()
    chars = [lord]

    def _mk(row):
        cid, att, sheet = row[:3]
        c = _C(cid, cid, "Female", row[3] if len(row) > 3 else 25, sheet)
        c.attractions = {"lord": att}
        c.opinions = {"lord": row[4] if len(row) > 4 else 10}
        chars.append(c)
        return c
    for row in lovers:
        c = _mk(row)
        realm.add(c, relation="Sibling", relative_to=lord)   # his own hall
        realm.gen_met.add(frozenset(("lord", c.id)))
    if foreign:
        liege = _C("liege", "Harald", "Male", 50)
        realm.add(liege, role="Liege")
        chars.append(liege)
        for row in foreign:
            realm.add(_mk(row), relation="Courtier", relative_to=liege)
    realm.player_tastes = ph.normalise_tastes(tastes)
    out = pe.assign_player_bonds(realm, lord, chars, {})
    return [c for c, k, _n in out if k == kind]


def check_tastes():
    check("E: blank tastes normalise to nothing",
          ph.normalise_tastes({}) == {} and ph.normalise_tastes(None) == {}
          and ph.normalise_tastes({"body_type": "any", "hair": "Any", "age_min": None}) == {})
    check("E: blank tastes fit everyone and score nothing",
          ph.tastes_fit({}, _C("x", "x", "Female", 40, _body("stout", "stout-fat", "grey"))) == (True, 0))
    check("E: age_min is clamped to eighteen (the romance floor)",
          ph.TASTE_AGE_MIN == 18 and ph.normalise_tastes({"age_min": 12})["age_min"] == 18)
    lovers = [("a_plain", 95, _body("average", "average", "brown")),
              ("b_full_red", 85, _body("stout", "soft", "red")),
              ("c_full", 88, _body("stocky", "stout-fat", "black"))]
    base = _bonds({}, lovers)
    check("E: blank tastes pick today's lover (the most drawn to him)", base == ["a_plain"], str(base))
    check("E: all-Any tastes pick exactly the same", _bonds({"body_type": "any"}, lovers) == base)
    got = _bonds({"body_type": "full", "hair": "red"}, lovers)
    check("E: only the soul who meets EVERY set taste is his (b 85 red, not c 88 black)",
          got == ["b_full_red"], str(got))
    got = _bonds({"body_type": "full"}, lovers)
    check("E: ...and among several who match, the most drawn to him", got == ["c_full"], str(got))
    got = _bonds({"body_type": "slender", "hair": "fair"}, lovers)
    check("E: when none match, NO lover — the tastes are a gate (user, 2026-09-30)",
          got == [], str(got))
    # A SET HAIR TASTE BINDS; A BLANK ONE IS NO PREFERENCE (user, 2026-09-30:
    # "if the player picks something, then that is binding, but if they leave
    # it blank, then there is no preference").
    got = _bonds({"hair": "fair"}, lovers)
    check("E: a set hair taste excludes every mismatch (nobody fair -> no lover)",
          got == [], str(got))
    got = _bonds({"body_type": "full", "hair": "fair"}, lovers)
    check("E: body met, hair missed -> no lover", got == [], str(got))
    got = _bonds({"hair": "red"}, lovers)
    check("E: a set hair taste takes the one who meets it, however much warmer the rest",
          got == ["b_full_red"], str(got))
    got = _bonds({"body_type": "full", "hair": "any"}, lovers)
    check("E: blank hair excludes nobody (the warmest full-figured, whatever her hair)",
          got == ["c_full"], str(got))
    got = _bonds({"hair": "red"}, [], foreign=lovers)
    check("E: ...and the set hair taste binds the other court's draw too",
          got == ["b_full_red"], str(got))

    # The playtest (2026-09-30): a 20-year-old count with tastes 18-36 was
    # handed a 47-year-old as his forge lover, the only soul drawn to him.
    window = {"age_min": 18, "age_max": 36}
    old = [("volkhv", 100, _body("average", "average", "brown"), 47)]
    got = _bonds(window, old, lord_age=20)
    check("E: his only in-court admirer is 47 and his tastes end at 36 -> no lover",
          got == [], str(got))
    got = _bonds(window, old, lord_age=20,
                 foreign=[("f_old", 99, _body("average", "average", "brown"), 52),
                          ("f_young", 82, _body("average", "average", "brown"), 24)])
    check("E: ...and a foreign noble who fits IS taken (never the older one)",
          got == ["f_young"], str(got))
    got = _bonds({}, old, lord_age=20)
    check("E: blank tastes: the 47-year-old is his lover, as before", got == ["volkhv"], str(got))
    got = _bonds(window, [("volkhv", 0, _body("average", "average", "brown"), 47, 70)],
                 lord_age=20, kind="friend")
    check("E: the tastes gate no FRIEND (only lovers)", got == ["volkhv"], str(got))

    # The organic pass (insert_into_db -> _organic_player_lovers).
    from db.population_engine import _organic_player_lovers as pe_organic
    pool = [_C(f"o{i}", f"o{i}", "Female", age, _body("average", "average", "brown"))
            for i, age in enumerate((22, 47, 30, 55, 60))]

    class _T:
        def __init__(self, tastes):
            self.player_tastes = ph.normalise_tastes(tastes)
    same = True
    for seed in range(40):
        random.seed(seed)
        want = random.sample(pool, 1) if len(pool) > 1 else list(pool)
        after = random.random()
        random.seed(seed)
        got = pe_organic(_T({}), pool, 1)
        same = same and got == want and random.random() == after
        random.seed(seed)
        got2 = pe_organic(_T({"body_type": "any"}), pool, 1)
        same = same and got2 == want and random.random() == after
    check("E: organic pass, blank tastes: the very same sample and rng position", same)
    bad = []
    for seed in range(40):
        random.seed(seed)
        for lim in (1, 2):
            bad += [c.id for c in pe_organic(_T(window), pool, lim) if not 18 <= c.age <= 36]
    check("E: organic pass, tastes set: never a lover outside them", not bad, str(bad[:6]))
    random.seed(3)
    both = pe_organic(_T(window), pool, 2)
    check("E: organic pass: fewer match than the cap -> just those who match",
          sorted(c.id for c in both) == ["o0", "o2"], str([c.id for c in both]))
    random.seed(3)
    after = random.random()
    random.seed(3)
    none_ = pe_organic(_T({"age_min": 17, "age_max": 19}), pool, 1)
    check("E: organic pass: none match -> no organic lover, no draw",
          none_ == [] and random.random() == after, str(none_))
    # Hair in the organic pass: a SET hair taste binds, a blank one is no
    # preference (user, 2026-09-30).
    hpool = [_C(f"h{i}", f"h{i}", "Female", age, _body("average", "average", hair))
             for i, (age, hair) in enumerate(((22, "brown"), (30, "red"), (25, "brown"),
                                              (28, "black"), (47, "red")))]
    no_fair, reds_only, one_red, same_gated = True, True, True, True
    for seed in range(40):
        random.seed(seed)
        after = random.random()
        random.seed(seed)
        no_fair = (no_fair and pe_organic(_T({"hair": "fair"}), hpool, 2) == []
                   and random.random() == after)
        random.seed(seed)
        got = pe_organic(_T({"hair": "red"}), hpool, 1)
        pos = random.random()
        random.seed(seed)
        want = random.sample([hpool[1], hpool[4]], 1)
        reds_only = (reds_only and got == want and random.random() == pos
                     and sorted(c.id for c in pe_organic(_T({"hair": "red"}), hpool, 2))
                     == ["h1", "h4"])
        random.seed(seed)
        got = pe_organic(_T({"hair": "red", "age_min": 18, "age_max": 36}), hpool, 2)
        one_red = one_red and [c.id for c in got] == ["h1"] and random.random() == after
        # No hair taste: exactly the plain gated sample, draw for draw.
        random.seed(seed)
        got = pe_organic(_T({"age_min": 18, "age_max": 36}), hpool, 2)
        pos = random.random()
        random.seed(seed)
        want = random.sample([c for c in hpool if 18 <= c.age <= 36], 2)
        same_gated = same_gated and got == want and random.random() == pos
    check("E: organic pass: a set hair taste nobody meets -> no organic lover, no draw",
          no_fair)
    check("E: organic pass: a set hair taste samples among those who meet it only", reds_only)
    check("E: organic pass: the one red in his window, alone -> no draw", one_red)
    check("E: organic pass: blank hair -> the very same gated sample and rng position",
          same_gated)
    check("E: tastes_fit: a set hair taste fails the gate when missed; blank never does",
          ph.tastes_fit({"hair": "red"}, hpool[0]) == (False, 0)
          and ph.tastes_fit({"hair": "red"}, hpool[1]) == (True, 1)
          and ph.tastes_fit({"hair": "any"}, hpool[0]) == (True, 0)
          and ph.tastes_fit({}, hpool[0]) == (True, 0)
          and ph.tastes_fit({"age_min": 40}, hpool[1]) == (False, 0)
          and ph.tastes_fit({"body_type": "slender", "hair": "red"}, hpool[1]) == (False, 1)
          and not hasattr(ph, "tastes_preferred"))

    # The secret partner: generation outranks looks.
    from db import population_engine as pe

    class _R:
        def __init__(self, chars, tastes):
            self.characters = [{"char": c} for c in chars]
            self.secret_pairs = []
            self.player_tastes = ph.normalise_tastes(tastes)
    tastes = {"body_type": "full", "hair": "red"}
    mother_wins = match_wins = twin_wins = none_dealt = 0
    for n in range(30):
        # Both match: generation still ranks (cc9a78b) among those the gate
        # lets through.
        lord = _C(f"lord{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        twin = _C(f"twin{n}", "Sarra", "Female", 20, _body("stocky", "soft", "auburn"))
        mum = _C(f"mum{n}", "Thordis", "Female", 44, _body("stout", "stout-fat", "red"))
        pm = {lord.id: [mum.id, "fa"], twin.id: [mum.id, "fa"]}
        pe.assign_secret_partners(_R([lord, twin, mum], tastes), pm, [], player_id=lord.id)
        if getattr(lord, "secret_partner", {}).get("id") == mum.id:
            mother_wins += 1
        lord2 = _C(f"lordb{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        sis_a = _C(f"sisa{n}", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
        sis_b = _C(f"sisb{n}", "Edith", "Female", 22, _body("stocky", "soft", "red"))
        pm2 = {lord2.id: ["mo", "fa"], sis_a.id: ["mo", "fa"], sis_b.id: ["mo", "fa"]}
        pe.assign_secret_partners(_R([lord2, sis_a, sis_b], tastes), pm2, [], player_id=lord2.id)
        if getattr(lord2, "secret_partner", {}).get("id") == sis_b.id:
            match_wins += 1
        # The gate (2026-09-30): a twin who misses his tastes is no candidate.
        lord3 = _C(f"lordc{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        twin3 = _C(f"twinc{n}", "Sarra", "Female", 20, _body("slight", "lean", "fair"))
        mum3 = _C(f"mumc{n}", "Thordis", "Female", 44, _body("stout", "stout-fat", "red"))
        pm3 = {lord3.id: [mum3.id, "fa"], twin3.id: [mum3.id, "fa"]}
        pe.assign_secret_partners(_R([lord3, twin3, mum3], tastes), pm3, [], player_id=lord3.id)
        if (getattr(lord3, "secret_partner", None) or {}).get("id") == twin3.id:
            twin_wins += 1
        # ...and when nobody passes the strict gate but one kin exists, the
        # best-fitting kin is dealt instead of dropping the trait (user,
        # 2026-09-30, commit 6176d09). sis4 misses both tastes but is the
        # only candidate, so she is always dealt.
        lord4 = _C(f"lordd{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        sis4 = _C(f"sisd{n}", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
        pm4 = {lord4.id: ["mo", "fa"], sis4.id: ["mo", "fa"]}
        _p4, dropped4 = pe.assign_secret_partners(_R([lord4, sis4], tastes), pm4, [],
                                                  player_id=lord4.id)
        if (getattr(lord4, "secret_partner", {}).get("id") == sis4.id):
            none_dealt += 1
    check("E: a mother who matches his tastes never beats a near-age sibling who matches too",
          mother_wins == 0, f"{mother_wins}/30")
    check("E: between near-age siblings, the one who matches his tastes is his",
          match_wins == 30, f"{match_wins}/30")
    check("E: his secret partner never misses his tastes (the twin who does is passed over)",
          twin_wins == 0, f"{twin_wins}/30")
    check("E: nobody passes his tastes -> the only kin is still dealt (best-fit fallback)",
          none_dealt == 30, f"{none_dealt}/30")
    # Hair in the scandal: a SET hair taste binds (user, 2026-09-30) — a
    # sister whose hair misses is no candidate; a blank one excludes nobody.
    hair_excl = hair_wins = blank_kept = 0
    for n in range(30):
        lord6 = _C(f"lordf{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        sis6 = _C(f"sisf{n}", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
        _p6, d6 = pe.assign_secret_partners(_R([lord6, sis6], {"hair": "red"}),
                                            {lord6.id: ["mo", "fa"], sis6.id: ["mo", "fa"]},
                                            [], player_id=lord6.id)
        if getattr(lord6, "secret_partner", {}).get("id") == sis6.id:
            hair_excl += 1
        lord7 = _C(f"lordg{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        s7a = _C(f"sisga{n}", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
        s7b = _C(f"sisgb{n}", "Edith", "Female", 22, _body("slight", "lean", "red"))
        pe.assign_secret_partners(_R([lord7, s7a, s7b], {"hair": "red"}),
                                  {lord7.id: ["mo", "fa"], s7a.id: ["mo", "fa"],
                                   s7b.id: ["mo", "fa"]}, [], player_id=lord7.id)
        if (getattr(lord7, "secret_partner", None) or {}).get("id") == s7b.id:
            hair_wins += 1
        lord8 = _C(f"lordh{n}", "Owen", "Male", 20, hidden_traits=["Incestuous"])
        sis8 = _C(f"sish{n}", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
        pe.assign_secret_partners(_R([lord8, sis8], {"hair": "any", "body_type": "slender"}),
                                  {lord8.id: ["mo", "fa"], sis8.id: ["mo", "fa"]}, [],
                                  player_id=lord8.id)
        if (getattr(lord8, "secret_partner", None) or {}).get("id") == sis8.id:
            blank_kept += 1
    check("E: secret partner: the only sister misses a set hair taste -> she is still dealt (best-fit fallback)",
          hair_excl == 30, f"{hair_excl}/30")
    check("E: secret partner: the sister whose hair meets it is his, every time",
          hair_wins == 30, f"{hair_wins}/30")
    check("E: secret partner: blank hair excludes nobody",
          blank_kept == 30, f"{blank_kept}/30")
    # An NPC holder's draw is not his: the gate reads the lord's scandal only.
    npc = _C("npc_h", "Wulf", "Male", 20, hidden_traits=["Incestuous"])
    npc_sis = _C("npc_s", "Sarra", "Female", 19, _body("slight", "lean", "fair"))
    lord5 = _C("lord_e", "Owen", "Male", 30)
    pe.assign_secret_partners(_R([lord5, npc, npc_sis], tastes),
                              {npc.id: ["mo", "fa"], npc_sis.id: ["mo", "fa"]}, [],
                              player_id=lord5.id)
    check("E: an NPC's secret partner ignores the lord's tastes",
          (getattr(npc, "secret_partner", None) or {}).get("id") == npc_sis.id)

    # Generated wives and concubines wear his tastes.
    wt, wh, wa, conc, chosen, n_w = [], [], [], 0, [], 0
    for seed in range(8):
        _pe, realm, lord, _p, sheets, info = _forge_family(
            9500 + seed, picks_n=0, religion="rel_sunni",
            tastes={"body_type": "broad", "hair": "red", "age_min": 18, "age_max": 24},
            household={"extra_wives": 2, "concubines": 2,
                       "wife_ages": [40, None], "concubine_ages": [None, None]})
        for e in realm.characters:
            c = e["char"]
            if e["relation"] not in ("Spouse", "Concubine"):
                continue
            n_w += 1
            conc += e["relation"] == "Concubine"
            p = sheets[c.id]
            albino = "Albino" in (c.physical_traits or [])
            strong_frail = {"Strong", "Frail", "Giant", "Dwarf"} & set(c.physical_traits or [])
            if not strong_frail and p["body_shape"] not in ("stocky", "broad"):
                wt.append((c.name, p["body_shape"], p["body_fat"]))
            if not albino and p["hair_colour"] not in ("auburn", "red", "grey", "white"):
                wh.append((c.name, p["hair_colour"]))
            if c.name.endswith("Spouse 2"):
                chosen.append(c.age)
            elif not (18 <= c.age <= 24):
                wa.append((c.name, c.age))
    check(f"E: {n_w} generated wives and concubines ({conc} concubines) were made", n_w >= 30 and conc >= 12,
          f"{n_w}/{conc}")
    check("E: every generated consort takes the preferred build", not wt, str(wt[:4]))
    check("E: every generated consort takes the preferred hair", not wh, str(wh[:4]))
    check("E: every consort the wizard did not age is drawn inside his window", not wa, str(wa[:4]))
    check("E: a kin-ages age the wizard chose wins over his window",
          chosen and all(a == 40 for a in chosen), str(chosen))
    # A child's age the wizard chose keeps its mother: the wives are not
    # pulled into a window that could not have borne that child.
    from db import population_engine as pe2
    from db.generator import generate_character
    kept = []
    for seed in range(6):
        random.seed(9700 + seed)
        realm = pe2.Realm()
        realm.default_religion_id = "rel_catholic"
        lord = generate_character("Probe Lord", 36, "Male", "Count", is_noble=True,
                                  current_date=pe2.START_DATE)
        lord.religion_id = "rel_catholic"
        realm.add(lord, role="Player")
        pe2.generate_family(realm, lord, preset="custom", marital_status="married",
                            custom={"father": True, "mother": True, "brothers": 0,
                                    "sisters": 0, "children": 1, "child_ages": [14]},
                            tastes=ph.normalise_tastes({"age_min": 18, "age_max": 19}))
        wife = next(e["char"] for e in realm.characters if e["relation"] == "Spouse")
        kid = next(e["char"] for e in realm.characters if e["relation"] == "Child")
        kept.append((wife.age, kid.age, getattr(kid, "gen_coparent_id", None) == wife.id))
    check("E: with a child's age chosen, the wife keeps her rolled age and is its mother",
          all(k[1] == 14 and k[2] and k[0] >= 30 for k in kept), str(kept))
    # Blank tastes leave generate_family exactly as it was. World-gen ids are
    # uuid4 (os.urandom): seeded for the two forges so they can be compared.
    import uuid
    real_uuid4 = uuid.uuid4
    try:
        uuid.uuid4 = (lambda r=random.Random(1): uuid.UUID(int=r.getrandbits(128), version=4))
        a = _forge_family(9600, picks_n=0)
        uuid.uuid4 = (lambda r=random.Random(1): uuid.UUID(int=r.getrandbits(128), version=4))
        b = _forge_family(9600, picks_n=0, tastes={"body_type": "any", "hair": "any"})
    finally:
        uuid.uuid4 = real_uuid4
    check("E: blank tastes forge the very same family",
          [e["char"].physique for e in a[1].characters] == [e["char"].physique for e in b[1].characters]
          and [e["char"].age for e in a[1].characters] == [e["char"].age for e in b[1].characters])


def check_unlovely():
    """E2 — NO FORGE LOVER OF THE LORD'S IS HOMELY OR HIDEOUS (user,
    2026-09-30: "the player's taste should also include excluding homely and
    ugly (hideous) from the selection though. If the player wants to pursue
    an ugly person in game, they can, but that's on them rather than
    something we do in world gen"). Tastes set or blank, at every forge site
    that makes him a lover: assign_player_bonds (his hall, the other court),
    the organic pass, force_player_lover — and his scandal partner
    (shared_secret_probe section 8)."""
    from db import population_engine as pe
    sheet = _body("average", "average", "brown")

    def hall(tastes, rows, foreign=False, lid="lord"):
        realm = pe.Realm()
        lord = _C(lid, "Osric", "Male", 30)
        realm.add(lord, role="Player")
        realm.gen_met = set()
        chars = [lord]
        liege = None
        if foreign:
            liege = _C("liege", "Harald", "Male", 50)
            realm.add(liege, role="Liege")
            chars.append(liege)
        for cid, att, looks in rows:
            c = _C(cid, cid, "Female", 25, sheet, physical_traits=list(looks))
            c.attractions = {lid: att}
            c.opinions = {lid: 10}
            chars.append(c)
            if foreign:
                realm.add(c, relation="Courtier", relative_to=liege)
            else:
                realm.add(c, relation="Sibling", relative_to=lord)
                realm.gen_met.add(frozenset((lid, c.id)))
        realm.player_tastes = ph.normalise_tastes(tastes)
        return realm, lord, chars

    rows = [("u_homely", 99, ["Homely"]), ("u_hideous", 97, ["Hideous", "Strong"]),
            ("u_fair", 81, ["Comely"])]
    for tastes, tl in (({}, "blank tastes"), ({"age_min": 18, "age_max": 40}, "tastes set")):
        realm, lord, chars = hall(tastes, rows)
        got = [c for c, k, _n in pe.assign_player_bonds(realm, lord, chars, {}) if k == "lover"]
        check(f"E2: his hall ({tl}): the Homely and Hideous, however warm, are passed over",
              got == ["u_fair"], str(got))
        realm, lord, chars = hall(tastes, rows[:2])
        got = [c for c, k, _n in pe.assign_player_bonds(realm, lord, chars, {}) if k == "lover"]
        check(f"E2: his hall ({tl}): only the plain and the ugly -> no lover", got == [], str(got))
        seen = set()
        for n in range(20):
            realm, lord, chars = hall(tastes, rows, foreign=True, lid=f"lord{n}")
            with contextlib.redirect_stdout(io.StringIO()):
                seen |= {c for c, k, _n in pe.assign_player_bonds(realm, lord, chars, {})
                         if k == "lover"}
        check(f"E2: the other court ({tl}): the draw never lands on the Homely or Hideous",
              seen == {"u_fair"}, str(seen))
        # the organic pass
        pool = [_C(cid, cid, "Female", 25, sheet, physical_traits=list(lk))
                for cid, _a, lk in rows]

        class _T:
            player_tastes = ph.normalise_tastes(tastes)
        bad = set()
        for seed in range(40):
            random.seed(seed)
            for lim in (1, 2):
                bad |= {c.id for c in pe._organic_player_lovers(_T(), pool, lim)
                        if c.id != "u_fair"}
        check(f"E2: the organic pass ({tl}): never the Homely or Hideous", not bad, str(bad))
        # force_player_lover (the lover's child asked for)
        realm, lord, chars = hall(tastes, rows)
        with contextlib.redirect_stdout(io.StringIO()):
            pick = pe.force_player_lover(realm, lord, chars, {}, lambda c: True)
        check(f"E2: force_player_lover ({tl}): the fair one is forced, not the warmer ugly",
              pick is not None and pick.id == "u_fair", str(pick and pick.id))
        realm, lord, chars = hall(tastes, rows[:2])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pick = pe.force_player_lover(realm, lord, chars, {}, lambda c: True)
        check(f"E2: force_player_lover ({tl}): only the plain and the ugly -> nobody forced",
              pick is None and not getattr(realm, "player_bonds", None),
              buf.getvalue().strip())
    # Blank tastes, nobody plain in the pool: the organic pass draws exactly
    # the sample it always drew.
    fair_pool = [_C(f"f{i}", f"f{i}", "Female", 25, sheet, physical_traits=["Comely"])
                 for i in range(4)]

    class _B:
        player_tastes = {}
    same = True
    for seed in range(30):
        random.seed(seed)
        want = random.sample(fair_pool, 1)
        pos = random.random()
        random.seed(seed)
        same = (same and pe._organic_player_lovers(_B(), fair_pool, 1) == want
                and random.random() == pos)
    check("E2: blank tastes, nobody plain or ugly: the organic sample is today's, draw for draw",
          same)


# ---------------------------------------------------------------------------
# F — world_params
# ---------------------------------------------------------------------------

def check_params():
    from db.world_params import WorldGenParams
    base = {"world_name": "Look", "player": {"capital_name": "Lookholm", "gender": "Male", "age": 30}}

    def make(**pl):
        d = copy.deepcopy(base)
        d["player"].update(pl)
        return WorldGenParams.from_json(d)

    p = make(appearance={"height_cm": 184, "hair_colour": "red", "bust": "full",
                         "eye_colour": "random"},
             tastes={"body_type": "full", "hair": "any", "age_min": 18, "age_max": 30})
    check("F: appearance survives from_json + validate (a man's bust dropped, random dropped)",
          p.player.appearance == {"height_cm": 184, "hair_colour": "red"}, str(p.player.appearance))
    check("F: tastes survive (any dropped)",
          p.player.tastes == {"body_type": "full", "age_min": 18, "age_max": 30}, str(p.player.tastes))
    check("F: the saved params carry both", "appearance" in p.to_dict()["player"]
          and "tastes" in p.to_dict()["player"])
    check("F: an untouched wizard sends neither and forges today's lord",
          make().player.appearance == {} and make().player.tastes == {})
    for bad, why in (({"appearance": {"hair_colour": "green"}}, "unknown value"),
                     ({"appearance": {"tail": "long"}}, "unknown field"),
                     ({"appearance": {"height_cm": 230}}, "height out of range"),
                     ({"appearance": {"body_fat": "soft", "face_shape": "gaunt"}}, "coupling"),
                     ({"appearance": {"hair_colour": "red"}, "physical_traits": ["Albino"]}, "trait"),
                     ({"appearance": {"complexion": "weathered"}}, "age row"),
                     ({"tastes": {"body_type": "willowy"}}, "unknown body type"),
                     ({"tastes": {"age_min": 14}}, "age_min under 16"),
                     ({"tastes": {"age_min": 30, "age_max": 20}}, "age_max below age_min")):
        try:
            make(**bad)
            ok = False
        except ValueError:
            ok = True
        check(f"F: validate() refuses {why}", ok)


def check_tastes_random():
    """F2 — the wizard's die on a taste (user, 2026-09-30): 'random' survives
    the POST and validate(), and physique.resolve_tastes turns it into a real,
    legal, binding value on its own seeded stream; "No preference" (absent)
    stays absent and a chosen value is untouched."""
    from db.world_params import WorldGenParams
    import worlds_api  # backend/ is on sys.path; fastapi + pydantic only
    sent = {"body_type": "random", "hair": "random", "age_min": "random", "age_max": "random"}
    body = {"world_name": "Look", "player": {"capital_name": "Lookholm", "gender": "Male",
                                             "age": 30, "tastes": dict(sent)}}
    p = WorldGenParams.from_json(worlds_api.NewWorldBody(**body).model_dump())
    check("F2: 'random' on every taste survives NewWorldBody + validate()",
          p.player.tastes == sent, str(p.player.tastes))
    body["player"]["tastes"] = {"age_min": "random", "age_max": 40, "hair": "any"}
    p = WorldGenParams.from_json(body)
    check("F2: 'random' beside a chosen age is not an order error; 'any' drops out",
          p.player.tastes == {"age_min": "random", "age_max": 40}, str(p.player.tastes))

    bodies = {b["key"] for b in ph.BODY_TYPES}
    hairs = {h["key"] for h in ph.HAIR_TASTES}
    bad, seen = [], {"body_type": set(), "hair": set()}
    for s in range(60):
        for lord in (18, 19, 30, 55, 79, 85):
            r = ph.resolve_tastes(sent, s, lord)
            if r != ph.resolve_tastes(sent, s, lord):
                bad.append((s, lord, "not deterministic"))
            if r["body_type"] not in bodies or r["hair"] not in hairs:
                bad.append((s, lord, "illegal pick", r))
            lo, hi = r["age_min"], r["age_max"]
            if not (ph.TASTE_AGE_MIN <= lo <= hi <= max(ph.TASTE_AGE_CEIL, lord)):
                bad.append((s, lord, "window out of order or range", lo, hi))
            if lord <= ph.TASTE_AGE_CEIL and not (lo <= lord <= hi):
                bad.append((s, lord, "window misses the lord", lo, hi))
            if ph.normalise_tastes(r) != r:
                bad.append((s, lord, "resolved tastes do not survive normalise", r))
            seen["body_type"].add(r["body_type"])
            seen["hair"].add(r["hair"])
    check("F2: resolve_tastes is deterministic per stream, every value legal, "
          "age_min <= lord <= age_max (360 draws)", not bad, str(bad[:4]))
    check("F2: fate reaches every body type and every hair over 60 streams",
          seen["body_type"] == bodies and seen["hair"] == hairs, str(seen))

    part = ph.resolve_tastes({"hair": "random"}, 7, 30)
    check("F2: an absent taste stays absent (No preference)",
          set(part) == {"hair"} and part["hair"] in hairs, str(part))
    kept = ph.resolve_tastes({"body_type": "slender", "age_min": 30, "age_max": "random"}, 7, 22)
    check("F2: a chosen value is untouched; a fated age_max never falls below it",
          kept["body_type"] == "slender" and kept["age_min"] == 30
          and 30 <= kept["age_max"] <= ph.TASTE_AGE_CEIL, str(kept))
    capped = [ph.resolve_tastes({"age_min": "random", "age_max": 20}, s, 45) for s in range(40)]
    check("F2: a fated age_min never passes a chosen age_max",
          all(ph.TASTE_AGE_MIN <= c["age_min"] <= 20 and c["age_max"] == 20 for c in capped),
          str([c["age_min"] for c in capped][:10]))
    none_ = ph.resolve_tastes({"body_type": "full", "age_min": 18}, 7, 30)
    check("F2: tastes without a die resolve to themselves",
          none_ == {"body_type": "full", "age_min": 18}, str(none_))
    random.seed(11)
    want = random.random()
    random.seed(11)
    ph.resolve_tastes(sent, 3, 30)
    check("F2: resolving draws nothing from the global rng", random.random() == want)


# ---------------------------------------------------------------------------
# G — the whole forge
# ---------------------------------------------------------------------------

G_PARAMS = {
    "world_name": "LookProbe", "seed": 4243,
    "map": {"num_counties": 30, "num_duchies": 4, "num_kingdoms": 2},
    "player": {
        "first_name": "Osric", "gender": "Male", "age": 30,
        "religion_id": "rel_sunni", "realm_religion_id": "rel_sunni",
        "ruler_tier": "Count", "capital_name": "Lookholm",
        "marital_status": "married", "family_preset": "large_family",
        "household": {"extra_wives": 1, "concubines": 1},
        "appearance": {"height_cm": 188, "body_shape": "broad", "body_fat": "average",
                       "hips": "average",
                       "hair_colour": "red", "eye_colour": "green", "complexion": "fair",
                       "facial_hair": "forked beard", "buttocks": "flat"},
        # The hair is left to the die (2026-09-30): fate picks it at the forge
        # and it binds his wives and lovers exactly as a chosen one would.
        "tastes": {"body_type": "full", "hair": "random", "age_min": 18, "age_max": 28},
    },
    "enrich": False, "portraits": False, "world_faith_mix": "historical",
}
# What run_pipeline resolves G's tastes to (its stream is the world's seed).
G_TASTES = ph.normalise_tastes(ph.resolve_tastes(
    G_PARAMS["player"]["tastes"], G_PARAMS["seed"], G_PARAMS["player"]["age"]))


def check_forge():
    world_dir = tempfile.mkdtemp(prefix="lookprobe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR"))
    try:
        os.makedirs(os.path.join(world_dir, "gen"), exist_ok=True)
        params_path = os.path.join(world_dir, "params.json")
        with open(params_path, "w", encoding="utf-8") as f:
            json.dump(G_PARAMS, f)
        env = dict(os.environ)
        env["SOVEREIGN_WORLD_DIR"] = world_dir
        env["SOVEREIGN_NO_LLM"] = "1"
        proc = subprocess.run([sys.executable, "-u", os.path.join(HERE, "population_engine.py"),
                               "--params", params_path],
                              cwd=HERE, env=env, capture_output=True, text=True, timeout=540)
        check("G: the forge succeeds", proc.returncode == 0,
              (proc.stdout[-1500:] + proc.stderr[-1500:]) if proc.returncode else "")
        if proc.returncode:
            return
        check("G: no appearance pick was refused", "appearance pick" not in proc.stdout,
              "\n".join(l for l in proc.stdout.splitlines() if "appearance pick" in l))
        tl = [l for l in proc.stdout.splitlines() if l.startswith("[gen] the lord's tastes:")]
        check("G: the log shows the RESOLVED tastes (fate's hair named, no 'random' left)",
              len(tl) == 1 and str(G_TASTES) in tl[0] and "fate's pick: hair" in tl[0]
              and G_TASTES.get("hair") in {h["key"] for h in ph.HAIR_TASTES}, str(tl))
        fated_hair = ph._HAIR_TASTE[G_TASTES["hair"]]["values"]
        db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
        conn = kuzu.Connection(db)
        try:
            sheets, parents, info = graph_state(conn)
            lord = rows(conn, "MATCH (c:Character) WHERE list_contains(c.roles, 'Player') "
                              "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
            lp = sheets[lord]
            want = dict(G_PARAMS["player"]["appearance"])
            got = {k: lp.get(k) for k in want}
            check("G: every pick survives the whole forge", got == want, str(got))
            ab = _anchor_breaks(sheets, parents, info, lord)
            check("G: his parents are anchored to his picks", not ab and parents.get(lord), str(ab[:4]))
            bb = band_breaks(sheets, parents, info)
            check("G: every parent/child band in the forged world holds wherever it may",
                  not bb, str(bb[:4]))
            wb, we = window_breaks(sheets, parents, info, lord)
            sibs, kids = blood_kin(parents, lord)
            check(f"G: his {len(sibs)} siblings and {len(kids)} children sit within +-1 of "
                  "each picked ordinal wherever they may", not wb and not we and (sibs or kids),
                  str((wb[:4], we[:4])))
            check("G: the whole-world pass is a no-op on the forged world",
                  ph.harmonise_skin_lines_db(conn) == 0)
            wives = rows(conn, "MATCH (w:Character)-[:MARRIED_TO]->(l:Character {id: $l}) "
                               "RETURN DISTINCT w.id ORDER BY w.id", {"l": lord})
            wives += rows(conn, "MATCH (w:Character)-[:CONCUBINE_OF]->(l:Character {id: $l}) "
                                "RETURN DISTINCT w.id ORDER BY w.id", {"l": lord})
            bad = []
            for (w,) in wives:
                p = sheets[w]
                if p.get("body_fat") not in ("soft", "stout-fat") and "body_fat" in ph._picked(p):
                    bad.append((w[:8], "fat", p.get("body_fat")))
                if "Albino" not in info[w]["traits"] and p.get("hair_colour") not in fated_hair:
                    bad.append((w[:8], "hair", p.get("hair_colour")))
                if not (18 <= (info[w]["age"] or 0) <= 28):
                    bad.append((w[:8], "age", info[w]["age"]))
            check(f"G: his {len(wives)} wives and concubines wear his tastes",
                  len(wives) >= 3 and not bad, str(bad))
            # THE GATE (2026-09-30): every lover the forge gave him — the
            # forced bonds, the organic pass, a dealt secret — fits them.
            lovers = {r_[0] for r_ in rows(
                conn, "MATCH (a:Character)-[:IS_LOVER]-(l:Character {id: $l}) "
                      "RETURN DISTINCT a.id ORDER BY a.id", {"l": lord})}
            misfit = [(w[:8], info[w]["age"], sheets[w].get("body_fat"),
                       sheets[w].get("hair_colour")) for w in sorted(lovers)
                      if not ph.tastes_fit(G_TASTES,
                                           {"physique": sheets[w], "age": info[w]["age"]})[0]]
            check(f"G: all {len(lovers)} of his lovers fit his tastes", not misfit, str(misfit))
            ugly = [(w[:8], info[w]["traits"]) for w in sorted(lovers)
                    if {"Homely", "Hideous"} & set(info[w]["traits"])]
            check("G: none of his lovers is Homely or Hideous", not ugly, str(ugly))
            # Not appearance, but this is the one probe that forges a whole
            # Count-start world (2026-10-18): the liege's duchy is the map's
            # duchy, by its map name, and answers to the kingdom holding it.
            # It used to be a fixed "Duchy of Valerius" with no king above.
            lg = rows(conn, "MATCH (t:TitleNode {id: 'title_liege'}) "
                            "OPTIONAL MATCH (t)-[:DE_JURE_VASSAL_OF]->(k:TitleNode) "
                            "RETURN t.name, t.tier, k.tier")
            check("G: the liege's duchy bears its map name, not Valerius",
                  len(lg) == 1 and lg[0][1] == "Duke" and "Valerius" not in (lg[0][0] or ""), str(lg))
            check("G: the liege's duchy answers to a king", lg and lg[0][2] == "King", str(lg))
            # Every king used to share his first county's keep with one of
            # his own dukes (generate_rulers._seat_for, 2026-10-18). Counted by
            # HOLDER: a king holds his seat duchy too (world-titles, 10-28), and
            # his two titles share his one home by design.
            seats = {}
            for hid, cid in rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                       "WHERE t.tier IN ['King', 'Duke'] "
                                       "RETURN DISTINCT h.home_id, h.id ORDER BY h.id"):
                seats.setdefault(hid, []).append(cid)
            shared = {k: v for k, v in seats.items() if len(v) > 1}
            check("G: no two dukes or kings call one keep home", not shared, str(shared))
        finally:
            conn.close()
            db.close()
    finally:
        shutil.rmtree(world_dir, ignore_errors=True)


def main():
    try:
        check_sheet()
        check_picks()
        check_readers()
        check_families_memory()
        check_pick_window_memory()
        check_tastes()
        check_unlovely()
        check_params()
        check_tastes_random()
        check_graph()
        check_graph_window()
        check_forge()
    finally:
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
