"""The outfit adapter: ONE soul as the game stores it -> what the spike's dressing code consumes.

    from gamemap.adapter import adapt
    out = adapt(snapshot)

PURE: no Kuzu, no backend import, no spike import (only garment_map.py and
catalogue_data.json beside it), so it runs in the Anny venv.

Input (a JSON snapshot of one soul, written by export_snapshots.py):

    {cid, name, gender, age, shown_age?, physical_traits, roles, titles?, is_noble,
     religion_id, station?, band?, pregnant?, physique: {...sheet...},
     outfit: {worn: {slot: {g, slot, fabric, pattern, dye?, dye2?, trim?, params?, item_id}}}}

Output:

    soul         the record the body bake and head_plan read (cid, name, age, gender,
                 physical_traits, pregnant, physique, roles, titles, is_noble,
                 religion_id, category, outfit = `outfit_values`)
    outfit_values  the spike's rolled-outfit shape, but ONLY what head_plan.plan_head reads:
                 {"v":1, "station", "hair": <state>, "head": {g, dye, fabric, wear?, ...}}
    spec         [{gid, params, extras}] the body pieces (the structure dress_wardrobe's
                 items are: (gid, params, extras); extras carry the HEXES)
    head_extras  hex / dye2_hex / fabric / pattern to lay over the head covering's extras
                 (head_plan resolves a head dye by the spike's own 22-dye table; the game's
                 28 dyes are used here)
    mapped_pieces  [{piece, params}] sorted: what the bake cache key hashes (geometry only;
                 dye, trim colour and hair colour are NOT in it)
    palette      {piece: {dye_hex, dye2_hex, trim_hex, lining_hex, fabric, pattern}} (colour,
                 apart from geometry)
    dropped      [{game, slot, reason}] worn garments that are not drawn, and why
    added        [{piece, why}] pieces the adapter supplied (modesty shift, an under-layer)
    notes        [str] stand-in notes for the worn set, for coverage.md
"""
from __future__ import annotations

import json
import pathlib

try:                                    # as a package (gamemap.adapter) or as a script
    from . import garment_map as GM
except ImportError:                     # pragma: no cover
    import garment_map as GM

HERE = pathlib.Path(__file__).resolve().parent
_DATA = None


def data():
    global _DATA
    if _DATA is None:
        _DATA = json.loads((HERE / "catalogue_data.json").read_text(encoding="utf-8"))
    return _DATA


# game slots, innermost first (outfit_catalogue.SLOTS): a later slot is the more visible one
SLOT_ORDER = ["shirt", "smallclothes", "body", "armour", "over", "outer", "head_under", "head", "legs",
              "limb_armour", "feet", "girdle", "blade", "purse", "hanging", "circlet", "neck", "brooch",
              "wrist", "ring", "ring_2"]

# game trim words -> a painted trim / a fur lining
TRIM_HEX = {"ermine": "#ece6da", "vair": "#a9b1bf", "miniver": "#f1ede4", "sable": "#2f241c",
            "fox fur": "#b0643a", "coney fur": "#b9a99a", "budge": "#2a2622",
            "gilt buttons": "#c9a240", "embroidered hem": "#c9a240", "pearls": "#eee8dc"}
FUR_TRIMS = ("ermine", "vair", "miniver", "sable", "fox fur", "coney fur", "budge")
GOLD = "#c9a240"
# Fallback hexes for raw heraldic tincture names (matches backend/db/heraldry.TINCTURE_RGB; pure data).
TINCTURE_HEX = {"or": "#d6ad3d", "argent": "#e8e6d9", "gules": "#b02926", "azure": "#29529e",
                "vert": "#29703d", "sable": "#1c1a1c", "purpure": "#70337a", "tenne": "#c46b21"}
HIGH = ("royal", "noble")
MIDDLE = ("officer", "merchant", "martial")
CONTRAST = ["#1c528a", "#9b382c", "#244b2f", "#c9a83e", "#1a1a1a", "#e2dac5", "#6b2d42"]
# metal / leather parts the wardrobe paints in trim_hex (brass studs, steel chapes ...)
PIECE_TRIM = {"buckle_belt": "#b48a3a", "pouch": "#b48a3a", "sword": "#bfc6cc", "cross_pendant": "#c6a064",
              "chain_office": "#8c1428", "jewel_girdle": "#8c1428",
              # 2026-11-14 pieces: hilts (steel / boxwood), pendant metals, beads, key brass, strap bosses
              "rondel_dagger": "#bfc6cc", "ballock_dagger": "#c6a064", "baselard": "#bfc6cc", "seax": "#c6a064",
              "eating_knife": "#c6a064", "thor_hammer": "#aeb4ba", "slavic_lunnitsa": "#cfd3d8",
              "holy_medallion": "#caa23c", "pilgrim_badge": "#b9bec4", "paternoster": "#c98a2b",
              "pomander": "#caa23c", "chatelaine_keys": "#b48a3a", "baldric": "#b48a3a"}
