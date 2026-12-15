"""
Heraldry rules - pure functions, no database, no `main`, no global `random`.

Every noble house and every title bears a coat of arms: a small spec dict. The
UI draws it as an SVG shield and presses the same arms into colourless wax
seals shown as small as 16 px, so two coats must differ by SHAPE, not only by
colour. The signature (division, ordinary kind, charge kind) is what the seal
sees; `roll_arms` guarantees `distance >= 2` against every coat already taken
(the store passes them in) whenever that is possible.

Spec shape (JSON, well under 1500 bytes):
  {"v": 1,
   "field": {"div": DIVISIONS, "t": [t1] if plain else [t1, t2]},
   "ordinary": None | {"kind": ORDINARIES, "t": tincture},
   "charge": None | {"kind": CHARGES, "t": tincture, "n": 1|2|3,
                     "arr": "centre"|"pale"|"fess"|"2_1"|"sides"},
   "diff": None}                      # reserved for cadency marks, always None
`roll_arms` may add "_crowded": True when no coat at distance >= 2 could be
found (the store logs it). is_valid tolerates that one extra key.

Distance model: a weighted score over what a 16 px wax seal shows - the
charge's silhouette family (2, or 1 for another kind of the same family), the
division (1), the ordinary (1) and the charge count/arrangement (1).
Tinctures never count. roll_arms keeps every new coat at
distance >= MIN_DISTANCE from every taken coat.
"""
import random
import zlib

SPEC_VERSION = 1
TINCTURES = ("or", "argent", "gules", "azure", "vert", "sable", "purpure", "tenne")
METALS = frozenset({"or", "argent"})
DIVISIONS = ("plain", "per_pale", "per_fess", "per_bend", "per_chevron", "per_saltire",
             "quarterly", "paly", "barry", "bendy", "chequy", "gyronny")
BUSY = frozenset({"paly", "barry", "bendy", "chequy", "gyronny"})
ORDINARIES = ("fess", "pale", "bend", "bend_sinister", "chevron", "cross", "saltire",
              "chief", "bordure", "pile", "canton")
CHARGES = ("lion_rampant", "lion_passant", "eagle", "griffin", "wolf", "boar", "stag",
           "bear", "horse", "martlet", "swan", "fish", "dragon", "fleur", "rose",
           "mullet", "crescent", "sun", "annulet", "cross_patee", "cross_moline",
           "escallop", "key", "tower", "sword", "axe", "horseshoe", "bugle_horn",
           "crown", "wheel", "tree", "garb")

# display RGB per tincture (0..1), muted medieval pigments
TINCTURE_RGB = {
    "or":      (0.84, 0.68, 0.24),
    "argent":  (0.91, 0.90, 0.85),
    "gules":   (0.69, 0.16, 0.15),
    "azure":   (0.16, 0.32, 0.62),
    "vert":    (0.16, 0.44, 0.24),
    "sable":   (0.11, 0.10, 0.11),
    "purpure": (0.44, 0.20, 0.48),
    "tenne":   (0.77, 0.42, 0.13),
}

# the game's 12 map colours (castle_style.REALM_PALETTE) -> tincture, exactly
_PALETTE_MAP = (
    ((0.75, 0.29, 0.27), "gules"),    # crimson
    ((0.83, 0.66, 0.25), "or"),       # gold
    ((0.38, 0.60, 0.32), "vert"),     # forest
    ((0.30, 0.62, 0.61), "azure"),    # teal
    ((0.36, 0.51, 0.75), "azure"),    # azure
    ((0.60, 0.42, 0.72), "purpure"),  # amethyst
    ((0.82, 0.51, 0.28), "tenne"),    # amber
    ((0.78, 0.45, 0.58), "purpure"),  # rose
    ((0.55, 0.60, 0.29), "vert"),     # olive
    ((0.44, 0.36, 0.65), "azure"),    # indigo
    ((0.71, 0.56, 0.42), "tenne"),    # tawny
    ((0.35, 0.55, 0.47), "vert"),     # jade
)


def tincture_of_rgb(rgb):
    r = tuple(float(x) for x in rgb)[:3]
    for ref, name in _PALETTE_MAP:
        if all(abs(a - b) <= 0.01 for a, b in zip(r, ref)):
            return name
    best, bd = "argent", 1e9
    for name in TINCTURES:
        c = TINCTURE_RGB[name]
        d = sum((a - b) ** 2 for a, b in zip(r, c))
        if d < bd:
            best, bd = name, d
    return best


