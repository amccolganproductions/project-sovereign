"""The fit's numbers in ONE store, adjustable from outside the code.

Every number that decides how cloth sits on a body -- how big a garment is
cut, how freely it hangs, how the sleeve falls, the gaps between layers --
is a KNOB here, with the value the code used to carry as its default. The
fit reads them through `v(key, b, body)`; nothing is read from a module
constant any more, so a tweak made in the Fit Studio (fitstudio/) is the
value the bake uses.

A tweak has a SCOPE: which garment ("*" = every garment) and which BUILD of
body ("*" = every build; "slim", "average", "heavy"). Stored as

    {"version": 1, "tweaks": {"<garment|*>": {"<build|*>": {"<knob>": value}}}}

in spikes/mannequin/fit_tweaks.json (read once at import; `use()` swaps the
set in a running process). For one garment on one body a knob resolves, most
specific first:  garment+build, garment+every build, every garment+build,
every garment+every build, the default. Builds are not classes with edges:
a body's BMI is placed between the anchors SLIM 18 / AVERAGE 23 / HEAVY 31
and the knob is interpolated between the values those builds resolve to, so
two people either side of a line never jump apart.

MANNEQUIN_FIT_TWEAKS=off ignores the file (the code's defaults: fitstudio/
regress.py, and a 'before' bake).

Values are in the code's own units (metres, a multiplier, passes); each
knob says how the studio should show it (`show`: "mm", "x", "n").
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import pathlib

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
FILE = HERE.parent / "fit_tweaks.json"

BUILDS = (("slim", 18.0), ("average", 23.0), ("heavy", 31.0))
BUILD_NAMES = tuple(n for n, _ in BUILDS)
NEUTRAL_BMI = 22.0

# slots whose CUT the ease knobs change (never hair, beards, veils, belts,
# jewels, footwear or hose: those are shaped on what they sit on)
EASE_SLOTS = ("body", "over", "outer")

# the regions of a garment's cut, by the skin it was cut over
REGIONS = (
    ("collar", ("neck", "head")),
    ("shoulders", ("clavicle.L", "clavicle.R")),
    ("chest", ("chest", "spine_mid")),
    ("waist", ("spine_lower",)),
    ("hips", ("root", "hips", "thigh.L", "thigh.R", "shin.L", "shin.R", "foot.L", "foot.R")),
    ("upper_sleeve", ("upperarm.L", "upperarm.R")),
    ("forearm", ("forearm.L", "forearm.R")),
    ("cuff", ("hand.L", "hand.R")),
)
REGION_NAMES = tuple(r for r, _ in REGIONS)


def _k(key, group, label, default, lo, hi, step, show, help_):
    return dict(key=key, group=group, label=label, default=default, min=lo, max=hi, step=step,
                show=show, help=help_)


_EASE_HELP = ("How big the garment is cut here, as a multiple of how it is cut now. "
              "1 is today's cut, 0.5 halves the space between cloth and skin, 0 lies on the skin.")

KNOBS = [
    # --- gravity: cloth rests where the body carries it, and stands off only
    # where it hangs (user, 2026-11-11: "it's fine to have that much gap under
    # hanging places, it just shouldn't be that the whole way around, like on
    # the shoulders")
    _k("rest.amount", "Rests and hangs", "Rests where the body carries it", 0.0, 0.0, 1.0, 0.05, "x",
       "Cloth lies down on every surface that faces upward (shoulder tops, the slope of the upper chest and back, "
       "the back of the neck, the top of a bust or belly) and keeps its looseness only where it hangs. "
       "0 is today's cut, the same space all the way round; 1 rests fully."),
    _k("rest.gap", "Rests and hangs", "Space under resting cloth", 0.004, 0.001, 0.015, 0.0005, "mm",
       "The space left between resting cloth and the skin (or the layer) under it. LOWER rests closer; "
       "below the skin gap (Gaps: cloth off the skin) it makes no difference."),
    _k("rest.slope", "Rests and hangs", "How steep a surface still carries cloth", 0.55, 0.2, 0.95, 0.05, "n",
       "Lower: only nearly flat tops carry cloth. Higher: slopes carry it too, so the resting reaches further "
       "down the chest, the back and round the shoulder."),
    _k("ease.all", "Rests and hangs", "Looseness of the whole garment", 1.0, 0.0, 1.6, 0.05, "x",
       "The one big lever: every part of the cut at once. 1 is today's cut (an overtunic stands about 35 mm off "
       "the body all round, a cote 25 mm); 0.5 halves that; 0 lies on the skin. The sliders under Cut then adjust "
       "one region against this."),
    _k("belt.cinch", "Rests and hangs", "A belt draws the cloth in", 0.0, 0.0, 1.0, 0.05, "x",
       "Under a belt, cord or girdle the cloth is pulled in onto the body (and onto the clothes beneath), "
       "blousing above it and springing out below. 0 is today: the belt rides on the loose cloth like a hoop. "
       "1 pulls it all the way in to the slack set under Belt."),
    _k("sleeve.lie", "Rests and hangs", "A sleeve lies on the arm", 0.0, 0.0, 1.0, 0.05, "x",
       "Each sleeve is slid over so that it rests on the side of the arm that is uppermost when the elbow bends, "
       "and all its fullness hangs below. Standing, the sleeve trails a little behind the arm; gesturing, it lies "
       "on top of the forearm instead of floating round it. 0 is today: the arm runs down the middle of the sleeve."),
    _k("belt.height", "Rests and hangs", "Belt at the natural waist", 0.0, 0.0, 1.0, 0.05, "x",
       "0 is today's line, low on the waist near the hips. 1 puts a waist belt (and the cloth's own belt line) "
       "at the narrowest part of this person's trunk. Hip belts stay on the hips. Set it for every garment: "
       "it is one line for the whole figure."),
    # (a label names what grows as the slider goes UP: this one read "How tight
    # the belt holds" and the user, wanting it tight, pushed it to the top --
    # 30 mm of slack)
    _k("cloak.rest", "Rests and hangs", "A cloak lies on the shoulders", 1.0, 0.0, 1.0, 0.05, "x",
       "The upper part of a cloak or mantle is laid down onto the shoulders, the upper chest and back and the "
       "clothes over them. At 0 it is the stiff cone it was, standing clear of the shoulders with its front edges "
       "in the air."),
    _k("belt.gap", "Rests and hangs", "Slack under the belt", 0.006, 0.001, 0.03, 0.001, "mm",
       "The space left between the cloth and what is under it at the belt. LOWER is tighter: "
       "a few millimetres holds the cloth on the body."),
    _k("belt.blouse", "Rests and hangs", "How far the belt's pull reaches", 0.12, 0.03, 0.3, 0.01, "mm",
       "The height above the belt over which the cloth eases back out to its own looseness (half as far below). "
       "Short gives a sharp tuck with cloth blousing over the belt; long tapers the whole trunk to the waist."),
    # --- the cut: how much bigger than the body the garment is, by region
    _k("ease.collar", "Cut", "Collar and neck", 1.0, 0.0, 1.6, 0.05, "x",
       _EASE_HELP + " The ring of the neckline and anything standing round the neck."),
    _k("ease.shoulders", "Cut", "Shoulders and upper chest", 1.0, 0.0, 1.6, 0.05, "x",
       _EASE_HELP + " From the base of the neck out to the shoulder point, front and back."),
    _k("ease.chest", "Cut", "Chest and back", 1.0, 0.0, 1.6, 0.05, "x", _EASE_HELP),
    _k("ease.waist", "Cut", "Waist and belly", 1.0, 0.0, 1.6, 0.05, "x", _EASE_HELP),
    _k("ease.hips", "Cut", "Hips and seat", 1.0, 0.0, 1.6, 0.05, "x",
       _EASE_HELP + " A skirt sewn on below follows the hips in or out."),
    _k("ease.upper_sleeve", "Cut", "Upper sleeve", 1.0, 0.0, 1.6, 0.05, "x", _EASE_HELP),
    _k("ease.forearm", "Cut", "Forearm", 1.0, 0.0, 1.6, 0.05, "x", _EASE_HELP),
    _k("ease.cuff", "Cut", "Cuff and wrist", 1.0, 0.0, 1.6, 0.05, "x", _EASE_HELP),
    _k("full.skirt", "Cut", "Skirt fullness", 1.0, 0.6, 1.5, 0.02, "x",
       "How far the skirt flares between the hips and the hem. Under 1 it falls straighter, over 1 it spreads."),
    _k("full.cape", "Cut", "Cloak fullness", 1.0, 0.6, 1.5, 0.02, "x",
       "How far a cloak or mantle spreads below the shoulders."),
    _k("carve.depth", "Cut", "Thickness of fur and carved edges", 1.0, 0.0, 1.5, 0.05, "x",
       "How thick the carved relief stands: a fur collar or fur band, rolled and trimmed edges, carved pleats. "
       "1 is today's; lower lays a fur mantle's collar flatter on the shoulders."),
    # --- the hang: how cloth falls from the body
    _k("hang.strength", "Hang", "Hangs free of the body", 1.0, 0.0, 1.0, 0.05, "x",
       "At 1 (today) the cloth is carried out to a tent round the trunk: straight across the back between the "
       "shoulders, straight down from the chest and shoulder blades. That is the barrel in the see-through view. "
       "At 0 it follows the body at its own looseness."),
    _k("hang.hull", "Hang", "Spans straight across the trunk", 1.0, 0.0, 1.0, 0.05, "x",
       "The barrel-maker inside the hang: at 1 the cloth is stretched straight across every hollow ROUND the trunk "
       "(between the shoulders across the back, from the chest round to the arm). At 0 the hang only works "
       "downward: cloth still falls from a bust, a chest or a belly instead of tucking under it, without the barrel. "
       "Try 'Hangs free' back up near 1 with this at 0."),
    _k("hang.back", "Hang", "How much the back hangs", 1.0, 0.0, 1.0, 0.05, "x",
       "The back's share of the hang: at 1 cloth runs straight from the shoulder blades to the seat, bridging the "
       "hollow of the back; at 0 the back follows the body and only the front falls free."),
    _k("hang.max_lift", "Hang", "Most it may hang out", 0.05, 0.0, 0.08, 0.002, "mm",
       "The furthest the hang may carry cloth out from where it was cut."),
    _k("hang.bridge", "Hang", "Hollows it bridges", 0.035, 0.0, 0.05, 0.001, "mm",
       "How deep a hollow the cloth may span instead of following (under the bust, the small of the back, between the shoulder blades)."),
    _k("hang.pull_in", "Hang", "Bumps pulled in", 0.006, 0.0, 0.02, 0.001, "mm",
       "How far cloth standing proud of the hang (a bump carried over from the body) is brought back in."),
    _k("hang.side_cap", "Hang", "Hang at the flanks", 0.006, 0.0, 0.03, 0.001, "mm",
       "How far the hang may push cloth out at the sides, under the arms. More makes the trunk wider side to side. "
       "(Shirt, overtunic, placket tunic and gown only: the other garments hang without this limit.)"),
    _k("hang.calm", "Hang", "Body relief smoothed", 14, 0, 30, 1, "n",
       "Smoothing passes over the trunk before it hangs. Fewer lets the body show through the cloth, more gives a blanker front. "
       "(Shirt, overtunic, placket tunic and gown only.)"),
    # --- sleeves
    _k("sleeve.fall", "Sleeves", "Sleeve stands off below the shoulder", 0.016, 0.0, 0.03, 0.001, "mm",
       "The sleeve is carried straight down from its widest point at the shoulder to the elbow, at most this far "
       "off where it was cut. At 0 the sleeve follows the arm."),
    # --- shoulders and armpit
    _k("shoulder.rest", "Shoulders and armpit", "Cloth above the shoulder top", 0.007, 0.001, 0.02, 0.001, "mm",
       "How far the cloth lies off the skin on top of the shoulder, whatever the garment's cut."),
    _k("shoulder.point", "Shoulders and armpit", "Shoulder corner squared out", 0.009, 0.0, 0.02, 0.001, "mm",
       "The most the corner of the shoulder is filled out into a tailored point. More makes shoulders broader and squarer."),
    _k("shoulder.point_radius", "Shoulders and armpit", "Shoulder corner radius", 0.020, 0.005, 0.04, 0.001, "mm",
       "The roundness of that corner."),
    _k("shoulder.point_power", "Shoulders and armpit", "Shoulder corner squareness", 2.8, 2.0, 4.0, 0.1, "n",
       "2 is a round corner; higher is squarer."),
    _k("armpit.wall", "Shoulders and armpit", "Gap at the inside of the arm", 0.012, 0.0, 0.03, 0.001, "mm",
       "The space kept between the trunk's cloth and the inside of the hanging arm. More tucks the cloth in harder under the arm."),
    _k("armpit.seam", "Shoulders and armpit", "Armhole seam groove", 0.005, 0.0, 0.01, 0.0005, "mm",
       "The depth of the groove where the sleeve is set into the body."),
    # --- gaps
    _k("gap.skin", "Gaps", "Cloth off the skin", 0.004, 0.001, 0.01, 0.0005, "mm",
       "The least space between any cloth and the skin under it."),
    _k("gap.layer", "Gaps", "Between one layer and the next", 0.008, 0.002, 0.015, 0.0005, "mm",
       "The least space between a garment and the garment under it. Every layer adds this much girth."),
    _k("gap.pose", "Gaps", "Cloak over hanging arms", 0.02, 0.004, 0.03, 0.001, "mm",
       "How far a cloak or mantle is held off the arms and clothes under it at its SIDES, where the arms hang. "
       "LOWER lies closer. It no longer lifts the cloak off the shoulder tops, where it rests on the clothes."),
]
# The studio's order. The four BIG LEVERS first: on their own the regional
# sliders move cloth a few millimetres and the hang then rebuilds its tent
# over them (user, 2026-11-11: "the sliders move the garment in such a tiny
# way when the gaps are really quite big").
BIG = ("ease.all", "hang.strength", "belt.cinch", "rest.amount", "sleeve.lie", "cloak.rest")
_GROUP = {"belt.height": "Belt", "belt.gap": "Belt", "belt.blouse": "Belt", "rest.gap": "Resting",
          "rest.slope": "Resting"}
for _kn in KNOBS:
    if _kn["key"] in BIG:
        _kn["group"] = "The big levers"
    elif _kn["key"] in _GROUP:
        _kn["group"] = _GROUP[_kn["key"]]
_ORDER = ["The big levers", "Belt", "Resting", "Cut", "Hang", "Sleeves", "Shoulders and armpit", "Gaps"]
KNOBS.sort(key=lambda k: (_ORDER.index(k["group"]), BIG.index(k["key"]) if k["key"] in BIG else 0))
# Knobs that belong to the FIGURE, not to one garment: a belt is one line and
# one pull for everything under it. They are read at the every-garment scope
# only (figure_v), and the studio always edits them there. (The user set the
# belt's pull to 0.25 while looking at the gown, then raised it at 'every
# garment' three times and saw nothing change: the gown's own value won.)
FIGURE = ("belt.cinch", "belt.gap", "belt.blouse", "belt.height", "cloak.rest")
for _kn in KNOBS:
    _kn["figure"] = _kn["key"] in FIGURE
BY_KEY = {k["key"]: k for k in KNOBS}
DEFAULT = {k["key"]: k["default"] for k in KNOBS}

_tweaks: dict = {}


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------
def clean(tweaks):
    """A tweak set with unknown knobs, builds and non-numbers dropped, values
    clamped to their knob's range, and empty scopes removed."""
    out = {}
    for g, by_build in (tweaks or {}).items():
        if not isinstance(by_build, dict):
            continue
        for bd, vals in by_build.items():
            if bd != "*" and bd not in BUILD_NAMES or not isinstance(vals, dict):
                continue
            keep = {}
            for key, val in vals.items():
                k = BY_KEY.get(key)
                if k is None or isinstance(val, bool) or not isinstance(val, (int, float)):
                    continue
                keep[key] = float(min(max(val, k["min"]), k["max"]))
            if keep:
                out.setdefault(str(g), {})[bd] = keep
    return out


