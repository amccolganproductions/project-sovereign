"""The 30 new garment pieces (2026-11-14): synthetic outfits, a hair-vs-headwear table, bounding boxes.

    <anny python> gamemap/new_pieces_check.py coverage   # every piece on 4 bodies -> out/pieces_test/coverage.json
    <anny python> gamemap/new_pieces_check.py table      # hair vertices OUTSIDE each head piece -> out/pieces_test/hair_table.json
    <anny python> gamemap/new_pieces_check.py table --legacy   # the same with the OLD hair rules (before head_plan knew the pieces)
    <anny python> gamemap/new_pieces_check.py sheets [--sheet sheet_a_helms,sheet_d_aprons]   # the sub-bakes for the close-up sheets

The test list below (BODIES, OUTFITS, HAIRS) is the tracked list of synthetic cases; nothing here
touches snapshots.json. Each case is a real snapshot's body with another worn set, dressed through
the adapter and dress_wardrobe exactly as dress_game.py does, into out/pieces_test/.
"""
from __future__ import annotations

import copy
import json
import pathlib
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dress_game as dg  # noqa: E402  (sets MANNEQUIN_OUT, imports the spike and dress_wardrobe)
import numpy as np  # noqa: E402
import adapter  # noqa: E402
from garments import REGISTRY, base  # noqa: E402
from garments import headkit as hk  # noqa: E402
import head_plan  # noqa: E402

dw = dg.dw
OUT = dg.SPIKE / "out" / "pieces_test"
OUT.mkdir(parents=True, exist_ok=True)

# the four bodies every piece is tried on (a snapshot's body each)
BODIES = {
    "man": "ch_3d5ae7ae7e9",          # Aldhelm Reeve, 172 cm, BMI 28, long hair, full beard
    "man_cropped": "ch_41ce5b9b9e9",  # Tewdwr Fowler, 168 cm, cropped tightly-curled hair, short beard
    "woman": "5124190d-06e4-4a52-9d5e-1c4c1b3c9a11",  # resolved by prefix below
    "child": "e90b5fbf-6a5c",         # Stigand, 10, 130 cm
    "heaviest": "82c88b59-4eec",      # Dagny Dyer, BMI 33
}
BODIES["woman"] = "5124190d-06e4"     # Countess Godiva, BMI 27, long hair

HEADS = ["bycocket", "feather_hat", "straw_hat", "kam_hat", "mitre", "priests_cap", "kippah", "turban",
         "soroka", "bascinet", "kettle_hat", "great_helm"]
HEADS_P1 = ["felt_cap", "doctors_cap", "pilgrim_hat", "beaver_hat", "fur_hat", "cap_of_estate"]  # 2026-12-10 lane P1
HEADS = HEADS + HEADS_P1  # 2026-12-10 lane P1
BLADES = ["rondel_dagger", "ballock_dagger", "baselard", "seax", "eating_knife"]
NECK = ["thor_hammer", "slavic_lunnitsa", "holy_medallion"]
HANG = ["paternoster", "pomander", "chatelaine_keys", "pilgrim_badge"]
OVER = ["work_apron", "linen_apron", "poneva", "lunar_mantlet"]
# 2026-12-10 lane P2: the soft head coverings and the crespine; the mail coif also under each helm
# (gamemap/adapter.py HEAD_UNDER_KEPT: drawn together) -- `table` runs those as "<helm>+mail_coif"
P2_HEADS = ["kerchief", "khimar", "goffered_veil", "mail_coif", "boqta", "jewelled_crespine"]  # 2026-12-10 lane P2
HEADS += P2_HEADS  # 2026-12-10 lane P2
P2_COMBOS = ["kettle_hat+mail_coif", "bascinet+mail_coif", "great_helm+mail_coif"]  # 2026-12-10 lane P2
TALL_HEADS = ("boqta",)  # 2026-12-10 lane P2: its column stands ~35 cm over the crown
LONG_HEADS = ("khimar",)  # 2026-12-10 lane P2: the veil falls over the chest, ~28 cm below the chin
# `table --heads a,b` measures only those head pieces (and "<helm>+mail_coif" cases)
TABLE_ONLY = sys.argv[sys.argv.index("--heads") + 1].split(",") if "--heads" in sys.argv else None  # 2026-12-10 lane P2
TORSO_P4 = ["buttoned_gown", "pigeon_pourpoint", "trained_gown", "dagged_houppelande"]  # 2026-12-10 lane P4
HANG += ["penner", "hunting_horn"]  # 2026-12-10 lane P5
LEGS = [("loose_trousers", "sirwal"), ("loose_trousers", "porty"), ("loose_trousers", "norse_trousers"),  # 2026-12-10 lane P5
        ("leg_wraps", "leg_wraps")]

# hair cases for the table: physique overrides (+ age) on a body
HAIRS = {
    "long_loose": dict(body="man", phys={"hair_length": "long", "hair_texture": "wavy"}),
    "cropped_curly": dict(body="man", phys={"hair_length": "cropped", "hair_texture": "tightly-curled"}),
    "rolled_bob": dict(body="man", phys={"hair_length": "collar", "hair_texture": "thick"}),
    "braids_f": dict(body="woman", phys={"hair_length": "long", "hair_texture": "wavy"}),
    "long_loose_f": dict(body="woman", phys={"hair_length": "long", "hair_texture": "curling"}, age=17),
    "child": dict(body="child", phys={}),  # 2026-12-10 lane P1: the felt cap and the fur hat are children's too
}
# 2026-12-10 lane H2: the men's styles (and the fringe crop), each length they are offered at, the
# three textures, a youth of 13, the four beards; a faith style with a soul of that faith
_H2 = lambda st, ln, tx="straight", beard=None, rel=None, body="man", age=None: dict(  # 2026-12-10 lane H2
    body=body, age=age, religion_id=rel,
    phys=dict({"hair_style": st, "hair_length": ln, "hair_texture": tx}, **({"facial_hair": beard} if beard else {})))