# --------------------------------------------------------------- the law
_ALL_ARR = {"centre", "pale", "fess", "2_1", "sides"}
_ARR_OPTS = {   # (n, arr) the table allows, per ordinary kind (None = no ordinary)
    None:          ((1, "centre"), (2, "pale"), (2, "fess"), (3, "2_1")),
    "chief":       ((1, "centre"), (3, "2_1")),
    "bordure":     ((1, "centre"), (3, "2_1")),
    "canton":      ((1, "centre"), (3, "2_1")),
    "fess":        ((2, "pale"), (3, "2_1")),
    "chevron":     ((3, "2_1"),),
    "bend":        ((2, "sides"),),
    "bend_sinister": ((2, "sides"),),
    "pale":        ((2, "fess"),),
    "cross": (), "saltire": (), "pile": (),
}
_NO_CHARGE_DIVS = BUSY | {"quarterly", "per_saltire"}
_ORD_LIMITED = BUSY | {"quarterly", "per_saltire"}   # ordinary None/chief/bordure only


def _charge_opts(div, ord_kind):
    """The (n, arr) pairs a charge may take on this field and ordinary."""
    if div in _NO_CHARGE_DIVS:
        return ()
    return _ARR_OPTS.get(ord_kind, ())


def _is_t(x):
    return isinstance(x, str) and x in TINCTURES


def is_valid(spec):
    try:
        if not isinstance(spec, dict):
            return False, "not a dict"
        extra = set(spec) - {"v", "field", "ordinary", "charge", "diff", "_crowded"}
        if extra:
            return False, f"unknown keys {sorted(extra)}"
        if spec.get("v") != SPEC_VERSION:
            return False, "bad version"
        if spec.get("diff") is not None:
            return False, "diff must be None in v1"
        f = spec.get("field")
        if not isinstance(f, dict):
            return False, "no field"
        div, ts = f.get("div"), f.get("t")
        if div not in DIVISIONS:
            return False, f"unknown division {div!r}"
        if not isinstance(ts, list) or not all(_is_t(t) for t in ts):
            return False, "unknown tincture in field"
        if div == "plain":
            if len(ts) != 1:
                return False, "plain field needs exactly one tincture"
        else:
            if len(ts) != 2:
                return False, "divided field needs exactly two tinctures"
            if (ts[0] in METALS) == (ts[1] in METALS):
                return False, "divided field needs one metal and one colour"
        o, c = spec.get("ordinary"), spec.get("charge")
        ok_kind = None
        if o is not None:
            if not isinstance(o, dict) or o.get("kind") not in ORDINARIES or not _is_t(o.get("t")):
                return False, "bad ordinary"
            ok_kind = o["kind"]
            if div in _ORD_LIMITED and ok_kind not in ("chief", "bordure"):
                return False, f"{div} field takes only a chief or bordure"
        if c is not None:
            if not isinstance(c, dict) or c.get("kind") not in CHARGES or not _is_t(c.get("t")):
                return False, "bad charge"
            n, arr = c.get("n"), c.get("arr")
            if isinstance(n, bool) or n not in (1, 2, 3) or arr not in _ALL_ARR:
                return False, "bad charge count/arrangement"
            if (n, arr) not in _charge_opts(div, ok_kind):
                return False, f"charge {n} {arr} not allowed with {div}/{ok_kind}"
        if div == "plain" and o is None and c is None:
            return False, "a plain field must carry an ordinary or a charge"
        for what, x in (("ordinary", o), ("charge", c)):
            if x is None:
                continue
            if div == "plain":
                if (x["t"] in METALS) == (ts[0] in METALS):
                    return False, f"{what} does not contrast with the field"
            elif x["t"] in ts:
                return False, f"{what} repeats a field tincture"
        if o is not None and c is not None and o["t"] == c["t"]:
            return False, "charge repeats the ordinary's tincture"
        return True, ""
    except Exception as e:  # malformed input is simply invalid
        return False, f"malformed: {e}"


