"""What each soul wears on its head, and what shows: hair, beard, head covering.

    built, missing = head_plan.add_head(soul, values, built, missing)

called by dress.py after plan_outfit. Reads the rolled outfit values
(outfit_values.roll_outfit -- consumed read-only: `hair` and `head`), the
soul's physique (`hair_colour`) and, for the sample souls, head_overrides.json
(the game's new beard code rolled their beards after the world copy was made;
it also names Thorstein's hair "greying fair" where his sheet says "grey").

The layering rules (the heads lane brief):
  * hair is HIDDEN under a veil_wimple, a veil, and a chaperon or cowl worn UP;
  * under a barbette_fillet or a brimmed hat (`HAIR_UNDER_BAND`), the style's
    own hair shows below the band (`under: "hat"`, cut cleanly inside the crown);
  * under a COIF only what shows below its edge is built (`under: "coif"`: the
    back and sides of a bob, a short fringe of cropped hair; none of shorn,
    tonsured or braided hair);
  * a hood worn DOWN hides nothing on the head; a beard then lies on its cape
    (`over`), and under a coif or a hood worn up the sideburns stop at its
    edge (`trim`);
  * a beard follows the hair's colour exactly; `balding` hair is a horseshoe
    fringe of the shorn or cropped style, grey under 70 and white from 70,
    and so is the beard.

The carved hair (ship bake, 2026-11-11): carve_style refines the rolled state
by the sheet -- length (collar / shoulder bob, long / waist), texture
(physique.hair_texture -> straight / wavy / curly), a Norman bowl for some
straight-haired cropped men, one or two plaits for some braided women
(northern faiths favour two); beard_style takes the sheet's facial_hair where
head_overrides.json has none, and wears some northern long beards braided.
Choices that are not on the sheet are stable per soul (a hash of the cid),
never an rng draw. Optional: the painted face (FACE_PAINT).
"""
from __future__ import annotations

import json
import pathlib

import outfit_values as ov
from garments import REGISTRY

HERE = pathlib.Path(__file__).resolve().parent
OVERRIDES = json.loads((HERE / "head_overrides.json").read_text(encoding="utf-8"))

# hair colours, sRGB: a little richer than life, so they read at game distance
HAIR_HEX = {
    "black": "#221e1c",
    "dark-brown": "#3d2b20",
    "brown": "#5e4231",
    "light-brown": "#7c5b3d",
    "chestnut": "#76412a",
    "auburn": "#87422a",
    "red": "#a64b2b",
    "fair": "#b39568",
    "flaxen": "#d5c08f",
    "grey": "#8e8b86",
    "white": "#e3dfd7",
}
ALIASES = {"dark brown": "dark-brown", "light brown": "light-brown", "blond": "fair",
           "blonde": "fair", "golden": "fair", "sandy": "fair", "ginger": "red",
           "silver": "grey", "gray": "grey", "raven": "black", "copper": "auburn"}
GREYING = 0.45         # "greying X" = X this far toward grey


def _mix(a, b, t):
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def hair_hex(colour):
    c = str(colour or "brown").lower().strip()
    greying = c.startswith("greying ")
    if greying:
        c = c[len("greying "):].strip()
    c = ALIASES.get(c, c)
    base = HAIR_HEX.get(c, HAIR_HEX["brown"])
    return _mix(base, HAIR_HEX["grey"], GREYING) if greying else base


def beard_id(style):
    s = str(style or "").lower().strip()
    if not s or s in ("clean-shaven", "clean shaven", "none"):
        return None
    gid = "beard:" + s.replace(" ", "_").replace("-", "_")
    return gid if gid in REGISTRY else None


def _is_female(s):
    return str(s.get("gender", "")).lower().startswith("f")


def _pick(cid, salt, n):
    """A stable choice 0..n-1 for this soul (no rng stream is touched)."""
    import hashlib
    h = hashlib.blake2b(f"headlook:{salt}:{cid}".encode(), digest_size=4).hexdigest()
    return int(h, 16) % n


NORTH = ("rel_norse", "rel_slavic")
# 2026-12-10 lane H1: the lengths each new style is cut to, and the styles that take a texture
H1_LEN_STYLES = {"chignon": ("shoulder", "long", "waist"), "face_plaits": ("shoulder", "long", "waist"),  # lane H1
                 "half_up": ("shoulder", "long", "waist"), "norse_knot": ("shoulder", "long", "waist"),  # lane H1
                 "collar_loose": ("collar", "shoulder")}  # 2026-12-10 lane H1