PIECE_TRIM.update({"loose_trousers": "#3b2b1e", "leg_wraps": "#3b2b1e",       # 2026-12-10 lane P5: dark cords / bands / garter
                   "penner": "#d8c8a2", "hunting_horn": "#b48a3a"})            # the inkhorn's pale horn; the horn's brass
# trim colours that replace the station default on cloth pieces (embroidered hem, silver crescent, leather thong)
PIECE_TRIM_FORCE = {"poneva": "#a63a2b", "lunar_mantlet": "#cfd3d8", "work_apron": "#4a3020"}
# pieces whose colour is not the game's cloth dye
PIECE_FIXED = {"sword": ("#3a2416", "leather"), "plate": ("#bfc6cc", "plate"), "chain_office": ("#caa23c", "gilt"),
               "jewel_girdle": ("#caa23c", "gilt"),
               # sheaths in dark leather like the sword's; cords and chains under their metal trim
               "rondel_dagger": ("#3a2416", "leather"), "ballock_dagger": ("#3a2416", "leather"),
               "baselard": ("#3a2416", "leather"), "seax": ("#3a2416", "leather"),
               "eating_knife": ("#3a2416", "leather"), "thor_hammer": ("#2a2320", "linen"),
               "slavic_lunnitsa": ("#6b5a46", "linen"), "holy_medallion": ("#9aa0a6", "plate"),
               "pilgrim_badge": ("#7a6a52", "linen"), "paternoster": ("#2a2320", "linen"),
               "pomander": ("#6b4a30", "leather"), "chatelaine_keys": ("#3a2416", "leather")}
# 2026-12-10 lane P1: head pieces with a FUR brim (TRIM): (default hex, the trims that may paint it)
HEAD_FUR_TRIM = {"fur_hat": ("#6b4a30", FUR_TRIMS),  # 2026-12-10 lane P1
                 "cap_of_estate": (TRIM_HEX["ermine"], ("ermine", "miniver"))}  # 2026-12-10 lane P1
# 2026-12-10 lane P2: head pieces whose colour is not the game's cloth dye (the crespine is gold net; its
# pearls are its TRIM, the MAP entry's trim_hex)
# (hex, fabric view or None to keep the instance's): the beaver hat is the undyed beaver felt (lane P1)
HEAD_FIXED = {"jewelled_crespine": ("#caa23c", "gilt"), "beaver_hat": ("#5a3f2c", None)}  # 2026-12-10 lanes P1, P2
# 2026-12-10 lane P2: a head_under piece that stays on, and is drawn, under these head pieces (a mail coif
# under a helm: head_plan builds both, the hair hidden by the coif). Every other pair still takes one
# covering, the higher rank (arming_cap under a helm is dropped as before).
HEAD_UNDER_KEPT = {"mail_coif": ("kettle_hat", "bascinet", "great_helm")}  # 2026-12-10 lane P2
# 2026-12-10 lane P3: the robe of estate's band, cords and tassels in gold; its ermine cape white
# fur with black tails (its trim)
PIECE_TRIM_FORCE.update({"robe_of_estate": GOLD, "ermine_cape": "#1c1a1c"})
PIECE_FIXED.update({"ermine_cape": ("#ece6da", "fur")})
PIECE_FIXED.update({"penner": ("#6b4226", "leather"), "hunting_horn": ("#d8c8a2", "leather")})  # 2026-12-10 lane P5: case leather; pale ox horn

CHILD_AGE = 12
INFANT_AGE = 2
ADULT_AGE = 18      # undressed: under this a linen shift, never the bare body (user 11-17)
STEEL = "#a6acb1"


# --------------------------------------------------------------------------
# colour
# --------------------------------------------------------------------------
def _rgb(h):
    return [int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]


def _hex(c):
    return "#" + "".join(f"{int(round(max(0.0, min(1.0, x)) * 255)):02x}" for x in c)


def _shade(h, k):
    return _hex([x * k for x in _rgb(h)])


def _lum(h):
    r, g, b = _rgb(h)
    return 0.299 * r + 0.587 * g + 0.114 * b


def _contrast(h, pool=CONTRAST):
    c = _rgb(h)
    return max(pool, key=lambda p: sum((a - b) ** 2 for a, b in zip(_rgb(p), c)) ** 0.5 + abs(_lum(p) - _lum(h)))


def _is_hex(s):
    return isinstance(s, str) and len(s) == 7 and s[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in s[1:])


def dye_hex(key):
    if not key:
        return None
    d = data()["dyes"].get(key)
    if d:
        return d["hex"]
    t = TINCTURE_HEX.get(str(key).strip().lower())
    if t:
        return t
    return key.lower() if _is_hex(key) else None


def _pattern_of(inst):
    raw = str((inst or {}).get("pattern") or "").strip().lower()
    if raw == "heraldic":
        return "heraldic"
    if raw in ("mi-parti", "mi_parti") or (inst or {}).get("dye2"):
        return "mi_parti"
    return "plain"