CHARGE_FAMILY = {
    "lion_rampant": "beast_rampant", "griffin": "beast_rampant", "wolf": "beast_rampant",
    "bear": "beast_rampant", "dragon": "beast_rampant",
    "lion_passant": "beast_passant", "boar": "beast_passant", "stag": "beast_passant",
    "horse": "beast_passant",
    "eagle": "bird", "martlet": "bird", "swan": "bird",
    "fish": "fish",
    "sun": "round", "rose": "round", "annulet": "round", "wheel": "round",
    "mullet": "round",
    "crescent": "crescent",
    "cross_patee": "cross", "cross_moline": "cross",
    "fleur": "fleur",
    "escallop": "shell",
    "key": "tool", "sword": "tool", "axe": "tool", "horseshoe": "tool",
    "bugle_horn": "tool",
    "tower": "building",
    "crown": "crown",
    "tree": "plant", "garb": "plant",
}
MIN_DISTANCE = 2


def signature(spec):
    """(division, ordinary kind, charge family, charge kind, n, arr)."""
    o, c = spec.get("ordinary"), spec.get("charge")
    return (spec["field"]["div"], o["kind"] if o else None,
            CHARGE_FAMILY[c["kind"]] if c else None, c["kind"] if c else None,
            c["n"] if c else None, c["arr"] if c else None)


def _sig_distance(x, y):
    d = (x[0] != y[0]) + (x[1] != y[1]) + (x[4:] != y[4:])
    if x[2] != y[2]:
        d += 2
    elif x[3] != y[3]:
        d += 1
    return d


def distance(a, b):
    return _sig_distance(signature(a), signature(b))


# --------------------------------------------------------------- the roll
_DIV_W = (("plain", 45), ("per_pale", 8), ("per_fess", 8), ("per_bend", 7),
          ("per_chevron", 7), ("quarterly", 7), ("per_saltire", 3), ("paly", 4),
          ("barry", 4), ("bendy", 3), ("chequy", 3), ("gyronny", 1))
_T_W = (("or", 3), ("argent", 3), ("gules", 4), ("azure", 4), ("vert", 2),
        ("sable", 3), ("purpure", 1), ("tenne", 1))
_ORD_W = (("fess", 3), ("pale", 1.5), ("bend", 2), ("bend_sinister", 0.7),
          ("chevron", 3), ("cross", 3), ("saltire", 1.5), ("chief", 3),
          ("bordure", 2), ("pile", 1), ("canton", 1))
_FAVOURED = {"lion_rampant", "eagle", "fleur", "mullet", "cross_patee", "crescent",
             "lion_passant"}
_CHARGE_W = tuple((k, 3.5 if k in _FAVOURED else 2.0) for k in CHARGES)
_ARR_W = {(1, "centre"): 6, (2, "pale"): 1.5, (2, "fess"): 1.2, (3, "2_1"): 3,
          (2, "sides"): 1}