def use(tweaks):
    """Swap the active tweak set (the studio's server, per request)."""
    global _tweaks
    _tweaks = clean(tweaks)
    return _tweaks


def current():
    return json.loads(json.dumps(_tweaks))


def load(path=None):
    """The saved tweaks ({} when there is no file, or MANNEQUIN_FIT_TWEAKS=off)."""
    p = pathlib.Path(path) if path else FILE
    if os.environ.get("MANNEQUIN_FIT_TWEAKS", "").lower() == "off" or not p.exists():
        return {}
    return clean(json.loads(p.read_text(encoding="utf-8")).get("tweaks", {}))


def save(tweaks, path=None):
    p = pathlib.Path(path) if path else FILE
    p.write_text(json.dumps({"version": 1, "tweaks": clean(tweaks)}, indent=1, sort_keys=True) + "\n",
                 encoding="utf-8")
    return p


def _at_build(key, gid, build):
    """(value, where it came from) for one garment at one build anchor."""
    for g, bd in ((gid, build), (gid, "*"), ("*", build), ("*", "*")):
        if g is None:
            continue
        val = _tweaks.get(g, {}).get(bd, {}).get(key)
        if val is not None:
            return val, (g, bd)
    return DEFAULT[key], None


def resolve(key, gid=None, bmi=None):
    """The knob's value for garment `gid` on a body of this BMI."""
    if not _tweaks:
        return DEFAULT[key]
    vals = [_at_build(key, gid, n)[0] for n in BUILD_NAMES]
    if vals[0] == vals[1] == vals[2]:
        return vals[0]
    x = NEUTRAL_BMI if bmi is None else float(bmi)
    return float(np.interp(x, [a for _, a in BUILDS], vals))