def cloth_hex(inst, entry_hex=None):
    """The part's dye hex: the instance's own dye (the game's table), else the entry's forced
    colour (steel for undyed armour), else a colour for its fabric."""
    h = dye_hex((inst or {}).get("dye"))
    if h:
        return h
    if entry_hex:
        return entry_hex
    return GM.FABRIC_HEX.get((inst or {}).get("fabric"), "#8a8378")


def trim_and_lining(slot, inst, hexv, station, dye2_hex=None, pattern="plain"):
    """(trim_hex, lining_hex) for a torso piece, as dress.trim_colours does but from the game's
    trim keys, dyes and heraldic livery."""
    trim = (inst or {}).get("trim")
    gold_ok = sum((a - b) ** 2 for a, b in zip(_rgb(hexv), _rgb(GOLD))) ** 0.5 > 0.35
    explicit_trim = (inst or {}).get("trim_hex")
    trim_dye = dye_hex(trim) if trim and trim not in TRIM_HEX else None
    if _is_hex(explicit_trim):
        t = explicit_trim.lower()
    elif trim in TRIM_HEX:
        t = TRIM_HEX[trim]
        if trim in ("gilt buttons", "embroidered hem") and not gold_ok:
            t = "#7e1929"
    elif trim_dye:
        t = trim_dye
    elif pattern == "heraldic":
        t = dye2_hex if (dye2_hex and dye2_hex.lower() != hexv.lower()) else (GOLD if gold_ok else "#7e1929")
    elif station in HIGH:
        t = GOLD if gold_ok else "#7e1929"
    elif station in MIDDLE:
        t = _contrast(hexv)
    else:
        t = _shade(hexv, 0.68)
    if trim in FUR_TRIMS:
        lining = TRIM_HEX[trim]
    elif trim == "silk lining":
        lining = _contrast(hexv, [d["hex"] for d in data()["dyes"].values() if d["tier"] >= 2])
    elif pattern == "heraldic" and dye2_hex and dye2_hex.lower() != hexv.lower():
        lining = dye2_hex
    elif station in HIGH:
        lining = _contrast(hexv, [d["hex"] for d in data()["dyes"].values() if d["tier"] >= 2])
    else:
        lining = _shade(hexv, 0.78)
    return t, lining


# --------------------------------------------------------------------------
# the soul
# --------------------------------------------------------------------------
def sex_of(snap):
    return "F" if str(snap.get("gender", "")).lower().startswith("f") else "M"


def age_of(snap):
    a = snap.get("shown_age")
    return float(a if a is not None else (snap.get("age") if snap.get("age") is not None else 30))


# A CHOSEN HAIR STYLE (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai):
# the styles a head of each length can be worn in (what carve_style can make of that length);
# who may wear each is the carved module's own WHO (garments/hair_*.py), read from its source so
# this module stays pure. physique.hair_style holds the choice; absent, nothing here changes.
HAIR_LEN_STYLES = {
    "shorn": ("shorn",), "cropped": ("cropped", "bowl", "fringe_crop", "sidelocks"),
    "collar": ("rolled_bob", "collar_loose", "fringe_crop", "forelock", "sidelocks"),
    "shoulder": ("rolled_bob", "long_loose", "braids_coiled", "plait", "plaits", "crown_braid",
                 "collar_loose", "chignon", "face_plaits", "half_up", "norse_knot", "queue", "kegul",
                 "forelock", "sidelocks"),
    "long": ("long_loose", "braids_coiled", "plait", "plaits", "crown_braid",
             "chignon", "face_plaits", "half_up", "norse_knot", "queue", "kegul", "forelock"),
    "waist": ("long_loose", "braids_coiled", "plait", "plaits", "crown_braid",
              "chignon", "face_plaits", "half_up", "norse_knot", "queue", "kegul", "forelock"),
}
# (WARDROBE VARIETY, 2026-12-10: a style named here before its garments/hair_<style>.py exists is
# simply not offered -- _hair_who knows only the modules on disk.)
_HAIR_WHO = None


def _hair_who():
    """{style: (WHO, FAITHS or None)} read from each carved module's source: WHO is all / men /
    women; FAITHS (a tuple of religion ids) makes the style a faith's own, offered only to a soul
    of that faith (a convert loses it the way a cut loses a style)."""
    global _HAIR_WHO
    if _HAIR_WHO is None:
        import re
        out = {}
        for f in (pathlib.Path(__file__).resolve().parent.parent / "garments").glob("hair_*.py"):
            src = f.read_text(encoding="utf-8")
            i, w = re.search(r'^ID = "hair:(\w+)"', src, re.M), re.search(r'^WHO = "(\w+)"', src, re.M)
            fa = re.search(r'^FAITHS = \(([^)]*)\)', src, re.M)
            if i and w:
                out[i.group(1)] = (w.group(1),
                                   tuple(re.findall(r'''["'](rel_\w+)["']''', fa.group(1))) if fa else None)
        _HAIR_WHO = out
    return _HAIR_WHO