H1_TEX_STYLES = ("collar_loose", "half_up", "norse_knot")  # 2026-12-10 lane H1
# 2026-12-10 lane H2: the new men's styles (and the fringe crop) take the sheet's texture, and the
# length where their size follows it (forelock's lock, the queue's tail, the kegul's loops, the
# sidelocks' head hair, the fringe crop to the collar); a chosen pick and a hair-way pick alike
H2_TEX_STYLES = ("fringe_crop", "queue", "forelock", "sidelocks")  # 2026-12-10 lane H2
H2_LEN_STYLES = {"fringe_crop": ("collar",), "queue": ("shoulder", "long", "waist"),  # 2026-12-10 lane H2
                 "kegul": ("shoulder", "long", "waist"), "forelock": ("collar", "shoulder", "long", "waist"),
                 "sidelocks": ("collar", "shoulder")}


def carve_style(s, style, phys):
    """The rolled hair state (outfit_values: shorn | cropped | rolled_bob |
    long_loose | braids_coiled | tonsure) refined by the sheet into the carved
    style and its params: the length (collar / shoulder, long / waist), the
    texture (straight / wavy / curly, physique.hair_texture), the Norman bowl
    for some cropped men, plaits for some braided women."""
    import garments.hairmass as hm
    cid = s.get("cid") or s.get("id")
    fem = _is_female(s)
    plen = str(phys.get("hair_length") or "").lower()
    tex = hm.texture_of(phys.get("hair_texture"))
    p = {}
    if style in ("cropped", "rolled_bob", "long_loose", "bowl", "tonsure") and tex != "straight":
        p["tex"] = tex
    # 2026-12-10 lane H1: the new styles only ever arrive chosen or as a hair-way pick; each takes
    # the sheet's length (shoulder / long / waist; collar_loose: collar / shoulder), the loose ones
    # and the Norse tail its texture, the face plaits a noblewoman's ribbon
    if style in H1_TEX_STYLES and tex != "straight":  # 2026-12-10 lane H1
        p["tex"] = tex  # 2026-12-10 lane H1
    if style in H1_LEN_STYLES and plen in H1_LEN_STYLES[style]:  # 2026-12-10 lane H1
        p["len"] = plen  # 2026-12-10 lane H1
    if style == "face_plaits" and fem and s.get("is_noble"):  # 2026-12-10 lane H1
        p["ribbon"] = True  # 2026-12-10 lane H1
    if style in H2_TEX_STYLES and tex != "straight":  # 2026-12-10 lane H2
        p["tex"] = tex
    if plen in H2_LEN_STYLES.get(style, ()):  # 2026-12-10 lane H2
        p["len"] = plen
    # A style the soul CHOSE (physique.hair_style, passed through by adapter.hair_state only when
    # valid) is worn as chosen: the per-soul bowl and plait picks below never override it
    # (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai).
    chosen = bool(phys.get("hair_style")) and phys.get("hair_style") == style
    # ... and so is a hair-way pick (adapter._way_pick, a hair_way 2 sheet from CHILD_AGE up,
    # wardrobe variety 2026-12-10): the pick already spans the bowl and the plaits, so the per-soul
    # picks below would only override it. A younger child keeps them (adapter keeps its first pick).
    if phys.get("hair_way") == 2 and style != "tonsure" and float(s.get("age") or 30) >= 12:
        chosen = True
    if chosen:
        if style == "rolled_bob" and plen == "shoulder":
            p["len"] = "shoulder"
        if style == "long_loose" and plen == "waist":
            p["len"] = "waist"
        if style in ("plait", "plaits", "crown_braid") and fem and s.get("is_noble"):
            p["ribbon"] = True
        return style, p
    if style == "cropped" and not fem and tex == "straight" and _pick(cid, "bowl", 5) < 2:
        style = "bowl"
    if style == "rolled_bob" and plen == "shoulder":
        p["len"] = "shoulder"
    if style == "long_loose" and plen == "waist":
        p["len"] = "waist"
    if style == "braids_coiled":
        k = _pick(cid, "braids", 3)
        north = s.get("religion_id") in NORTH
        if north and k < 2:
            style = "plaits"
        elif k == 0:
            style = "plait"
        elif k == 1 and fem:
            style = "crown_braid"
        if style != "braids_coiled" and fem and s.get("is_noble"):
            # a noble woman's plaits have a ribbon plaited in (TRIM)
            p["ribbon"] = True
    return style, p