def explain(gid=None, bmi=None):
    """For the studio: every knob's resolved value for this garment and body,
    and the scope each build's value comes from (None = the default)."""
    out = {}
    for key in DEFAULT:
        src = {n: _at_build(key, gid, n) for n in BUILD_NAMES}
        out[key] = {"value": resolve(key, gid, bmi),
                    "builds": {n: {"value": v, "from": list(w) if w else None} for n, (v, w) in src.items()}}
    return out


@contextlib.contextmanager
def defaults():
    """The code's defaults for the span, whatever tweaks are active."""
    global _tweaks
    held, _tweaks = _tweaks, {}
    try:
        yield
    finally:
        _tweaks = held


def authoring(fn):
    """A binding is AUTHORED at the defaults: it is cut once on the neutral
    and cached on disk under a key that knows nothing of tweaks, and some
    pieces are cut over a fitted under-layer (a hood on a mantle, hair over a
    collar). Authored under whatever tweaks happened to be active, the cache
    would hold one studio request's cut for every later fit. Tweaks act when
    a binding is laid on a body, never when it is made."""
    @functools.wraps(fn)
    def run(*a, **k):
        with defaults():
            return fn(*a, **k)
    return run


def active(key):
    """Is this knob set away from its default in ANY scope? (To skip a whole
    step's set-up when nobody has turned it on.)"""
    d = DEFAULT[key]
    scopes = [_tweaks.get("*", {})] if key in FIGURE else list(_tweaks.values())
    return any(vals.get(key, d) != d for by in scopes for vals in by.values())