def _station_of(snap):
    return snap.get("station") or ("noble" if snap.get("is_noble") else "commoner")


def hair_locked(snap, station=None):
    """Why this head cannot be styled or cut, else None: a babe, a tonsured cleric (his office's
    cut), a balding head (shorn by the sheet's own rule, physique 'a balding head is shorn')."""
    station = station or _station_of(snap)
    phys = snap.get("physique") or {}
    if age_of(snap) < INFANT_AGE:
        return "infant"
    if station == "clergy" and sex_of(snap) == "M" and age_of(snap) >= 16 \
            and snap.get("religion_id") in ("rel_catholic", "rel_orthodox"):
        return "tonsure"
    if "bald" in str(phys.get("hair_colour") or "").lower():
        return "balding"
    return None


def hair_styles_for(snap, station=None, plen=None):
    """The styles this soul may wear at `plen` (default: the sheet's hair_length); [] if locked."""
    if hair_locked(snap, station):
        return []
    plen = str(plen or (snap.get("physique") or {}).get("hair_length") or "").lower().strip()
    want = ("all", "women") if sex_of(snap) == "F" else ("all", "men")
    who = _hair_who()
    faith = snap.get("religion_id")
    return [s for s in HAIR_LEN_STYLES.get(plen, ())
            if s in who and who[s][0] in want and (who[s][1] is None or faith in who[s][1])]


def chosen_hair(snap, station=None):
    """The stored physique.hair_style when it is valid for this head now, else None."""
    st = (snap.get("physique") or {}).get("hair_style")
    return st if st and st in hair_styles_for(snap, station) else None


# THE HAIR WAY (wardrobe variety, 2026-12-10). A sheet stamped hair_way 2 (physique.roll_physique
# stamps every NEW sheet) wears its hair, when the soul has chosen none, in a pick of its own among
# every style its length allows: the first pick below keeps the most weight (the familiar look
# stays the common one), a girl in her teens leans to half-up; then, apart, a style of the soul's
# own faith (FAITHS on its module) is taken WAY_P_FAITH of the time. The two draws are apart so a
# convert keeps the ordinary style it had (the neutral list does not depend on the faith) and only
# takes up the new faith's own style, or lays the old one down, by the second draw. A child under
# CHILD_AGE keeps the first pick. Stable per soul (each style keyed apart, _way_key, so the
# pick holds as the hair grows back); no rng stream.
HAIR_WAY = 2
WAY_W_FIRST = 4.0
WAY_W_OTHER = 1.0
WAY_W_HALF_UP_YOUNG = 3.0
WAY_P_FAITH = 0.3


def _way_key(tag, cid, style, w=1.0):
    """One style's own key for a soul (weighted, Efraimidis-Spirakis: the largest key wins with
    probability w / the total weight). It does not depend on the length or on the other styles
    offered, so a soul's pick holds while its hair grows back through lengths that offer it, and
    moves only when the list or a weight changes."""
    import math
    import random
    return math.log(random.Random(f"{tag}:{cid}:{style}").random() or 1e-12) / w


def _way_pick(snap, station, first):
    styles = hair_styles_for(snap, station)
    if not styles:
        return first
    import random
    who = _hair_who()
    cid = snap.get("cid")
    own = [s for s in styles if who[s][1] is not None]
    if own and random.Random(f"hair_way_faith:{cid}").random() < WAY_P_FAITH:
        return max(own, key=lambda s: _way_key("hair_way_own", cid, s))
    plain = [s for s in styles if who[s][1] is None]
    if not plain:
        return first
    young = sex_of(snap) == "F" and age_of(snap) < 20
    w = {s: WAY_W_FIRST if s == first else WAY_W_HALF_UP_YOUNG if (s == "half_up" and young)
         else WAY_W_OTHER for s in plain}
    return max(plain, key=lambda s: _way_key("hair_way", cid, s, w[s]))


def hair_state(snap, station):
    """The spike's rolled hair state (outfit_values.roll_outfit), from the sheet: infant, tonsure
    (a Catholic or Orthodox cleric -- NOT every cleric: a rabbi, an imam, a godi keep their hair),
    shorn, cropped, rolled_bob, long_loose, braids_coiled -- or the soul's own chosen style, or (a
    hair_way 2 sheet) its own pick among every style the length allows (_way_pick)."""
    sex = sex_of(snap)
    age = age_of(snap)
    phys = snap.get("physique") or {}
    fem = sex == "F"
    faith = snap.get("religion_id")
    if age < INFANT_AGE:
        return "infant"
    if station == "clergy" and not fem and faith in ("rel_catholic", "rel_orthodox") and age >= 16:
        return "tonsure"
    chosen = chosen_hair(snap, station) if phys.get("hair_style") else None
    if chosen:
        return chosen
    first = _first_pick(phys, fem, age)
    if phys.get("hair_way") == HAIR_WAY and age >= CHILD_AGE:
        return _way_pick(snap, station, first)
    return first