# a ribbon plaited into a noble woman's hair (stable per soul)
RIBBONS = ["#9b1b30", "#c9a227", "#2f4f9a", "#2e6b3a", "#6b2c6b"]


def ribbon_hex(cid):
    return RIBBONS[_pick(cid, "ribbon", len(RIBBONS))]


def beard_style(s, phys, over):
    """The beard: the game's beard code where the sample predates it
    (head_overrides.json), else the sheet's facial_hair; a northern long
    beard is sometimes worn braided."""
    b = over.get("beard") or phys.get("facial_hair")
    if b == "long beard" and s.get("religion_id") in NORTH and _pick(s.get("cid"), "braid", 2) == 0:
        b = "braided beard"
    return b


# the stylised painted face (face_paint.py): None = off (the default); a
# design name, or the MANNEQUIN_FACE_PAINT environment variable, turns it on
# for every soul
FACE_PAINT = None


def face_paint_design():
    import os
    d = os.environ.get("MANNEQUIN_FACE_PAINT") or FACE_PAINT
    return d if d in REGISTRY.get("face_paint").DESIGNS else None


# A hood worn DOWN over one of these wardrobe pieces (ship/dress_wardrobe.py)
# is cut to lie ON it (coverkit.worn_points), and a beard over that hood is
# cut over the hood as it is then cut. The September and ship bakes wear none
# of them, so nothing there changes.
HOOD_ON = ("fur_mantle", "fur_collar")
# ... and long loose hair is cut to lie ON these (a fur collar or a mantle's
# fur stands 3-5 cm off the cote, plate's gorget about as much: hair cut on
# the cote alone lay inside them, and the fit's layer push reaches 3 cm)
HAIR_ON = ("fur_collar", "fur_mantle", "plate")
HAIR_ON += ("ermine_cape",)  # 2026-12-10 lane P3: the robe of estate's fur cape stands as far off
HAIR_ON_STYLES = ("hair:long_loose",)
# 2026-12-10 lane H1: the half-up's fall, the Norse tail and the loose collar hair hang there too
HAIR_ON_STYLES += ("hair:half_up", "hair:norse_knot", "hair:collar_loose")  # 2026-12-10 lane H1
HAIR_ON_STYLES = HAIR_ON_STYLES + ("hair:queue", "hair:forelock")  # 2026-12-10 lane H2 (the tail, the lock)


# ... and so is a beard long enough to lie on the chest (beardkit: cut on the
# tunic alone, the knight's long beard lay inside his gorget and the fit's
# layer push crumpled its lower half -- "straight to bushy at the bottom")
BEARD_ON_STYLES = ("beard:long_beard",)


# The 2026-11-14 head pieces (user's condition: hair never clips through headwear).
# A SHELL hides the hair completely (nothing of it is built); a BRIMMED / OPEN cover
# lets only the hair below its own edge show: the coif's `under` variant (thin over the
# skull inside the edge, the style's own from under it down; styles it cannot cut
# -- braids, plaits, tonsure, bowl, balding -- are hidden under it, as under a coif).
# The kippah sits ON the hair (the hair stays): authored on the bare skull it was buried in
# cropped / bob hair (80% of its vertices under it), so its author lifts by the hair's own
# thickness over the crown (KIPPAH_LIFT_MM, measured: the most the hair stood proud of the
# kippah in head_plan's styles), param `hair_mm`.
# The mitre's back lappets hang over the hair's own fall, so long loose hair is hidden under it.
HAIR_HIDDEN_BY = ("great_helm", "bascinet", "soroka", "turban")
_UNDER_ALL = ("rolled_bob", "cropped", "long_loose")
HAIR_UNDER_EDGE = {"kettle_hat": _UNDER_ALL, "priests_cap": _UNDER_ALL, "bycocket": _UNDER_ALL,
                   "feather_hat": _UNDER_ALL, "straw_hat": _UNDER_ALL, "kam_hat": _UNDER_ALL,
                   "barbette_fillet": _UNDER_ALL, "mitre": ("rolled_bob", "cropped")}