def gid_of(b):
    return None if b is None else b["meta"]["id"]


def bmi_of(body):
    return None if body is None else getattr(body, "bmi", None)


def v(key, b=None, body=None):
    """The knob for this binding on this body (the fit's one way to a number)."""
    return resolve(key, gid_of(b), bmi_of(body))


def figure_v(key, body=None):
    """A figure-wide knob (FIGURE): the every-garment value for this body."""
    return resolve(key, None, bmi_of(body))


def n(key, b=None, body=None):
    """... as a whole number of passes."""
    return int(round(v(key, b, body)))


def build_of(bmi):
    """The nearest build name, for a label (the fit itself interpolates)."""
    x = NEUTRAL_BMI if bmi is None else float(bmi)
    return min(BUILDS, key=lambda nb: abs(nb[1] - x))[0]


# ---------------------------------------------------------------------------
# the belt's height: today's low line, or the body's own waist
# ---------------------------------------------------------------------------
BELT_IDS = ("buckle_belt", "hip_belt", "waist_belt", "cord", "girdle", "jewel_girdle")
_TRUNK: dict = {}


def trunk_profile(body):
    """(ys, thetas, R, axis, waist_y): the trunk's radius about a vertical
    axis by height and azimuth (arms left out), and the height of its
    narrowest girth between the hips and the ribs -- the natural waist."""
    key = id(body)
    hit = _TRUNK.get(key)
    if hit is not None and hit[0] is body:
        return hit[1]
    arm = sum(body.dense[:, body.J[n]] for n in ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R",
                                                 "hand.L", "hand.R"))
    V = body.V[arm < 0.3]
    y_hip, y_neck = float(body.joint("hips")[1]), float(body.joint("neck")[1])
    s = body.height / 1.661
    dy = 0.01 * s
    ys = np.arange(y_hip - 0.30 * s, y_neck, dy)
    n_t = 48
    thetas = 2 * np.pi * np.arange(n_t) / n_t
    axis = np.array([0.0, float(body.joint("hips")[2])])
    R = radial_grid(V, ys, thetas, axis)
    for k in range(len(ys)):
        g = np.isfinite(R[k])
        if g.sum() >= 3:
            R[k] = np.interp(thetas, thetas[g], R[k, g], period=2 * np.pi)
    for k in range(n_t):
        g = np.isfinite(R[:, k])
        if g.any():
            R[:, k] = np.interp(ys, ys[g], R[g, k])
    R = np.nan_to_num(R, nan=float(np.nanmean(R)))
    girth = R.sum(1)
    band = (ys > y_hip + 0.03 * s) & (ys < y_hip + 0.45 * (y_neck - y_hip))
    waist_y = float(ys[band][np.argmin(girth[band])]) if band.any() else y_hip + 0.075 * s
    out = (ys, thetas, R, axis, waist_y)
    _TRUNK[key] = (body, out)
    return out