HAIRS.update({  # 2026-12-10 lane H2
    "h2_fringe_cropped": _H2("fringe_crop", "cropped", beard="full beard"),
    "h2_fringe_collar_wavy": _H2("fringe_crop", "collar", "wavy", body="man_cropped"),
    "h2_fringe_curly_13": _H2("fringe_crop", "cropped", "tightly-curled", body="child", age=13),
    "h2_queue_shoulder": _H2("queue", "shoulder", beard="forked beard"),
    "h2_queue_long_wavy": _H2("queue", "long", "wavy"),
    "h2_queue_waist_curly_13": _H2("queue", "waist", "tightly-curled", body="child", age=13),
    "h2_kegul_shoulder": _H2("kegul", "shoulder", beard="braided beard", rel="rel_tengri"),
    "h2_kegul_long_wavy": _H2("kegul", "long", "wavy", rel="rel_tengri", body="man_cropped"),
    "h2_kegul_waist_13": _H2("kegul", "waist", "tightly-curled", rel="rel_tengri", body="child", age=13),
    "h2_forelock_collar": _H2("forelock", "collar", rel="rel_slavic"),
    "h2_forelock_shoulder_wavy": _H2("forelock", "shoulder", "wavy", beard="long beard", rel="rel_slavic"),
    "h2_forelock_long_curly": _H2("forelock", "long", "tightly-curled", beard="full beard", rel="rel_slavic"),
    "h2_forelock_waist_13": _H2("forelock", "waist", rel="rel_slavic", body="child", age=13),
    "h2_sidelocks_cropped_curly": _H2("sidelocks", "cropped", "tightly-curled", beard="full beard", rel="rel_jewish"),
    "h2_sidelocks_collar": _H2("sidelocks", "collar", beard="long beard", rel="rel_jewish"),
    "h2_sidelocks_shoulder_wavy": _H2("sidelocks", "shoulder", "wavy", beard="forked beard", rel="rel_jewish"),
    "h2_sidelocks_13": _H2("sidelocks", "cropped", rel="rel_jewish", body="child", age=13),
})


# 2026-12-10 lane H1: the new women's styles and the loose collar hair, each CHOSEN (physique.hair_style)
# at every length it is offered, straight / wavy / curling, on the woman and on a girl of 13 (the
# child's body as a girl), under every covering that leaves hair to show or must hide it. A case's
# `heads` are GAME ids (H1_HEAD_GAME names the spike piece and params where they differ);
# `gender` / `religion_id` override the body's snapshot.
H1_BAND = ["straw_hat", "bycocket", "fillet", "chaperon"]
H1_ALL_F = ["veil", "veil_wimple", "linen_coif", "kettle_hat"] + H1_BAND
H1_ALL_M = ["linen_coif", "kettle_hat", "priests_cap", "mitre", "kippah", "straw_hat", "bycocket", "chaperon"]
H1_HEAD_GAME = {"fillet": ("barbette_fillet", {"barbette": "with"}), "linen_coif": ("coif", {})}
_GIRL = dict(body="child", gender="Female", age=13)


def _h1(style, plen, tex, heads, **kw):
    return dict(dict(body="woman"), phys={"hair_style": style, "hair_length": plen, "hair_texture": tex},
                heads=heads, **kw)


for _st in ("chignon", "face_plaits", "half_up", "norse_knot"):
    _rel = {"religion_id": "rel_norse"} if _st == "norse_knot" else {}
    HAIRS[f"{_st}_long_f"] = _h1(_st, "long", "straight", H1_ALL_F, **_rel)
    HAIRS[f"{_st}_shoulder_girl"] = _h1(_st, "shoulder", "wavy", H1_BAND, **_GIRL, **_rel)
    HAIRS[f"{_st}_waist_f"] = _h1(_st, "waist", "curling", H1_BAND, **_rel)
HAIRS["collar_loose_m"] = dict(_h1("collar_loose", "collar", "straight", H1_ALL_M), body="man")
HAIRS["collar_loose_shoulder_f"] = _h1("collar_loose", "shoulder", "wavy", H1_BAND + ["linen_coif"])
HAIRS["collar_loose_girl"] = _h1("collar_loose", "collar", "curling", H1_BAND, **_GIRL)
ONLY_HAIRS = None
if "--hairs" in sys.argv:
    ONLY_HAIRS = sys.argv[sys.argv.index("--hairs") + 1].split(",")


def item(g, slot, dye="murrey", fabric="wool", params=None):
    return {"g": g, "slot": slot, "fabric": fabric, "pattern": "plain", "dye": dye, "params": params or {},
            "item_id": f"test_{g}"}


def snaps_by_prefix():
    s = json.loads(dg.SNAP.read_text(encoding="utf-8"))
    return {k: next(x for x in s if x["cid"].startswith(v)) for k, v in BODIES.items()}


def plain(fem):
    """A minimal outfit under the test pieces."""
    w = {"body": item("kirtle" if fem else "cote", "body", "tawny", "fustian",
                      {"len": "floor", "sleeve": "tight"} if fem else {"len": "knee", "sleeve": "tight"}),
         "legs": item("linen_hose", "legs", "unbleached linen", "linen"),
         "feet": item("turnshoes", "feet", "walnut brown", "leather")}
    return w


def make_snap(base_snap, worn, phys=None, age=None, name=None, station=None):
    s = copy.deepcopy(base_snap)
    s["outfit"] = {"worn": worn}
    if station:
        s["station"] = station       # (a clergy man of the Catholic faith is always tonsured: hair tests use commoners)
    if phys:
        s["physique"] = dict(s["physique"], **phys)
    if age is not None:
        s["age"] = age
        s.pop("shown_age", None)
    if name:
        s["name"] = name
    return s


def dress(snap, bodies, neutral, out_glb, want_parts=True):
    r = adapter.adapt(snap)
    cid = snap["cid"]
    soul = dict(r["soul"])
    spec = [(g["gid"], g["params"], g["extras"]) for g in r["spec"] if g["gid"] in REGISTRY]
    s2 = dict(r["soul"])
    head_items = dw.head(soul, s2, spec)
    hx = r["head_extras"]
    hg = r["outfit_values"]["head"].get("g")
    fixed = []
    for g, p, e in head_items:
        if hx and g == hg and e.get("slot") == "head":
            e = dict(e, **hx)
            e["dye"] = r["outfit_values"]["head"].get("dye", e.get("dye"))
        fixed.append((g, p, e))
    full = spec + fixed
    items = dw.make_items(full, neutral)
    parts = []
    counts = dw.assemble(cid, bodies[cid], neutral, items, out_glb, {"wardrobe": [g for g, _, _ in full], "game_map": True},
                         bake_dir=dg.GB, parts_out=parts)
    return r, s2, counts, parts


# ------------------------------------------------------------------ hair vs the headwear's outer surface
def ray_hits(C, dirs, V, F):
    """Moller-Trumbore, many rays from one point against one mesh -> (hit mask, t of the farthest hit)."""
    A, B, Cc = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    e1, e2 = B - A, Cc - A
    far = np.full(len(dirs), -1.0)
    for i0 in range(0, len(dirs), 512):
        d = dirs[i0:i0 + 512]
        h = np.cross(d[:, None, :], e2[None, :, :])
        a = np.einsum("tk,ntk->nt", e1, h)
        ok = np.abs(a) > 1e-12
        f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
        s = C[None, None, :] - A[None, :, :]
        u = f * np.einsum("ntk,ntk->nt", np.broadcast_to(s, h.shape), h)
        q = np.cross(np.broadcast_to(s, h.shape), e1[None, :, :])
        v = f * np.einsum("nk,ntk->nt", d, q)
        t = f * np.einsum("tk,ntk->nt", e2, q)
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
        far[i0:i0 + 512] = np.where(hit, t, -1.0).max(1)
    return far >= 0, far


