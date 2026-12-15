"""wardrobe_variety_probe — the wardrobe variety epic (2026-12-10): 29 new garments, six of them
fancy pieces sold only in shops, and the hair way (every style a length allows, a faith's own).

Pure: it rolls synthetic souls and reads the catalogue, the shelves, the commission list, the
3D garment map and the hair adapter. It opens no world (run_probes gives it a copy anyway):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wardrobe_variety_probe

  W1  a SHOP_ONLY piece is never rolled onto anyone (worn, wardrobe), and every new everyday
      garment does turn up on someone
  W2  every SHOP_ONLY piece is on a shop's shelf or a Mercer's showpieces, can be cut to measure,
      and costs its SHOP_ONLY multiple of the same cut in the same cloth
  W3  every station a new garment names has at least one of its fabrics within that station's
      sumptuary cap (the jewelled crespine once named merchants it could never be sold to)
  W4  every catalogue garment has a 3D mapping (gamemap/garment_map.MAP)
  W5  the hair: every style the adapter offers has its wardrobe words and a carved module; the
      four faith styles are offered to their own faith only
  W1c a rolled mail coif stays under a helm; W6d a stamped pick holds as the hair grows
  W6  an UNSTAMPED sheet (every soul of a world made before this epic) keeps the old rolled hair
      state; a stamped sheet spreads over the styles; physique stamps every new sheet
  W7  a convert keeps an ordinary style: the pick under a faith with no style of its own is the
      pick under any other, or that faith's own style
  W8  an identical twin re-locked to its anchor keeps its OWN chosen style and its own cut
  W9  a faith change drops the soul's cached figure key (religion.follow -> body_bake.invalidate)
  W10 the tall or jewelled head pieces clash with a circlet; a child's tunic is not on an adult's
      ready-made shelf
"""
import collections
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import body_bake               # noqa: E402
from db import clothes_shop            # noqa: E402
from db import commissions             # noqa: E402
from db import dressing                # noqa: E402
from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_values as OV     # noqa: E402
from db import physique as P           # noqa: E402
from db import religion                # noqa: E402
from db import trade_catalog as tc     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


EVERYDAY = ["long_gown", "buttoned_gown", "boys_tunic", "jack", "short_cloak", "mail_coif",
            "kerchief", "felt_cap", "pilgrim_hat", "beaver_hat", "doctors_cap", "goffered_veil",
            "khimar", "fur_hat", "boqta", "leg_wraps", "sirwal", "porty", "norse_trousers",
            "slavic_boots", "studded_belt", "penner", "hunting_horn"]
FANCY = ["pigeon_pourpoint", "trained_gown", "dagged_houppelande", "robe_of_estate",
         "cap_of_estate", "jewelled_crespine"]
FAITH_STYLES = {"norse_knot": "rel_norse", "kegul": "rel_tengri", "forelock": "rel_slavic",
                "sidelocks": "rel_jewish"}
NEW_STYLES = ["chignon", "face_plaits", "half_up", "norse_knot", "collar_loose", "fringe_crop",
              "queue", "kegul", "forelock", "sidelocks"]
OLD_STATES = {"infant", "tonsure", "shorn", "cropped", "rolled_bob", "long_loose", "braids_coiled"}

check("setup: the catalogue holds every new garment and SHOP_ONLY names the six fancy ones",
      all(g in OC.CATALOGUE for g in EVERYDAY + FANCY) and set(OC.SHOP_ONLY) == set(FANCY),
      str(sorted(set(OC.SHOP_ONLY) ^ set(FANCY))))