def radial_grid(V, ys, thetas, axis):
    """The largest radius about `axis` of the points V in each bin of height
    and azimuth and its neighbours (NaN where there are none)."""
    n_t = len(thetas)
    dy = ys[1] - ys[0]
    d = V[:, [0, 2]] - axis
    r = np.linalg.norm(d, axis=1)
    th = np.arctan2(d[:, 0], d[:, 1])
    R = np.full((len(ys), n_t), np.nan)
    j = np.round((V[:, 1] - ys[0]) / dy).astype(int)
    i = np.round(th / thetas[1]).astype(int) % n_t
    ok = (j >= 0) & (j < len(ys))
    for dj in (-1, 0, 1):
        for di in (-1, 0, 1):
            jj, ii = np.clip(j[ok] + dj, 0, len(ys) - 1), (i[ok] + di) % n_t
            np.fmax.at(R, (jj, ii), r[ok])
    return R


def grid_at(R, ys, thetas, th, y):
    """R (heights x azimuths) read at azimuths th (radians) and heights y."""
    fy = np.clip((y - ys[0]) / (ys[1] - ys[0]), 0, len(ys) - 1)
    j0 = np.floor(fy).astype(int)
    j1 = np.minimum(j0 + 1, len(ys) - 1)
    wy = fy - j0
    fx = np.mod(th, 2 * np.pi) / thetas[1]
    i0 = np.floor(fx).astype(int) % len(thetas)
    i1 = (i0 + 1) % len(thetas)
    wx = fx - np.floor(fx)
    return ((1 - wy) * ((1 - wx) * R[j0, i0] + wx * R[j0, i1])
            + wy * ((1 - wx) * R[j1, i0] + wx * R[j1, i1]))