def hair_outside(parts, body, head_id):
    """Hair vertices lying outside the head covering's outer surface, among those it covers.
    A hair vertex is `covered` when the ray from the head's centre through it meets the covering
    (so hair hanging below a brim or a helm's edge is not counted); it is OUTSIDE when it is farther
    from the centre than the covering's farthest surface point on that ray (+1 mm)."""
    head = hk.Head(body)
    cov = [p for p in parts if p["extras"].get("garment") == head_id]
    hair = [p for p in parts if str(p["extras"].get("garment", "")).startswith("hair:")]
    if not cov:
        return None
    cV, cF = cov[0]["positions"], cov[0]["indices"]
    res = dict(hair_vertices=0, covered=0, outside=0, max_mm=0.0)
    C = np.asarray(head.C, float)
    for h in hair:
        X = h["positions"]
        d = X - C
        r = np.linalg.norm(d, axis=1)
        hit, t = ray_hits(C, d / np.maximum(r[:, None], 1e-9), cV, cF)
        out = hit & (r > t + 0.001)
        res["hair_vertices"] += len(X)
        res["covered"] += int(hit.sum())
        res["outside"] += int(out.sum())
        if out.any():
            res["max_mm"] = max(res["max_mm"], float(((r - t)[out]).max() * 1000))
    return res


# ------------------------------------------------------------------ plausibility of where a piece lands
def landmarks(body):
    h = hk.Head(body)
    return dict(crown=h.y_crown, chin=h.y_chin, neck=h.y_neck, shoulder=h.y_shoulder, chest=h.y_chest,
                hip=h.y_hip, knee=float(body.y_knee), ankle=float(body.y_ankle))


def placement(piece, P, lm):
    """(ok, text): the piece's bounding box in cm next to the landmark it should sit on."""
    y0, y1 = P[:, 1].min(), P[:, 1].max()
    cm = lambda v: round(float(v) * 100, 1)
    box = f"y {cm(y0)}..{cm(y1)} x {cm(P[:, 0].min())}..{cm(P[:, 0].max())} z {cm(P[:, 2].min())}..{cm(P[:, 2].max())}"
    want = {
        "head": (lm["chin"] - 0.25, lm["crown"] + 0.25, "crown " + str(cm(lm["crown"]))),
        "dagger": (lm["knee"], lm["hip"] + 0.32, "hip " + str(cm(lm["hip"]))),
        "neck": (lm["hip"] + 0.10, lm["neck"] + 0.06, f"neck {cm(lm['neck'])} chest {cm(lm['chest'])}"),
        "hang": (lm["ankle"], lm["hip"] + 0.15, "hip " + str(cm(lm["hip"]))),
        "apron": (lm["ankle"] - 0.05, lm["neck"] + 0.08, f"neck {cm(lm['neck'])} hip {cm(lm['hip'])}"),
        "baldric": (lm["hip"] - 0.05, lm["neck"] + 0.06, f"neck {cm(lm['neck'])} hip {cm(lm['hip'])}"),
        "cape": (lm["hip"] - 0.30, lm["neck"] + 0.10, f"neck {cm(lm['neck'])} hip {cm(lm['hip'])}"),
        "legs": (-0.001, lm["hip"] + 0.12, f"ankle {cm(lm['ankle'])} hip {cm(lm['hip'])}"),  # 2026-12-10 lane P5
    }
    kind = "legs" if piece in {p for p, _ in LEGS} else None  # 2026-12-10 lane P5
    kind = kind or ("head" if piece in HEADS else "dagger" if piece in BLADES else "neck" if piece in NECK + ["pilgrim_badge"]
            else "hang" if piece in HANG else "apron" if piece in ("work_apron", "linen_apron", "poneva")
            else "baldric" if piece == "baldric" else "cape")
    want["tall_head"] = (lm["chin"] - 0.25, lm["crown"] + 0.55, "crown " + str(cm(lm["crown"])))  # 2026-12-10 lane P2
    want["long_head"] = (lm["chin"] - 0.32, lm["crown"] + 0.25, "crown " + str(cm(lm["crown"])))  # 2026-12-10 lane P2
    if piece in TALL_HEADS:  # 2026-12-10 lane P2
        kind = "tall_head"  # 2026-12-10 lane P2
    if piece in LONG_HEADS:  # 2026-12-10 lane P2
        kind = "long_head"  # 2026-12-10 lane P2
    if piece in TORSO_P4:  # 2026-12-10 lane P4: a torso garment, from the floor (a train) to above the neck
        kind, want["torso"] = "torso", (-1e-6, lm["neck"] + 0.14, f"neck {cm(lm['neck'])} floor 0")
    lo, hi, landmark = want[kind]
    ok = bool(y0 >= lo - 1e-6 and y1 <= hi + 1e-6)
    return ok, f"{box}  [want y {cm(lo)}..{cm(hi)}; landmark {landmark}]"


def outfits():
    """Twelve outfits covering every one of the 30 pieces at least once (head i, blade, neck, hang, over, strap)."""
    out = []
    for i in range(12):
        out.append({"head": HEADS[i], "blade": BLADES[i % 5], "neck": NECK[i % 3], "hanging": HANG[i % 4],
                    "over": OVER[i % 4]})
    out[-1]["girdle"] = "baldric"
    out[-2]["girdle"] = "baldric"
    out[-3]["girdle"] = "baldric"
    for j, hd in enumerate(HEADS_P1):  # 2026-12-10 lane P1: the hats, one outfit each
        out.append({"head": hd, "blade": BLADES[j % 5], "neck": NECK[j % 3], "hanging": HANG[j % 4],
                    "over": OVER[j % 4]})
    for k, g in enumerate(P2_HEADS):  # 2026-12-10 lane P2: one outfit per piece, then the coif under a bascinet
        out.append({"head": g, "blade": BLADES[k % 5], "neck": NECK[k % 3], "hanging": HANG[k % 4],  # 2026-12-10 lane P2
                    "over": OVER[k % 4]})  # 2026-12-10 lane P2
    out.append({"head": "bascinet", "head_under": "mail_coif", "blade": BLADES[0], "neck": NECK[0],  # 2026-12-10 lane P2
                "hanging": HANG[0], "over": OVER[0]})  # 2026-12-10 lane P2
    out += P4_OUTFITS  # 2026-12-10 lane P4
    # 2026-12-10 lane P5: each leg garment (with boots, then shoes) and the two new hanging things
    for i, (_, g) in enumerate(LEGS * 2):
        out.append({"head": HEADS[i], "blade": BLADES[i % 5], "neck": NECK[i % 3], "hanging": HANG[-1 - (i % 2)],
                    "over": OVER[i % 4], "legs": g, "feet": "riding_boots" if i < len(LEGS) else "turnshoes",
                    "purse": "leather_pouch"})
    return out


