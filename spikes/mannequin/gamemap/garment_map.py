"""The garment map: every garment id of the GAME's catalogue
(backend/db/outfit_catalogue.py, copied to catalogue_data.json) -> the built 3D
piece that shows it (a stand-in until more are modelled), or an explicit None
with the reason it is not drawn.

Pure data plus two tiny helpers; no imports beyond the standard library. The
right-hand side names only pieces the spike builds -- garments/__init__.py
REGISTRY, the wardrobe lane (garments/wardrobe_registry.py) and the head lane
(garments/head_registry.py) -- and coverage.py asserts that, and that the
left-hand side is exactly the catalogue's id set.

An entry is a dict:

    piece    the spike piece id, or None (not drawn; `reason` says why)
    p        the piece's params: {param: literal | (game_param, {game value: piece value}, default)}
    role     "visible" (drawn when worn; the default)
             "under"   a shirt/chemise: drawn only when it would be seen (nothing else
                       on the torso)
             "modesty" braies: never drawn for itself; the adapter adds a piece in its
                       colour only when the legs would otherwise show bare
    fabric   force the spike fabric (armour: "mail", "plate")
    hex      force a colour (steel) where the game gives no dye
    F / M / child   overrides of the entry for one sex / for a child
    extra    further pieces this one garment also shows (a breastplate: the jupon
             stand-in AND the plate pauldrons/gorget)
    by       {"param": ..., "values": {game value: entry-dict-or-None}} to branch on a
             game param (the fillet worn with / without a barbette)
    note     what the stand-in is, and what it loses (shown in coverage.md)
    reason   why a None is a None

Layering is the spike's: garments/fit.py layers every garment by its module's
LAYER (body 1, over/outer 2, plate 2.7, fur collar 2.8, cloak 3, belts 2.5,
weapons/pouch 2.6, chain 3.5), and two garments of one layer would coincide.
PIECES below records each piece's LAYER and what it needs; adapter.py keeps at
most one torso piece per layer (the outermost game slot wins) and supplies a
sleeved layer-1 garment under any sleeveless piece. coverage.py asserts PIECES
agrees with the real module constants.
"""
from __future__ import annotations