# 2026-11-15 (bug 20261115-000456, "too much of the hair is cut from under the hat, leaving
# the scalp visible"): a brimmed hat whose crown stops at a brow band (its module's BAND_H)
# no longer takes the COIF's cut, whose edge runs down over the ears to the jaw and nape;
# the style is built whole and only what is inside the crown is dropped (under="hat").
# 2026-11-20 (bug 20261120-104516): barbette_fillet joins HAIR_UNDER_BAND so long loose,
# cropped, bobbed and braided hair all render below the pillbox fillet instead of leaving a
# bare skull. The kettle hat and priest's cap keep the coif's cut.
HAIR_UNDER_BAND = ("straw_hat", "bycocket", "feather_hat", "kam_hat", "barbette_fillet")
# ... and every style is cut so, braids and balding included (bug batch 11-15, "Why does Hawise not
# have hair?": a braided woman under a bycocket took the coif's rule -- braids cannot be cut to a
# coif's edge, so hidden -- and showed a bare skull below the band; the crown cut has no such limit:
# the cap and anything inside the crown go, the coils, the plaits and the fringe below the band stay).
HAIR_UNDER_BAND_STYLES = ("rolled_bob", "cropped", "long_loose", "shorn", "braids_coiled", "plait",
                          "plaits", "crown_braid")
KIPPAH_LIFT_MM = {"bowl": 14, "cropped": 10, "rolled_bob": 9, "long_loose": 4}
# 2026-12-10 lane P1: the wardrobe-variety hats stop at a brow band (their modules' BAND_H) like
# the straw hat and the bycocket: the style's own hair is built and cut inside the crown. Both
# tables, because HAIR_UNDER_BAND is only read inside the HAIR_UNDER_EDGE branch.
_P1_HATS = ("felt_cap", "doctors_cap", "pilgrim_hat", "beaver_hat", "fur_hat", "cap_of_estate")  # 2026-12-10 lane P1
HAIR_UNDER_EDGE.update({g: _UNDER_ALL for g in _P1_HATS})  # 2026-12-10 lane P1
HAIR_UNDER_BAND = HAIR_UNDER_BAND + _P1_HATS  # 2026-12-10 lane P1
# a head covering drawn in more than its two paints: further parts added with it, each with its
# own fixed colour (the cap of estate's ermine brim and its black tails)
HEAD_EXTRA_PARTS = {"cap_of_estate": (("ermine_tails", "#1d1a1b", "fur"),)}  # 2026-12-10 lane P1
# 2026-12-10 lane H1: every new style is cut at a brimmed hat's band (each module handles
# under="hat" with hairmass.cut_under_hat); the loose collar hair also takes the coif's cut under
# the kettle hat, the priest's cap, the mitre and a coif (as the rolled bob, fall_under_coif). The
# bound women's styles (a knot, face plaits, the half-up's knot, the Norse knot) cannot be cut to
# a coif's edge: hidden under a coif / kettle hat / priest's cap / mitre, as braids are.
HAIR_UNDER_BAND_STYLES += ("chignon", "face_plaits", "half_up", "norse_knot", "collar_loose")  # lane H1
for _hg in ("kettle_hat", "priests_cap", "mitre"):  # 2026-12-10 lane H1
    HAIR_UNDER_EDGE[_hg] = HAIR_UNDER_EDGE[_hg] + ("collar_loose",)  # 2026-12-10 lane H1
HAIR_UNDER_COIF_H1 = ("collar_loose", "fringe_crop")  # 2026-12-10 lane H1: plan_head's coif branch (+ lane H2's fringe crop: its module cuts it as cropped hair)
KIPPAH_LIFT_MM["collar_loose"] = 9  # 2026-12-10 lane H1 (the rolled bob's mass over the crown)
# 2026-12-10 lane H2: every H2 style is cut at a hat's band (hairmass.cut_under_hat); the fringe crop
# takes the cropped coif cut under the kettle hat, the priest's cap and the mitre; the rest are hidden
# there (as braids are); the kippah rides on each one's own crown (the kegul's crown is shaven)
HAIR_UNDER_BAND_STYLES = HAIR_UNDER_BAND_STYLES + ("fringe_crop", "queue", "kegul", "forelock",  # 2026-12-10 lane H2
                                                   "sidelocks")