# ---------------------------------------------------------------------------
# W1 rolls
# ---------------------------------------------------------------------------
print("\n--- W1 rolls ---")
faiths = [None, "rel_catholic", "rel_sunni", "rel_slavic", "rel_norse", "rel_tengri", "rel_jewish"]
roles = [[], ["Clerk"], ["Physician"], ["Steward"], ["Huntsman"], ["Soldier"], ["Merchant"]]
seen, shop_rolled = collections.Counter(), []
coif_helm = 0
for i in range(4200):
    soul = {"id": f"wv{i}", "gender": "Male" if i % 2 else "Female", "age": (8, 14, 25, 40, 62)[i % 5],
            "roles": roles[i % 7], "is_noble": i % 6 == 0, "title_tiers": [], "royal": i % 97 == 0,
            "religion_id": faiths[(i // 2) % 7], "visible_traits": [], "homeless": False}
    worn = OV.roll_worn(soul)
    if (worn.get("head") or {}).get("g") in ("kettle_hat", "bascinet", "great_helm") \
            and (worn.get("head_under") or {}).get("g") == "mail_coif":
        coif_helm += 1
    for inst in list(worn.values()) + list(OV.roll_wardrobe(soul, worn=worn)):
        if inst["g"] in OC.SHOP_ONLY:
            shop_rolled.append((soul["id"], inst["g"]))
        seen[inst["g"]] += 1
check("W1a: no shop-only piece is rolled onto anyone (4200 souls, worn and wardrobe)",
      not shop_rolled, str(shop_rolled[:5]))
missing = [g for g in EVERYDAY if not seen[g]]
check("W1b: every new everyday garment turns up on someone", not missing, str(missing))
check("W1c: a rolled mail coif stays on under a helm (not swapped for an arming cap)", coif_helm > 0,
      str(coif_helm))

# ---------------------------------------------------------------------------
# W2 shops, commissions, price
# ---------------------------------------------------------------------------
print("\n--- W2 shops ---")
on_shelf = set()
for spec in tc.SHOP_GARMENT_SHELVES.values():
    on_shelf |= set(spec.get("pool") or ()) | set(spec.get("showpiece_pool") or ())
check("W2a: every fancy piece is in some shop's pool or showpieces",
      set(FANCY) <= on_shelf, str(sorted(set(FANCY) - on_shelf)))
shown = set()
for week in range(300):
    for subcat in ("Tailor", "Mercer"):
        for it in clothes_shop.roll_shelf(f"wv_shop_{subcat}", subcat, week) or ():
            shown.add(it["inst"]["g"])
check("W2b: every fancy piece actually comes onto a shelf within 300 weeks",
      set(FANCY) <= shown, str(sorted(set(FANCY) - shown)))
kinds = set(commissions.cloth_kinds())
check("W2c: every fancy piece can be cut to measure", set(FANCY) <= kinds, str(sorted(set(FANCY) - kinds)))
bad_price = []
for g in FANCY:
    e = OC.CATALOGUE[g]
    inst = {"g": g, "slot": e["slot"], "fabric": e["fabrics"][0], "pattern": "plain"}
    fancy = OV.price(inst)
    saved = OC.SHOP_ONLY
    OC.SHOP_ONLY = {}
    try:
        plain = OV.price(inst)
    finally:
        OC.SHOP_ONLY = saved
    if fancy != plain * saved[g] or saved[g] < 2:
        bad_price.append((g, fancy, plain, saved[g]))
check("W2d: a fancy piece costs its SHOP_ONLY multiple (at least twice) of the same cut", not bad_price,
      str(bad_price))

# ---------------------------------------------------------------------------
# W3 sumptuary
# ---------------------------------------------------------------------------
print("\n--- W3 sumptuary ---")
unsellable = []
for g in EVERYDAY + FANCY:
    e = OC.CATALOGUE[g]
    for st in e["stations"]:
        cap = OC.SUMPTUARY[st]["fabric"]
        if not any(OC.FABRICS.get(f, {"tier": 0})["tier"] <= cap for f in e["fabrics"]):
            unsellable.append((g, st))
check("W3: every station a new garment names may wear one of its fabrics", not unsellable, str(unsellable))

# ---------------------------------------------------------------------------
# W4 the 3D map
# ---------------------------------------------------------------------------
print("\n--- W4 the 3D map ---")
AD = body_bake._adapter()
check("setup: the hair adapter imports", AD is not None)
GM = getattr(AD, "GM", None)
unmapped = [g for g in OC.CATALOGUE if GM is None or g not in GM.MAP]
check("W4: every catalogue garment has a 3D mapping", not unmapped, str(unmapped[:8]))

# ---------------------------------------------------------------------------
# W5..W7 the hair
# ---------------------------------------------------------------------------
print("\n--- W5 the hair styles ---")
who = AD._hair_who()
offered = sorted({s for v in AD.HAIR_LEN_STYLES.values() for s in v})
no_words = [s for s in offered if s not in dressing.HAIR_STYLE_WORDS]
check("W5a: every style the adapter offers has its wardrobe words", not no_words, str(no_words))
no_module = [s for s in NEW_STYLES if s not in who]
check("W5b: every new style has its carved module (garments/hair_<style>.py)", not no_module, str(no_module))
wrong_faith = [(s, who.get(s, (None, None))[1]) for s, rid in FAITH_STYLES.items()
               if who.get(s, (None, None))[1] != (rid,)]
check("W5c: the four faith styles name their faith (FAITHS)", not wrong_faith, str(wrong_faith))
leak = []
for s, rid in FAITH_STYLES.items():
    sex = "Female" if who.get(s, ("all",))[0] == "women" else "Male"
    for plen in ("collar", "shoulder", "long"):
        for faith in faiths:
            snap = {"cid": f"wf_{s}_{plen}", "gender": sex, "age": 30, "religion_id": faith,
                    "physique": {"hair_length": plen}}
            got = s in AD.hair_styles_for(snap)
            if got and faith != rid:
                leak.append((s, plen, faith))
check("W5d: a faith's own style is never offered outside that faith", not leak, str(leak[:6]))
own_ok = all(any(s in AD.hair_styles_for({"cid": "w", "gender": "Female" if who.get(s, ("all",))[0] == "women"
                                          else "Male", "age": 30, "religion_id": rid,
                                          "physique": {"hair_length": plen}})
                 for plen in ("cropped", "collar", "shoulder", "long"))
             for s, rid in FAITH_STYLES.items())
check("W5e: ... and is offered to its own faith at some length", own_ok)

print("\n--- W6 the hair way ---")
sheet = P.roll_physique("wv_new_sheet", "Female", 30, [])
check("W6a: physique stamps the hair way on a new sheet", sheet.get(P.HAIR_WAY_KEY) == P.HAIR_WAY == 2,
      str(sheet.get(P.HAIR_WAY_KEY)))
old_bad, spread = [], collections.Counter()
for i in range(600):
    sex = "Male" if i % 2 else "Female"
    plen = ("cropped", "collar", "shoulder", "long", "waist")[i % 5]
    base = {"cid": f"wh{i}", "gender": sex, "age": 30, "religion_id": faiths[i % 7]}
    st = AD.hair_state(dict(base, physique={"hair_length": plen}), "commoner")
    if st not in OLD_STATES:
        old_bad.append((i, plen, st))
    spread[AD.hair_state(dict(base, physique={"hair_length": plen, "hair_way": 2}), "commoner")] += 1
check("W6b: an unstamped sheet (a world made before this epic) keeps the old rolled hair", not old_bad,
      str(old_bad[:5]))
check("W6c: stamped sheets spread over at least 12 styles, new ones among them",
      len(spread) >= 12 and any(s in spread for s in NEW_STYLES), str(spread.most_common()))

same_len = AD.HAIR_LEN_STYLES.get("long") == AD.HAIR_LEN_STYLES.get("waist")
regrow = []
for i in range(400):
    base = {"cid": f"wg{i}", "gender": "Male" if i % 2 else "Female", "age": 30, "religion_id": faiths[i % 7]}
    a, b = (AD.hair_state(dict(base, physique={"hair_length": ln, "hair_way": 2}), "commoner")
            for ln in ("long", "waist"))
    if a != b:
        regrow.append((i, a, b))
check("W6d: a stamped soul keeps its pick as its hair grows from long to waist (the same styles offered)",
      same_len and not regrow, f"same lists {same_len}; {regrow[:4]}")

print("\n--- W7 a convert's hair ---")
moved = []
for i in range(400):
    sex = "Male" if i % 2 else "Female"
    plen = ("collar", "shoulder", "long", "waist")[i % 4]
    phys = {"hair_length": plen, "hair_way": 2}
    before = AD.hair_state({"cid": f"wc{i}", "gender": sex, "age": 30, "religion_id": "rel_catholic",
                            "physique": phys}, "commoner")
    for rid in ("rel_norse", "rel_tengri", "rel_slavic", "rel_jewish", "rel_sunni"):
        after = AD.hair_state({"cid": f"wc{i}", "gender": sex, "age": 30, "religion_id": rid,
                               "physique": phys}, "commoner")
        if after != before and who.get(after, (None, None))[1] != (rid,):
            moved.append((i, plen, rid, before, after))
check("W7: a convert keeps an ordinary style, or takes the new faith's own", not moved, str(moved[:4]))

# ---------------------------------------------------------------------------
# W8 twins
# ---------------------------------------------------------------------------
print("\n--- W8 twins ---")
anchor = P.roll_physique("wv_twin_a", "Female", 30, [])
anchor.update(hair_style="plaits", hair_natural="long", hair_length="collar")
foll = P.roll_physique("wv_twin_b", "Female", 30, [])
foll["hair_style"] = "chignon"
P.lock_to_anchor(foll, anchor, "wv_twin_a")
check("W8a: a re-locked twin keeps its own chosen style", foll.get("hair_style") == "chignon",
      str(foll.get("hair_style")))
check("W8b: ... and the anchor's cut does not reach it: it has the shared natural length, uncut",
      foll.get("hair_length") == "long" and "hair_natural" not in foll,
      f"{foll.get('hair_length')} {foll.get('hair_natural')}")
foll2 = P.roll_physique("wv_twin_c", "Female", 30, [])
foll2.update(hair_natural="waist", hair_length="shoulder", hair_grow_month=7)
uncut = {k: v for k, v in anchor.items() if k not in ("hair_natural", "hair_style")}
uncut["hair_length"] = "waist"
P.lock_to_anchor(foll2, uncut, "wv_twin_a")
check("W8c: a cut twin keeps its own cut and its regrowth clock",
      foll2.get("hair_length") == "shoulder" and foll2.get("hair_natural") == "waist"
      and foll2.get("hair_grow_month") == 7 and "hair_style" not in foll2,
      f"{foll2.get('hair_length')} {foll2.get('hair_natural')} {foll2.get('hair_style')}")

# ---------------------------------------------------------------------------
# W9 a faith change re-keys the figure
# ---------------------------------------------------------------------------
print("\n--- W9 faith change ---")


class _NullConn:
    def execute(self, *_a, **_k):
        return None


dropped = []
real = body_bake.invalidate
body_bake.invalidate = lambda cid: dropped.append(cid)
try:
    religion.follow(_NullConn(), "wv_convert", "rel_norse")
finally:
    body_bake.invalidate = real
check("W9: religion.follow drops the soul's cached figure key", dropped == ["wv_convert"], str(dropped))

# ---------------------------------------------------------------------------
# W10 small rules
# ---------------------------------------------------------------------------
print("\n--- W10 ---")
check("W10a: boqta, the cap of estate and the jewelled crespine clash with a circlet",
      {"boqta", "cap_of_estate", "jewelled_crespine"} <= OC.CIRCLET_CLASH)
adult_shelf_child = [(sub, g) for sub, spec in tc.SHOP_GARMENT_SHELVES.items()
                     for g in (spec.get("pool") or ()) if "adult" not in OC.CATALOGUE[g]["ages"]]
check("W10b: no child-only garment is on a ready-made shelf (rolled as an adult's cut)",
      not adult_shelf_child, str(adult_shelf_child))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