def belt_rise(y_line, body):
    """How far a belt (or a garment's belt line) at height y_line goes up:
    'belt.height' of the way to the natural waist. A hip belt (at or under the
    hip joint's own height + 4 cm) stays where it is. One value for the
    whole figure: read at the every-garment scope, so the belt and the
    cloth under it move together."""
    h = resolve("belt.height", None, bmi_of(body))
    if h <= 0:
        return 0.0
    s = body.height / 1.661
    if y_line < float(body.joint("hips")[1]) + 0.04 * s:
        return 0.0
    return h * (trunk_profile(body)[4] - y_line)


def cinch_y(y, b, body):
    """A garment's belt line (its module's cinch(body)), raised with the belt."""
    return y + belt_rise(y, body)


def raise_belt(P, b, body):
    """A belt's own vertices carried up to the raised line, each keeping its
    stand-off from the trunk: its radius changes by the trunk's own change of
    radius between the two heights, along its azimuth."""
    used = np.zeros(len(P), bool)
    used[np.asarray(b["faces"]).ravel()] = True
    ring = used & (np.asarray(b["zone"]) == 0)
    if ring.sum() < 8:
        return P
    dy = belt_rise(float(np.median(P[ring, 1])), body)
    if dy == 0.0:
        return P
    ys, thetas, R, axis, _ = trunk_profile(body)
    d = P[:, [0, 2]] - axis
    r = np.maximum(np.linalg.norm(d, axis=1), 1e-9)
    th = np.mod(np.arctan2(d[:, 0], d[:, 1]), 2 * np.pi)

    def at(y):
        fy = np.clip((y - ys[0]) / (ys[1] - ys[0]), 0, len(ys) - 1)
        j0 = np.floor(fy).astype(int)
        j1 = np.minimum(j0 + 1, len(ys) - 1)
        wy = fy - j0
        fx = th / thetas[1]
        i0 = np.floor(fx).astype(int) % len(thetas)
        i1 = (i0 + 1) % len(thetas)
        wx = fx - np.floor(fx)
        return ((1 - wy) * ((1 - wx) * R[j0, i0] + wx * R[j0, i1])
                + wy * ((1 - wx) * R[j1, i0] + wx * R[j1, i1]))
    # LEVEL as it rises. A belt is bound to the skin, so on a body whose
    # pelvis tips or whose back is hollow its ring follows the skin's own
    # slope: on the thin woman it ran several cm lower at the back than at the
    # front, so its upper edge stood out of the hollow of her back however
    # tightly it was cinched ("look at this gap, it's still there", user
    # 2026-11-11). Each row of the band goes to its own mean height, by the
    # same share as the rise (belt.height); rolled edges follow their row.
    h = resolve("belt.height", None, bmi_of(body))
    yn = P[:, 1] + dy
    rc = b.get("grid_rc") if hasattr(b, "get") else None
    if rc is not None:
        rc = np.asarray(rc)
        shift = np.zeros(len(P))
        for row in np.unique(rc[rc[:, 0] >= 0, 0]):
            ids = np.nonzero(rc[:, 0] == row)[0]
            shift[ids] = h * (P[ids, 1].mean() - P[ids, 1])
        if "rim_src" in b:
            src = np.asarray(b["rim_src"])
            rim = src >= 0
            shift[rim] = shift[src[rim]]
        yn = yn + shift
    rn = np.maximum(r + at(yn) - at(P[:, 1]), 0.01)
    Q = P.copy()
    Q[:, 0] = axis[0] + d[:, 0] * rn / r
    Q[:, 2] = axis[1] + d[:, 1] * rn / r
    Q[:, 1] = yn
    return Q