HAIR_UNDER_EDGE = dict(HAIR_UNDER_EDGE, **{g: HAIR_UNDER_EDGE[g] + ("fringe_crop",)  # 2026-12-10 lane H2
                                           for g in ("kettle_hat", "priests_cap", "mitre")})
BEARD_AWARE_STYLES = ("sidelocks",)  # 2026-12-10 lane H2: hair laid over the beard (plan_head)
HOOD_TUCK_STYLES = ("forelock", "sidelocks")  # 2026-12-10 lane H2: to the collar under a hood thrown back
KIPPAH_LIFT_MM.update({"fringe_crop": 12, "queue": 11, "sidelocks": 10, "forelock": 0, "kegul": 0})  # 2026-12-10 lane H2
# a beard is not hair on the head: it shows where the piece leaves the jaw bare. The great
# helm hides the whole head; the bascinet's sides and aventail cover the sideburns.
BEARD_HIDDEN_BY = ("great_helm",)
BEARD_TRIM_BY = {"bascinet": "coif"}
# 2026-12-10 lane P2 (wardrobe variety): the kerchief, the khimar, the goffered veil, the boqta, the
# jewelled crespine and the mail coif hide all the hair (the kerchief as the soroka does: the hair bound up
# under it; cut the coif's way, the hair falling below its nape edge stood outside the knot and the point,
# and new_pieces_check's table counts the coif's own under-hair as outside it too). The mail coif falls
# over the chin and the throat: a beard is hidden under it -- also when it is worn under a helm
# (plan_head: values["head"]["under"], gamemap/adapter.py HEAD_UNDER_KEPT).
HAIR_HIDDEN_BY = HAIR_HIDDEN_BY + ("kerchief", "khimar", "goffered_veil", "boqta", "jewelled_crespine",  # 2026-12-10 lane P2
                                   "mail_coif")  # 2026-12-10 lane P2
BEARD_HIDDEN_BY = BEARD_HIDDEN_BY + ("mail_coif",)  # 2026-12-10 lane P2


def hair_on(hid, worn):
    """The `on` param of a hair style (or a chest beard) over the wardrobe
    pieces in `worn`."""
    if hid not in HAIR_ON_STYLES + BEARD_ON_STYLES:
        return None
    on = [g for g in HAIR_ON if g in worn]
    return "+".join(on) or None