# --------------------------------------------------------------------------
# the built pieces: what the adapter must know about them
# --------------------------------------------------------------------------
# kind: torso | legs | feet | belt | head | weapon | pouch | jewel
# layer: the module's LAYER constant (asserted by coverage.py)
# sleeves: a torso piece that clothes the arms by itself
# hem: how far down the torso garment reaches (params may change it: HEM below)
#      1 hip, 2 upper thigh, 3 knee, 4 calf, 5 floor
# rank: head pieces, higher wins when a soul wears two head things
PIECES = {
    "kirtle": dict(kind="torso", layer=1, sleeves=True, hem=5),
    "cote": dict(kind="torso", layer=1, sleeves=True, hem=3),
    "placket_tunic": dict(kind="torso", layer=1, sleeves=True, hem=3),
    "shirt": dict(kind="torso", layer=1, sleeves=True, hem=2),
    "habit": dict(kind="torso", layer=1, sleeves=True, hem=5),
    "gown": dict(kind="torso", layer=1, sleeves=True, hem=5),
    "hauberk": dict(kind="torso", layer=1, sleeves=True, hem=3),
    "cotehardie": dict(kind="torso", layer=2, sleeves=True, hem=3),
    "jupon": dict(kind="torso", layer=2, sleeves=False, hem=2),
    "overtunic": dict(kind="torso", layer=2, sleeves=False, hem=3),
    "surcoat_sideless": dict(kind="torso", layer=2, sleeves=False, hem=5),
    "houppelande": dict(kind="torso", layer=2, sleeves=True, hem=5),
    "plate": dict(kind="torso", layer=2.7, sleeves=False, hem=0, add_on=True),
    "fur_collar": dict(kind="torso", layer=2.8, sleeves=False, hem=0, add_on=True),
    "mantle": dict(kind="torso", layer=3, sleeves=False, hem=4, add_on=True),
    "fur_mantle": dict(kind="torso", layer=3, sleeves=False, hem=4, add_on=True),
    "hose": dict(kind="legs", layer=0),
    "shoes": dict(kind="feet", layer=0),
    "boots": dict(kind="feet", layer=0),
    "waist_belt": dict(kind="belt", layer=2.5),
    "hip_belt": dict(kind="belt", layer=2.5),
    "girdle": dict(kind="belt", layer=2.5),
    "cord": dict(kind="belt", layer=2.5),
    "buckle_belt": dict(kind="belt", layer=2.5),
    "jewel_girdle": dict(kind="belt", layer=2.5),
    "pouch": dict(kind="pouch", layer=2.6),
    "sword": dict(kind="weapon", layer=2.6),
    "cross_pendant": dict(kind="jewel", layer=2.6),
    "chain_office": dict(kind="jewel", layer=3.5),
    "coif": dict(kind="head", layer=2.5, rank=3),
    "chaperon": dict(kind="head", layer=2.5, rank=4),
    "cowl": dict(kind="head", layer=2.5, rank=4),
    "barbette_fillet": dict(kind="head", layer=2.5, rank=5),
    "veil": dict(kind="head", layer=2.5, rank=6),
    "veil_wimple": dict(kind="head", layer=2.5, rank=6),
    # 2026-11-14: the carved hats, helms and clerical caps (head_plan decides the hair under each)
    "bycocket": dict(kind="head", layer=2.5, rank=7), "feather_hat": dict(kind="head", layer=2.5, rank=7),
    "straw_hat": dict(kind="head", layer=2.5, rank=7), "kam_hat": dict(kind="head", layer=2.5, rank=7),
    "kippah": dict(kind="head", layer=2.5, rank=7), "turban": dict(kind="head", layer=2.5, rank=7),
    "soroka": dict(kind="head", layer=2.5, rank=7), "priests_cap": dict(kind="head", layer=2.5, rank=7),
    "mitre": dict(kind="head", layer=2.5, rank=8),
    "kettle_hat": dict(kind="head", layer=2.5, rank=9), "bascinet": dict(kind="head", layer=2.5, rank=9),
    "great_helm": dict(kind="head", layer=2.5, rank=9),
    # blades (one blade slot: never with the sword), hung and neck things, belt strap, aprons and wraps
    "rondel_dagger": dict(kind="weapon", layer=2.6), "ballock_dagger": dict(kind="weapon", layer=2.6),
    "baselard": dict(kind="weapon", layer=2.6), "seax": dict(kind="weapon", layer=2.6),
    "eating_knife": dict(kind="weapon", layer=2.6),
    "thor_hammer": dict(kind="jewel", layer=2.85, row="neck"), "slavic_lunnitsa": dict(kind="jewel", layer=2.85, row="neck"),
    "holy_medallion": dict(kind="jewel", layer=2.85, row="neck"),
    "pilgrim_badge": dict(kind="jewel", layer=2.85, row="badge"),
    "paternoster": dict(kind="jewel", layer=2.6, row="hang"), "pomander": dict(kind="jewel", layer=2.6, row="hang"),
    "chatelaine_keys": dict(kind="jewel", layer=2.6, row="hang"),
    "baldric": dict(kind="belt", layer=2.5),
    "linen_apron": dict(kind="torso", layer=2, sleeves=False, hem=0, add_on=True),
    "work_apron": dict(kind="torso", layer=2, sleeves=False, hem=0, add_on=True),
    "poneva": dict(kind="torso", layer=2, sleeves=False, hem=0, add_on=True),
    "lunar_mantlet": dict(kind="torso", layer=3, sleeves=False, hem=0, add_on=True),
    # 2026-12-10 lane P1: the wardrobe-variety hats
    "felt_cap": dict(kind="head", layer=2.5, rank=7), "doctors_cap": dict(kind="head", layer=2.5, rank=7),  # 2026-12-10 lane P1
    "pilgrim_hat": dict(kind="head", layer=2.5, rank=7), "beaver_hat": dict(kind="head", layer=2.5, rank=7),  # 2026-12-10 lane P1
    "fur_hat": dict(kind="head", layer=2.5, rank=7), "cap_of_estate": dict(kind="head", layer=2.5, rank=7),  # 2026-12-10 lane P1
    # 2026-12-10 lane P2: the soft head coverings and the crespine (ranks as the P0 stand-ins they replace)
    "kerchief": dict(kind="head", layer=2.5, rank=3), "mail_coif": dict(kind="head", layer=2.5, rank=8.5),  # 2026-12-10 lane P2 (armour: above any cap, hood or mitre; below the helms it is kept under)
    "khimar": dict(kind="head", layer=2.5, rank=6), "goffered_veil": dict(kind="head", layer=2.5, rank=6),  # 2026-12-10 lane P2
    "jewelled_crespine": dict(kind="head", layer=2.5, rank=5), "boqta": dict(kind="head", layer=2.5, rank=7),  # 2026-12-10 lane P2
    # 2026-12-10 lane P4: the trained gown's short sleeves need the kirtle's under them (sleeves=False)
    "buttoned_gown": dict(kind="torso", layer=1, sleeves=True, hem=5),  # 2026-12-10 lane P4
    "pigeon_pourpoint": dict(kind="torso", layer=1, sleeves=True, hem=1),  # 2026-12-10 lane P4
    "trained_gown": dict(kind="torso", layer=2, sleeves=False, hem=5),  # 2026-12-10 lane P4
    "dagged_houppelande": dict(kind="torso", layer=2, sleeves=True, hem=5),  # 2026-12-10 lane P4
    "loose_trousers": dict(kind="legs", layer=0.5), "leg_wraps": dict(kind="legs", layer=0.5),  # 2026-12-10 lane P5
    "penner": dict(kind="jewel", layer=2.6, row="hang"), "hunting_horn": dict(kind="jewel", layer=2.6, row="hang"),  # 2026-12-10 lane P5
}
PIECES.update({  # 2026-12-10 lane P3: the jack, the short cloak, the long gown, the robe of estate and its cape
    "jack": dict(kind="torso", layer=2, sleeves=True, hem=2),
    "short_cloak": dict(kind="torso", layer=3, sleeves=False, hem=2, add_on=True),
    "long_gown": dict(kind="torso", layer=1, sleeves=True, hem=5),
    "robe_of_estate": dict(kind="torso", layer=3, sleeves=False, hem=5, add_on=True),
    "ermine_cape": dict(kind="torso", layer=3.3, sleeves=False, hem=0, add_on=True),
})

# how far down a torso piece reaches, by its `len` param (overrides PIECES[..]["hem"])
HEM = {
    "cote": {"knee": 3, "ankle": 5},
    "cotehardie": {"hip": 1, "knee": 3, "floor": 5},
    "overtunic": {"hip": 1, "knee": 3},
    "houppelande": {"knee": 3, "floor": 5},
    "mantle": {"calf": 4, "ankle": 5},
    "fur_mantle": {"calf": 4, "ankle": 5},
    "dagged_houppelande": {"knee": 3, "floor": 5},  # 2026-12-10 lane P4
}

# where a piece's colour comes from when the game gives no dye (undyed armour, bare leather)
FABRIC_HEX = {
    "mail": "#8d9399", "plate": "#a6acb1", "boiled leather": "#3a2416", "leather": "#7a4a29",
    "linen": "#e3dac9", "canvas": "#d8cfb4", "russet": "#7a4b3a", "fustian": "#b5a48b",
    "wool": "#9e8e7a", "worsted": "#7d7567", "fine wool": "#8b8174", "silk": "#b8a98e",
    "velvet": "#6b2d42", "damask": "#8b7d62", "samite": "#8f7a4e", "cloth-of-gold": "#c9a240",
    "fur": "#6b4a30",
}