# 2026-12-10 lane P4: the fancy torso pieces, each worn as the game would (over the kirtle, under a mantle,
# with a belt / girdle and a pouch over it); "f" on a woman's body, "m" on a man's (child = a girl's case)
def _p4(g, slot, dye, fabric, params=None, trim=None):
    it = item(g, slot, dye, fabric, params)
    if trim:
        it["trim"] = trim
    return it


P4_OUTFITS = [
    {"p4": True,
     "f": {"body": ("buttoned_gown", "body", "azure", "fine wool", {"neckline": "round", "sleeve": "tight"}, "gilt buttons"),
           "girdle": ("girdle", "girdle", "crimson", "silk"), "purse": ("almoner_purse", "purse", "crimson", "silk")},
     "m": {"body": ("pigeon_pourpoint", "body", "crimson", "velvet", {}, "gilt buttons"),
           "girdle": ("hip_belt", "girdle", "raven black", "leather"), "purse": ("leather_pouch", "purse", "walnut brown", "leather")}},
    {"p4": True,
     "f": {"body": ("kirtle", "body", "tawny", "fine wool", {"len": "floor", "sleeve": "tight"}),
           "over": ("trained_gown", "over", "murrey", "velvet", {"neckline": "low"}, "ermine"),
           "outer": ("mantle", "outer", "azure", "fine wool", {"len": "ankle"})},
     "m": {"body": ("pigeon_pourpoint", "body", "azure", "silk", {}),
           "outer": ("dagged_houppelande", "outer", "kermes scarlet", "velvet", {"len": "floor"}, "silk lining"),
           "girdle": ("waist_belt", "girdle", "raven black", "leather"), "purse": ("leather_pouch", "purse", "walnut brown", "leather")}},
    {"p4": True,
     "f": {"body": ("buttoned_gown", "body", "murrey", "silk", {"neckline": "high", "sleeve": "tippet"}),
           "girdle": ("girdle", "girdle", "raven black", "silk")},
     "m": {"body": ("cote", "body", "tawny", "wool", {"len": "knee", "sleeve": "tight"}),
           "outer": ("dagged_houppelande", "outer", "woad blue", "fine wool", {"len": "knee"}, "silk lining"),
           "girdle": ("waist_belt", "girdle", "raven black", "leather")}},
    {"p4": True,
     "f": {"body": ("kirtle", "body", "azure", "fine wool", {"len": "floor", "sleeve": "tight"}),
           "over": ("trained_gown", "over", "crimson", "damask", {"neckline": "high"}),
           "girdle": ("girdle", "girdle", "crimson", "silk"), "purse": ("almoner_purse", "purse", "crimson", "silk")},
     "m": {"body": ("pigeon_pourpoint", "body", "raven black", "damask", {}, "gilt buttons"),
           "outer": ("mantle", "outer", "crimson", "fine wool", {"len": "calf"})}},
    {"p4": True,
     "f": {"body": ("kirtle", "body", "tawny", "fine wool", {"len": "floor", "sleeve": "tight"}),
           "outer": ("dagged_houppelande", "outer", "deep green", "velvet", {"len": "floor"}, "silk lining"),
           "girdle": ("waist_belt", "girdle", "raven black", "leather")},
     "m": {"body": ("pigeon_pourpoint", "body", "deep green", "fine wool", {}),
           "girdle": ("studded_belt", "girdle", "raven black", "leather")}},
]


def p4_worn(o, fem):
    """The worn set of a lane P4 outfit for this body (legs and feet from plain())."""
    w = plain(fem)
    w.pop("body")
    for slot, spec in o["f" if fem else "m"].items():
        w[slot] = _p4(*spec)
    return w


def worn_for(o, fem):
    if o.get("p4"):  # 2026-12-10 lane P4
        return p4_worn(o, fem)
    w = plain(fem)
    if o.get("head") in ("bascinet", "kettle_hat", "great_helm"):
        w["head_under"] = item("arming_cap", "head_under", "natural ecru", "linen")
    w["head"] = item(o["head"], "head", "murrey", "fine wool")
    if o.get("head_under"):  # 2026-12-10 lane P2: the mail coif under the helm
        w["head_under"] = item(o["head_under"], "head_under", "undyed grey", "mail")  # 2026-12-10 lane P2
    w["blade"] = item(o["blade"], "blade", None, "steel")
    w["blade"].pop("dye")
    w["neck"] = item(o["neck"], "neck", "black cord", "linen")
    w["hanging"] = item(o["hanging"], "hanging", "black cord", "linen")
    ov = o["over"]
    w["over"] = item(ov, "over", "woad blue" if ov != "poneva" else "madder red", "wool",
                     {"len": "waist"} if ov == "lunar_mantlet" else {"len": "knee"} if ov == "work_apron" else {"len": "calf"})
    if o.get("girdle"):
        w["girdle"] = item("baldric", "girdle", "walnut brown", "leather")
    if o.get("legs"):  # 2026-12-10 lane P5
        w["legs"] = item(o["legs"], "legs", "undyed fawn", "wool")
        w["feet"] = item(o["feet"], "feet", "walnut brown", "leather", {"len": "calf"} if o["feet"] == "riding_boots" else None)
        w["girdle"] = w.get("girdle") or hip_belt()
        w["purse"] = item(o["purse"], "purse", "walnut brown", "leather")
    return w