def _first_pick(phys, fem, age):
    """The pick every figure wore before the hair way (and an unstamped sheet still wears)."""
    plen = str(phys.get("hair_length") or "").lower().strip()
    if plen == "shorn":
        return "shorn"
    if plen == "cropped":
        return "cropped"
    if plen == "collar":
        return "rolled_bob" if (not fem or age >= 12) else "cropped"
    if plen == "shoulder":
        return "rolled_bob" if not fem else ("braids_coiled" if age >= 20 else "long_loose")
    if plen in ("long", "waist"):
        return "long_loose" if (not fem or age < 20) else "braids_coiled"
    return "rolled_bob" if not fem else ("braids_coiled" if age >= 20 else "long_loose")


def category_of(snap, station):
    """The lineup's ghost-colour category (view/render_all.mjs STATION): lord, lady, martial,
    officer, clergy, commoner_woman, thin_man, child."""
    sex = sex_of(snap)
    if age_of(snap) < CHILD_AGE:
        return "child"
    if station == "clergy":
        return "clergy"
    if station == "martial":
        return "martial"
    if station == "officer":
        return "officer"
    if station in ("noble", "royal") or snap.get("is_noble"):
        return "lady" if sex == "F" else "lord"
    return "commoner_woman" if sex == "F" else "thin_man"


# --------------------------------------------------------------------------
# candidates
# --------------------------------------------------------------------------
def _cand(gid, slot, inst, e, piece, params, fabric=None, hexv=None):
    return {"game": gid, "slot": slot, "inst": inst, "piece": piece, "params": params,
            "role": e.get("role", "visible"), "fabric": fabric or e.get("fabric"), "hex": hexv or e.get("hex"),
            "trim_hex": e.get("trim_hex"), "note": e.get("note", "")}


def _candidates(snap):
    sex, child = sex_of(snap), age_of(snap) < CHILD_AGE
    worn = ((snap.get("outfit") or {}).get("worn")) or {}
    G = data()["garments"]
    cands, dropped, notes = [], [], []
    for slot in SLOT_ORDER:
        inst = worn.get(slot)
        if not inst:
            continue
        gid = inst["g"]
        if gid not in GM.MAP or gid not in G:
            raise KeyError(f"garment {gid!r} is not in the garment map / catalogue data")
        e = GM.entry_for(gid, sex, child, inst.get("params"))
        if e.get("piece") is None:
            dropped.append({"game": gid, "slot": slot, "reason": "not drawn: " + e.get("reason", "")})
            continue
        if e.get("role") == "modesty":
            cands.append(_cand(gid, slot, inst, e, e["piece"], {}))
            continue
        cands.append(_cand(gid, slot, inst, e, e["piece"], GM.resolve_params(e, inst.get("params"))))
        for x in e.get("extra") or []:
            cands.append(_cand(gid, slot, inst, x, x["piece"], GM.resolve_params(x, inst.get("params")),
                               fabric=x.get("fabric") or e.get("fabric"), hexv=x.get("hex") or e.get("hex")))
        if e.get("note"):
            notes.append(f"{gid} -> {e['piece']}: {e['note']}")
    return cands, dropped, notes


def _hem(piece, params):
    t = GM.HEM.get(piece, {})
    return t.get(params.get("len"), GM.PIECES[piece].get("hem", 0))