def plan_head(s, values, worn=()):
    """-> list of (gid, params, extras) for the head, and a note dict.
    worn: the garment ids already planned for the body (the wardrobe's)."""
    cid = s.get("cid") or s.get("id")
    age = int(s.get("age") or 30)
    phys = s.get("physique") if isinstance(s.get("physique"), dict) else {}
    over = OVERRIDES.get(cid, {})
    colour = over.get("hair_colour") or phys.get("hair_colour") or "brown"
    style = values.get("hair") or "cropped"
    hparams = {}
    if "bald" in str(colour).lower():
        style = style if style in ("shorn", "cropped") else "cropped"
        hparams["balding"] = True
        colour = "white" if age >= 70 else "grey"
    elif style != "infant":
        style, hparams = carve_style(s, style, phys)
    hexc = hair_hex(colour)
    head = values.get("head") or {"g": "bare"}
    hg = head.get("g", "bare")
    wear = head.get("wear")
    items, note = [], {"hair_colour": colour, "hair_style": style}
    if hg in ("chaperon", "cowl") and wear == "up" and HOODS_UP_AS_DOWN and show_hair():
        # (ship bake) a hood worn UP still shows dark specks -- the tunic's
        # neckline and the jaw coming through its cape and sides on bodies
        # unlike the neutral; until that is solved it is worn thrown back
        wear = "down"
        note["hood_up_worn_down"] = hg

    # the head covering
    hood_on = None
    if hg in REGISTRY:
        cp = {"wear": wear or "down"} if hg in ("chaperon", "cowl") else {}
        if hg == "kippah" and not hparams.get("balding") and KIPPAH_LIFT_MM.get(style):
            cp = {"hair_mm": KIPPAH_LIFT_MM[style]}
        if cp.get("wear") == "down":
            on = [g for g in HOOD_ON if g in worn]
            if on:
                hood_on = cp["on"] = "+".join(on)
        dye = head.get("dye", "bleached linen")
        ex = {"garment": hg, "slot": "head", "dye": dye,
              "hex": ov.DYES.get(dye, {"hex": "#e8e2d6"})["hex"],
              "fabric": head.get("fabric", "linen"), "pattern": head.get("pattern", "plain")}
        if head.get("pattern") == "mi_parti" and head.get("dye2"):
            ex["dye2"] = head["dye2"]
            ex["dye2_hex"] = ov.DYES.get(head["dye2"], {"hex": "#888888"})["hex"]
        ex.update({k: cp[k] for k in ("wear", "on") if k in cp})
        items.append((hg, cp, ex))
        for xg, xhex, xfab in HEAD_EXTRA_PARTS.get(hg, ()):  # 2026-12-10 lane P1
            if xg in REGISTRY:
                items.append((xg, {}, {"garment": xg, "slot": "head", "dye": "", "hex": xhex, "fabric": xfab,
                                       "pattern": "plain", "part_of": hg}))
    # 2026-12-10 lane P2: a covering worn UNDER the head piece and drawn with it (gamemap/adapter.py
    # HEAD_UNDER_KEPT: a mail coif under a helm). Absent on every soul but those. FIRST in the list: the
    # head pass fits it before the helm, which then clears it (ship/dress_wardrobe.py HEAD_UNDER_FIRST).
    under = head.get("under") if isinstance(head.get("under"), dict) else None
    if under and under.get("g") in REGISTRY:
        items.insert(0, (under["g"], {}, {"garment": under["g"], "slot": "head", "dye": under.get("dye", ""),
                                       "hex": under.get("hex") or "#8d9399", "fabric": under.get("fabric", "mail"),
                                       "pattern": under.get("pattern", "plain")}))
    else:
        under = None

    # the hair: what shows
    hid = f"hair:{style}"
    show = style != "infant" and hid in REGISTRY
    if hg in ("veil_wimple", "veil"):
        show, note["hair_hidden_by"] = False, hg
    elif hg in ("chaperon", "cowl") and wear == "up":
        show, note["hair_hidden_by"] = False, f"{hg} up"
    elif hg in HAIR_HIDDEN_BY:
        show, note["hair_hidden_by"] = False, hg
    elif hg in HAIR_UNDER_EDGE:
        if style == "bowl":
            style, hid = "cropped", "hair:cropped"
        if hg in HAIR_UNDER_BAND and style in HAIR_UNDER_BAND_STYLES:
            # the style's own mass, cut only inside the crown (hairmass.cut_under_hat)
            hparams = dict(hparams, under="hat", edge=hg)
        elif style in HAIR_UNDER_EDGE[hg] and not hparams.get("balding") and hg not in HAIR_UNDER_BAND:
            hparams = {k: v for k, v in hparams.items() if k == "len"}
            hparams["under"] = "coif"
        else:
            show, note["hair_hidden_by"] = False, hg
    elif hg == "coif" and style in HAIR_UNDER_COIF_H1 and not hparams.get("balding"):  # 2026-12-10 lane H1
        hparams = {k: v for k, v in hparams.items() if k == "len"}  # 2026-12-10 lane H1
        hparams["under"] = "coif"  # 2026-12-10 lane H1
    elif hg == "coif":
        if style == "bowl":
            style, hid = "cropped", "hair:cropped"
        if style in ("rolled_bob", "cropped", "long_loose") and not hparams.get("balding"):
            # under a coif only the hair below its edge is built (the
            # style's length, not its texture)
            hparams = {k: v for k, v in hparams.items() if k == "len"}
            hparams["under"] = "coif"
        else:
            show, note["hair_hidden_by"] = False, hg
    if under and under["g"] in HAIR_HIDDEN_BY:     # 2026-12-10 lane P2: the coif under the helm hides it
        show, note["hair_hidden_by"] = False, under["g"]
    if show:
        on = hair_on(hid, worn)
        if on:
            hparams = dict(hparams, on=on)
    if show and style in BEARD_AWARE_STYLES and not _is_female(s) and age >= 18 and hg not in BEARD_HIDDEN_BY:
        # 2026-12-10 lane H2: the sidelocks are laid over the beard he wears (hair_sidelocks)
        b = beard_id(beard_style(s, phys, over))
        if b:
            hparams = dict(hparams, beard=b.split(":", 1)[1])
    if (show and style in HOOD_TUCK_STYLES and hg in ("chaperon", "cowl") and (wear or "down") == "down"
            and hparams.get("len", "long" if style == "forelock" else "cropped") not in ("cropped", "collar")):
        # 2026-12-10 lane H2: a hood thrown back lies round the neck and down the back: the lock /
        # the bob's ends below it are under it, so only what reaches the collar is built (longer,
        # they lay over its cape: 15-22 corners through it in new_pieces_check's table)
        hparams = dict(hparams, len="collar")
    note["hair_style"] = style
    note["hair_params"] = dict(hparams)
    if show:
        ex = {"garment": hid, "slot": "hair", "hex": hexc, "fabric": "hair", "pattern": "plain",
              "colour": colour, "style": style}
        for k in ("balding", "under", "coils_only", "len", "tex", "on", "ribbon"):
            if hparams.get(k):
                ex[k] = hparams[k]
        if hparams.get("ribbon"):
            ex["trim_hex"] = ribbon_hex(cid)
        # this soul's lock pattern (hairmass.lock_drop): the same style ends differently head to head
        items.append((hid, dict(hparams, locks=_pick(cid, "locks", 8)), ex))

    # the beard (men only; the sample's from the new beard code)
    bstyle = beard_style(s, phys, over) if not _is_female(s) else None
    bid = beard_id(bstyle) if bstyle else None
    if bid and age < 18:
        bid = None             # (physique.beard_of: no grown beard under 18)
    if bid and hg in BEARD_HIDDEN_BY:
        bid = None             # a great helm hides the head, beard and all
        note["beard_hidden_by"] = hg
    if bid and under and under["g"] in BEARD_HIDDEN_BY:   # 2026-12-10 lane P2
        bid = None
        note["beard_hidden_by"] = under["g"]
    note["beard"] = bstyle or "not rolled"
    if bid:
        bp = {}
        btex = hparams.get("tex") or (__import__("garments.hairmass", fromlist=["x"])
                                      .texture_of(phys.get("hair_texture")))
        if btex == "curly" and bid in ("beard:full_beard", "beard:long_beard", "beard:short_beard"):
            bp["tex"] = "curly"
        if hg in ("chaperon", "cowl") and (wear or "down") == "down":
            bp["over"] = hg
            if hood_on:
                bp["on"] = hood_on
        elif hg == "coif" or hg in BEARD_TRIM_BY:
            bp["trim"] = BEARD_TRIM_BY.get(hg, "coif")
        elif hg in ("chaperon", "cowl") and wear == "up":
            bp["trim"] = "hood"
        if "on" not in bp:
            on = hair_on(bid, worn)
            if on:
                bp["on"] = on
        ex = {"garment": bid, "slot": "beard", "hex": hexc, "fabric": "hair", "pattern": "plain",
              "colour": colour, "style": bstyle}
        ex.update({k: v for k, v in bp.items()})
        items.append((bid, dict(bp, locks=_pick(cid, "locks", 8)), ex))
    return items, note