def run_coverage():
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    sb = snaps_by_prefix()
    res, seen = [], {}
    for bname in ("man", "woman", "child", "heaviest"):
        bs = sb[bname]
        fem = bs["gender"].lower().startswith("f")
        for i, o in enumerate(outfits()):
            if ONLY is not None and i not in ONLY:
                continue
            w = worn_for(o, fem)
            snap = make_snap(bs, w, name=f"{bname} outfit {i}")
            t = time.perf_counter()
            try:
                r, s2, counts, parts = dress(snap, bodies, neutral, OUT / f"cov_{bname}_{i}.glb")
            except Exception as ex:
                import traceback
                print("FAILED", bname, i, o, ex, flush=True)
                res.append(dict(body=bname, outfit=i, error=str(ex), trace=traceback.format_exc()))
                continue
            lm = landmarks(bodies[bs["cid"]])
            row = dict(body=bname, outfit=i, outfit_def=o, seconds=round(time.perf_counter() - t, 1), pieces={},
                       dropped=[d["game"] + ": " + d["reason"] for d in r["dropped"]])
            for p in parts:
                gid = p["extras"].get("garment")
                if gid in NEW_IDS:
                    ok, txt = placement(gid, p["positions"], lm)
                    row["pieces"][gid] = dict(triangles=int(len(p["indices"])), ok=ok, box=txt)
                    seen.setdefault(gid, set()).add(bname)
            res.append(row)
            print(f"{bname:9s} outfit {i:2d}: {sorted(row['pieces'])}  ({row['seconds']}s)", flush=True)
    (OUT / "coverage.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    missing = [g for g in NEW_IDS if len(seen.get(g, ())) < 4]
    print("pieces seen on all 4 bodies:", len(NEW_IDS) - len(missing), "of", len(NEW_IDS), "; short:", {g: sorted(seen.get(g, ())) for g in missing})
    bad = [(r["body"], r["outfit"], g, v["box"]) for r in res for g, v in r.get("pieces", {}).items() if not v["ok"]]
    print("placement out of range:", len(bad))
    for b in bad:
        print("  ", b)


ONLY = None
if "--outfits" in sys.argv:
    ONLY = {int(x) for x in sys.argv[sys.argv.index("--outfits") + 1].split(",")}

NEW_IDS = HEADS + BLADES + NECK + HANG + OVER + ["baldric"]
NEW_IDS = NEW_IDS + TORSO_P4  # 2026-12-10 lane P4
NEW_IDS += sorted({p for p, _ in LEGS})  # 2026-12-10 lane P5


def run_table(legacy=False):
    if legacy:
        head_plan.HAIR_HIDDEN_BY = ()
        head_plan.HAIR_UNDER_EDGE = ()
        head_plan.BEARD_HIDDEN_BY = ()
        head_plan.BEARD_TRIM_BY = {}
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    sb = snaps_by_prefix()
    rows = []
    # 2026-12-10 lane P1: --heads a,b / --hairs x,y run only those (a lane checks its own pieces)
    only_heads = sys.argv[sys.argv.index("--heads") + 1].split(",") if "--heads" in sys.argv else None
    only_hairs = sys.argv[sys.argv.index("--hairs") + 1].split(",") if "--hairs" in sys.argv else None
    for hname, hc in HAIRS.items():
        if only_hairs and hname not in only_hairs:
            continue
        if ONLY_HAIRS is not None and hname not in ONLY_HAIRS:  # 2026-12-10 lane H1
            continue
        bs = sb[hc["body"]]
        fem = hc.get("gender", bs["gender"]).lower().startswith("f")  # (gender: lane H1)
        for piece in hc.get("heads", HEADS + P2_COMBOS):  # lane P2: + the mail coif under each helm; lane H1: per-case heads
            if TABLE_ONLY and piece not in TABLE_ONLY:  # 2026-12-10 lane P2
                continue  # 2026-12-10 lane P2
            case = piece  # 2026-12-10 lane P2
            piece, _, under = piece.partition("+")  # 2026-12-10 lane P2
            w = plain(fem)
            if piece in ("bascinet", "kettle_hat", "great_helm"):
                w["head_under"] = item("arming_cap", "head_under", "natural ecru", "linen")
            w["head"] = item(piece, "head", "murrey", "fine wool")
            if under:  # 2026-12-10 lane P2
                w["head_under"] = item(under, "head_under", "undyed grey", "mail")  # 2026-12-10 lane P2
            snap = make_snap(bs, w, hc["phys"], hc.get("age"), name=f"{hname} {case}", station="commoner")
            if piece in H1_HEAD_GAME:  # 2026-12-10 lane H1: a game id whose spike piece differs
                w["head"]["params"] = dict(H1_HEAD_GAME[piece][1])
            for k in ("gender", "religion_id"):  # 2026-12-10 lane H1
                if hc.get(k):  # (lane H2 cases carry religion_id=None: keep the body's)
                    snap[k] = hc[k]
            try:
                r, s2, counts, parts = dress(snap, bodies, neutral, OUT / f"hair_{'legacy_' if legacy else ''}{hname}_{piece}.glb")
            except Exception as ex:
                import traceback
                print("FAILED", hname, piece, ex, flush=True)
                print(traceback.format_exc())
                continue
            note = s2.get("head_plan", {})
            ho = hair_outside(parts, bodies[bs["cid"]], H1_HEAD_GAME.get(piece, (piece,))[0])  # (lane H1)
            garm = [p["extras"].get("garment") for p in parts]
            hair_id = next((g for g in garm if str(g).startswith("hair:")), None)
            beard_id = next((g for g in garm if str(g).startswith("beard:")), None)
            row = dict(hair_case=hname, piece=piece, hair=hair_id, hair_params=note.get("hair_params"), beard=beard_id,
                       hidden_by=note.get("hair_hidden_by"), measure=ho)
            row["case"], row["under"] = case, under or None  # 2026-12-10 lane P2
            if under:  # 2026-12-10 lane P2
                print(f"{hname:14s} {case}: worn {sorted(g for g in set(garm) if g in (piece, under))}", flush=True)  # 2026-12-10 lane P2
            rows.append(row)
            if ho is None:
                print(f"{hname:14s} {piece:12s} piece missing from parts", flush=True)
            else:
                print(f"{hname:14s} {piece:12s} hair={hair_id or 'hidden':20s} covered={ho['covered']:5d} OUTSIDE={ho['outside']:4d} max={ho['max_mm']:.1f}mm beard={beard_id}", flush=True)
    if only_heads or only_hairs:  # 2026-12-10 lane P1: a filtered run keeps its own file
        (OUT / "hair_table_filtered.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
        return
    (OUT / f"hair_table{'_legacy' if legacy else ''}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ the four close-up sheets
def hip_belt():
    return item("hip_belt", "girdle", "walnut brown", "leather")


def sheet_cases():
    """sheet -> [(body key, worn-set builder, label)]; three figures each."""
    def worn(fem, **kw):
        w = plain(fem)
        for slot, (g, dye, fab, params) in kw.items():
            w[slot] = item(g, slot, dye, fab, params)
        return w

    def helm(g):
        return dict(head_under=("arming_cap", "natural ecru", "linen", None), head=(g, "murrey", "fine wool", None),
                    body=("hauberk", None, "mail", {"len": "knee", "sleeve": "tight"}))

    return {
        "sheet_a_helms": [("man", worn(False, **helm("bascinet")), "bascinet"),
                          ("man_cropped", worn(False, **helm("kettle_hat")), "kettle hat"),
                          ("man", worn(False, **helm("great_helm")), "great helm")],
        "sheet_b_hats": [("man_cropped", worn(False, head=("bycocket", "murrey", "fine wool", None)), "bycocket"),
                         ("woman", worn(True, head=("soroka", "bleached linen", "linen", None)), "soroka"),
                         ("man", worn(False, head=("mitre", "bleached linen", "silk", None)), "mitre")],
        "sheet_c_hips": [("man", worn(False, girdle=("hip_belt", "walnut brown", "leather", None),
                                      blade=("rondel_dagger", None, "steel", None), neck=("thor_hammer", "black cord", "linen", None),
                                      hanging=("chatelaine_keys", "black cord", "linen", None)), "rondel + hammer + keys"),
                         ("man_cropped", worn(False, girdle=("baldric", "walnut brown", "leather", None),
                                              blade=("seax", None, "steel", None), neck=("holy_medallion", "black cord", "linen", None),
                                              hanging=("pilgrim_badge", "black cord", "linen", None)), "baldric + seax + medallion + badge"),
                         ("woman", worn(True, girdle=("hip_belt", "walnut brown", "leather", None),
                                        blade=("eating_knife", None, "steel", None), neck=("slavic_lunnitsa", "black cord", "linen", None),
                                        hanging=("paternoster", "black cord", "linen", None),
                                        over=("lunar_mantlet", "woad blue", "wool", {"len": "waist"})), "mantlet + knife + lunnitsa + paternoster")],
        "sheet_d_aprons": [("man", worn(False, girdle=("waist_belt", "walnut brown", "leather", None),
                                        over=("work_apron", "undyed fawn", "linen", {"len": "knee"})), "work apron"),
                           ("woman", worn(True, over=("linen_apron", "bleached linen", "linen", {"len": "calf"})), "linen apron"),
                           ("heaviest", worn(True, body=("rubakha", "woad blue", "linen", {"len": "ankle"}),
                                             over=("poneva", "madder red", "wool", {"len": "calf"})), "poneva")],
        # 2026-12-10 lane P1: the hats (the fur hat in a fox-fur brim; the cap of estate in crimson velvet)
        "sheet_p1a": [("child", worn(False, head=("felt_cap", "russet", "russet", None)), "felt cap (child)"),
                      ("man", worn(False, head=("doctors_cap", "raven black", "fine wool", None)), "doctor's cap"),
                      ("woman", worn(True, head=("pilgrim_hat", "sheep grey", "wool", None)), "pilgrim hat")],
        "sheet_p1b": [("man_cropped", worn(False, head=("beaver_hat", None, "fur", None)), "beaver hat"),
                      ("woman", dict(worn(True, head=("fur_hat", "woad blue", "wool", None)),
                                     head=dict(item("fur_hat", "head", "woad blue", "wool"), trim="fox fur")), "fur hat"),
                      ("man", worn(False, head=("cap_of_estate", "crimson", "velvet", None)), "cap of estate")],
        # 2026-12-10 lane P2: the soft head coverings, the crespine, the mail coif alone and under each helm
        "sheet_p2a": [("woman", worn(True, head=("kerchief", "unbleached linen", "linen", None)), "kerchief"),  # 2026-12-10 lane P2
                      ("woman", worn(True, head=("khimar", "woad blue", "wool", None)), "khimar"),  # 2026-12-10 lane P2
                      ("woman", worn(True, head=("goffered_veil", "bleached linen", "linen", None)), "goffered veil")],  # 2026-12-10 lane P2
        "sheet_p2b": [("woman", worn(True, head=("boqta", "madder red", "silk", None)), "boqta"),  # 2026-12-10 lane P2
                      ("woman", worn(True, head=("jewelled_crespine", "deep green", "silk", None)), "jewelled crespine"),  # 2026-12-10 lane P2
                      ("child", worn(False, head=("kerchief", "unbleached linen", "linen", None)), "kerchief, child")],  # 2026-12-10 lane P2
        "sheet_p2c": [("man", worn(False, head_under=("mail_coif", "undyed grey", "mail", None),  # 2026-12-10 lane P2
                                   body=("hauberk", None, "mail", {"len": "knee", "sleeve": "tight"})), "mail coif"),  # 2026-12-10 lane P2
                      ("man_cropped", worn(False, head_under=("mail_coif", "undyed grey", "mail", None),  # 2026-12-10 lane P2
                                           head=("kettle_hat", "murrey", "fine wool", None),  # 2026-12-10 lane P2
                                           body=("hauberk", None, "mail", {"len": "knee", "sleeve": "tight"})), "kettle hat over mail coif"),  # 2026-12-10 lane P2
                      ("man", worn(False, head_under=("mail_coif", "undyed grey", "mail", None),  # 2026-12-10 lane P2
                                   head=("bascinet", "murrey", "fine wool", None),  # 2026-12-10 lane P2
                                   body=("hauberk", None, "mail", {"len": "knee", "sleeve": "tight"})), "bascinet over mail coif")],  # 2026-12-10 lane P2
        "sheet_p2d": [("man", worn(False, head_under=("mail_coif", "undyed grey", "mail", None),  # 2026-12-10 lane P2
                                   head=("great_helm", "murrey", "fine wool", None),  # 2026-12-10 lane P2
                                   body=("hauberk", None, "mail", {"len": "knee", "sleeve": "tight"})), "great helm over mail coif"),  # 2026-12-10 lane P2
                      ("heaviest", worn(True, head=("khimar", "undyed fawn", "linen", None)), "khimar, heaviest"),  # 2026-12-10 lane P2
                      ("heaviest", worn(True, head=("goffered_veil", "bleached linen", "silk", None)), "goffered veil, heaviest")],  # 2026-12-10 lane P2
        "sheet_p4": p4_sheet(),  # 2026-12-10 lane P4
        # 2026-12-10 lane H1: the five new hair styles bare, then under a covering
        "sheet_h1": [
            ("woman", worn(True), "chignon", _hx("chignon", "long", "straight")),
            ("woman", worn(True), "face plaits", _hx("face_plaits", "long", "wavy")),
            ("child", worn(True), "half-up, a girl of 13", dict(_hx("half_up", "shoulder", "wavy"), **_GIRL_X)),
            ("woman", worn(True), "Norse knot", _hx("norse_knot", "waist", "straight", religion_id="rel_norse")),
            ("man", worn(False), "loose to the collar", _hx("collar_loose", "collar", "straight")),
            ("heaviest", worn(True), "loose to the shoulder, wavy", _hx("collar_loose", "shoulder", "wavy"))],
        "sheet_h1_covered": [
            ("woman", worn(True, head=("straw_hat", "undyed fawn", "straw", None)), "chignon, straw hat",
             _hx("chignon", "long", "straight")),
            ("woman", worn(True, head=("fillet", "bleached linen", "linen", {"barbette": "with"})),
             "face plaits, barbette", _hx("face_plaits", "long", "straight")),
            ("child", worn(True, head=("straw_hat", "undyed fawn", "straw", None)), "half-up, straw hat",
             dict(_hx("half_up", "shoulder", "straight"), **_GIRL_X)),
            ("woman", worn(True, head=("chaperon", "madder red", "wool", None)), "Norse knot, hood thrown back",
             _hx("norse_knot", "long", "wavy", religion_id="rel_norse")),
            ("man", worn(False, head=("bycocket", "murrey", "fine wool", None)), "collar hair, bycocket",
             _hx("collar_loose", "collar", "straight"))],
        # 2026-12-10 lane H2: the men's hair (SHEET_SOUL gives each figure its style, length, faith)
        "sheet_h2": [("man_cropped", worn(False), "fringe crop"),
                     ("man", worn(False), "queue"),
                     ("man", worn(False), "kegul"),
                     ("man", worn(False), "forelock"),
                     ("man", worn(False, head=("kippah", "woad blue", "wool", None)), "sidelocks + kippah"),
                     ("man_cropped", worn(False, head=("bycocket", "murrey", "fine wool", None)), "queue + bycocket"),
                     ("man", worn(False, head=("chaperon", "madder red", "wool", None)), "forelock + hood back")],
    }


def p4_sheet():
    """2026-12-10 lane P4: the four fancy torso pieces, worn as the game would. The child is the
    snapshot's boy (130 cm): the buttoned gown is the same piece on a well-born girl's body."""
    o = P4_OUTFITS
    girl = plain(True)
    girl["body"] = _p4("buttoned_gown", "body", "royal purple", "silk", {"neckline": "high", "sleeve": "tippet"},
                       "gilt buttons")
    girl["girdle"] = _p4("girdle", "girdle", "weld yellow", "silk")
    return [("man", p4_worn(o[0], False), "pigeon pourpoint"),
            ("woman", p4_worn(o[0], True), "buttoned gown"),
            ("heaviest", p4_worn(o[1], True), "trained gown over kirtle, mantle"),
            ("man", p4_worn(o[1], False), "dagged houppelande over pourpoint"),
            ("child", girl, "buttoned gown with tippets (child)"),
            ("man_cropped", p4_worn(o[2], False), "dagged houppelande, knee")]


def _hx(style, plen, tex, **kw):
    """lane H1: a sheet case's overrides -- the chosen style at a length and texture."""
    return dict(phys={"hair_style": style, "hair_length": plen, "hair_texture": tex}, **kw)


_GIRL_X = dict(gender="Female", age=13)   # lane H1: the child's body as a girl of 13


# 2026-12-10 lane H2: per-figure soul overrides of a sheet ((sheet, index) -> {key: value}; physique merged)
_PH = lambda st, ln, tx="straight": {"hair_style": st, "hair_length": ln, "hair_texture": tx}  # 2026-12-10 lane H2
SHEET_SOUL = {  # 2026-12-10 lane H2
    ("sheet_h2", 0): {"physique": _PH("fringe_crop", "cropped")},
    ("sheet_h2", 1): {"physique": _PH("queue", "long", "wavy")},
    ("sheet_h2", 2): {"physique": _PH("kegul", "long"), "religion_id": "rel_tengri"},
    ("sheet_h2", 3): {"physique": dict(_PH("forelock", "long"), facial_hair="moustache"), "religion_id": "rel_slavic"},
    ("sheet_h2", 4): {"physique": _PH("sidelocks", "collar", "tightly-curled"), "religion_id": "rel_jewish"},
    ("sheet_h2", 5): {"physique": _PH("queue", "shoulder")},
    ("sheet_h2", 6): {"physique": _PH("forelock", "shoulder", "wavy"), "religion_id": "rel_slavic"},
}
# 2026-12-10 lane P5: legs and hanging things, one sheet per piece (three figures each)
_sheet_cases_before_p5 = sheet_cases


def sheet_cases():
    d = _sheet_cases_before_p5()

    def worn(fem, **kw):
        w = plain(fem)
        for slot, (g, dye, fab, params) in kw.items():
            w[slot] = item(g, slot, dye, fab, params)
        return w

    short = ("doublet", "woad blue", "wool", {"len": "hip", "sleeve": "tight"})
    belt = ("hip_belt", "walnut brown", "leather", None)
    boots = ("riding_boots", "walnut brown", "leather", {"len": "calf"})
    d["sheet_p5a_trousers"] = [
        ("man", worn(False, body=short, girdle=belt, legs=("sirwal", "bleached linen", "linen", None)), "sirwal"),
        ("child", worn(False, body=short, girdle=belt, feet=boots, legs=("porty", "unbleached linen", "linen", None)), "porty, boots"),
        ("heaviest", worn(False, body=short, girdle=belt, legs=("norse_trousers", "undyed fawn", "wool", None)), "norse trousers")]
    d["sheet_p5b_wraps"] = [
        ("man", worn(False, body=short, girdle=belt, legs=("leg_wraps", "russet", "russet", None)), "leg wraps"),
        ("man_cropped", worn(False, body=("cote", "tawny", "wool", {"len": "knee", "sleeve": "tight"}), girdle=belt,
                             feet=boots, legs=("leg_wraps", "undyed fawn", "wool", None)), "leg wraps, boots"),
        ("woman", worn(True, legs=("sirwal", "madder red", "linen", None)), "sirwal under a kirtle")]
    d["sheet_p5c_penner"] = [
        ("man", worn(False, body=short, girdle=belt, blade=("arming_sword", None, "steel", None),
                     purse=("leather_pouch", "walnut brown", "leather", None),
                     hanging=("penner", None, "leather", None)), "penner + sword + pouch"),
        ("woman", worn(True, girdle=("girdle", "murrey", "silk", None), blade=("eating_knife", None, "steel", None),
                       hanging=("penner", None, "leather", None)), "penner + knife"),
        ("heaviest", worn(False, girdle=belt, blade=("seax", None, "steel", None),
                          purse=("leather_pouch", "walnut brown", "leather", None),
                          hanging=("penner", None, "leather", None)), "penner + seax + pouch")]
    d["sheet_p5d_horn"] = [
        ("man", worn(False, body=short, girdle=("baldric", "walnut brown", "leather", None),
                     blade=("rondel_dagger", None, "steel", None), purse=("leather_pouch", "walnut brown", "leather", None),
                     hanging=("hunting_horn", None, "leather", None), feet=boots), "horn + baldric + dagger + pouch"),
        ("man_cropped", worn(False, body=short, girdle=belt, blade=("arming_sword", None, "steel", None),
                             hanging=("hunting_horn", None, "leather", None),
                             legs=("norse_trousers", "undyed fawn", "wool", None)), "horn + sword"),
        ("heaviest", worn(False, girdle=belt, outer=("mantle", "woad blue", "wool", {"len": "calf"}),
                          hanging=("hunting_horn", None, "leather", None)), "horn under a mantle")]
    return d


def run_sheets():
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    sb = snaps_by_prefix()
    souls = {s["cid"]: s for s in json.loads((dg.GB / "souls.json").read_text(encoding="utf-8"))}
    only = sys.argv[sys.argv.index("--sheet") + 1].split(",") if "--sheet" in sys.argv else None
    for sheet, cases in sheet_cases().items():
        if only and sheet not in only:
            continue
        folder = dg.GB / sheet
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir()
        shutil.copy2(dg.GB / "poses.json", folder / "poses.json")
        manifest = []
        for i, case in enumerate(cases):
            bname, worn, label = case[:3]
            hx = case[3] if len(case) > 3 else {}      # 2026-12-10 lane H1: phys / age / gender / religion_id
            bs = sb[bname]
            w = {}
            for slot, inst in worn.items():
                inst = dict(inst)
                if inst.get("dye") is None:
                    inst.pop("dye", None)
                w[slot] = inst
            snap = make_snap(bs, w, hx.get("phys"), hx.get("age"), name=label, station="commoner")
            for k in ("gender", "religion_id"):  # 2026-12-10 lane H1
                if k in hx:
                    snap[k] = hx[k]
            for k, v in SHEET_SOUL.get((sheet, i), {}).items():  # 2026-12-10 lane H2: a hair case's sheet
                snap[k] = dict(snap[k], **v) if k == "physique" else v
            alias = f"{bs['cid']}_{sheet[6]}{i}"
            out_glb = folder / f"dressed_{alias}.glb"
            r, s2, counts, parts = dress(snap, bodies, neutral, out_glb)
            e = dict(souls[bs["cid"]])
            e.update(cid=alias, name=label, category=f"c{i}")
            e["dressed_glb"] = f"{sheet}/dressed_{alias}.glb"
            manifest.append(e)
            print(sheet, i, label, counts["total_triangles"], "t", flush=True)
        (folder / "souls.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print("sheets in", dg.GB)


# ------------------------------------------------------------------ 2026-12-10 lane P3: torso
# the jack, the short cloak, the long gown, the robe of estate (+ its ermine cape). Outfits 12.. of
# `coverage` (each a worn set over plain(); "--outfits 12,13,14,15,16" runs only these), placed
# against their own landmarks, and two close-up sheets (sheet_P3: jack and cloak; sheet_P3b: gown, robe).
P3 = ["jack", "short_cloak", "long_gown", "robe_of_estate", "ermine_cape"]
NEW_IDS = NEW_IDS + P3
_ROBE = ("robe_of_estate", "murrey", "velvet", None, "ermine")
P3_OUTFITS = [
    {"p3": {"armour": ("jack", "undyed fawn", "fustian", {"fitting": "close"}),
            "girdle": ("hip_belt", "walnut brown", "leather", None)}},
    {"p3": {"armour": ("jack", "woad blue", "linen", {"fitting": "loose"}),
            "outer": ("short_cloak", "russet", "wool", None),
            "girdle": ("baldric", "walnut brown", "leather", None), "blade": ("arming_sword", None, "steel", None)}},
    {"p3": {"body": ("long_gown", "raven black", "fine wool", {"sleeve": "wide", "fitting": "close"}, "budge"),
            "girdle": ("waist_belt", "walnut brown", "leather", None)}},
    {"p3": {"body": ("long_gown", "murrey", "wool", {"sleeve": "tight", "fitting": "loose"}),
            "outer": _ROBE, "neck": ("chain", None, "gold", None), "head": ("liripipe_hood", "raven black", "wool", None)}},
    {"p3": {"body": ("cote", "tawny", "wool", {"len": "knee", "sleeve": "wide"}),
            "outer": ("short_cloak", "sanguine", "fine wool", None, "coney fur"),
            "head": ("liripipe_hood", "woad blue", "wool", None)}},
]


def _p3_inst(slot, spec):
    g, dye, fab, params = spec[:4]
    inst = item(g, slot, dye, fab, params)
    if dye is None:
        inst.pop("dye")
    if len(spec) > 4:
        inst["trim"] = spec[4]
    return inst


_outfits_p0 = outfits
_worn_for_p0 = worn_for
_placement_p0 = placement


def outfits():
    return _outfits_p0() + P3_OUTFITS


def worn_for(o, fem):
    if "p3" not in o:
        return _worn_for_p0(o, fem)
    w = plain(fem)
    for slot, spec in o["p3"].items():
        w[slot] = _p3_inst(slot, spec)
    return w


def placement(piece, P, lm):
    if piece not in P3:
        return _placement_p0(piece, P, lm)
    y0, y1 = P[:, 1].min(), P[:, 1].max()
    cm = lambda v: round(float(v) * 100, 1)
    lo, hi = {"jack": (lm["hip"] - 0.28, lm["neck"] + 0.08), "short_cloak": (lm["hip"] - 0.15, lm["neck"] + 0.12),
              "long_gown": (lm["ankle"] - 0.08, lm["neck"] + 0.10), "robe_of_estate": (-0.001, lm["neck"] + 0.12),
              "ermine_cape": (lm["hip"] - 0.05, lm["neck"] + 0.12)}[piece]
    box = f"y {cm(y0)}..{cm(y1)} x {cm(P[:, 0].min())}..{cm(P[:, 0].max())} z {cm(P[:, 2].min())}..{cm(P[:, 2].max())}"
    return bool(y0 >= lo - 1e-6 and y1 <= hi + 1e-6), f"{box}  [want y {cm(lo)}..{cm(hi)}]"


_sheet_cases_p0 = sheet_cases


def sheet_cases():
    d = _sheet_cases_p0()

    def w(fem, **kw):
        out = plain(fem)
        for slot, spec in kw.items():
            out[slot] = _p3_inst(slot, spec)
        return out
    d["sheet_P3"] = [
        ("man", w(False, armour=("jack", "undyed fawn", "fustian", {"fitting": "close"}),
                  girdle=("hip_belt", "walnut brown", "leather", None)), "jack (close) over a cote"),
        ("woman", w(True, armour=("jack", "woad blue", "linen", {"fitting": "loose"})), "jack (loose) over a kirtle"),
        ("man_cropped", w(False, outer=("short_cloak", "russet", "wool", None),
                          girdle=("baldric", "walnut brown", "leather", None), blade=("arming_sword", None, "steel", None),
                          head=("liripipe_hood", "woad blue", "wool", None)), "short cloak, baldric + sword, hood"),
        ("heaviest", w(True, outer=("short_cloak", "sanguine", "fine wool", None, "coney fur"),
                       girdle=("waist_belt", "walnut brown", "leather", None)), "short cloak (coney) on the heaviest"),
    ]
    d["sheet_P3b"] = [
        ("man", w(False, body=("long_gown", "raven black", "fine wool", {"sleeve": "wide", "fitting": "close"}, "budge"),
                  girdle=("waist_belt", "walnut brown", "leather", None)), "long gown wide, belted"),
        ("man_cropped", w(False, body=("long_gown", "murrey", "wool", {"sleeve": "tight", "fitting": "loose"})),
         "long gown tight, loose"),
        ("man", w(False, body=("long_gown", "raven black", "fine wool", {"sleeve": "tight", "fitting": "close"}),
                  outer=_ROBE, neck=("chain", None, "gold", None)), "robe of estate + chain"),
        ("woman", w(True, outer=("robe_of_estate", "azure", "cloth-of-gold", None, "miniver"),
                    head=("veil", "bleached linen", "linen", None)), "robe of estate, veil"),
    ]
    return d


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "coverage"
    if mode == "coverage":
        run_coverage()
    elif mode == "sheets":
        run_sheets()
    elif mode == "table":
        run_table("--legacy" in sys.argv)
    else:
        raise SystemExit(__doc__)


