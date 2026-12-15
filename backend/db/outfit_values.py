"""Clothes as VALUES — the logic over db/outfit_catalogue.py (clothes-values
epic, phase 1; docs/clothes_values_plan.md).

PURE. Nothing here touches the graph: a soul goes in as a dict, values come
out. The ONE writer of what a soul wears is `outfit_store.wear()`; the lazy
wardrobe mint is `db/wardrobe.ensure()`.

A soul dict carries: id, gender, age (or dob + today), roles, is_noble,
religion_id (the PUBLIC faith id), title_tiers, royal (by kin), homeless.

A garment INSTANCE is
    {"g": gid, "slot": slot, "fabric": key, "pattern": key,
     "dye": key?, "dye2": key?, "trim": key?, "params": {name: value},
     "item_id": "gar_<cid>_<tag>_<slot>_<n>"}
— every key a catalogue key, so an instance is a 3D asset address plus its
material, never prose. `item_id` is stamped AT ROLL TIME (review decision 6):
the lazy mint creates exactly those items and never re-rolls the worn set.

DETERMINISM. Streams per soul, each seeded from its id alone:
    outfit:size:{cid}          the wardrobe's size (worn + spare share one count)
    outfit:{cid}               the worn set
    outfit:wardrobe:{cid}      the spare garments
    outfit:cut:{cid}           params added after the merge (the neckline) on
    outfit:cut:wardrobe:{cid}  the worn set / the spares — their own streams, so
                               adding a param reshuffled no existing roll
    outfit:fit:{cid}           the OWN-STREAM params (outfit_catalogue.
    outfit:fit:wardrobe:{cid}  OWN_STREAM_PARAMS: the fitting) of the worn set
                               / the spares — a base rate for every adult, a
                               trait leans it (an office's garment and body
                               armour take no base rate: base_exempt); a
                               stream of their own, so drawing one moves no
                               other field of any roll
    outfit:faithmix:{cid}:{slot}  the coin that says whether a faith's ESSENTIAL
                               garment is worn today or a general one (one
                               draw per soul and essential slot; ESSENTIAL_FAITH_P)
    outfit:lapse:{cid}         a Lunatic's lapse (trait-dress)
so the wardrobe is the same whenever it is minted, and rolling the wardrobe
never disturbs the worn roll.

TRAITS (trait-dress, 2026-09-28). A soul's VISIBLE traits (`visible_traits`
in the soul dict) weight the dice through outfit_catalogue.TRAIT_DRESS —
`dress_profile` folds them into one profile per roll. Every weight applies to
candidates the filters already admitted, so a trait never breaches the
sumptuary law, the sex / age / faith / role filters or the wardrobe's size.
A soul with no dress-relevant trait takes EXACTLY the old code path (the same
draws in the same order): only a soul whose traits matter rolls differently.
(Two things now move every soul, each on its OWN stream so no other field
does: the fitting's base rate, and a faith's essential garment being worn
only ESSENTIAL_FAITH_P of the time.)
"""
import colorsys
import random

from db import outfit_catalogue as OC
from db.ages import ADULT_AGE, INFANT_AGE

# The catalogue's own band edge (outfit_catalogue.AGE_BANDS: youth 12-15).
# INFANT_AGE and ADULT_AGE come from db/ages.py, the one place for age lines.
YOUTH_AGE = 12

# ---------------------------------------------------------------------------
# Occasion sets — garments a soul OWNS but is not rolled into on an ordinary
# day. Logic, not data: the catalogue says what a garment is, these say when
# it is put on.
# ---------------------------------------------------------------------------
NIGHT = frozenset({"nightcap"})
MOURNING = frozenset({"mourning_cloak", "barbe"})
PENANCE = frozenset({"hair_shirt"})
LITURGICAL = frozenset({"alb", "chasuble", "cope", "dalmatic", "phelonion", "mitre"})
BATTLE = frozenset({"great_helm", "full_limb_harness", "sabatons",
                    "coat_of_plates", "breastplate", "greaves", "poleyns",
                    "rerebraces", "gauntlets", "mail_chausses", "longsword"})
# Occasional kit that never makes an everyday worn set (pattens go over
# shoes in the mud; winter_coat is kept in the wardrobe and put on outdoors in
# cold weather).
UNWORN_DAILY = frozenset({"pattens", "winter_coat"})
OCCASION = NIGHT | MOURNING | PENANCE | LITURGICAL | BATTLE | UNWORN_DAILY

# Kit only a fighting man puts on for the day's duty.
ARMS = frozenset({"arming_gambeson", "arming_cap", "bascinet", "kettle_hat",
                  "great_helm", "arming_sword", "longsword", "scimitar",
                  "hauberk", "haubergeon", "coat_of_plates", "brigandine",
                  "breastplate", "cuir_bouilli", "mail_chausses", "poleyns",
                  "greaves", "vambraces", "rerebraces", "gauntlets",
                  "mail_voiders", "full_limb_harness", "sabatons",
                  # 2026-12-10
                  "jack", "mail_coif"})
# The helms a mail coif is worn under (the 3D figure draws both: spike adapter HEAD_UNDER_KEPT). Under
# any other head piece the figure shows one covering, so a coif is rolled only bare-headed or under these.
HELMS_OVER_COIF = ("kettle_hat", "bascinet", "great_helm")

# Slots every clothed soul fills when the catalogue offers an ESSENTIAL
# garment (the minimum set: a grown man's shirt, braies, body garment, hose,
# shoes and girdle; a grown woman's chemise, body garment, stockings, shoes
# and girdle; an infant's swaddling and biggin). Kept first-to-last when only
# the homeless must shed.
ESSENTIAL_ORDER = ("body", "shirt", "smallclothes", "feet", "legs", "girdle",
                   "head_under")
# Optional slots, rolled in this order.
OPTIONAL_ORDER = ("smallclothes", "over", "outer", "armour", "head",
                  "head_under", "limb_armour", "blade", "purse", "hanging")
# Optional garments are shed first-to-last when a wardrobe is too small to
# hold them. The essential set is never shed, except by the homeless.
SHED_ORDER = ("hanging", "purse", "blade", "limb_armour", "head_under",
              "head", "outer", "over", "armour", "smallclothes")
HOMELESS_KEEP = ("body", "shirt")

# Per-station floor: the tier a soul's cloth is drawn FROM when the garment
# offers it (the rich wear rich cloth; SUMPTUARY is the ceiling).
FLOOR = {"commoner": 0, "servant": 0, "clergy": 0, "merchant": 1,
         "officer": 1, "martial": 1, "noble": 2, "royal": 3}

TRIM_P = {"commoner": 0.08, "servant": 0.08, "clergy": 0.1, "merchant": 0.25,
          "officer": 0.25, "martial": 0.2, "noble": 0.5, "royal": 0.7}

# Chance an optional slot is filled on an ordinary day, by primary station.
OPTIONAL_P = {
    "smallclothes": {"default": 0.3},
    "over": {"default": 0.2, "noble": 0.35, "royal": 0.45, "martial": 0.6},
    "outer": {"default": 0.25, "noble": 0.45, "royal": 0.6},
    "armour": {"default": 0.0, "martial": 0.35},
    "head": {"default": 0.55, "martial": 0.5},
    "head_under": {"default": 0.3},
    "limb_armour": {"default": 0.0, "martial": 0.2},
    "blade": {"default": 0.35, "martial": 0.9},
    "purse": {"default": 0.45},
    "hanging": {"default": 0.25},
}
# The only lay outer garments a soul in orders is rolled into.
CLERGY_PLAIN_OUTER = frozenset({"travel_cloak", "mantle", "winter_coat"})
ROLE_P = 0.9     # a garment of the soul's own office, when the slot offers one
FAITH_P = 0.6    # a garment of the soul's own faith, in an optional slot
# ... and in an ESSENTIAL slot, when a general garment would do as well (the
# rubakha, the kyrtill, the deel, the thobe, the faith's sash and shoes):
# before 2026-09-29 the faith garment was worn EVERY time (every Slavic woman
# in a rubakha). An office garment (a habit, a cassock) is still always worn.
# The coin comes from its own stream (outfit:faithmix), so no other roll moves.
ESSENTIAL_FAITH_P = 0.6

# Spare-garment slot weights for the wardrobe roll.
SPARE_W = {"shirt": 3.0, "smallclothes": 2.0, "body": 3.0, "legs": 2.0, "feet": 1.5, "outer": 1.5,
           "over": 1.0, "head": 1.5, "head_under": 1.0, "girdle": 1.0,
           "hanging": 0.5, "purse": 0.5, "blade": 0.5, "armour": 1.0,
           "limb_armour": 0.8}
SPARE_PER_GID = 2

# Linen takes shades, not dyes (the historian's correction).
LINEN_SHADES = ("bleached linen", "unbleached linen", "chalk white", "natural ecru")
_LINEN_ONLY = ("bleached linen", "unbleached linen")
# Leather takes tanner's colours, not the dyer's whole vat.
LEATHER_DYES = ("undyed fawn", "oatmeal brown", "walnut brown", "russet",
                "tawny", "sheep black", "madder red", "murrey", "sanguine",
                "raven black", "crimson", "kermes scarlet")
_SOBER = ("sheep black", "raven black", "sheep grey", "oatmeal brown",
          "undyed fawn", "walnut brown", "russet", "chalk white")
_BLACK = ("sheep black", "raven black")
# Garments whose colour is their office or their occasion.
PALETTE = {
    "mourning_cloak": _BLACK, "cathar_robe": _BLACK,
    "habit": _SOBER, "nun_habit": _SOBER, "scapular": _SOBER,
    "monk_cowl": _SOBER, "cassock": _SOBER, "rason": _SOBER,
    "podryasnik": _SOBER, "klobuk": _SOBER, "priests_cap": _SOBER,
}