def _wchoice(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.random() * total
    for k, w in pairs:
        x -= w
        if x < 0:
            return k
    return pairs[-1][0]


def _candidate(seed, salt, field_tincture):
    rng = random.Random(zlib.crc32(f"{seed}|{salt}".encode()))
    div = _wchoice(rng, _DIV_W)
    t1 = field_tincture if field_tincture in TINCTURES else _wchoice(rng, _T_W)
    if div == "plain":
        ts = [t1]
    else:
        want_metal = t1 not in METALS
        pool = tuple(p for p in _T_W if (p[0] in METALS) == want_metal)
        ts = [t1, _wchoice(rng, pool)]
    limited = div in _ORD_LIMITED
    ok = None
    if rng.random() < (0.3 if limited else 0.35):
        pool = (("chief", 1), ("bordure", 1)) if limited else _ORD_W
        ok = _wchoice(rng, pool)
    want_charge = False
    if _charge_opts(div, ok):
        if ok is None:
            want_charge = (div == "plain") or rng.random() < 0.8
        else:
            want_charge = rng.random() < 0.45
    if div == "plain" and ok is None:
        want_charge = True       # rule 3: a plain field must carry a mark
    used_f = set(ts)

    def pick(exclude):
        if div == "plain":
            cls_metal = ts[0] not in METALS
            pool = tuple(p for p in _T_W
                         if (p[0] in METALS) == cls_metal and p[0] not in exclude)
        else:
            pool = tuple(p for p in _T_W if p[0] not in used_f and p[0] not in exclude)
        return _wchoice(rng, pool)

    o_spec = c_spec = None
    ot = None
    if ok is not None:
        ot = pick(())
        o_spec = {"kind": ok, "t": ot}
    if want_charge:
        opts = _charge_opts(div, ok)
        n, arr = _wchoice(rng, tuple((o, _ARR_W[o]) for o in opts))
        kind = _wchoice(rng, _CHARGE_W)
        c_spec = {"kind": kind, "t": pick((ot,) if ot else ()), "n": n, "arr": arr}
    return {"v": SPEC_VERSION, "field": {"div": div, "t": ts},
            "ordinary": o_spec, "charge": c_spec, "diff": None}


def roll_arms(seed, *, field_tincture=None, taken=(), avoid_charges=()):
    sigs = [signature(t) for t in taken]
    avoid = frozenset(avoid_charges or ())
    first_ok = None
    best, best_lvl = None, -1
    for salt in range(2001):
        if salt == 200 and first_ok is not None:
            return first_ok
        cand = _candidate(seed, salt, field_tincture)
        sg = signature(cand)
        lvl = 9
        for t in sigs:
            d = _sig_distance(sg, t)
            if d < lvl:
                lvl = d
                if d == 0:
                    break
        if lvl >= MIN_DISTANCE:
            if salt < 200 and (sg[3] is None or sg[3] not in avoid):
                return cand
            if first_ok is None:
                first_ok = cand
                if salt >= 200:
                    return cand
        elif lvl > best_lvl:
            best, best_lvl = cand, lvl
    if first_ok is not None:
        return first_ok
    best["_crowded"] = True
    return best


# --------------------------------------------------------------- the words
_TNAME = {"or": "or", "argent": "argent", "gules": "gules", "azure": "azure",
          "vert": "vert", "sable": "sable", "purpure": "purpure", "tenne": "tenné"}
_TPLAIN = {"or": "gold", "argent": "silver", "gules": "red", "azure": "blue",
           "vert": "green", "sable": "black", "purpure": "purple", "tenne": "tawny"}
_CNAME = {   # blazon names (singular, plural)
    "lion_rampant": ("lion rampant", "lions rampant"),
    "lion_passant": ("lion passant", "lions passant"),
    "eagle": ("eagle displayed", "eagles displayed"),
    "griffin": ("griffin", "griffins"), "wolf": ("wolf", "wolves"),
    "boar": ("boar", "boars"), "stag": ("stag", "stags"), "bear": ("bear", "bears"),
    "horse": ("horse", "horses"), "martlet": ("martlet", "martlets"),
    "swan": ("swan", "swans"), "fish": ("fish", "fish"),
    "dragon": ("dragon", "dragons"), "fleur": ("fleur-de-lis", "fleurs-de-lis"),
    "rose": ("rose", "roses"), "mullet": ("mullet", "mullets"),
    "crescent": ("crescent", "crescents"),
    "sun": ("sun in splendour", "suns in splendour"),
    "annulet": ("annulet", "annulets"),
    "cross_patee": ("cross pattée", "crosses pattée"),
    "cross_moline": ("cross moline", "crosses moline"),
    "escallop": ("escallop", "escallops"), "key": ("key", "keys"),
    "tower": ("tower", "towers"), "sword": ("sword", "swords"),
    "axe": ("axe", "axes"), "horseshoe": ("horseshoe", "horseshoes"),
    "bugle_horn": ("bugle-horn", "bugle-horns"), "crown": ("crown", "crowns"),
    "wheel": ("wheel", "wheels"), "tree": ("tree", "trees"), "garb": ("garb", "garbs"),
}
_CPLAIN = {   # everyday names (singular, plural)
    "lion_rampant": ("lion", "lions"), "lion_passant": ("walking lion", "walking lions"),
    "eagle": ("eagle", "eagles"), "griffin": ("griffin", "griffins"),
    "wolf": ("wolf", "wolves"), "boar": ("boar", "boars"), "stag": ("stag", "stags"),
    "bear": ("bear", "bears"), "horse": ("horse", "horses"),
    "martlet": ("small bird", "small birds"), "swan": ("swan", "swans"),
    "fish": ("fish", "fish"), "dragon": ("dragon", "dragons"),
    "fleur": ("lily", "lilies"), "rose": ("rose", "roses"),
    "mullet": ("star", "stars"), "crescent": ("crescent moon", "crescent moons"),
    "sun": ("sun", "suns"), "annulet": ("ring", "rings"),
    "cross_patee": ("flared cross", "flared crosses"),
    "cross_moline": ("forked cross", "forked crosses"),
    "escallop": ("scallop shell", "scallop shells"), "key": ("key", "keys"),
    "tower": ("tower", "towers"), "sword": ("sword", "swords"),
    "axe": ("axe", "axes"), "horseshoe": ("horseshoe", "horseshoes"),
    "bugle_horn": ("hunting horn", "hunting horns"), "crown": ("crown", "crowns"),
    "wheel": ("wheel", "wheels"), "tree": ("tree", "trees"),
    "garb": ("sheaf of wheat", "sheaves of wheat"),
}
_ONAME = {"fess": "fess", "pale": "pale", "bend": "bend", "bend_sinister": "bend sinister",
          "chevron": "chevron", "cross": "cross", "saltire": "saltire", "chief": "chief",
          "bordure": "bordure", "pile": "pile", "canton": "canton"}
_OPLAIN = {"fess": "band across", "pale": "upright stripe", "bend": "slanting stripe",
           "bend_sinister": "slanting stripe", "chevron": "chevron", "cross": "cross",
           "saltire": "diagonal cross", "chief": "band along the top",
           "bordure": "border", "pile": "wedge", "canton": "corner square"}
_NUM = {1: "a", 2: "two", 3: "three"}
_DIVWORD = {"per_pale": "Per pale", "per_fess": "Per fess", "per_bend": "Per bend",
            "per_chevron": "Per chevron", "per_saltire": "Per saltire",
            "quarterly": "Quarterly", "paly": "Paly", "barry": "Barry",
            "bendy": "Bendy", "chequy": "Chequy", "gyronny": "Gyronny"}
_DIVPLAIN = {"per_pale": "split down the middle", "per_fess": "split across",
             "per_bend": "split slantwise", "per_chevron": "split in a chevron",
             "per_saltire": "split in an X", "quarterly": "in four quarters",
             "paly": "striped upright", "barry": "striped across",
             "bendy": "striped slantwise", "chequy": "chequered",
             "gyronny": "in eight wedges"}
_ARRWORD = {"pale": " in pale", "fess": " in fess"}


def _art(word):
    return ("an " if word[:1] in "aeiou" else "a ") + word


def _charge_phrase(c):
    sg, pl = _CNAME[c["kind"]]
    n = c["n"]
    s = _art(sg) if n == 1 else f"{_NUM[n]} {pl}"
    return s + _ARRWORD.get(c["arr"], "") + " " + _TNAME[c["t"]]


def blazon(spec):
    f = spec["field"]
    ts = f["t"]
    if f["div"] == "plain":
        head = _TNAME[ts[0]].capitalize()
    else:
        head = f"{_DIVWORD[f['div']]} {_TNAME[ts[0]]} and {_TNAME[ts[1]]}"
    o, c = spec.get("ordinary"), spec.get("charge")
    tail = None
    if o:
        tail = _art(_ONAME[o["kind"]]) + " " + _TNAME[o["t"]]
        if c:
            if o["kind"] in ("chief", "bordure", "canton"):
                tail += " charged with " + _charge_phrase(c)
            else:
                tail += " between " + _charge_phrase(c)
    elif c:
        tail = _charge_phrase(c)
    return head + (", " + tail if tail else "")


def plain_words(spec):
    f = spec["field"]
    ts = f["t"]
    if f["div"] == "plain":
        field = f"on {_TPLAIN[ts[0]]}"
    else:
        field = f"on {_TPLAIN[ts[0]]} and {_TPLAIN[ts[1]]}, {_DIVPLAIN[f['div']]}"
    o, c = spec.get("ordinary"), spec.get("charge")
    cw = ow = None
    if c:
        sg, pl = _CPLAIN[c["kind"]]
        t = _TPLAIN[c["t"]]
        cw = _art(f"{t} {sg}") if c["n"] == 1 else f"{_NUM[c['n']]} {t} {pl}"
    if o:
        ow = _art(f"{_TPLAIN[o['t']]} {_OPLAIN[o['kind']]}")
    if cw and ow:
        link = "on" if o["kind"] in ("chief", "bordure", "canton") else "round"
        return f"{cw} {link} {ow}, {field}"
    if cw:
        return f"{cw} {field}"
    if ow:
        return f"{ow} {field}"
    return field[3:]