# ---------------------------------------------------------------------------
# the cut: ease by region, applied where a binding is laid on a body
# ---------------------------------------------------------------------------
_REGION_CACHE: dict = {}
_EXTEND_CACHE: dict = {}


def region_weights(b, body):
    """(G, len(REGIONS)) rows summing to 1: how much of each garment vertex
    belongs to each region of the cut, from the skin weights of the body
    triangle it is bound to (template data: the same on every body). The
    collar and the cuff are sharpened -- the neck's and the hand's weight
    fades over a hand's breadth of skin, and the ring of a neckline or a
    wrist would otherwise be mostly 'chest' or 'forearm'."""
    key = id(b["tri"])
    hit = _REGION_CACHE.get(key)
    if hit is not None and hit[0] is b["tri"]:
        return hit[1]
    W = (b["bary"][:, :, None] * body.dense[b["tri"]]).sum(1)
    raw = np.stack([sum(W[:, body.J[j]] for j in js if j in body.J) for _, js in REGIONS], 1)

    def sharp(x):
        t = np.clip((x - 0.05) / 0.30, 0.0, 1.0)
        return t * t * (3 - 2 * t)
    ic, iu = REGION_NAMES.index("collar"), REGION_NAMES.index("cuff")
    collar = sharp(raw[:, ic])
    cuff = sharp(raw[:, iu]) * (1 - collar)
    rest = raw.copy()
    rest[:, [ic, iu]] = 0
    s = rest.sum(1)
    left = 1 - collar - cuff
    rest = np.where(s[:, None] > 1e-9, rest / np.maximum(s, 1e-9)[:, None], 0.0) * left[:, None]
    # a vertex bound wholly to neck or hand skin: what is left stays with it
    rest[:, ic] = collar + np.where(s > 1e-9, 0.0, left) * (raw[:, ic] >= raw[:, iu])
    rest[:, iu] = cuff + np.where(s > 1e-9, 0.0, left) * (raw[:, ic] < raw[:, iu])
    _REGION_CACHE[key] = (b["tri"], rest)
    return rest


def ease_scale(b, body):
    """(G,) multiplier on each surface-bound vertex's stand-off from the skin,
    or None when this garment's cut is not changed (the defaults, or a slot
    the ease does not act on)."""
    if b["meta"].get("slot") not in EASE_SLOTS:
        return None
    e = np.array([v(f"ease.{r}", b, body) for r in REGION_NAMES]) * v("ease.all", b, body)
    if np.all(e == 1.0):
        return None
    return region_weights(b, body) @ e


def _extend_op(b):
    """Sparse operator carrying a displacement of the SURFACE-bound vertices
    onto the HANGING ones (skirt, hem, a cloak's fall): each hanging vertex
    takes the mean of its already-reached neighbours, ring by ring outward
    from the seam, then the hanging cloth is smoothed along itself. A skirt
    sewn to a bodice that is taken in at the hips comes in with it, by the
    same amount all the way down."""
    key = id(b["faces"])
    hit = _EXTEND_CACHE.get(key)
    if hit is not None and hit[0] is b["faces"]:
        return hit[1]
    from scipy import sparse
    F = np.asarray(b["faces"], np.int64)
    G = len(b["tri"])
    mode = np.asarray(b["mode"])
    E = np.unique(np.sort(np.r_[F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=1), axis=0)
    A = sparse.coo_matrix((np.ones(2 * len(E)), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])),
                          shape=(G, G)).tocsr()
    reached = mode == 0
    M = sparse.identity(G, format="csr").multiply(reached[:, None]).tocsr()     # rows of hanging verts: 0
    for _ in range(400):
        cnt = np.asarray(A @ reached.astype(float)).ravel()
        new = ~reached & (cnt > 0)
        if not new.any():
            break
        R = sparse.diags(np.where(new, 1.0 / np.maximum(cnt, 1), 0.0)) @ A @ M
        M = (M + R).tocsr()
        reached |= new
    hang = mode != 0
    if hang.any():
        deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)
        S = sparse.diags(np.where(hang, 0.5, 1.0)) + sparse.diags(np.where(hang, 0.5 / deg, 0.0)) @ A
        for _ in range(8):
            M = (S @ M).tocsr()
    _EXTEND_CACHE[key] = (b["faces"], M)
    return M