# Heraldic & household livery garments dyed from house/employer arms on their
# own RNG stream (outfit:livery:{cid} / outfit:livery:wardrobe:{cid}) so
# unrelated souls' outfits never shift.
HERALDIC_GARMENTS = frozenset({"livery_tabard", "jupon", "surcoat_sideless", "tabard"})
# Heraldic tincture -> valid OC.DYES keys, richest first (sumptuary-safe: every
# tincture has a tier <= 1 fallback legal for servants and commoners).
TINCTURE_DYES = {
    "or":      ("saffron", "weld yellow"),
    "argent":  ("chalk white", "bleached linen", "natural ecru"),
    "gules":   ("kermes scarlet", "crimson", "brazilwood red", "madder red"),
    "azure":   ("azure", "slate blue", "woad blue"),
    "vert":    ("deep green", "green"),
    "sable":   ("raven black", "sheep black"),
    "purpure": ("royal purple", "archil violet", "murrey", "madder red", "russet"),
    "tenne":   ("tawny", "russet"),
}
_TINCTURE_TRIMS = {
    "or":     ("gilt buttons", "embroidered hem"),
    "argent": ("miniver", "ermine", "vair", "embroidered hem"),
    "sable":  ("sable", "dagged edges", "embroidered hem"),
}


def arms_tinctures(arms):
    """(primary, secondary) tincture keys from an ArmsSpec, or (None, None)."""
    if not isinstance(arms, dict):
        return None, None
    ft = list((arms.get("field") or {}).get("t") or [])
    if not ft:
        return None, None
    t1 = ft[0]
    t2 = (ft[1] if len(ft) > 1
          else (arms.get("charge") or {}).get("t")
          or (arms.get("ordinary") or {}).get("t"))
    return (t1, None if t2 == t1 else t2)


def tincture_dye(tincture, dye_cap, opts=None, exclude=()):
    """Best sumptuary-legal OC.DYES key matching `tincture`, or None."""
    for d in TINCTURE_DYES.get(str(tincture or "").lower(), ()):
        if d in exclude or d not in OC.DYES:
            continue
        if _dye_tier(d) <= dye_cap and (opts is None or d in opts):
            return d
    return None


def dye_heraldic_garment(inst, arms, stations, rng=None):
    """Return a copy of a heraldic/livery garment dyed in `arms`'s tinctures
    within sumptuary caps. Non-heraldic garments pass through untouched."""
    gid = inst.get("g") if isinstance(inst, dict) else None
    g = OC.CATALOGUE.get(gid) if gid in HERALDIC_GARMENTS else None
    t1, t2 = arms_tinctures(arms) if (g and g.get("dyeable")) else (None, None)
    if not t1:
        return inst
    caps = garment_caps(gid, stations)
    opts = _dye_options(gid, inst.get("fabric"), caps["dye"])
    d1 = tincture_dye(t1, caps["dye"], opts=opts)
    if not d1:
        return inst
    d2 = tincture_dye(t2, caps["dye"], opts=opts, exclude=(d1,)) if t2 else None
    out = dict(inst, dye=d1)
    pats = g["patterns"]
    if "heraldic" in pats and _pat_tier("heraldic") <= caps["pattern"]:
        pat = "heraldic"
    elif "mi-parti" in pats and _pat_tier("mi-parti") <= caps["pattern"] and d2:
        pat = "mi-parti"
    else:
        legal = [p for p in pats if _pat_tier(p) <= caps["pattern"]]
        pat = legal[0] if legal else min(pats, key=_pat_tier)
    out["pattern"] = pat
    if pat in ("heraldic", "mi-parti") and d2:
        out["dye2"] = d2
    else:
        out.pop("dye2", None)
    tr = [t for t in g["trims"] if _trim_tier(t) <= caps["trim"]]
    if tr:
        pool = [t for t in _TINCTURE_TRIMS.get(t2 or t1, ()) if t in tr] or tr
        out["trim"] = rng.choice(pool) if rng is not None else pool[0]
    return out


def apply_heraldic_livery(worn, arms, stations, cid="anon", stream="outfit:livery"):
    """Apply house/employer tinctures to heraldic/livery garments in `worn` on its
    own deterministic RNG stream (never shifting non-heraldic garments or other souls)."""
    if not worn or not arms:
        return worn
    lrng = random.Random(f"{stream}:{cid}")
    out = dict(worn)
    for slot in OC.SLOTS:
        if slot in out and (out[slot] or {}).get("g") in HERALDIC_GARMENTS:
            out[slot] = dye_heraldic_garment(out[slot], arms, stations, rng=lrng)
    return out


# ---------------------------------------------------------------------------
# Tiers
# ---------------------------------------------------------------------------

def _mat_tier(fabric):
    if fabric in OC.FABRICS:
        return int(OC.FABRICS[fabric]["tier"])
    if fabric in OC.MATERIALS:
        return int(OC.MATERIALS[fabric]["tier"])
    if fabric in OC.METALS:          # a jewel's metal rides the fabric axis
        return int(OC.METALS[fabric]["tier"])
    return 0


def _dye_tier(dye):
    return int(OC.DYES[dye]["tier"]) if dye in OC.DYES else 0


def _trim_tier(trim):
    if trim in OC.TRIMS:
        return int(OC.TRIMS[trim]["tier"])
    if trim in OC.STONES:            # a jewel's stone rides the trim axis
        return int(OC.STONES[trim]["tier"])
    return 0


def _pat_tier(pattern):
    return int(OC.PATTERNS[pattern]["tier"]) if pattern in OC.PATTERNS else 0


def instance_tiers(inst):
    """{fabric, dye, trim, pattern} tiers of one instance (0 where absent)."""
    return {"fabric": _mat_tier(inst.get("fabric")),
            "dye": max(_dye_tier(inst.get("dye")), _dye_tier(inst.get("dye2"))),
            "trim": _trim_tier(inst.get("trim")),
            "pattern": _pat_tier(inst.get("pattern"))}


# ---------------------------------------------------------------------------
# Who the soul is, for dress
# ---------------------------------------------------------------------------

def age_band(age):
    """The catalogue band for an age in years. None (no dob) reads adult —
    an unknown age must not swaddle a grown soul."""
    if age is None:
        return "adult"
    if age < INFANT_AGE:
        return "infant"
    if age < YOUTH_AGE:
        return "child"
    if age < ADULT_AGE:
        return "youth"
    return "adult"


def _age_of(soul):
    if soul.get("age") is not None:
        try:
            return int(soul["age"])
        except (TypeError, ValueError):
            return None
    dob, today = soul.get("dob"), soul.get("today")
    if dob and today:
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return None


def _sex(gender):
    return "f" if str(gender or "").strip().lower().startswith("f") else "m"


def faith_key(religion_id):
    """The canonical faith id the catalogue's `faiths` use, or None."""
    if not religion_id:
        return None
    rid = str(religion_id)
    if rid.lower() in ("secular", "none"):
        return None
    try:
        from db import religion_catalog
        return religion_catalog.ALIASES.get(rid, rid)
    except Exception:
        return rid


def stations_of(soul):
    """(primary, set) — the station the clothes are rolled for, and every
    station whose garments the soul may wear. A noble in orders or under arms
    keeps the office that SHOWS (station_of) and may still own noble cloth."""
    from db import outfit_store
    roles = [str(r) for r in (soul.get("roles") or [])]
    tiers = soul.get("title_tiers") or []
    is_noble = bool(soul.get("is_noble") or soul.get("titles") or tiers)
    faith = faith_key(soul.get("religion_id"))
    primary = outfit_store.station_of(is_noble, roles, faith=faith)
    royal = bool(soul.get("royal")) or outfit_store.is_royal(roles, tiers)
    if primary == "noble" and royal:
        primary = "royal"
    allowed = {primary}
    if is_noble and primary not in ("noble", "royal"):
        allowed.add("royal" if royal else "noble")
    return primary, allowed


def _traits_of(soul):
    raw = soul.get("visible_traits") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(t).strip() for t in raw if t and str(t).strip()]


def _context(soul):
    cid = str(soul.get("id") or "anon")
    primary, allowed = stations_of(soul)
    age = _age_of(soul)
    ctx = {
        "cid": cid, "sex": _sex(soul.get("gender")), "age": age,
        "band": age_band(age), "primary": primary, "stations": allowed,
        "faith": faith_key(soul.get("religion_id")),
        "roles": [str(r).strip().lower() for r in (soul.get("roles") or []) if r],
        "homeless": bool(soul.get("homeless")),
        "traits": _traits_of(soul),
    }
    ctx["dress"] = dress_profile(ctx["traits"], ctx["sex"], ctx["band"])
    return ctx


# ---------------------------------------------------------------------------
# Traits — the weights (outfit_catalogue.TRAIT_DRESS)
# ---------------------------------------------------------------------------

TIER_W = 4.0      # per tier step, per point of tier bias
COLOUR_W = 4.0    # a dye in a family the soul leans to
ODD_W = 6.0       # an Eccentric's lean away from the hue already worn
TIER_BIAS_MAX = 2
# Params added after the clothes-values merge draw from the soul's own cut
# stream, never the main one: adding one reshuffled no existing roll.
_CUT_PARAMS = frozenset(OC.PARAM_BASE_WEIGHTS)

_NATURAL = frozenset(d for d, v in OC.DYES.items() if v.get("natural"))
_FAMILY = {
    "sober": frozenset(OC.DYE_FAMILIES["sober"]),
    "muted": frozenset(OC.DYE_FAMILIES["muted"]) | _NATURAL,
    "bright": frozenset(d for d in OC.DYES
                        if d not in _NATURAL and d not in OC.DYE_FAMILIES["muted"]),
}