# the game's fabric words -> the fabric names the viewer's material knows (mqStyle.ts FABRIC)
FABRIC_VIEW = {
    "canvas": "linen", "russet": "wool", "fustian": "wool", "worsted": "wool",
    "samite": "silk", "boiled leather": "leather", "wool": "wool", "linen": "linen",
    "fine wool": "fine wool", "silk": "silk", "velvet": "velvet", "damask": "damask",
    "leather": "leather", "fur": "fur", "cloth-of-gold": "cloth-of-gold", "mail": "mail",
    "plate": "plate",
}

# game param values -> piece param values, reused below
_SLV_COTE = {"tight": "tight", "wide": "wide", "short": "tight", "buttoned": "tight", "tippet": "tight",
             "funnel": "wide", "bagpipe": "wide", "sleeveless": "tight"}
_LEN_COTE = {"knee": "knee", "calf": "ankle", "ankle": "ankle", "floor": "ankle"}
_LEN_COTE_LONG = {"knee": "ankle", "calf": "ankle", "ankle": "ankle", "floor": "ankle"}
_LEN_OVERTUNIC = {"hip": "hip", "waist": "hip", "knee": "knee", "calf": "knee", "ankle": "knee", "floor": "knee"}
_LEN_HOUP = {"knee": "knee", "calf": "floor", "ankle": "floor", "floor": "floor"}
_LEN_MANTLE = {"calf": "calf", "ankle": "ankle", "floor": "ankle"}
_LEN_COTEHARDIE_M = {"hip": "hip", "waist": "hip", "knee": "knee", "calf": "knee", "ankle": "knee", "floor": "knee"}
_LEN_COTEHARDIE_F = {"hip": "hip", "waist": "hip", "knee": "knee", "calf": "floor", "ankle": "floor", "floor": "floor"}
_LEN_BOOT = {"calf": "calf", "knee": "knee"}


def E(piece, p=None, **kw):
    d = {"piece": piece, "p": p or {}}
    d.update(kw)
    return d


def NONE(reason):
    return {"piece": None, "p": {}, "reason": reason}


# a sleeved, belted tunic standing in for the faiths' and the commoners' body garments
def _tunic(note, long=False, **kw):
    ln = _LEN_COTE_LONG if long else _LEN_COTE
    return E("cote", {"len": ("len", ln, "knee"), "sleeve": ("sleeve", _SLV_COTE, "tight")}, note=note, **kw)


def _robe_f_kirtle(note, **kw):
    """A tunic for men and children; for a woman the fitted long kirtle where the garment is
    long (the woman's long smock reads as a woman's gown, not as a man's tunic)."""
    return _tunic(note, F=E("kirtle", {"len": "floor", "sleeve": "tight"}, note=note + " (woman: kirtle)"), **kw)