# --------------------------------------------------------------------------
# the adapter
# --------------------------------------------------------------------------
def adapt(snap):
    sex = sex_of(snap)
    age = age_of(snap)
    child = age < CHILD_AGE
    station = snap.get("station") or ("noble" if snap.get("is_noble") else "commoner")
    cands, dropped, notes = _candidates(snap)
    added = []

    # ---- torso: at most one piece per spike LAYER; the outermost game slot wins
    torso = [c for c in cands if GM.PIECES[c["piece"]]["kind"] == "torso"]
    layers, unders, demoted, armoured = {}, [], [], False
    for c in torso:                                 # candidates are in slot order, innermost first
        if c["role"] == "under":
            unders.append(c)
            continue
        L = GM.PIECES[c["piece"]]["layer"]
        old = layers.get(L)
        if old is not None:
            dropped.append({"game": old["game"], "slot": old["slot"],
                            "reason": f"hidden: layer {L} taken by {c['game']} ({c['piece']})"})
            if old["slot"] in ("body", "over") and (old["inst"] or {}).get("dye"):
                demoted.append(old)      # its cloth is what a supplied under-layer is cut from
            if old["slot"] == "armour":
                armoured = True          # a surcoat over a harness: the arms under it stay mail
        layers[L] = c
    # 2026-12-10 lane P3: under the jack's padded sleeve a WIDE sleeve is worn tight (a bell
    # sleeve under it ballooned the jack's sleeve and stood out past its cuff)
    if (layers.get(GM.PIECES["jack"]["layer"]) or {}).get("piece") == "jack" and 1 in layers \
            and layers[1]["params"].get("sleeve") == "wide" \
            and "tight" in GM.PIECE_VALID.get(layers[1]["piece"], {}).get("sleeve", ()):
        layers[1] = dict(layers[1], params=dict(layers[1]["params"], sleeve="tight"))
    core = [c for L, c in layers.items() if not GM.PIECES[c["piece"]].get("add_on")]
    top = max(core, key=lambda c: GM.PIECES[c["piece"]]["layer"]) if core else None
    base_needed = None
    # UNDRESSED (user 11-17): nothing worn at all. A grown body is the bare
    # carved figure - no piece supplied; anyone under 18 (by real age OR the
    # age they look) wears the linen shift, never bare.
    undressed = not ((snap.get("outfit") or {}).get("worn") or {})
    real_age = snap.get("age")
    minor = age < ADULT_AGE or (real_age is not None and float(real_age) < ADULT_AGE)
    # NOTHING ON THE TORSO (bug 20261120-220437): a grown body in only its
    # underclothes, legwear, shoes and belt (the breast band is drawn as
    # nothing) is the bare carved figure in those pieces, like the undressed
    # body above - not a knee-length linen shift that reads as a white dress
    # whatever she changes into. A cloak / plate / fur collar with nothing
    # under it still gets the shift (the branch below).
    torso_bare = not layers and not unders
    if undressed and not minor:
        pass                                        # the bare body
    elif undressed or (torso_bare and minor):
        base_needed = "minor_shift"
    elif torso_bare:
        pass                                        # the bare body, in what she has on
    elif not core:
        base_needed = "shift"                       # only a cloak / plate / fur collar: nothing under it
    elif 1 not in layers and (top["piece"] == "surcoat_sideless"
                              or (top["piece"] == "cotehardie" and top["params"].get("len") == "floor")):
        base_needed = "kirtle"                      # the lady's deep neckline / side openings show what is under
    elif not any(GM.PIECES[c["piece"]]["sleeves"] for c in core):
        base_needed = "base"                        # a sleeveless piece (jupon, overtunic) alone
    u = unders[-1] if unders else None
    if base_needed:
        if base_needed == "minor_shift":
            piece, params = "cote", {"len": "knee", "sleeve": "tight"}
        elif base_needed == "kirtle":
            piece, params = "kirtle", {"len": "floor", "sleeve": "tight"}
        elif base_needed == "base" and armoured:
            piece, params = "hauberk", {"len": "knee", "sleeve": "tight"}
        elif u is not None:
            piece, params = u["piece"], dict(u["params"])
        elif sex == "M" and not child:
            piece, params = "shirt", {}
        else:
            piece, params = "cote", {"len": "knee", "sleeve": "tight"}
        inst = (demoted[-1]["inst"] if demoted else (u or {}).get("inst")) or {"fabric": "linen", "dye": "natural ecru"}
        if piece == "hauberk":
            inst = {"fabric": "mail"}
        layers[GM.PIECES[piece]["layer"]] = {
            "game": (u or {}).get("game", "(supplied)"), "slot": (u or {}).get("slot", "shirt"), "inst": inst,
            "piece": piece, "params": params, "role": "visible", "fabric": None, "hex": None, "note": ""}
        added.append({"piece": piece, "why": {
            "shift": "nothing covers the torso: a linen shift",
            "minor_shift": "undressed and under 18: a linen shift, never bare",
            "base": "a sleeveless piece needs a sleeved garment under it",
            "kirtle": "the lady's cut is deep-necked / open at the sides: a kirtle under it"}[base_needed]})
        if u is not None and piece == u["piece"]:
            unders = [x for x in unders if x is not u]
    for u in unders:
        dropped.append({"game": u["game"], "slot": u["slot"], "reason": "hidden: worn under the visible torso garment"})

    # ---- everything else, one per kind
    chosen = {}

    def put(kind, c):
        old = chosen.get(kind)
        if old is not None:
            dropped.append({"game": old["game"], "slot": old["slot"],
                            "reason": f"hidden: the {kind} row takes one piece ({c['game']} wins)"})
        chosen[kind] = c

    for c in cands:
        k = GM.PIECES[c["piece"]]["kind"]
        if k in ("legs", "feet", "belt", "pouch", "weapon", "jewel") and c["role"] != "modesty":
            put(k + (":" + (GM.PIECES[c["piece"]].get("row") or c["piece"]) if k == "jewel" else ""), c)
    # braies: the modesty candidate
    braies = next((c for c in cands if c["role"] == "modesty"), None)

    # ---- modesty: hose when the legs would show bare under a short garment
    core2 = [c for L, c in layers.items() if not GM.PIECES[c["piece"]].get("add_on")]
    hem = max([_hem(c["piece"], c["params"]) for c in core2] or [0])
    # (a grown body undressed is bare: no braies supplied - user 11-17)
    if "legs" not in chosen and hem <= 2 and not (undressed and not minor):
        inst = braies["inst"] if braies else {"fabric": "linen", "dye": "natural ecru"}
        if not inst.get("dye"):
            inst = dict(inst, dye="natural ecru")
        chosen["legs"] = {"game": braies["game"] if braies else "(supplied)", "slot": "smallclothes", "inst": inst,
                          "piece": "hose", "params": {}, "role": "visible", "fabric": None, "hex": None, "note": ""}
        added.append({"piece": "hose", "why": "the garment ends above the knee: braies in linen"})
    if braies is not None and chosen.get("legs", {}).get("game") != braies["game"]:
        dropped.append({"game": braies["game"], "slot": braies["slot"],
                        "reason": "hidden: smallclothes under the tunic and the leg garment"})

    # ---- the head: one covering (head_plan builds it; hair hides under it)
    head = None
    heads = [c for c in cands if GM.PIECES[c["piece"]]["kind"] == "head"]
    for c in sorted(heads, key=lambda c: (GM.PIECES[c["piece"]]["rank"], 1 if c["slot"] == "head" else 0)):
        if head is not None:
            dropped.append({"game": head["game"], "slot": head["slot"], "reason": f"hidden: the head takes one covering ({c['game']} wins)"})
        head = c
    # 2026-12-10 lane P2: ... but a mail coif stays on under a helm (HEAD_UNDER_KEPT), drawn under it
    head_under = None
    if head is not None:
        kept = [c for c in heads if c is not head and head["piece"] in HEAD_UNDER_KEPT.get(c["piece"], ())]
        if kept:
            head_under = kept[-1]
            dropped[:] = [d for d in dropped if not (d["game"] == head_under["game"] and d["slot"] == head_under["slot"]
                                                     and d["reason"].startswith("hidden: the head takes one"))]

    # ---- build the spec
    spec, palette = [], {}
    parts = [c for L, c in sorted(layers.items(), key=lambda kv: kv[0])]
    for k in ("legs", "feet"):
        if k in chosen:
            parts.append(chosen[k])
    for k in sorted(chosen):
        if k.split(":")[0] in ("belt", "pouch", "weapon", "jewel"):
            parts.append(chosen[k])
    for c in parts:
        piece, inst = c["piece"], c["inst"] or {}
        slot = GM.SLOT_OF[piece]
        fixed = PIECE_FIXED.get(piece)
        fabric = c.get("fabric") or GM.FABRIC_VIEW.get(inst.get("fabric"), "wool")
        hx = cloth_hex(inst, c.get("hex"))
        if fixed:
            hx, fabric = fixed
        if c.get("fabric") in ("mail", "plate"):
            hx = c.get("hex") or hx
        pat = _pattern_of(inst)
        ex = {"garment": piece, "slot": slot, "dye": inst.get("dye") or "", "hex": hx, "fabric": fabric,
              "pattern": pat, "game_garment": c["game"]}
        if c["game"] != piece:
            ex["stand_in_for"] = c["game"]
        for kk in ("len", "sleeve"):
            if c["params"].get(kk):
                ex[kk] = c["params"][kk]
        if c["params"].get("at"):
            ex["at"] = c["params"]["at"]
        if inst.get("dye2"):
            ex["dye2"] = inst["dye2"]
            ex["dye2_hex"] = dye_hex(inst["dye2"]) or hx
        trim = inst.get("trim")
        if trim:
            ex["trim"] = trim
        if slot in ("body", "over", "outer") and piece not in ("plate",):
            ex["trim_hex"], ex["lining_hex"] = trim_and_lining(
                slot, inst, hx, station, dye2_hex=ex.get("dye2_hex"), pattern=pat)
            if piece in ("fur_mantle",) and "trim" not in ex:
                ex["trim"] = "coney fur" if c["game"] == "winter_coat" else "ermine"
            if piece in PIECE_TRIM_FORCE:
                ex["trim_hex"] = PIECE_TRIM_FORCE[piece]
            if piece == "jack":  # 2026-12-10 lane P3: its painted quilting lines, a darker shade of the cloth
                ex["trim_hex"] = _shade(hx, 0.62)
        elif piece in PIECE_TRIM:
            ex["trim_hex"] = TRIM_HEX.get(trim) if (trim in TRIM_HEX and piece in ("chain_office", "jewel_girdle")) else PIECE_TRIM[piece]
        if c.get("trim_hex"):
            ex["trim_hex"] = c["trim_hex"]
        spec.append({"gid": piece, "params": dict(c["params"]), "extras": ex})
        palette[piece] = {"dye_hex": hx, "dye2_hex": ex.get("dye2_hex"), "trim_hex": ex.get("trim_hex"),
                          "lining_hex": ex.get("lining_hex"), "fabric": fabric, "pattern": ex["pattern"]}

    # ---- the head covering as head_plan wants it (values["head"])
    head_values = {"g": "bare"}
    head_extras = None
    if head is not None:
        inst = head["inst"] or {}
        hx = cloth_hex(inst, head.get("hex"))
        fabric = head.get("fabric") or GM.FABRIC_VIEW.get(inst.get("fabric"), "linen")
        hpat = _pattern_of(inst)
        head_values = {"g": head["piece"], "dye": inst.get("dye") or "bleached linen", "fabric": fabric,
                       "pattern": hpat}
        if inst.get("dye2"):
            head_values["dye2"] = inst["dye2"]
        if head["params"].get("wear"):
            head_values["wear"] = head["params"]["wear"]
        if head.get("fabric") in ("mail", "plate"):
            hx = head.get("hex") or hx            # steel helms keep their steel whatever the dye
        if head["piece"] in HEAD_FIXED:            # 2026-12-10 lane P2: gold net whatever the silk
            hx, fx = HEAD_FIXED[head["piece"]]
            if fx:
                fabric = head_values["fabric"] = fx
        head_extras = {"hex": hx, "fabric": fabric, "pattern": hpat}
        if head.get("trim_hex"):
            head_extras["trim_hex"] = head["trim_hex"]
        elif inst.get("trim") and (inst["trim"] in TRIM_HEX or dye_hex(inst["trim"])):
            head_extras["trim_hex"] = TRIM_HEX.get(inst["trim"]) or dye_hex(inst["trim"])
        if head["piece"] in HEAD_FUR_TRIM:  # 2026-12-10 lane P1: a fur brim is the instance's fur, else plain fur
            dflt, furs = HEAD_FUR_TRIM[head["piece"]]
            head_extras["trim_hex"] = TRIM_HEX[inst["trim"]] if inst.get("trim") in furs else dflt
        if inst.get("dye2"):
            head_extras["dye2_hex"] = dye_hex(inst["dye2"]) or hx
        palette[head["piece"]] = {"dye_hex": hx, "dye2_hex": head_extras.get("dye2_hex"),
                                  "trim_hex": head_extras.get("trim_hex"),
                                  "lining_hex": None, "fabric": fabric, "pattern": hpat}
        if head["note"]:
            notes.append(f"{head['game']} -> {head['piece']}: {head['note']}")
    if head_under is not None:                     # 2026-12-10 lane P2: the mail coif under the helm
        uinst = head_under["inst"] or {}
        ufab = head_under.get("fabric") or GM.FABRIC_VIEW.get(uinst.get("fabric"), "linen")
        uhx = cloth_hex(uinst, head_under.get("hex"))
        if head_under.get("fabric") in ("mail", "plate"):
            uhx = head_under.get("hex") or uhx
        head_values["under"] = {"g": head_under["piece"], "dye": uinst.get("dye") or "", "fabric": ufab,
                                "pattern": "plain", "hex": uhx}
        palette[head_under["piece"]] = {"dye_hex": uhx, "dye2_hex": None, "trim_hex": None, "lining_hex": None,
                                        "fabric": ufab, "pattern": "plain"}

    hair = hair_state(snap, station)
    values = {"v": 1, "station": station, "hair": hair, "head": head_values}
    phys = snap.get("physique") or {}
    soul = {
        "cid": snap["cid"], "name": snap.get("name", ""), "age": age, "gender": snap.get("gender"),
        "physical_traits": list(snap.get("physical_traits") or []),
        "face_flaws": list(snap.get("face_flaws") or []),     # a Homely/Hideous soul's dealt flaws (mapping.FLAW_L)
        "pregnant": round(max(0.0, min(1.0, float(snap.get("pregnant") or 0.0))), 3), "physique": phys, "describe": snap.get("describe", ""),
        "roles": list(snap.get("roles") or []), "titles": list(snap.get("titles") or []),
        "is_noble": bool(snap.get("is_noble")), "religion_id": snap.get("religion_id"),
        "category": category_of(snap, station), "outfit": values,
    }
    mapped = [{"piece": s["gid"], "params": s["params"]} for s in spec]
    if head is not None:
        mapped.append({"piece": head["piece"], "params": dict(head["params"])})
    if head_under is not None:                     # 2026-12-10 lane P2
        mapped.append({"piece": head_under["piece"], "params": dict(head_under["params"])})
    mapped.append({"piece": "hair:" + hair, "params": {}})
    if sex == "M" and phys.get("facial_hair") and age >= 18:
        mapped.append({"piece": "beard:" + str(phys["facial_hair"]).replace(" ", "_").replace("-", "_"), "params": {}})
    mapped.sort(key=lambda m: (m["piece"], json.dumps(m["params"], sort_keys=True)))
    return {"cid": snap["cid"], "soul": soul, "outfit_values": values, "spec": spec, "head_extras": head_extras,
            "mapped_pieces": mapped, "palette": palette, "dropped": dropped, "added": added, "notes": notes}


if __name__ == "__main__":
    import sys
    snaps = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
    for s in snaps:
        r = adapt(s)
        print(s["name"], [m["piece"] for m in r["mapped_pieces"]], "dropped", [d["game"] for d in r["dropped"]])