def dress_profile(traits, sex="m", band="adult"):
    """Fold a soul's visible traits into one set of weights, or None when no
    trait touches dress (the soul then rolls exactly as it always did).
    Biases add (clamped to +-TIER_BIAS_MAX), weights multiply, chances take
    the strongest. A rule's `bands` gate it by age (Lustful: adults only)."""
    rules = []
    for t in dict.fromkeys(traits or ()):
        rule = OC.TRAIT_DRESS.get(t)
        if not rule or band not in rule.get("bands", OC.AGE_BANDS):
            continue
        rules.append(rule)
        if isinstance(rule.get(sex), dict):
            rules.append(rule[sex])
    if not rules:
        return None
    prof = {"fabric": 0, "dye": 0, "trim": 0, "trim_p": 1.0, "colour": {},
            "garments": {}, "shapes": {}, "patterns": {}, "trims": {},
            "params": {}, "slot_p": {}, "faith_p": 0.0, "spare": {},
            "veiled": False, "odd": False, "lapse": 0.0, "keep": frozenset(),
            "show_cut": False}
    for r in rules:
        prof["keep"] = prof["keep"] | frozenset(r.get("keep", ()))
        for k in ("fabric", "dye", "trim"):
            prof[k] += int(r.get(k, 0))
        prof["trim_p"] *= float(r.get("trim_p", 1.0))
        for fam in r.get("colour", ()):
            prof["colour"][fam] = prof["colour"].get(fam, 1.0) * COLOUR_W
        for key in ("garments", "shapes", "patterns", "trims", "spare"):
            for k, w in (r.get(key) or {}).items():
                prof[key][k] = prof[key].get(k, 1.0) * float(w)
        for pk, vals in (r.get("params") or {}).items():
            d = prof["params"].setdefault(pk, {})
            for v, w in vals.items():
                d[v] = d.get(v, 1.0) * float(w)
        for slot, (p, gids) in (r.get("slot_p") or {}).items():
            prof["slot_p"].setdefault(slot, []).append(
                (float(p), None if gids is None else frozenset(gids)))
        prof["faith_p"] = max(prof["faith_p"], float(r.get("faith_p", 0.0)))
        prof["veiled"] = prof["veiled"] or bool(r.get("veiled"))
        prof["show_cut"] = prof["show_cut"] or bool(r.get("show_cut"))
        prof["odd"] = prof["odd"] or bool(r.get("odd"))
        prof["lapse"] = max(prof["lapse"], float(r.get("lapse", 0.0)))
    for k in ("fabric", "dye", "trim"):
        prof[k] = max(-TIER_BIAS_MAX, min(TIER_BIAS_MAX, prof[k]))
    return prof


def _wchoice(rng, items, weights):
    """A weighted pick — and when every weight is the same, exactly the old
    unweighted `rng.choice`, so a neutral soul's draws never change."""
    items = list(items)
    if not weights or len(set(weights)) <= 1:
        return rng.choice(items)
    return rng.choices(items, weights=weights, k=1)[0]


def _tier_w(bias, t, lo):
    return TIER_W ** (bias * (t - lo)) if bias else 1.0


def _slot_p(prof, slot, cands):
    """The least chance a trait gives an optional slot, given what the soul
    may put in it (0 when no rule applies)."""
    best = 0.0
    have = set(cands)
    for p, gids in prof["slot_p"].get(slot, ()):
        if gids is None or gids & have:
            best = max(best, p)
    return best


def _param_weights(prof, slot, name):
    out = {}
    if not prof:
        return out
    for key in (name, f"{slot}/{name}"):
        for v, w in (prof["params"].get(key) or {}).items():
            out[v] = out.get(v, 1.0) * w
    return out