# User, 2026-09-26: hair and beards "don't look so great" on the faceless heads
# -- leave them off the September (egg-headed) mannequins. User, 2026-11-11:
# "Yes try beards and hair tonight. Make them look COOL though." -- the carved
# hair and beards (hairmass, lockkit, beardkit) are built for the SHIP bake's
# real head, so they show there and stay off the egg. None = by the bake;
# True / False forces it.
SHOW_HAIR = None
HOODS_UP_AS_DOWN = True


def show_hair():
    if SHOW_HAIR is not None:
        return SHOW_HAIR
    from garments import headkit
    return headkit.ship_head() is not None


def add_head(s, values, built, missing):
    """dress.py's hook: the head items join the built list; the head covering
    leaves the not-built list."""
    items, note = plan_head(s, values, worn=[b[0] for b in built])
    if not show_hair():
        items = [it for it in items if not it[0].startswith(("hair:", "beard:"))]
        note["hair_shells"] = "off"
    elif face_paint_design():
        d = face_paint_design()
        items.append(("face_paint", {"design": d},
                      {"garment": "face_paint", "slot": "face", "part": "face_paint",
                       "hex": REGISTRY["face_paint"].HEX, "fabric": "paint", "pattern": "plain",
                       "design": d}))
        note["face_paint"] = d
    s["head_plan"] = note
    done = {g for g, _, _ in items}
    return built + items, [g for g in missing if g not in done]