def recut(P, q, N, o, b, body, ratio):
    """base.apply_binding's last step: the garment's rest positions P (bound
    points q, frame normals N, scaled offsets o) with this body's ease and
    fullness. Returns P unchanged (the same array) at the defaults."""
    mode = np.asarray(b["mode"]) if "mode" in b else np.zeros(len(P), np.int64)
    if b["meta"].get("id") in BELT_IDS:
        return raise_belt(P, b, body) if hasattr(body, "dense") else P
    cut = b["meta"].get("slot") in EASE_SLOTS
    s = ease_scale(b, body)
    rest = v("rest.amount", b, body) if cut else 0.0
    if s is not None or rest > 0:
        surf = mode == 0
        oN = o[:, 2]
        floor = np.minimum(oN, DEFAULT["gap.skin"] * ratio)
        # the looseness is what stands ABOVE the skin gap, and that is what is
        # scaled: clamped to the gap instead, a gown's edge and the chemise
        # band sunk under it both landed ON it at a low ease and tore through
        # each other (a ragged white collar, user 2026-11-11)
        new = oN if s is None else np.where(oN > floor, floor + (oN - floor) * s, oN)
        if rest > 0:
            # gravity: where the skin under the cloth faces up, the cloth lies
            # on it (N is the body's own smoothed normal at the bound point);
            # an over garment rests one layer gap higher per layer, as
            # fit.shoulder_rest stacks them
            lo = 0.9 - v("rest.slope", b, body)       # the upward tilt at which resting begins
            up = np.clip((N[:, 1] - lo) / 0.35, 0.0, 1.0)
            up = up * up * (3 - 2 * up)
            lie = (v("rest.gap", b, body)
                   + (v("gap.layer", b, body) + 0.001) * max(0.0, float(b["meta"]["layer"]) - 1.0)) * ratio
            # (a quarter of what stood above the gap is kept, so what lay
            # over what still does)
            tgt = lie + 0.25 * np.clip(new - floor, 0.0, None)
            new = np.where(new > tgt, new + rest * up * (tgt - new), new)
        D = np.where(surf[:, None], (new - oN)[:, None] * N, 0.0)
        # a rolled edge's rings ride with the edge vertex they roll from (as
        # every shaping step of the fit carries them: fit._follow_rims); cut
        # on their own, the inner ring's smaller offset scaled differently
        # and the roll opened or turned inside out
        if "rim_src" in b:
            rim = np.asarray(b["rim_src"]) >= 0
            if rim.any():
                D[rim] = D[np.asarray(b["rim_src"])[rim]]
        # ... and a hooked piece (a chemise band at a neckline, a stud) with
        # the vertex it is hooked to: left to its own offset the band crumpled
        # where the collar was taken in
        if "hook" in b:
            hk = np.asarray(b["hook"]) >= 0
            if hk.any():
                D[hk] = D[np.asarray(b["hook"])[hk]]
        if (~surf).any():
            D = _extend_op(b) @ D
        P = P + D
    if cut:
        # (a cloak's fullness, 'full.cape', is applied where its flare is
        # made: mantle.post_fit carries each column's radius down as a running
        # maximum AFTER this, and undid any narrowing done here)
        for m, key, joint in ((1, "full.skirt", "hips"),):
            f = v(key, b, body)
            sel = mode == m
            if f == 1.0 or not sel.any():
                continue
            y = P[sel, 1]
            top, bot = float(y.max()), float(y.min())
            t = np.clip((top - y) / max(top - bot, 1e-6), 0.0, 1.0)
            c = body.joint(joint)[[0, 2]]
            P = P.copy()
            P[sel, 0] = c[0] + (P[sel, 0] - c[0]) * (1 + (f - 1) * t)
            P[sel, 2] = c[1] + (P[sel, 2] - c[1]) * (1 + (f - 1) * t)
    return P


_tweaks = load()