def _hue(dye):
    """A dye's hue (0..1), or None for a natural or unsaturated shade."""
    d = OC.DYES.get(dye) or {}
    hx = d.get("hex")
    if not hx or d.get("natural"):
        return None
    r, g, b = (int(hx[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    h, s, _v = colorsys.rgb_to_hsv(r, g, b)
    return h if s >= 0.3 else None


def _odd_w(worn_dye, dye):
    """An Eccentric's lean: the further round the colour wheel from the hue
    already worn, the likelier (a clash, not a match)."""
    ha, hb = _hue(worn_dye), _hue(dye)
    if ha is None or hb is None:
        return 1.0
    dist = abs(ha - hb)
    return 1.0 + ODD_W * (min(dist, 1.0 - dist) * 2.0)


def caps_for(stations):
    """The sumptuary ceiling for a set of stations: the most any of them may
    wear, per axis."""
    caps = {"fabric": 0, "dye": 0, "trim": 0, "pattern": 0}
    for st in stations:
        law = OC.SUMPTUARY.get(st) or OC.SUMPTUARY["commoner"]
        for k in caps:
            caps[k] = max(caps[k], int(law.get(k, 0)))
    return caps


def garment_caps(gid, stations):
    """The ceiling for ONE garment. A garment made only for the clergy is
    dressed by its office, not by the clergy's plain-cloth law, WHEN none of
    its own fabrics fall within that law (the catalogue's note: 'vestments
    exceed via garment fabrics') — but never past what a noble may wear. A
    habit, which comes in plain wool, is held to the plain-cloth law."""
    caps = caps_for(stations)
    g = OC.CATALOGUE[gid]
    if tuple(g["stations"]) == ("clergy",) and             not any(_mat_tier(f) <= caps["fabric"] for f in g["fabrics"]):
        noble = OC.SUMPTUARY["noble"]
        caps = {k: max(v, int(noble[k])) for k, v in caps.items()}
    return caps


def _role_match(want, roles):
    return any(w in r for w in want for r in roles)


def eligible(gid, ctx):
    """May this soul wear this garment at all (sex, age, station, faith, role)?"""
    g = OC.CATALOGUE[gid]
    if g["sex"] != "any" and g["sex"] != ctx["sex"]:
        return False
    if ctx["band"] not in g["ages"]:
        return False
    if not (set(g["stations"]) & ctx["stations"]):
        return False
    if g["faiths"] is not None and ctx["faith"] not in g["faiths"]:
        return False
    if g["roles"] is not None and not _role_match(g["roles"], ctx["roles"]):
        return False
    caps = garment_caps(gid, ctx["stations"])
    return any(_mat_tier(f) <= caps["fabric"] for f in g["fabrics"])


def _pools(ctx):
    """Every garment this soul may be ROLLED into, by slot. The shop-only pieces
    (outfit_catalogue.SHOP_ONLY) are never here: no roller (roll_worn,
    roll_wardrobe, the plain set, the washable spares) puts one on anybody; a soul
    owns one only because it was bought, made to measure or given."""
    pools = {s: [] for s in OC.SLOTS}
    for gid, g in OC.CATALOGUE.items():
        if gid not in OC.SHOP_ONLY and eligible(gid, ctx):
            pools[g["slot"]].append(gid)
    return pools


# ---------------------------------------------------------------------------
# One instance
# ---------------------------------------------------------------------------

def _dye_options(gid, fabric, cap):
    if fabric == "linen":
        opts = [d for d in LINEN_SHADES if _dye_tier(d) <= cap]
    elif fabric in ("leather", "boiled leather"):
        opts = [d for d in LEATHER_DYES if _dye_tier(d) <= cap]
    else:
        opts = [d for d in OC.DYES if d not in _LINEN_ONLY and _dye_tier(d) <= cap]
    pal = PALETTE.get(gid)
    if pal:
        within = [d for d in pal if d in opts]
        opts = within or [d for d in opts if OC.DYES[d].get("natural")]
    return opts


def base_exempt(gid):
    """Does a param's BASE rate stop short of this garment — is it one that
    belongs to an office (habit, cassock, lunar gown ...) or body armour?
    (outfit_catalogue.BASE_EXEMPT_PARAMS says which params.)"""
    g = OC.CATALOGUE[gid]
    return g["roles"] is not None or g["slot"] in OC.BASE_EXEMPT_SLOTS


def roll_instance(rng, gid, ctx, allow_trim=True):
    """Roll one garment's materials within the soul's law, or None when the
    garment offers nothing this soul may wear."""
    g = OC.CATALOGUE[gid]
    prof = ctx.get("dress")
    caps = garment_caps(gid, ctx["stations"])
    floor = FLOOR.get(ctx["primary"], 0)
    fabs = [f for f in g["fabrics"] if _mat_tier(f) <= caps["fabric"]]
    if not fabs:
        return None
    rich = [f for f in fabs if _mat_tier(f) >= floor]
    fb = prof["fabric"] if prof else 0
    if fb > 0 and rich:
        # Arrogant / Ambitious: the richest cloth the law allows, from the
        # station's floor up.
        lo = min(_mat_tier(f) for f in rich)
        fabric = _wchoice(rng, rich, [_tier_w(fb, _mat_tier(f), lo) for f in rich])
    elif fb < 0:
        # Humble: the plainest the garment offers, below the floor if need be.
        lo = min(_mat_tier(f) for f in fabs)
        fabric = _wchoice(rng, fabs, [_tier_w(fb, _mat_tier(f), lo) for f in fabs])
    else:
        fabric = rng.choice(rich) if rich else max(fabs, key=_mat_tier)
    inst = {"g": gid, "slot": g["slot"], "fabric": fabric}

    # Pattern: within the ceiling; a garment whose OWN pattern exceeds it
    # (the tallit's stripes, the livery badge's arms) keeps its lowest one —
    # a garment's weave is its identity, not a luxury.
    pats = [p for p in g["patterns"] if _pat_tier(p) <= caps["pattern"]]
    if not pats:
        pats = [min(g["patterns"], key=_pat_tier)]
    weights = [4.0 if p == "plain" else 1.0 for p in pats]
    if prof and prof["patterns"]:
        weights = [w * prof["patterns"].get(p, 1.0) for p, w in zip(pats, weights)]
    pattern = rng.choices(pats, weights=weights, k=1)[0]
    inst["pattern"] = pattern

    if g["dyeable"]:
        opts = _dye_options(gid, fabric, caps["dye"])
        if opts:
            rich_d = [d for d in opts if _dye_tier(d) >= floor]
            if prof is None:
                inst["dye"] = rng.choice(rich_d or opts)
            else:
                inst["dye"] = _trait_dye(rng, rich_d, opts, prof, ctx)
            if pattern == "mi-parti":
                others = [d for d in opts if d != inst["dye"]]
                if others:
                    if prof and prof["odd"]:
                        inst["dye2"] = _wchoice(rng, others,
                                                [_odd_w(inst["dye"], d) for d in others])
                    else:
                        inst["dye2"] = rng.choice(others)
            if prof and prof["odd"]:
                ctx["_last_dye"] = inst.get("dye2") or inst["dye"]
    if allow_trim and g["trims"]:
        tr = [t for t in g["trims"] if _trim_tier(t) <= caps["trim"]]
        p_trim = TRIM_P.get(ctx["primary"], 0.1)
        if prof:
            p_trim = min(0.95, p_trim * prof["trim_p"])
        if tr and rng.random() < p_trim:
            if prof is None:
                inst["trim"] = rng.choice(tr)
            else:
                lo = min(_trim_tier(t) for t in tr)
                inst["trim"] = _wchoice(rng, tr, [
                    _tier_w(prof["trim"], _trim_tier(t), lo) * prof["trims"].get(t, 1.0)
                    for t in tr])
    params = {}
    for name in sorted(g["params"]):
        vals = list(g["params"][name])
        if not vals:
            continue
        if name in OC.PARAM_SEX and OC.PARAM_SEX[name] != ctx["sex"]:
            continue
        if ctx["band"] != "adult" and name in OC.ADULT_ONLY_PARAMS:
            vals = [v for v in vals if v not in OC.ADULT_ONLY_PARAMS[name]]
            if not vals:
                continue
        base = OC.PARAM_BASE_WEIGHTS.get(name) \
            or (OC.PARAM_BASE_WEIGHTS_SEX.get(name) or {}).get(ctx["sex"]) or {}
        pw = _param_weights(prof, g["slot"], name)
        exempt = OC.BASE_EXEMPT_PARAMS.get(name) if base_exempt(gid) else None
        if name in OC.OWN_STREAM_PARAMS:
            # Its own stream, never the main or the cut one: every adult
            # draws the fitting at its base rate, and no other field moves.
            prng = ctx.get("fit_rng") or random.Random(f"outfit:fit:{ctx['cid']}:{gid}")
        else:
            prng = (ctx.get("cut_rng") or rng) if name in _CUT_PARAMS else rng
        if not base and not pw:
            params[name] = prng.choice(vals)
        else:
            params[name] = _wchoice(prng, vals, [base.get(v, 1.0) * pw.get(v, 1.0)
                                                 for v in vals])
        if exempt:
            # An office's garment or a harness (OC.BASE_EXEMPT_PARAMS): the
            # base rate is a lay adult's and does not reach it. The exceptional
            # value stands only when a TRAIT leans to it (Lustful); otherwise
            # the default is certain — including the case the branches above
            # answer with a uniform coin (no base, no weight). The draw above
            # is STILL TAKEN, on the same own stream, so every other garment
            # of this soul draws the fit it always did; nothing else moves.
            rare, usual = exempt
            if params[name] == rare and usual in vals and pw.get(rare, 1.0) <= 1.0:
                params[name] = usual
    if params:
        inst["params"] = params
    return inst


def _trait_dye(rng, rich_d, opts, prof, ctx):
    """The dye for a soul whose traits weigh on colour: the tier bias (a
    humble soul may go below the floor), the colour families it leans to,
    and an Eccentric's clash with the hue already worn. With nothing to
    weigh, exactly the neutral draw."""
    b = prof["dye"]
    pool = opts if b < 0 else (rich_d or opts)
    lo = min(_dye_tier(d) for d in pool)
    last = ctx.get("_last_dye") if prof["odd"] else None
    ws = []
    for d in pool:
        w = _tier_w(b, _dye_tier(d), lo)
        for fam, m in prof["colour"].items():
            if d in _FAMILY.get(fam, ()):
                w *= m
        if last:
            w *= _odd_w(last, d)
        ws.append(w)
    return _wchoice(rng, pool, ws)


# ---------------------------------------------------------------------------
# The worn set
# ---------------------------------------------------------------------------

def wardrobe_size(soul_or_ctx):
    """How many garments this soul owns, worn set included — drawn from its
    own stream so the worn roll and the wardrobe roll agree on it."""
    ctx = soul_or_ctx if "stations" in soul_or_ctx and "band" in soul_or_ctx \
        else _context(soul_or_ctx)
    if ctx["homeless"]:
        lo, hi = OC.HOMELESS_SIZE
    else:
        lo = hi = 0
        for st in ctx["stations"]:
            a, b = OC.WARDROBE_SIZE.get(st, OC.WARDROBE_SIZE["commoner"])
            lo, hi = max(lo, a), max(hi, b)
    return random.Random(f"outfit:size:{ctx['cid']}").randint(lo, hi)


def _shows_low(ctx):
    """A Lustful adult WOMAN (TRAIT_DRESS "show_cut"): the one soul whose
    garment choice leans to a low neckline that SHOWS (wg-tweaks T5,
    2026-09-29). Every rule keyed on this touches her roll alone."""
    prof = ctx.get("dress")
    return bool(prof and prof["show_cut"] and ctx["sex"] == "f" and ctx["band"] == "adult")


def _offers_low(gid):
    return "low" in OC.CATALOGUE[gid]["params"].get("neckline", ())


def _hides_neck(gid):
    """A closed over-layer with no neckline of its own (a tabard, a
    gardecorps, a caftan): worn over her gown it hides the neck and the cut.
    An office's garment is never counted — it is worn for the office."""
    g = OC.CATALOGUE[gid]
    return (gid not in OC.OPEN_FRONT and "neckline" not in g["params"]
            and g["roles"] is None)


def _low_tier(tier, cands):
    """A Lustful adult woman's essential tier: the garments in it that offer
    a low neck; and when none does (the rubakha, the kyrtill, the deel — the
    faith coin's pick, or a plain cote), the general garments that do. An
    office garment is still always worn. Draws nothing."""
    if any(OC.CATALOGUE[g]["roles"] is not None for g in tier):
        return tier
    low = [g for g in tier if _offers_low(g)]
    if low:
        return low
    alt = [g for g in cands if OC.CATALOGUE[g]["roles"] is None
           and OC.CATALOGUE[g]["faiths"] is None and _offers_low(g)]
    return alt or tier


def _tiered(cands, ctx, rng, optional, slot=None):
    """Split candidates by office and faith, and pick the tier to draw from.
    `slot` is the slot the candidates fill (default: read off the first).
    For a Lustful adult woman an essential tier is then narrowed to what
    offers a low neck (_low_tier) — after every coin is drawn, so no stream
    moves for her or anyone."""
    tier = _tier_of(cands, ctx, rng, optional, slot)
    if not optional and _shows_low(ctx):
        tier = _low_tier(tier, cands)
    return tier


def _tier_of(cands, ctx, rng, optional, slot=None):
    role = [g for g in cands if OC.CATALOGUE[g]["roles"] is not None]
    faith = [g for g in cands if g not in role and OC.CATALOGUE[g]["faiths"] is not None]
    general = [g for g in cands if g not in role and g not in faith]
    # An office garment is ALWAYS worn in an essential slot (a monk is in
    # his habit); in an optional one, usually.
    if role and (not optional or rng.random() < ROLE_P):
        return role
    prof = ctx.get("dress")
    if faith and general and not optional:
        # A faith's essential garment is worn ESSENTIAL_FAITH_P of the time,
        # a general one otherwise (a Zealous soul leans to her faith by
        # faith_p, as in an optional slot). One coin per soul and slot, from
        # its OWN stream — the main rng is not touched, so a soul whose faith
        # has no essential garment of its own rolls exactly as it did, and a
        # faith soul whose coin lands on the faith garment rolls as it did.
        p = max(ESSENTIAL_FAITH_P, prof["faith_p"]) if prof else ESSENTIAL_FAITH_P
        slot = slot or OC.CATALOGUE[cands[0]]["slot"]
        coin = random.Random(f"outfit:faithmix:{ctx['cid']}:{slot}").random()
        return faith if coin < p else general
    faith_p = max(FAITH_P, prof["faith_p"]) if prof else FAITH_P
    if faith and (not optional or rng.random() < faith_p or not general):
        return faith
    return general or faith or role


def _garment_weights(gids, prof):
    return [prof["garments"].get(g, 1.0)
            * prof["shapes"].get(OC.CATALOGUE[g].get("shape"), 1.0) for g in gids]


def _pick(rng, cands, ctx, allow_trim=True):
    order = list(cands)
    prof = ctx.get("dress")
    ws = _garment_weights(order, prof) if prof else None
    if ws is None or len(set(ws)) <= 1:
        rng.shuffle(order)
    else:
        # A weighted order (Efraimidis-Spirakis keys): the favoured garments
        # come first more often; the rest still follow, so a garment that
        # offers this soul nothing is passed over as before.
        keys = sorted(((rng.random() ** (1.0 / w), i) for i, w in enumerate(ws)),
                      key=lambda k: (-k[0], k[1]))
        order = [order[i] for _, i in keys]
    for gid in order:
        inst = roll_instance(rng, gid, ctx, allow_trim=allow_trim)
        if inst is not None:
            return inst
    return None


def _daily_ok(gid, ctx):
    if gid in OCCASION:
        return False
    if gid in ARMS and ctx["primary"] != "martial":
        return False
    return True


def roll_worn(soul, rng=None, tag=None):
    """What this soul has on today: {slot: instance}, item ids stamped.

    The essential minimum (body, under, feet, legs, girdle — and the infant's
    biggin) from the catalogue's `essential` flags; then the optional slots by
    station; the whole set never larger than the soul's wardrobe."""
    ctx = _context(soul)
    rng = rng or random.Random(f"outfit:{ctx['cid']}")
    ctx["cut_rng"] = random.Random(f"outfit:cut:{ctx['cid']}")
    ctx["fit_rng"] = random.Random(f"outfit:fit:{ctx['cid']}")
    prof = ctx["dress"]
    tag = tag or ctx["band"]
    n = wardrobe_size(ctx)
    pools = _pools(ctx)
    worn = {}
    essential = set()

    for slot in ESSENTIAL_ORDER:
        cands = [g for g in pools[slot]
                 if OC.CATALOGUE[g]["essential"] and _daily_ok(g, ctx)]
        if not cands:
            continue
        inst = _pick(rng, _tiered(cands, ctx, rng, optional=False, slot=slot), ctx)
        if inst is None:
            inst = _pick(rng, cands, ctx)
        if inst is not None:
            worn[slot] = inst
            essential.add(slot)

    martial = ctx["primary"] == "martial"
    # A fighting man on duty: the arming gambeson IS his body garment, worn
    # over the shirt and under the harness — and then the harness goes on.
    armed_body = False
    if martial and "arming_gambeson" in pools["body"] and rng.random() < 0.7:
        inst = roll_instance(rng, "arming_gambeson", ctx)
        if inst is not None:
            worn["body"] = inst
            essential.add("body")
            armed_body = True

    for slot in OPTIONAL_ORDER:
        if slot in worn:
            continue
        cands = [g for g in pools[slot] if _daily_ok(g, ctx)]
        if slot == "head_under" and worn.get("head") and worn["head"]["g"] not in HELMS_OVER_COIF:
            cands = [g for g in cands if g != "mail_coif"]   # (no coif under a cap or a hood)
        if not cands:
            continue
        role = [g for g in cands if OC.CATALOGUE[g]["roles"] is not None]
        table = OPTIONAL_P.get(slot, {})
        p = table.get(ctx["primary"], table.get("default", 0.0))
        if slot == "armour" and armed_body:
            p = 0.9
        if role:
            p = max(p, ROLE_P)
        if prof:
            p = max(p, _slot_p(prof, slot, cands))
        if ctx["band"] in ("infant", "child") and slot in ("blade", "purse", "armour", "limb_armour"):
            p = 0.0
        if rng.random() >= p:
            continue
        if ctx["primary"] == "clergy" and slot in ("over", "outer"):
            # Orders wear their own over-garments and a plain cloak, not a
            # layman's surcoat or a courtier's houppelande.
            cands = [g for g in cands if OC.CATALOGUE[g]["roles"] is not None
                     or OC.CATALOGUE[g]["faiths"] is not None
                     or g in CLERGY_PLAIN_OUTER]
            if not cands:
                continue
        if slot in _CHAIN_DROP and _shows_low(ctx):
            # A Lustful adult woman does not wear a closed over-layer with no
            # neckline (a tabard over her gown hid it — wg-tweaks T5,
            # 2026-09-29); none left, the slot stays empty. Filtered after the
            # slot's coin, so her other draws hold; no one else's list moves.
            cands = [g for g in cands if not _hides_neck(g)]
            if not cands:
                continue
        if martial and slot == "blade":
            swords = [g for g in cands if g in ARMS]
            if swords and rng.random() < 0.8:
                cands = swords
        if martial and slot == "head":
            helms = [g for g in cands if g in ARMS]
            if helms and rng.random() < 0.6:
                cands = helms
        inst = _pick(rng, _tiered(cands, ctx, rng, optional=True), ctx)
        if inst is not None:
            worn[slot] = inst
    # A helm is worn over an arming cap, never over a lady's wimple -- or over the mail coif it
    # already has (wardrobe variety 2026-12-10: the 3D figure draws the coif under the helm).
    head = worn.get("head")
    if head and head["g"] in ARMS and "arming_cap" in pools["head_under"] \
            and (worn.get("head_under") or {}).get("g") != "mail_coif":
        cap = roll_instance(rng, "arming_cap", ctx)
        if cap is not None:
            worn["head_under"] = cap

    # One head covering at a time where the catalogue offers the pair as
    # one garment: a veil-and-wimple is not worn over a second wimple.
    if (worn.get("head") or {}).get("g") == "veil_wimple" and \
            (worn.get("head_under") or {}).get("g") == "wimple":
        worn.pop("head_under", None)

    # A chaste woman's hair is covered (trait-dress): the veil or wimple is
    # kept through the shedding below while anything else can go first; so is
    # a zealous soul's devotional piece (TRAIT_DRESS "keep").
    keep = set()
    if prof and prof["veiled"] and ctx["sex"] == "f":
        keep = _ensure_veiled(rng, worn, pools, ctx)
    if prof and prof["keep"]:
        keep |= {s for s, inst in worn.items() if inst["g"] in prof["keep"]}

    for slot in SHED_ORDER:
        if len(worn) <= n:
            break
        if slot not in essential and slot not in keep:
            worn.pop(slot, None)
    if keep:
        # Still over the size: the kept pieces go too, the wimple first.
        for slot in SHED_ORDER:
            if len(worn) <= n:
                break
            if slot in keep and slot not in essential:
                worn.pop(slot, None)
    if ctx["homeless"]:
        for slot in reversed(ESSENTIAL_ORDER):
            if len(worn) <= n:
                break
            if slot not in HOMELESS_KEEP:
                worn.pop(slot, None)
        for slot in reversed(HOMELESS_KEEP):
            if len(worn) <= n:
                break
            worn.pop(slot, None)

    if prof and prof["lapse"] > 0:
        _lapse(worn, pools, ctx, n, prof["lapse"])

    if prof and prof["show_cut"]:
        _ensure_cut(worn, ctx)

    if soul.get("arms"):
        worn = apply_heraldic_livery(worn, soul["arms"], ctx["stations"], cid=ctx["cid"])

    return stamp_ids(ctx["cid"], worn, tag)


# The torso layers, outermost first.
TORSO_ORDER = ("outer", "over", "armour", "body", "shirt")


def visible_torso(worn):
    """The slot of the torso garment a viewer SEES: the outermost layer not
    worn open at the front (outfit_catalogue.OPEN_FRONT — a cloak, an apron,
    a shawl shows what is under it), or the innermost when every layer is
    open. None when nothing is worn on the torso."""
    worn = _worn_of(worn)
    present = [s for s in TORSO_ORDER if worn.get(s)]
    for s in present:
        if worn[s].get("g") not in OC.OPEN_FRONT:
            return s
    return present[-1] if present else None


def _ensure_cut(worn, ctx):
    """A Lustful soul's cut SHOWS (TRAIT_DRESS "show_cut"; lustful cut,
    2026-09-29): the torso garment a viewer sees carries a woman's low
    neckline or a close fitting. When the dice left it neither, it is cut so
    — a low neck where the garment offers a woman's neckline, else
    close-fitted. Draws nothing: no stream moves. The low neck under a
    rubakha that no one sees (the 09-29 report) never counted."""
    slot = visible_torso(worn)
    if slot is None or ctx["band"] != "adult":      # ADULT_ONLY_PARAMS, twice over
        return
    inst = worn[slot]
    offered = OC.CATALOGUE[inst["g"]]["params"]
    params = dict(inst.get("params") or {})
    fem = ctx["sex"] == "f"                         # the neckline is a woman's (PARAM_SEX)
    can_low = fem and (params.get("neckline") == "low" or "low" in offered.get("neckline", ()))
    # Already close-fitted: done — unless she is a woman whose garment offers a
    # low neck (wg-tweaks T5, 2026-09-29: a close-fitted kirtle was left
    # round-necked, and the painter covered her). A man keeps the old return.
    if params.get("fitting") == "close" and not can_low:
        return
    close = "close" in offered.get("fitting", ())
    if can_low:
        params["neckline"] = "low"
        # A layer the attire sentence may DROP when it runs long (_CHAIN_DROP:
        # over, outer) keeps its place only when cut close (_compose), so a
        # low neck on one is cut close as well: the cue must survive the
        # shortening (and a soul who was not cut by a trait is never touched,
        # so no neutral sentence changes).
        if slot in _CHAIN_DROP and close:
            params["fitting"] = "close"
    elif close:
        params["fitting"] = "close"
    else:
        return
    inst["params"] = params


def _ensure_veiled(rng, worn, pools, ctx):
    """A chaste woman always wears a veil or wimple when one is ownable
    (outfit_catalogue.VEILS; the filters decide what is). A wimple goes under
    whatever is on her head; else a veil on it. Never under a helm. Returns
    the slots holding the covering, for the shedding to keep."""
    held = {s for s in ("head", "head_under")
            if (worn.get(s) or {}).get("g") in OC.VEILS}
    if held:
        return held
    head = worn.get("head")
    if head is not None and head["g"] in ARMS:
        return set()
    tries = []
    if "wimple" in pools["head_under"] and (head or {}).get("g") != "veil_wimple":
        tries.append(("head_under", "wimple"))
    for gid in ("veil", "veil_wimple"):
        if gid in pools["head"]:
            tries.append(("head", gid))
    for slot, gid in tries:
        if gid not in OC.VEILS or not _daily_ok(gid, ctx):
            continue
        inst = roll_instance(rng, gid, ctx)
        if inst is not None:
            worn[slot] = inst
            return {slot}
    return set()


def _lapse(worn, pools, ctx, n, p):
    """A Lunatic's lapse, now and then (chance p, on the soul's OWN lapse
    stream so nothing else in the roll moves): a piece missing from the worn
    set (outfit_catalogue.LAPSE_MISSING — no shoes, no girdle, the hair
    uncovered) or a piece from the wrong place worn by day (LAPSE_WRONG — a
    nightcap, a mourning cloak, pattens with no shoes). The filters still
    decide what may be worn, and the set never grows past the wardrobe."""
    lrng = random.Random(f"outfit:lapse:{ctx['cid']}")
    if lrng.random() >= p:
        return
    kinds = ["missing", "wrong"]
    if lrng.random() < 0.5:
        kinds.reverse()
    for kind in kinds:
        if kind == "missing":
            present = [s for s in OC.LAPSE_MISSING if s in worn]
            if present:
                worn.pop(lrng.choice(present), None)
                return
            continue
        wrong = [(gid, slot) for gid, slot in OC.LAPSE_WRONG.items()
                 if gid in pools[slot] and (worn.get(slot) or {}).get("g") != gid
                 and (slot in worn or len(worn) < n)]
        if wrong:
            gid, slot = lrng.choice(wrong)
            inst = roll_instance(lrng, gid, ctx)
            if inst is not None:
                worn[slot] = inst
                return


def stamp_ids(cid, worn, tag):
    """Deterministic item ids for a worn set: gar_<cid>_<tag>_<slot>_0."""
    out = {}
    for slot in OC.SLOTS:
        if slot in worn:
            inst = dict(worn[slot])
            inst["item_id"] = f"gar_{cid}_{tag}_{slot}_0"
            out[slot] = inst
    return out


def roll_wardrobe(soul, rng=None, worn=None, tag=None):
    """Everything this soul owns: the worn set plus spare garments, a list of
    instances. Capped at the wardrobe size (HOMELESS_SIZE for the homeless:
    their spare count is whatever is left after what they stand up in, often
    nothing). Sumptuary-, faith-, role-, sex- and age-filtered like the worn
    roll, but occasion garments (night, mourning, vestments, battle kit) may
    be owned."""
    ctx = _context(soul)
    if worn is None:
        worn = roll_worn(soul, tag=tag)
    tag = tag or _tag_of(worn) or ctx["band"]
    rng = rng or random.Random(f"outfit:wardrobe:{ctx['cid']}")
    ctx["cut_rng"] = random.Random(f"outfit:cut:wardrobe:{ctx['cid']}")
    ctx["fit_rng"] = random.Random(f"outfit:fit:wardrobe:{ctx['cid']}")
    prof = ctx["dress"]
    n = wardrobe_size(ctx)
    items = [worn[s] for s in OC.SLOTS if s in worn]
    worn_n = len(items)
    spare_n = max(0, n - worn_n)
    pools = _pools(ctx)
    # winter_coat is guaranteed separately on its own stream (winter_coat.roll_winter_coat_spare)
    # so it must not enter the random spare pool and shift existing wardrobe RNG streams.
    if "winter_coat" in pools.get("outer", ()):
        pools["outer"] = [g for g in pools["outer"] if g != "winter_coat"]
    armed = bool(ctx["stations"] & {"martial", "noble", "royal"})
    count = {}
    for inst in items:
        count[inst["g"]] = count.get(inst["g"], 0) + 1
    per_slot = {s: 1 for s in OC.SLOTS}
    tries = 0
    while spare_n > 0 and tries < spare_n * 6 + 12:
        tries += 1
        slots = [s for s in OC.SLOTS
                 if pools[s] and SPARE_W.get(s, 0) > 0
                 and (armed or s not in ("armour", "limb_armour"))]
        slots = [s for s in slots
                 if any(count.get(g, 0) < SPARE_PER_GID for g in pools[s])]
        if not slots:
            break
        sw = [SPARE_W[s] for s in slots]
        if prof and prof["spare"]:
            sw = [w * prof["spare"].get(s, 1.0) for s, w in zip(slots, sw)]
        slot = rng.choices(slots, weights=sw, k=1)[0]
        cands = [g for g in pools[slot] if count.get(g, 0) < SPARE_PER_GID]
        if not cands:
            continue
        inst = _pick(rng, cands, ctx)
        if inst is None:
            continue
        inst["item_id"] = f"gar_{ctx['cid']}_{tag}_{slot}_{per_slot[slot]}"
        per_slot[slot] += 1
        count[inst["g"]] = count.get(inst["g"], 0) + 1
        items.append(inst)
        spare_n -= 1
    if soul.get("arms"):
        lrng = random.Random(f"outfit:livery:wardrobe:{ctx['cid']}")
        for idx in range(worn_n, len(items)):
            if (items[idx] or {}).get("g") in HERALDIC_GARMENTS:
                items[idx] = dye_heraldic_garment(items[idx], soul["arms"], ctx["stations"], rng=lrng)
    return items


# ---------------------------------------------------------------------------
# THE PLAIN RIDING SET (Living Inn, "going plainly", the user 2026-10-04).
# A lord's own garments are his rank's: a noble's worn set claims "noble"
# (claimed_station), so he can never pass for a plain traveller in them, and
# garment buying is an unbuilt epic. So a NEW world's lord is given ONE plain
# set of common cloth to put on when he wants to ride unmarked
# (wardrobe.seed_plain_set mints it, kept on his person).
#
# Rolled as a COMMONER of his own sex and age, on streams of its own
# (outfit:plain:*): his own worn roll and his own wardrobe roll never move.
# A commoner's law (SUMPTUARY) caps every axis at tier 1, so the set claims
# "commoner" whatever dice fall; a cloak and a head covering are forced when
# the dice leave them out, so that going plainly covers the two slots a
# noble's finery most often fills. PURE — the graph is not touched.
# ---------------------------------------------------------------------------
PLAIN_TAG = "plain"
_PLAIN_FORCED = ("outer", "head")


def roll_plain_set(soul, tag=PLAIN_TAG):
    """{slot: instance} of one plain riding set for this soul (item ids
    stamped gar_<cid>_plain_<slot>_0, distinct from every id of the soul's own
    roll and wardrobe). Only the soul's id, sex and age are read."""
    plain = {"id": soul.get("id"), "gender": soul.get("gender"),
             "age": soul.get("age"), "dob": soul.get("dob"),
             "today": soul.get("today"), "roles": [], "is_noble": False,
             "title_tiers": [], "royal": False, "religion_id": None,
             "visible_traits": [], "homeless": False}
    ctx = _context(plain)
    cid = ctx["cid"]
    rng = random.Random(f"outfit:plain:{cid}")
    worn = roll_worn(plain, rng=rng, tag=tag)
    ctx["cut_rng"] = random.Random(f"outfit:cut:plain:{cid}")
    ctx["fit_rng"] = random.Random(f"outfit:fit:plain:{cid}")
    pools = _pools(ctx)
    for slot in _PLAIN_FORCED:
        if slot in worn:
            continue
        cands = [g for g in pools[slot] if _daily_ok(g, ctx)]
        if slot == "outer" and "travel_cloak" in cands:
            cands = ["travel_cloak"]
        inst = _pick(rng, cands, ctx) if cands else None
        if inst is not None:
            worn[slot] = inst
    return stamp_ids(cid, worn, tag)


def _tag_of(worn):
    """The tag a stamped worn set was rolled under (from its item ids)."""
    for inst in (worn or {}).values():
        iid = str(inst.get("item_id") or "")
        slot = inst.get("slot") or ""
        tail = f"_{slot}_0"
        if iid.startswith("gar_") and iid.endswith(tail):
            head = iid[: -len(tail)]
            return head.rsplit("_", 1)[-1] if "_" in head else None
    return None


# ---------------------------------------------------------------------------
# Value
# ---------------------------------------------------------------------------

def price(inst):
    """Pence — the slot's base times the multiplier of the dearest thing in
    it (fabric, dye, trim or pattern).

    JEWELLERY adds instead of taking the dearest (the jeweller, 2026-11-12): the
    slot's base x the metal's `mult`, PLUS the stone's price, PLUS the engraver's
    fee when it carries an inscription - so every step of the picker (the metal, the
    stone, the engraving) moves the quote, and gold and gems are the money sink."""
    base = int(OC.PRICE["slot_base"].get(inst.get("slot"), 8))
    if inst.get("slot") in OC.ACCESSORY_SLOTS:
        m = OC.METALS.get(inst.get("fabric")) or {}
        total = base * int(m.get("mult", 1))
        total += int((OC.STONES.get(inst.get("trim")) or {}).get("price", 0))
        if (inst.get("params") or {}).get("engraving"):
            total += int(OC.ENGRAVING_FEE)
        return total
    t = max(instance_tiers(inst).values())
    # a shop-only piece costs the cut's labour on top (outfit_catalogue.SHOP_ONLY)
    return base * int(OC.PRICE["tier_mult"].get(t, 1)) * int(OC.SHOP_ONLY.get(inst.get("g"), 1))


def is_distinctive(inst):
    """Would an owner know this garment on another's back? Dyed (not a
    natural shade), trimmed, patterned, or a FABRIC of tier 2+ (armour
    materials do not count: one mail shirt is much like the next). Plain
    undyed wool is never recognised."""
    if not inst:
        return False
    for key in ("dye", "dye2"):
        d = inst.get(key)
        if d and not OC.DYES.get(d, {}).get("natural", False):
            return True
    if inst.get("trim"):
        return True
    if (inst.get("pattern") or "plain") != "plain":
        return True
    if (inst.get("params") or {}).get("engraving"):
        return True          # an inscription is the owner's mark
    f = inst.get("fabric")
    if f in OC.METALS:
        return int(OC.METALS[f]["tier"]) >= 2
    return f in OC.FABRICS and int(OC.FABRICS[f]["tier"]) >= 2


# ---------------------------------------------------------------------------
# Words
# PROMPT TEXT — orchestrator owns wording. Everything below rides NPC
# prompts (Character.clothing), the dossier's Attire line, the painter's
# 'wearing …' clause and the ItemNode names in a chest.
# ---------------------------------------------------------------------------

DESCRIBE_MAX = 250        # the painter's _garb_text clamps at 260
# PROMPT TEXT (user 11-17: "Instead of saying nothing at all, let's say naked"). Older worlds
# may still hold LEGACY_NAKED_TEXT until the soul dresses again; readers accept both.
NAKED_TEXT = "Naked."
LEGACY_NAKED_TEXT = "Nothing at all."

_MATERIAL_TOKENS = frozenset({
    "linen", "wool", "leather", "silk", "fur", "straw", "wooden", "iron",
    "steel", "plate", "plates", "mail", "bone", "pewter", "bronze", "silver",
    "gilt", "gold", "velvet", "canvas", "fustian",
    # 2026-12-10: the noun names its stuff ("Flemish beaver hat", "felt cap", "hunting horn")
    "beaver", "felt", "horn"})
_LEN_WORD = {"floor": "floor-length", "ankle": "ankle-length",
             "calf": "calf-length", "knee": "knee-length", "hip": "hip-length",
             "waist": "waist-length", "shoulder": "shoulder-length"}
_TOE_WORD = {"pointed": "pointed", "round": "round-toed",
             "poulaine_short": "short-pointed", "poulaine_long": "long-pointed"}
_WEAR_WORD = {"up": "worn up", "down": "worn down",
              "turban": "worn as a turban", "draped": "worn draped"}
_VISOR_WORD = {"open": "open-faced", "klappvisor": "with a klappvisor",
               "hounskull": "with a hounskull visor"}
# The neckline (trait-dress): round is unsaid. Orchestrator-approved words.
_NECK_WORD = {"high": "high-necked", "low": "low-necked"}
# The fitting (lustful cut, 2026-09-29): loose is unsaid. "close-fitted" is
# the painter's own word (portrait.py's baked noble finery says "a
# close-fitted bodice").
_FIT_WORD = {"close": "close-fitted"}
_LEN_SLOTS = ("body", "over", "outer")
_NO_LEN_WORD = frozenset({"swaddling"})
# Objects, not cloth: when the noun names its own stuff ("gilt pomander",
# "iron Mjolnir amulet") no colour is laid on it either.
_OBJECT_SLOTS = ("blade", "hanging")


def _article(phrase):
    p = phrase.strip()
    if not p:
        return p
    first = p.split()[0].lower()
    if first in ("a", "an", "the"):
        return p
    return f"an {p}" if first[0] in "aeiou" else f"a {p}"


def _colour_words(inst):
    dye, dye2 = inst.get("dye"), inst.get("dye2")
    pat = inst.get("pattern") or "plain"
    fabric = inst.get("fabric")

    def word(d):
        if fabric == "linen" and d in _LINEN_ONLY:
            return d.split()[0]            # "bleached", never "bleached linen linen"
        return OC.DYES[d]["word"] if d in OC.DYES else ""

    if pat in ("mi-parti", "heraldic") and dye and dye2:
        return f"{pat} {word(dye)} and {word(dye2)}"
    parts = []
    if pat != "plain" and pat in OC.PATTERNS:
        parts.append(OC.PATTERNS[pat]["word"])
    if dye:
        parts.append(word(dye))
    return " ".join(p for p in parts if p)


def _fabric_word(inst, noun):
    fabric = inst.get("fabric")
    if not fabric or inst.get("slot") == "blade":
        return ""
    if set(noun.lower().split()) & _MATERIAL_TOKENS:
        return ""                       # the noun already names its stuff
    if fabric in ("mail", "plate"):
        return ""                       # an armour noun names its metal
    if fabric in OC.FABRICS:
        return OC.FABRICS[fabric]["word"]
    if fabric in OC.MATERIALS:
        return OC.MATERIALS[fabric]["word"]
    if fabric in OC.METALS:
        return OC.METALS[fabric]["word"]
    return ""


def colour_noun(words, noun):
    """Lead words onto a garment noun: after "pair of" ("pair of deep raven
    black stockings", never "deep raven black pair of stockings"), never on a
    "bunch of", and a word the noun already says is not said twice ("raven
    black mourning cloak", not "raven black black mourning cloak")."""
    if not words or noun.startswith("bunch of "):
        s = noun
    elif noun.startswith("pair of "):
        s = f"pair of {words} {noun[len('pair of '):]}"
    else:
        s = f"{words} {noun}"
    out = []
    for w in s.split():
        if out and out[-1].lower() == w.lower():
            continue
        out.append(w)
    return " ".join(out)


def garment_phrase(inst, detail=False, trim=None, neck=None, fit=None):
    """A garment as a short noun phrase WITHOUT an article (an ItemNode's
    name). `detail` adds cut (length, sleeves, toes, visor, how a hood sits);
    `trim` (default: = detail) adds the trim; `neck` (default: = detail) the
    neckline word alone (trait-dress: the sentence keeps a neckline longer
    than the rest of the cut); `fit` (default: = neck) the fitting word
    alone, kept exactly as long as the neckline (lustful cut)."""
    if not inst or inst.get("g") not in OC.CATALOGUE:
        return ""
    g = OC.CATALOGUE[inst["g"]]
    noun = g["noun"]
    params = inst.get("params") or {}
    lead = []
    tail = []
    say_neck = detail if neck is None else neck
    say_fit = say_neck if fit is None else fit
    neck_word = _NECK_WORD.get(params.get("neckline")) if say_neck else None
    fit_word = _FIT_WORD.get(params.get("fitting")) if say_fit else None
    if neck_word and fit_word:
        lead.append(f"{neck_word}, {fit_word}")     # "low-necked, close-fitted"
    elif neck_word or fit_word:
        lead.append(neck_word or fit_word)
    if detail:
        if inst.get("slot") in _LEN_SLOTS and params.get("len") in _LEN_WORD                 and inst.get("g") not in _NO_LEN_WORD:
            lead.append(_LEN_WORD[params["len"]])
        if params.get("toe") in _TOE_WORD:
            lead.append(_TOE_WORD[params["toe"]])
        if params.get("visor") == "open":
            lead.append(_VISOR_WORD["open"])
        if params.get("sleeve") == "sleeveless":
            lead.append("sleeveless")
    colour = _colour_words(inst) if g["dyeable"] or inst.get("pattern") not in (None, "plain") else ""
    if inst.get("slot") in _OBJECT_SLOTS and (
            inst.get("slot") == "blade"
            or set(noun.lower().split()) & _MATERIAL_TOKENS):
        colour = ""
    stuff = _fabric_word(inst, noun)
    # A colour word the cloth or the noun already says is not said twice
    # ("coarse russet nun's habit", never "russet coarse russet nun's habit").
    if colour:
        said = set(f"{stuff} {noun}".lower().split())
        colour = " ".join(w for w in colour.split() if w.lower() not in said)
    words = " ".join(w for w in lead + [colour, stuff] if w)
    phrase = colour_noun(words, noun)
    if params.get("barbette") == "with":
        phrase = f"{phrase} and barbette"
    if detail:
        sleeve = params.get("sleeve")
        if params.get("visor") in ("klappvisor", "hounskull"):
            tail.append(_VISOR_WORD[params["visor"]])
        if params.get("wear") in _WEAR_WORD:
            tail.append(_WEAR_WORD[params["wear"]])
        show_trim = detail if trim is None else trim
        t = inst.get("trim") if show_trim else None
        if sleeve == "tippet" and t == "tippets":
            sleeve = None
        tword = OC.TRIMS[t]["word"] if t in OC.TRIMS else (
            OC.STONES[t]["word"] if t in OC.STONES else "")
        if sleeve and sleeve != "sleeveless":
            if tword.startswith("with "):
                tail.append(f"with {sleeve} sleeves and {tword[5:]}")
                tword = ""
            else:
                tail.append(f"with {sleeve} sleeves")
        if tword:
            tail.append(tword)
        if params.get("engraving") and inst.get("slot") in OC.ACCESSORY_SLOTS:
            tail.append(f"engraved with {params['engraving']}")
    elif trim:
        t = inst.get("trim")
        if t in OC.TRIMS:
            tail.append(OC.TRIMS[t]["word"])
        elif t in OC.STONES:
            tail.append(OC.STONES[t]["word"])
    if tail:
        phrase = f"{phrase} {', '.join(tail)}"
    return phrase


def _worn_of(outfit_or_worn):
    if not outfit_or_worn:
        return {}
    if isinstance(outfit_or_worn, dict) and "worn" in outfit_or_worn \
            and isinstance(outfit_or_worn.get("worn"), dict):
        return outfit_or_worn["worn"] or {}
    return outfit_or_worn


_COVER = ("outer", "over", "armour", "body")
# Jewellery is named right after the head: a sentence squeezed under DESCRIBE_MAX drops
# from the END, so a ring survives the belt kit (the jeweller, 2026-11-12). A set with no
# jewellery reads exactly as it always did.
_EXTRA_ORDER = ("head",) + OC.ACCESSORY_SLOTS + (
    "legs", "limb_armour", "feet", "girdle", "blade", "purse", "hanging")


def _join(items):
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _head_phrase(worn, level):
    head, under = worn.get("head"), worn.get("head_under")
    d = level >= 2
    if head and under:
        return (f"{_article(garment_phrase(head, detail=d, trim=False))} over "
                f"{_article(garment_phrase(under))}")
    one = head or under
    return _article(garment_phrase(one, detail=d, trim=False)) if one else ""


# A sentence level between 1 and 0: bare phrases, but the neckline (and a
# close fitting, lustful cut) said.
NECK_LEVEL = 0.5

# When the sentence must shorten, the chain loses these layers first: the
# harness and the body garment say more about a soul than a cloak over them.
_CHAIN_DROP = ("over", "outer")


def _compose(worn, level, keep_extras, chain_max=3):
    """One attempt at the sentence. level 2: cut and trim on the principal
    garment, cut on the rest of the chain; 1: trim dropped past the first,
    and past it only the neckline is said; NECK_LEVEL: bare phrases but for
    the neckline; 0: bare phrases throughout. `chain_max` caps the layers
    named. The neckline is said once, on the outermost layer that has one."""
    chain = [s for s in _COVER if s in worn]
    if "shirt" in worn and (not chain or ("armour" in worn and "body" not in worn)):
        chain.append("shirt")
    # A layer cut CLOSE (lustful cut) is the one whose cut the viewer sees,
    # so a cloak or an apron over it goes first. Every adult's garment now
    # carries a fitting (loose, the default, is unsaid), so the guard is the
    # close cut, not the mere presence of the param: a loose layer drops as a
    # layer with no fitting always did. (_ensure_cut cuts a seen layer that
    # could be dropped close as well as low, so its cue survives this.)
    for slot in _CHAIN_DROP:
        if len(chain) > chain_max and slot in chain \
                and (worn[slot].get("params") or {}).get("fitting") != "close":
            chain.remove(slot)
    chain = chain[:chain_max]
    # The neckline that SHOWS is the outermost named layer's that has one
    # (trait-dress): it is said there, once; the layers under it keep theirs
    # unsaid (round, the default, is never said). The fitting likewise: said
    # once, on the outermost named layer cut close (loose is never said).
    neck_slot = next((s for s in chain
                      if "neckline" in (worn[s].get("params") or {})), None)
    fit_slot = next((s for s in chain
                     if (worn[s].get("params") or {}).get("fitting") == "close"), None)
    parts = []
    for i, slot in enumerate(chain):
        inst = worn[slot]
        nk = slot == neck_slot
        ft = slot == fit_slot
        if level >= 2:
            ph = garment_phrase(inst, detail=True, trim=(i == 0), neck=nk, fit=ft)
        elif level == 1:
            ph = garment_phrase(inst, detail=(i == 0), trim=False, neck=nk, fit=ft)
        elif level == NECK_LEVEL:
            ph = garment_phrase(inst, neck=nk, fit=ft)
        else:
            ph = garment_phrase(inst)
        parts.append(_article(ph))
    torso = " over ".join(parts)
    extras = []
    head = _head_phrase(worn, level)
    for slot in _EXTRA_ORDER:
        if slot == "head":
            if head:
                extras.append(head)
            continue
        if slot in worn:
            if slot in OC.ACCESSORY_SLOTS:
                # a jewel says its metal and its stone (never its inscription: that
                # is read off the piece in the hand, not across a room)
                extras.append(_article(garment_phrase(worn[slot], trim=(level >= NECK_LEVEL))))
                continue
            extras.append(_article(garment_phrase(worn[slot], detail=(level >= 2 and slot == "feet"))))
    extras = extras[:keep_extras]
    text = torso
    if extras:
        text = f"{torso}, worn with {_join(extras)}"
    return text


def describe_outfit(worn):
    """The derived attire sentence — Character.clothing. One clean noun
    phrase, capitalised, full stop, never longer than DESCRIBE_MAX.

    Nothing worn, underwear only, armour, and a full set each read as plain
    English; the chain is outermost first ('A … over a …'), then what else is
    worn."""
    worn = _worn_of(worn)
    worn = {s: v for s, v in worn.items() if v and v.get("g") in OC.CATALOGUE}
    if not worn:
        return NAKED_TEXT
    covered = any(s in worn for s in _COVER)
    if not covered:
        order = ("shirt", "smallclothes", "head_under", "head", "legs",
                 "feet", "girdle", "hanging", "purse", "blade", "limb_armour")             + OC.ACCESSORY_SLOTS
        items = [_article(garment_phrase(worn[s], trim=(s in OC.ACCESSORY_SLOTS)))
                 for s in order if s in worn]
        while items:
            text = f"Nothing but {_join(items)}."
            if len(text) <= DESCRIBE_MAX:
                return text
            items.pop()
        return NAKED_TEXT
    n_extra = len(_EXTRA_ORDER)
    # Detail goes before anything worn is dropped: every garment named
    # plainly beats half of them named richly. The NECKLINE (trait-dress) is
    # the last detail to go, and it OUTRANKS the small belt kit (orchestrator,
    # 2026-09-28): a low or high neck says more of a soul than a knife or a
    # coin bag, and the painter paints only this sentence. So every rung that
    # keeps the neckline is tried, dropping extras, before any rung without
    # it. For a set with no neckline the two kinds of rung read the same.
    # A close FITTING (lustful cut, 2026-09-29) rides the same rungs as the
    # neckline, so it too outranks the belt kit.
    N = NECK_LEVEL
    for level, keep, cmax in ([(2, n_extra, 3), (1, n_extra, 3), (N, n_extra, 3),
                               (1, n_extra, 2), (N, n_extra, 2)]
                              + [(N, k, 2) for k in range(n_extra - 1, -1, -1)]
                              + [(0, k, 2) for k in range(n_extra, -1, -1)]):
        text = _compose(worn, level, keep, cmax)
        text = text[0].upper() + text[1:] + "."
        if len(text) <= DESCRIBE_MAX:
            return text
    text = _compose(worn, 0, 0)
    text = text[0].upper() + text[1:]
    return (text[:DESCRIBE_MAX - 1].rsplit(" ", 1)[0].rstrip(",") + ".")


def descriptor_of(worn):
    """How an unknowing witness names the wearer — a short noun phrase for
    name_knowledge / sneak_state (the stranger label)."""
    worn = _worn_of(worn)
    worn = {s: v for s, v in worn.items() if v and v.get("g") in OC.CATALOGUE}
    if not worn:
        return "a naked figure"
    for slot in _COVER:
        if slot in worn:
            return f"a figure in {_article(garment_phrase(worn[slot]))}"
    first = next((worn[s] for s in OC.SLOTS
                  if s in worn and s not in OC.ACCESSORY_SLOTS), None)
    if first is None:           # nothing but jewellery: a stranger sees a bare soul
        return "a naked figure"
    return f"a half-dressed figure in {_article(garment_phrase(first))}"


def claimed_station(worn, default="commoner"):
    """The station a worn set claims to a stranger — for a set rolled by
    someone else (a disguise). Office garments first, then the cloth."""
    worn = _worn_of(worn)
    if not worn:
        return default
    gids = {v.get("g") for v in worn.values() if v}
    for gid in gids:
        g = OC.CATALOGUE.get(gid) or {}
        if tuple(g.get("stations") or ()) == ("clergy",):
            return "clergy"
    if "armour" in worn:
        return "martial"
    if gids & {"livery_tabard", "livery_badge"}:
        return "servant"
    # jewellery is wealth, not station: a gold ring does not make a stranger a noble
    top = max((max(instance_tiers(v).values()) for s, v in worn.items()
               if v and s not in OC.ACCESSORY_SLOTS), default=0)
    if top >= 3:
        return "noble"
    if top >= 2:
        return "merchant"
    return default if default in ("commoner", "servant") else "commoner"


# ---------------------------------------------------------------------------
# What a soul's clothes look like they cost (cases epic C2b-1, user 11-22)
# ---------------------------------------------------------------------------
# A soul's REAL coin is no one else's to read: a full purse gave a skimming
# steward away in every prompt and on every dossier. What the eye can judge is
# the cost of what he wears - the sum of the worn garments' own prices (price()
# above: the slot's base times its dearest fabric, dye, trim or pattern, plus
# jewellery). ARMS ARE NOT DRESS: armour, limb armour and blades are left out
# (a guard's issued mail made a man with 11d read "costly" - measured 11-22 on
# the tutorial world). Measured there without arms in mind: commoners' median
# 106d, p90 300d; nobles' median 616d, p90 952d. Never "new": that is for the
# eye to notice itself.
ATTIRE_COST_BANDS = [          # (floor_pence, words)
    (1000, "very costly"),
    (500, "costly"),
    (200, "good, of some cost"),
    (80, "modest"),
    (0, "plain and cheap"),
]
_NOT_DRESS = ("armour", "limb_armour", "blade")


def attire_cost(outfit_or_worn):
    """Pence: what the worn garments cost, arms excepted (0 when nothing is worn)."""
    total = 0
    for slot, inst in _worn_of(outfit_or_worn).items():
        if slot in _NOT_DRESS or (isinstance(inst, dict) and inst.get("slot") in _NOT_DRESS):
            continue
        if isinstance(inst, dict):
            try:
                total += int(price(inst))
            except Exception:
                continue
    return total


def attire_cost_words(outfit_or_worn):
    """The band's words for what the clothes look like they cost ('' when
    nothing is worn: the bare-body clauses speak for that)."""
    if not any(not (slot in _NOT_DRESS or (isinstance(inst, dict)
                                           and inst.get("slot") in _NOT_DRESS))
               for slot, inst in _worn_of(outfit_or_worn).items()):
        return ""       # nothing but arms (or nothing) worn: no clothes to price
    p = attire_cost(outfit_or_worn)
    for floor, words in ATTIRE_COST_BANDS:
        if p >= floor:
            return words
    return ATTIRE_COST_BANDS[-1][1]


def attire_cost_bulk(conn, cids):
    """{cid: words} for many souls in ONE query ('' for one with no outfit)."""
    import json as _json
    ids = sorted({c for c in (cids or ()) if c})
    out = {c: "" for c in ids}
    if not ids:
        return out
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                           "RETURN c.id, coalesce(c.outfit, '')", {"ids": ids})
        while res.has_next():
            cid, raw = res.get_next()
            try:
                rec = _json.loads(raw) if raw else None
            except (TypeError, ValueError):
                rec = None
            out[cid] = attire_cost_words(rec) if isinstance(rec, dict) else ""
    except Exception as exc:
        print(f"[outfit] attire cost read skipped: {exc}")
    return out