MAP = {
    # ----------------------------------------------------------------- shirt
    "shirt": E("shirt", role="under", note="the linen shirt; drawn only when nothing else covers the torso"),
    "chemise": E("cote", {"len": ("len", {"knee": "knee", "calf": "ankle", "ankle": "ankle"}, "knee"), "sleeve": "tight"},
                 role="under", note="a plain linen tunic (no chemise piece); drawn only when nothing else covers the torso"),
    "hair_shirt": E("shirt", role="under", note="a penitent's shirt; reads as an ordinary shirt (sheep-grey)"),

    # ---------------------------------------------------------- smallclothes
    "braies": E("hose", role="modesty",
                note="never drawn for itself (hidden under the tunic); the adapter adds hose in the braies' linen only "
                     "when the legs would show bare under a short garment"),
    "breast_band": NONE("worn under everything; the adapter's linen shift covers a woman whose torso would otherwise show"),

    # ------------------------------------------------------------------ body
    "arming_gambeson": E("jupon", {"len": "hip"}, note="quilted padded coat -> the padded jupon (hip length, sleeveless: a "
                                                        "sleeved shirt/tunic is supplied under it)"),
    "cotehardie": E("cotehardie", {"len": ("len", _LEN_COTEHARDIE_M, "knee"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
                    F=E("cotehardie", {"len": ("len", _LEN_COTEHARDIE_F, "floor"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
                        note="the lady's cotehardie; a kirtle is supplied under it (its neckline is deep)"),
                    note="the man's cotehardie (hip / knee); a calf or ankle length shows as knee; tippets and buttoned "
                         "sleeves show as plain tight ones"),
    "cote": E("cote", {"len": ("len", _LEN_COTE, "knee"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
              note="the loose belted tunic; calf and ankle both show as ankle"),
    "doublet": E("cotehardie", {"len": ("len", {"hip": "hip", "waist": "hip"}, "hip"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
                 note="a fitted buttoned jacket -> the man's cotehardie at hip length"),
    "peasant_tunic": E("placket_tunic", {"len": "knee"},
                       note="the commoner's henley tunic; calf length shows as knee, short sleeves as full ones"),
    "child_frock": E("cote", {"len": ("len", {"knee": "knee", "ankle": "ankle"}, "knee"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
                     note="a child's frock -> the loose belted tunic"),
    "kirtle": E("kirtle", {"len": "floor", "sleeve": "tight"}, note="ankle and floor both show as floor; buttoned sleeves as tight"),
    "girl_kirtle": E("kirtle", {"len": "floor", "sleeve": "tight"}, note="a girl's ankle-length kirtle, shown floor length"),
    "habit": E("habit", {"len": "floor", "sleeve": "wide"}, note="the monastic habit"),
    "nun_habit": E("habit", {"len": "floor", "sleeve": "wide"}, note="the nun's habit is the same robe; her veil and wimple come from the head slot"),
    "cassock": E("cote", {"len": "ankle", "sleeve": "tight"},
                 note="long close-sleeved clerical robe -> the loose tunic at ankle length (the habit would read as a monk, "
                      "the kirtle as a woman)"),
    "alb": E("cote", {"len": "ankle", "sleeve": "tight"}, note="the white alb -> the loose tunic at ankle length (floor not built as a man's)"),
    "thobe": _tunic("the thobe -> the loose tunic; floor shows as ankle", long=True),
    "kyrtill": _robe_f_kirtle("Norse kyrtill -> the loose tunic (woman: kirtle where long)"),
    "deel": E("cote", {"len": "ankle", "sleeve": ("sleeve", _SLV_COTE, "wide")}, note="Tengri deel -> the loose tunic at ankle length, wide sleeves"),
    "rubakha": _robe_f_kirtle("Slavic rubakha -> the loose tunic (woman: kirtle where long)"),
    "cathar_robe": E("habit", {"len": "floor", "sleeve": "wide"}, note="the Perfect's plain robe -> the habit (reads as a robed monk/nun)"),
    "jewish_tunic": E("cote", {"len": ("len", _LEN_COTE, "knee"), "sleeve": "tight"}, note="long tunic -> the loose tunic"),
    "arba_kanfot": E("overtunic", {"len": "hip"}, note="the four-cornered tallit katan, a small tabard -> the sleeveless overtunic (a shirt is supplied under it)"),
    "podryasnik": E("cote", {"len": "ankle", "sleeve": "tight"}, note="Orthodox cassock -> the loose tunic at ankle length"),
    "lunar_gown": E("habit", {"len": "floor", "sleeve": "wide"},
                    note="priestess's flowing wide-sleeved gown -> the habit (an unsexed floor-length robe; not the noble lady's gown)"),
    "swaddling": E("cote", {"len": "ankle", "sleeve": "tight"}, note="an infant's swaddling cloth -> a long tunic (infant bodies are not shown as people in the first cut)"),

    # ---------------------------------------------------------------- armour
    "hauberk": E("hauberk", {"len": "knee", "sleeve": ("sleeve", {"short": "short", "tight": "tight"}, "tight")}, fabric="mail",
                 note="the mail hauberk"),
    "haubergeon": E("hauberk", {"len": "knee", "sleeve": ("sleeve", {"short": "short", "tight": "tight"}, "tight")}, fabric="mail",
                    note="the shorter haubergeon (hip) shows as the knee-length hauberk"),
    "coat_of_plates": E("jupon", {"len": "hip"}, fabric="plate", hex="#a6acb1",
                        note="coat of plates -> the padded jupon in steel (reads as a harness torso; a hauberk or tunic with "
                             "sleeves is supplied under it)"),
    "brigandine": E("jupon", {"len": "hip"}, fabric="plate", hex="#a6acb1",
                    note="cloth-covered plates -> the padded jupon in steel (a sleeved layer is supplied under it)"),
    "breastplate": E("jupon", {"len": "hip"}, fabric="plate", hex="#a6acb1",
                     extra=[E("plate")],
                     note="steel breastplate -> the jupon in steel plus the plate piece (pauldrons, gorget, vambraces)"),
    "cuir_bouilli": E("jupon", {"len": "hip"}, fabric="leather", hex="#3a2416",
                      note="boiled-leather cuirass -> the jupon in dark leather (a sleeved layer is supplied under it)"),

    # ------------------------------------------------------------------ over
    "closed_surcoat": E("overtunic", {"len": ("len", _LEN_OVERTUNIC, "knee")},
                        F=E("cotehardie", {"len": ("len", _LEN_COTEHARDIE_F, "floor"), "sleeve": ("sleeve", _SLV_COTE, "tight")},
                            note="woman's closed surcoat -> the lady's cotehardie over her gown"),
                        note="closed over-gown -> the sleeveless overtunic (the garment under it keeps its sleeves)"),
    "surcoat_sideless": E("surcoat_sideless", {"len": "floor"}, note="the noble lady's sideless surcoat (a kirtle is supplied under it)"),
    "tabard": E("overtunic", {"len": ("len", _LEN_OVERTUNIC, "knee")}, note="the sleeveless overtunic"),
    "livery_tabard": E("overtunic", {"len": ("len", _LEN_OVERTUNIC, "knee")}, note="the sleeveless overtunic in the livery's colours"),
    "cyclas": E("overtunic", {"len": "knee"}, note="the long sleeveless surcoat -> the overtunic at knee length (calf not built)"),
    "chasuble": E("mantle", {"len": ("len", _LEN_MANTLE, "calf")}, note="the bell-shaped vestment -> the open cloak (no chasuble built)"),
    "work_apron": E("work_apron", {"len": ("len", {"knee": "knee", "calf": "calf"}, "knee")}, note="the working apron (bib, neck strap and back tie) over the tunic"),
    "linen_apron": E("linen_apron", {"len": ("len", {"calf": "calf", "ankle": "ankle"}, "calf")}, note="the waist apron over the gown"),
    "jubba": E("houppelande", {"len": ("len", _LEN_HOUP, "floor")}, note="the long wide-sleeved open coat -> the houppelande (its high collar and "
                                                                           "wide funnel sleeves are the nearest cut)"),
    "apron_dress": E("overtunic", {"len": "knee"}, note="the smokkr strap dress -> the sleeveless overtunic (calf length shows as knee)"),
    "poneva": E("poneva", {"len": ("len", {"calf": "calf", "ankle": "ankle"}, "calf")}, note="the open-front wrap skirt over the long shirt; embroidered red hem"),
    "shaman_coat": E("cotehardie", {"len": "knee", "sleeve": "wide"}, note="the fringed kam's coat -> the cotehardie at knee length (fringe lost)"),
    "jupon": E("jupon", {"len": "hip"}, note="the heraldic jupon (a sleeved layer is supplied under it)"),
    "scapular": E("overtunic", {"len": "knee"}, note="the monastic scapular strip -> the sleeveless overtunic over the habit"),
    "dalmatic": E("houppelande", {"len": ("len", {"knee": "knee", "calf": "floor"}, "knee")}, note="the wide-sleeved dalmatic -> the houppelande"),
    "phelonion": E("mantle", {"len": ("len", _LEN_MANTLE, "ankle")}, note="Orthodox priest's cape-vestment -> the open cloak"),
    "lunar_mantlet": E("lunar_mantlet", {"len": ("len", {"hip": "hip", "waist": "waist"}, "waist")}, note="the closed shoulder cape with a crescent clasp (silver trim)"),
    "tallit": E("mantle", {"len": "calf"}, note="the prayer shawl hangs from the shoulders -> the open cloak at calf length"),

    # ----------------------------------------------------------------- outer
    "gardecorps": E("houppelande", {"len": ("len", _LEN_HOUP, "floor")}, note="the wide-sleeved over-robe -> the houppelande (hood lost)"),
    "cope": E("mantle", {"len": "ankle"}, note="the ceremonial cope -> the open cloak"),
    "rason": E("habit", {"len": "floor", "sleeve": "wide"}, note="Orthodox monk's outer robe -> the habit (outranks a cassock on the layer)"),
    "mourning_cloak": E("mantle", {"len": ("len", _LEN_MANTLE, "ankle")}, note="the open cloak (hood not shown)"),
    "fur_mantle": E("fur_mantle", {"len": ("len", {"ankle": "ankle", "floor": "ankle", "calf": "calf"}, "calf")}, note="the fur-edged mantle"),
    "houppelande": E("houppelande", {"len": ("len", _LEN_HOUP, "floor")}, note="the houppelande; calf length shows as floor; bagpipe and funnel sleeves as wide"),
    "mantle": E("mantle", {"len": ("len", _LEN_MANTLE, "calf")}, note="the half-circle cloak"),
    "travel_cloak": E("mantle", {"len": ("len", _LEN_MANTLE, "calf")}, note="the open cloak (the hood is not shown)"),
    "herigaut": E("houppelande", {"len": "floor"}, note="the loose slit-sleeved gown -> the houppelande"),
    "caftan": E("houppelande", {"len": "floor"}, note="the long coat -> the houppelande"),
    "winter_coat": E("fur_mantle", {"len": ("len", {"ankle": "ankle", "floor": "ankle", "calf": "calf"}, "calf")}, note="heavy winter coat -> the fur-edged mantle (layer 3 add-on over all inner layers)"),

    # ------------------------------------------------------------ head_under
    "arming_cap": E("coif", fabric="mail", hex="#8d9399", note="the padded cap under a helm -> the coif in mail grey (reads as a mail coif)"),
    "linen_coif": E("coif", note="the linen coif"),
    "wimple": E("veil_wimple", note="the wimple -> the veil and wimple"),
    "fillet": {"piece": None, "p": {}, "by": {"param": "barbette", "values": {
        "with": E("barbette_fillet", note="fillet with barbette"),
        "without": NONE("a bare linen band: the hair shows and no band piece is built")}},
        "note": "fillet with a barbette -> the barbette and fillet"},
    "crispinette": E("barbette_fillet", note="hair-net and fillet -> the barbette and fillet (hides the hair but for the coils)"),
    "infant_biggin": E("coif", note="an infant's cap -> the coif"),

    # ------------------------------------------------------------------ head
    "bascinet": E("bascinet", fabric="plate", hex="#a6acb1", trim_hex="#8d9399", note="the steel pointed skull with a mail aventail (painted mail-grey: one fabric per part); the visor is not shown"),
    "kettle_hat": E("kettle_hat", fabric="plate", hex="#a6acb1", note="the steel brimmed kettle hat"),
    "great_helm": E("great_helm", fabric="plate", hex="#a6acb1", trim_hex="#7f858b", note="the flat-topped steel great helm, whole head covered (hair, beard hidden)"),
    "bycocket": E("bycocket", note="the pointed hunting hat with a long beak"),
    "straw_hat": E("straw_hat", note="the wide flat sun hat"),
    "liripipe_hood": E("chaperon", {"wear": ("wear", {"up": "up", "down": "down"}, "down")}, note="the hood (the bake wears it thrown back)"),
    "chaperon": E("chaperon", {"wear": ("wear", {"turban": "up", "draped": "down"}, "down")}, note="the chaperon (the bake wears it thrown back)"),
    "barbe": E("veil_wimple", note="the mourning barbe -> the veil and wimple"),
    "mitre": E("mitre", trim_hex="#c9a24b", note="the bishop's mitre with gilt bands"),
    "priests_cap": E("priests_cap", note="the priest's close skull-cap (pileus)"),
    "klobuk": E("cowl", {"wear": "up"}, note="the monk's klobuk and veil -> the cowl (the bake wears it thrown back)"),
    "turban": E("turban", note="the wound cloth turban"),
    "kam_hat": E("kam_hat", trim_hex="#6b4a30", note="the kam's round felt hat with a fur band"),
    "soroka": E("soroka", trim_hex="#a63a2b", note="the married woman's horned cap with an embroidered front panel; hides the hair"),
    "nightcap": E("coif", note="the linen nightcap -> the coif"),
    "veil": E("veil", note="the veil"),
    "veil_wimple": E("veil_wimple", note="the veil and wimple"),
    "monk_cowl": E("cowl", {"wear": ("wear", {"up": "up", "down": "down"}, "down")}, note="the monastic cowl hood"),
    "kippah": E("kippah", note="the small skullcap on the crown; the hair stays"),
    "feather_hat": E("feather_hat", trim_hex="#cfc6b0", note="the soft brimmed hat with a side feather"),
    "lunar_circlet": NONE("a circlet; no jewellery drawn"),

    # ------------------------------------------------------------------ legs
    "hose": E("hose", note="the hose"),
    "joined_hose": E("hose", note="the hose"),
    "stockings": E("hose", note="a woman's stockings -> the hose (hidden under her skirt)"),
    "linen_hose": E("hose", note="the hose"),
    "mail_chausses": E("hose", fabric="mail", hex="#8d9399", note="mail leggings -> the hose in mail"),
    "riding_trousers": E("hose", note="trousers -> the hose"),

    # ----------------------------------------------------------- limb armour
    "poleyns": NONE("knee plates: no limb armour piece built"),
    "greaves": E("boots", {"len": "knee"}, fabric="plate", hex="#a6acb1", note="shin plates -> the knee boots in steel"),
    "vambraces": E("plate", note="forearm plates -> the plate piece (it also adds pauldrons and a gorget that are not worn)"),
    "rerebraces": E("plate", note="upper-arm plates -> the plate piece (it also adds pauldrons and a gorget)"),
    "gauntlets": NONE("hands are not modelled"),
    "mail_voiders": NONE("mail patches at the joints: no piece"),
    "full_limb_harness": E("plate", note="arm harness -> the plate piece (leg harness not built: the legs stay cloth)"),

    # ------------------------------------------------------------------ feet
    "turnshoes": E("shoes", note="the shoes (toe shape not shown)"),
    "poulaines": E("shoes", note="the shoes (the long point is not shown)"),
    "pattens": E("shoes", note="the shoes"),
    "riding_boots": E("boots", {"len": ("len", _LEN_BOOT, "calf")}, note="the boots"),
    "sabatons": E("shoes", fabric="plate", hex="#a6acb1", note="plate foot armour -> the shoes in steel"),
    "babouche": E("shoes", note="slippers -> the shoes"),
    "lapti": E("shoes", note="woven shoes -> the shoes"),
    "gutul": E("boots", {"len": "calf"}, note="felt boots -> the calf boots"),
    "monk_sandals": E("shoes", note="sandals -> the shoes (the feet are not bare)"),
    "ankle_boots": E("boots", {"len": "calf"}, note="ankle boots -> the calf boots (an ankle boot is not built)"),
    "clogs": E("shoes", note="clogs -> the shoes"),

    # ----------------------------------------------------------------- girdle
    "waist_belt": E("waist_belt", note="the waist belt"),
    "girdle": E("girdle", note="the long woven girdle"),
    "knightly_belt": E("buckle_belt", {"at": "hip"}, note="the plaque belt -> the buckled sword belt at the hip"),
    "hip_belt": E("hip_belt", note="the hip belt"),
    "monastic_cord": E("cord", note="the knotted cord"),
    "baldric": E("baldric", note="the diagonal strap with its buckle and bosses (it is the girdle row)"),
    "cloth_sash": E("waist_belt", note="a cloth sash -> the waist belt in the sash's dye"),

    # ------------------------------------------------------------------ blade
    "eating_knife": E("eating_knife", note="the small eating knife in its sheath"),
    "ballock_dagger": E("ballock_dagger", note="the ballock dagger in its sheath"),
    "rondel_dagger": E("rondel_dagger", note="the rondel dagger in its sheath"),
    "baselard": E("baselard", note="the H-hilted baselard in its sheath"),
    "arming_sword": E("sword", note="the sword in its scabbard"),
    "longsword": E("sword", note="the two-handed sword -> the sword in its scabbard"),
    "seax": E("seax", note="the broken-back seax in a horizontal sheath"),
    "scimitar": E("sword", note="the curved sword -> the straight sword in its scabbard"),

    # ------------------------------------------------------------------ purse
    "leather_pouch": E("pouch", note="the belt pouch"),
    "almoner_purse": E("pouch", note="the aumoniere -> the belt pouch"),
    "belt_pouch": E("pouch", note="the belt pouch"),
    "coin_bag": E("pouch", note="the coin bag -> the belt pouch"),
    "travellers_scrip": E("pouch", note="the scrip -> the belt pouch"),

    # ---------------------------------------------------------------- hanging
    "chatelaine_keys": E("chatelaine_keys", note="a bunch of keys on a belt hook"),
    "paternoster": E("paternoster", note="the prayer beads hung from the belt"),
    "livery_badge": NONE("a small badge: no piece"),
    "pilgrim_badge": E("pilgrim_badge", note="the scallop-shell badge pinned to the chest"),
    "pomander": E("pomander", note="the pierced pomander ball on a belt chain"),
    "shears": NONE("shears: no piece"),
    "holy_medallion": E("holy_medallion", note="the stamped medallion on a chain"),
    "thor_hammer": E("thor_hammer", note="Thor's hammer on a cord"),
    "tengri_talisman": NONE("a small talisman: no piece"),
    "slavic_lunnitsa": E("slavic_lunnitsa", note="the crescent lunnitsa on a cord"),
    "lunar_talisman": E("slavic_lunnitsa", note="the lunar faith's crescent amulet -> the crescent on a cord"),

    # -------------------------------------------------------------- jewellery
    "circlet": NONE("jewellery is not drawn yet"),
    "chain": E("chain_office", note="a chain -> the lord's chain of office (heavier than a plain chain)"),
    "pendant": E("holy_medallion", note="a pendant -> the medallion on a chain"),
    "pendant_cross": E("cross_pendant", note="a cross on a cord"),
    "hammer_pendant": E("thor_hammer", note="the Norse hammer amulet -> Thor's hammer on a cord"),
    "ring_brooch": NONE("jewellery is not drawn yet"),
    "dress_pin": NONE("jewellery is not drawn yet"),
    "arm_ring": NONE("jewellery is not drawn yet"),
    "bracelet": NONE("jewellery is not drawn yet"),
    "plain_ring": NONE("jewellery is not drawn yet"),
    "signet_ring": NONE("jewellery is not drawn yet"),

    # ===================================================== WARDROBE VARIETY (2026-12-10)
    # Each block below belongs to ONE builder lane (logs/wardrobe-variety/PLAN.md). At P0 every
    # entry points at an EXISTING stand-in piece so the game dresses end to end; the lane flips
    # its own block to its new piece. No existing garment's entry changes (no existing key moves).

    # --- map only (no new piece): the existing piece shows it faithfully
    "boys_tunic": E("placket_tunic", {"len": "knee"}, note="a boy's knee tunic -> the henley tunic"),
    "slavic_boots": E("boots", {"len": "calf"}, note="the Rus soft boots -> the calf boots"),
    "studded_belt": E("buckle_belt", {"at": "waist"}, note="the studded belt -> the buckled belt at the waist"),

    # --- lane P1: hats
    "felt_cap": E("felt_cap", note="the close round felt cap with a rolled brim"),
    "doctors_cap": E("doctors_cap", note="the physician's pileus: a close round cap with a stalk at the crown"),
    "pilgrim_hat": E("pilgrim_hat", note="the broad-brimmed felt hat, its brim turned up in front"),
    "beaver_hat": E("beaver_hat", note="the tall flat-topped Flemish beaver hat (undyed beaver brown)"),
    "fur_hat": E("fur_hat", note="the cloth crown in a deep turned-up fur brim (the fur trim's colour, else fur brown)"),
    "cap_of_estate": E("cap_of_estate", note="the crimson cap of maintenance in a deep ermine brim with black tails"),

    # --- lane P2: soft head coverings and the crespine
    "kerchief": E("kerchief", note="the linen coverchief knotted at the nape, its point hanging behind; the hair is hidden under it (head_plan.HAIR_HIDDEN_BY)"),
    "khimar": E("khimar", note="the long head-veil wrapped close round the throat and over the shoulders; hides the hair"),
    "goffered_veil": E("goffered_veil", note="the veil with rows of goffered frills framing the face; hides the hair"),
    "mail_coif": E("mail_coif", fabric="mail", hex="#8d9399", note="the hood of mail over head, throat and shoulders; hides the hair and beard; stays on under a kettle hat, bascinet or great helm"),
    "boqta": E("boqta", trim_hex="#c9a240", note="the Mongol lady's tall column headdress with gilt bands and a plume; hides the hair"),
    "jewelled_crespine": E("jewelled_crespine", trim_hex="#eee8dc", note="gold net cauls at the temples set with pearls (TRIM), joined by a jewelled fillet; hides the hair"),

    # --- lane P3: torso (jack, short cloak, long gown, robe of estate)
    "jack": E("jack", {"fitting": ("fitting", {"close": "close", "loose": "loose"}, "close")},
              note="the quilted padded jack (sleeved, layer 2 over the tunic; close to the hip, loose to the upper thigh)"),
    "short_cloak": E("short_cloak", note="the round cloak to the hip, pinned on the right shoulder (open down the right side)"),
    "long_gown": E("long_gown", {"sleeve": ("sleeve", {"wide": "wide", "tight": "tight"}, "wide"),
                                 "fitting": ("fitting", {"close": "close", "loose": "loose"}, "close")},
                   note="the man's sober ankle gown: standing collar, buttoned front, banded hem; close = belted"),
    "robe_of_estate": E("robe_of_estate", extra=[E("ermine_cape", note="the robe's deep cape of spotted ermine")],
                        note="the floor-length mantle of state tied with cords and tassels, under its ermine cape"),

    # --- lane P4: the fancy torso pieces (and the buttoned gown)
    "pigeon_pourpoint": E("pigeon_pourpoint",
                          note="the court pourpoint: pigeon breast, a close row of buttons throat to hem, sleeves "
                               "buttoned wrist to elbow (buttons in the trim colour; `fitting` not shown)"),
    "trained_gown": E("trained_gown", {"neckline": ("neckline", {"high": "high", "round": "round", "low": "low"}, "round")},
                      note="the gown over the kirtle: elbow sleeves with long tippets, a train on the floor behind "
                           "(a kirtle or tunic is supplied under it; `fitting` not shown)"),
    "dagged_houppelande": E("dagged_houppelande", {"len": ("len", {"knee": "knee", "floor": "floor"}, "floor")},
                            note="the houppelande's high collar, huge hanging sleeves, hem and sleeve mouths cut into "
                                 "leaf dags (their insides the lining colour)"),
    "buttoned_gown": E("buttoned_gown", {"neckline": ("neckline", {"high": "high", "round": "round", "low": "low"}, "round"),
                                         "sleeve": ("sleeve", {"tight": "tight", "tippet": "tippet"}, "tight")},
                       note="the fitted gown buttoned throat to hem; tight sleeves, or tippets over tight under-sleeves "
                            "(`fitting` not shown)"),

    # --- lane P5: legs and hanging things
    "sirwal": E("loose_trousers", {"gather": "ankle"}, note="the full trousers gathered on a band at the ankle"),
    "porty": E("loose_trousers", {"gather": "wrapped"},
               note="loose linen trousers, the shins wound in onuchi and criss-crossed by dark cords"),
    "norse_trousers": E("loose_trousers", {"gather": "knee"},
                        note="wide pleated trousers bound by a dark band below the knee, the calf close"),
    "leg_wraps": E("leg_wraps", note="winingas: bands wound in a spiral from the ankle to under the knee, a dark garter"),
    "penner": E("penner", note="the leather pen-case and the horn inkhorn on a cord from the belt (the hanging row)"),
    "hunting_horn": E("hunting_horn", note="the ox-horn bugle with brass bands, on two chains from the belt at the right hip"),
}

# the one param a piece may carry that no game garment sets directly, as the spike expects it
PARAM_DEFAULTS = {"jupon": {"len": "hip"}, "overtunic": {"len": "knee"}, "cote": {"len": "knee", "sleeve": "tight"}}


def resolve_params(spec, inst_params):
    """Evaluate an entry's `p` for a worn instance: literals stay; (game_param, map, default)
    reads the instance's params."""
    out = {}
    for k, v in (spec.get("p") or {}).items():
        if isinstance(v, tuple):
            gp, table, dflt = v
            out[k] = table.get((inst_params or {}).get(gp), dflt)
        else:
            out[k] = v
    return out


def entry_for(gid, sex=None, child=False, params=None):
    """The entry that applies to this wearer (sex / child overrides, `by` branches).
    Returns the dict (possibly with piece None)."""
    e = MAP[gid]
    if sex in ("F", "M") and isinstance(e.get(sex), dict):
        e = e[sex]
    if child and isinstance(e.get("child"), dict):
        e = e["child"]
    by = e.get("by")
    if by:
        e = by["values"].get((params or {}).get(by["param"]))
        if e is None:
            return NONE("param value not mapped")
    return e


# the spike's SLOT constant of each piece (extras.slot); coverage.py asserts it against the modules
SLOT_OF = {
    "kirtle": "body", "cote": "body", "placket_tunic": "body", "shirt": "body", "habit": "body",
    "gown": "body", "hauberk": "body", "cotehardie": "body", "jupon": "over", "overtunic": "over",
    "surcoat_sideless": "over", "houppelande": "outer", "plate": "over", "fur_collar": "over",
    "mantle": "outer", "fur_mantle": "outer", "hose": "legs", "shoes": "feet", "boots": "feet",
    "waist_belt": "belt", "hip_belt": "belt", "girdle": "belt", "cord": "belt", "buckle_belt": "belt",
    "jewel_girdle": "belt", "pouch": "belt", "sword": "belt", "cross_pendant": "jewel",
    "chain_office": "jewel", "coif": "head", "chaperon": "head", "cowl": "head",
    "barbette_fillet": "head", "veil": "head", "veil_wimple": "head",
    "bycocket": "head", "feather_hat": "head", "straw_hat": "head", "kam_hat": "head", "kippah": "head",
    "turban": "head", "soroka": "head", "priests_cap": "head", "mitre": "head", "kettle_hat": "head",
    "bascinet": "head", "great_helm": "head",
    "rondel_dagger": "belt", "ballock_dagger": "belt", "baselard": "belt", "seax": "belt", "eating_knife": "belt",
    "thor_hammer": "jewel", "slavic_lunnitsa": "jewel", "holy_medallion": "jewel", "pilgrim_badge": "jewel",
    "paternoster": "belt", "pomander": "belt", "chatelaine_keys": "belt", "baldric": "belt",
    "linen_apron": "over", "work_apron": "over", "poneva": "over", "lunar_mantlet": "outer",
    "felt_cap": "head", "doctors_cap": "head", "pilgrim_hat": "head", "beaver_hat": "head",  # 2026-12-10 lane P1
    "fur_hat": "head", "cap_of_estate": "head",  # 2026-12-10 lane P1
    "kerchief": "head", "khimar": "head", "goffered_veil": "head", "mail_coif": "head",  # 2026-12-10 lane P2
    "boqta": "head", "jewelled_crespine": "head",  # 2026-12-10 lane P2
    "buttoned_gown": "body", "pigeon_pourpoint": "body", "trained_gown": "over", "dagged_houppelande": "outer",  # 2026-12-10 lane P4
    "loose_trousers": "legs", "leg_wraps": "legs", "penner": "belt", "hunting_horn": "belt",  # 2026-12-10 lane P5
}
SLOT_OF.update({"jack": "over", "short_cloak": "outer", "long_gown": "body",  # 2026-12-10 lane P3
                "robe_of_estate": "outer", "ermine_cape": "outer"})


# the param values each built piece accepts (read from the modules' author()/params_for; coverage.py
# asserts every param the map can produce is in here)
PIECE_VALID = {
    "kirtle": {"len": {"floor"}, "sleeve": {"tight"}},
    "cote": {"len": {"knee", "ankle"}, "sleeve": {"tight", "wide"}},
    "mantle": {"len": {"calf", "ankle"}},
    "boots": {"len": {"calf", "knee"}},
    "cotehardie": {"len": {"hip", "knee", "floor"}, "sleeve": {"tight", "wide"}},
    "hauberk": {"len": {"knee"}, "sleeve": {"tight", "short"}},
    "jupon": {"len": {"hip"}},
    "habit": {"len": {"floor"}, "sleeve": {"wide"}},
    "surcoat_sideless": {"len": {"floor"}},
    "houppelande": {"len": {"knee", "floor"}, "sleeve": {"wide"}},
    "fur_mantle": {"len": {"calf", "ankle"}},
    "overtunic": {"len": {"knee", "hip"}},
    "placket_tunic": {"len": {"knee"}},
    "buckle_belt": {"at": {"hip", "waist"}},
    "chaperon": {"wear": {"up", "down"}},
    "cowl": {"wear": {"up", "down"}},
    "work_apron": {"len": {"knee", "calf"}},
    "linen_apron": {"len": {"calf", "ankle"}},
    "poneva": {"len": {"calf", "ankle"}},
    "lunar_mantlet": {"len": {"hip", "waist"}},
    "buttoned_gown": {"neckline": {"high", "round", "low"}, "sleeve": {"tight", "tippet"}},  # 2026-12-10 lane P4
    "trained_gown": {"neckline": {"high", "round", "low"}},  # 2026-12-10 lane P4
    "dagged_houppelande": {"len": {"knee", "floor"}},  # 2026-12-10 lane P4
    "loose_trousers": {"gather": {"ankle", "wrapped", "knee"}},  # 2026-12-10 lane P5
}
PIECE_VALID.update({"jack": {"fitting": {"close", "loose"}},  # 2026-12-10 lane P3
                    "long_gown": {"sleeve": {"wide", "tight"}, "fitting": {"close", "loose"}}})
