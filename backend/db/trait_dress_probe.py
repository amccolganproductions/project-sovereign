"""Trait dress — a soul's visible traits weight what they own and wear, as
VALUES (user, 2026-09-28; outfit_catalogue.TRAIT_DRESS).

Pure roller statistics over thousands of synthetic souls per trait, each
PAIRED with the same soul (same id, same dice) with no traits — the baseline:

T1  Lustful women own and wear low necklines far more often than baseline
T2  Chaste women almost always wear a veil or wimple, and high necklines
T3  Humble's mean trim tier is below baseline, Arrogant's above
T4  Zealous own devotional pieces far more often
T5  a Lunatic's worn set misses or mismatches a piece — rarely, never never
T6  sumptuary is NEVER exceeded for any trait (commoners never get tier-3
    cloth, even Arrogant), nor the filters, nor the wardrobe's size
T7  determinism; a soul with no dress trait rolls exactly as with none
T8  describe_outfit stays within 250 characters with necklines, reads clean,
    and says the neckline in the approved words only
T9  the painter no longer appends the old trait accent
T10 no child or youth is ever rolled a low neckline, whatever their traits
T11 THE CUT SHOWS (lustful cut, 2026-09-29): every adult Lustful soul, every
    faith and station, wears a low neckline (a woman) or a close fitting ON
    THE TORSO GARMENT A VIEWER SEES — never a chemise's low neck hidden under
    a rubakha — and the attire sentence and the composed portrait prompt say
    it on that garment
T12 the FITTING has a base rate for every adult (2026-09-29, was trait-only):
    women close:loose about 1:7, men about 1:11, Chaste x0.1, children and
    youths never close; it is drawn from a stream of its own, so drawing it
    moves no other field of any roll; the catalogue audit — every adult daily
    torso garment that is not worn open can carry the cut; loose is unsaid and
    a loose layer is dropped from a long sentence like any other; the BASE rate
    stops at an office's garment (habit, cassock, lunar gown ...) and at body
    armour — never close with no trait, still leaned by Lustful (T12l-r)
T13 THE RATES a neutral soul shows (no dress trait): the seen torso garment
    has a low neck or a close fit in 12-25% of women and 6-12% of men; Lustful
    stays 100%; Chaste women stay under 5%
T14 FAITH ESSENTIALS ARE NOT ALWAYS WORN (2026-09-29): a faith's essential
    garment (rubakha, kyrtill, deel, thobe, the faith's sash and shoes) is worn
    about 60% of the time, a general one otherwise; an office garment is still
    always worn; the coin is its own stream (outfit:faithmix) and touches no
    other; every essential slot stays filled; a soul whose faith has no
    essential garment of its own rolls byte-for-byte as the code before this
    change did (a golden digest, fitting aside)
T15 A LUSTFUL WOMAN'S NECK SHOWS (wg-tweaks T5, 2026-09-29): every lay Lustful
    adult woman's seen torso garment is said "low-necked" (no rubakha, kyrtill
    or deel with no low neck when a general gown offers one; no tabard or other
    closed neckless over-layer; a close-fitted gown still cut low); a Lustful
    nun keeps her habit; every other soul — Lustful men included — rolls
    byte-for-byte as before (a golden digest, fitting included)
Also printed (and lightly checked): Lustful men, Greedy, Eccentric, Shy.

Pure — opens no world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe trait_dress_probe
    backend\\.venv\\Scripts\\python.exe backend\\db\\trait_dress_probe.py --print-golden
"""
import hashlib
import json
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_values as OV  # noqa: E402
from db import outfit_store  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


FAITHS = ("rel_catholic", "rel_orthodox", "rel_sunni", "rel_jewish", "rel_norse",
          "rel_tengri", "rel_cathar", "rel_slavic", "rel_matriarchal", None)
STATION_SOULS = {
    "commoner": {"roles": ["Resident", "Farmer"]},
    "servant": {"roles": ["Resident", "Chambermaid"]},
    "merchant": {"roles": ["Resident", "Merchant"]},
    "officer": {"roles": ["Resident", "Steward"]},
    "martial": {"roles": ["Resident", "Guard Sergeant"]},
    "clergy": {"roles": ["Resident", "Priest"]},
    "noble": {"roles": ["Resident", "Courtier"], "is_noble": True},
    "royal": {"roles": ["Ruler", "King"], "is_noble": True, "title_tiers": ["King"]},
}
LAY = ("commoner", "servant", "merchant", "officer", "noble", "royal")
N = 2500


def soul(i, station, gender, age, faith="rel_catholic", traits=(), tag="td"):
    base = STATION_SOULS[station]
    return {"id": f"{tag}_{station}_{i}", "gender": gender, "age": age,
            "roles": list(base["roles"]), "is_noble": base.get("is_noble", False),
            "title_tiers": list(base.get("title_tiers", [])),
            "religion_id": faith, "visible_traits": list(traits)}


def roll(s):
    worn = OV.roll_worn(s)
    return worn, OV.roll_wardrobe(s, worn=worn)


def paired(make, traits, n=N):
    """[(base_worn, base_wd, trait_worn, trait_wd, soul)] over n souls."""
    out = []
    for i in range(n):
        s = make(i)
        bw, bwd = roll(dict(s, visible_traits=[]))
        t = dict(s, visible_traits=list(traits))
        tw, twd = roll(t)
        out.append((bw, bwd, tw, twd, t))
    return out


def frac(xs):
    xs = list(xs)
    return sum(1 for x in xs if x) / max(1, len(xs))


def neck(inst):
    return (inst.get("params") or {}).get("neckline")


def woman(rng, i, stations=LAY, faith="rand"):
    st = stations[i % len(stations)]
    f = rng.choice(FAITHS) if faith == "rand" else faith
    return soul(i, st, "Female", rng.randint(18, 60), faith=f)


# ---------------------------------------------------------------------------

def t1_lustful():
    rng = random.Random(11)
    rows = paired(lambda i: woman(rng, i), ["Lustful"])
    wear_b = frac(any(neck(x) == "low" for x in bw.values()) for bw, _, _, _, _ in rows)
    wear_t = frac(any(neck(x) == "low" for x in tw.values()) for _, _, tw, _, _ in rows)
    own_b = frac(any(neck(x) == "low" for x in bwd) for _, bwd, _, _, _ in rows)
    own_t = frac(any(neck(x) == "low" for x in twd) for _, _, _, twd, _ in rows)
    check("T1a Lustful women WEAR low necklines far more often than baseline",
          wear_t >= 0.5 and wear_t >= 2.5 * wear_b,
          f"worn low neckline: baseline {wear_b:.1%} -> Lustful {wear_t:.1%}")
    def low_share(wds):
        ns = [neck(x) for wd in wds for x in wd if neck(x)]
        return sum(1 for v in ns if v == "low") / max(1, len(ns))
    sh_b = low_share(r[1] for r in rows)
    sh_t = low_share(r[3] for r in rows)
    check("T1b ... and OWN them far more often",
          sh_t >= 0.6 and sh_t >= 2.5 * sh_b and own_t > own_b,
          f"low share of owned necklines: baseline {sh_b:.1%} -> Lustful {sh_t:.1%}; "
          f"owns at least one: {own_b:.1%} -> {own_t:.1%}")
    said_b = frac("low-necked" in OV.describe_outfit(bw) for bw, *_ in rows)
    said_t = frac("low-necked" in OV.describe_outfit(tw) for _, _, tw, _, _ in rows)
    check("T1i ... and the derived sentence says so (text == canvas)",
          said_t >= 2 * said_b and said_t >= 0.3,
          f"'low-necked' in describe_outfit: baseline {said_b:.1%} -> Lustful {said_t:.1%}")
    nob = [r for r in rows if OV.stations_of(r[4])[0] in ("noble", "royal")]
    sl_b = frac((bw.get("over") or {}).get("g") == "surcoat_sideless" for bw, *_ in nob)
    sl_t = frac((tw.get("over") or {}).get("g") == "surcoat_sideless" for _, _, tw, _, _ in nob)
    check("T1c Lustful noblewomen wear the sideless surcoat more often",
          sl_t > 1.5 * sl_b, f"baseline {sl_b:.1%} -> Lustful {sl_t:.1%}")
    ct_b = frac((bw.get("body") or {}).get("g") == "cotehardie" for bw, *_ in rows)
    ct_t = frac((tw.get("body") or {}).get("g") == "cotehardie" for _, _, tw, _, _ in rows)
    check("T1d ... and the close-fitted cotehardie", ct_t > ct_b,
          f"baseline {ct_b:.1%} -> Lustful {ct_t:.1%}")

    def bright(worn):
        ds = [x.get("dye") for x in worn.values() if x.get("dye")]
        return sum(1 for d in ds if d in OV._FAMILY["bright"]) / max(1, len(ds))
    br_b = sum(bright(bw) for bw, *_ in rows) / len(rows)
    br_t = sum(bright(tw) for _, _, tw, _, _ in rows) / len(rows)
    check("T1e Lustful souls wear brighter (dyed) colours", br_t > br_b + 0.05,
          f"bright share of worn dyes: baseline {br_b:.1%} -> Lustful {br_t:.1%}")
    # Men: short body garments, joined hose.
    rngm = random.Random(12)
    men = paired(lambda i: soul(i, LAY[i % len(LAY)], "Male", rngm.randint(18, 60),
                                faith=rngm.choice(FAITHS), tag="tdm"), ["Lustful"])
    hip = lambda w: ((w.get("body") or {}).get("params") or {}).get("len") in ("hip", "waist")
    hip_b = frac(hip(bw) for bw, *_ in men)
    hip_t = frac(hip(tw) for _, _, tw, _, _ in men)
    jh_b = frac((bw.get("legs") or {}).get("g") == "joined_hose" for bw, *_ in men)
    jh_t = frac((tw.get("legs") or {}).get("g") == "joined_hose" for _, _, tw, _, _ in men)
    check("T1f Lustful men wear short (hip/waist) body garments more often",
          hip_t > 1.5 * hip_b, f"baseline {hip_b:.1%} -> Lustful {hip_t:.1%}")
    check("T1g ... and joined hose", jh_t > 1.5 * jh_b,
          f"baseline {jh_b:.1%} -> Lustful {jh_t:.1%}")
    no_neck_men = all(neck(x) is None for _, _, tw, twd, _ in men
                      for x in list(tw.values()) + twd)
    check("T1h a man's garment never carries a neckline", no_neck_men)


def t2_chaste():
    rng = random.Random(21)
    rows = paired(lambda i: woman(rng, i), ["Chaste"])
    veiled = lambda w: any((w.get(s) or {}).get("g") in OC.VEILS for s in ("head", "head_under"))
    v_b = frac(veiled(bw) for bw, *_ in rows)
    v_t = frac(veiled(tw) for _, _, tw, _, _ in rows)
    check("T2a Chaste women almost always wear a veil or wimple",
          v_t >= 0.97, f"baseline {v_b:.1%} -> Chaste {v_t:.1%}")

    def neck_share(worns, value):
        ns = [neck(x) for w in worns for x in w.values() if neck(x)]
        return sum(1 for v in ns if v == value) / max(1, len(ns))
    hi_b = neck_share([r[0] for r in rows], "high")
    hi_t = neck_share([r[2] for r in rows], "high")
    lo_t = neck_share([r[2] for r in rows], "low")
    check("T2b ... and high necklines", hi_t >= 0.6 and hi_t >= 3 * hi_b,
          f"high share of worn necklines: baseline {hi_b:.1%} -> Chaste {hi_t:.1%} "
          f"(low {lo_t:.1%})")
    full = lambda w: ((w.get("body") or {}).get("params") or {}).get("len") in ("ankle", "floor")
    f_b = frac(full(bw) for bw, *_ in rows)
    f_t = frac(full(tw) for _, _, tw, _, _ in rows)
    check("T2c ... full lengths", f_t >= f_b, f"baseline {f_b:.1%} -> Chaste {f_t:.1%}")
    # A youth (no wimple yet) is veiled too; a nun keeps her habit.
    rngy = random.Random(22)
    youths = [OV.roll_worn(soul(i, "commoner", "Female", rngy.randint(13, 15),
                                traits=["Chaste"], tag="tdy")) for i in range(400)]
    check("T2d a Chaste youth is veiled", frac(veiled(w) for w in youths) >= 0.97)
    nun = soul(0, "clergy", "Female", 40, traits=["Chaste"], tag="tdnun")
    nun["roles"] = ["Resident", "Nun"]
    nw = OV.roll_worn(nun)
    check("T2e a Chaste nun: her habit, veiled", (nw.get("body") or {}).get("g") == "nun_habit"
          and veiled(nw), OV.describe_outfit(nw))


def _tiers(wds):
    tr = [OV.instance_tiers(x)["trim"] for wd in wds for x in wd]
    fb = [OV.instance_tiers(x)["fabric"] for wd in wds for x in wd
          if x.get("fabric") in OC.FABRICS]
    return sum(tr) / max(1, len(tr)), sum(fb) / max(1, len(fb))


def t3_humble_arrogant():
    rng = random.Random(31)
    mk = lambda i: soul(i, LAY[i % len(LAY)], rng.choice(("Male", "Female")),
                        rng.randint(18, 60), faith=rng.choice(FAITHS), tag="tdh")
    base_souls = [mk(i) for i in range(N)]
    res = {}
    for label, traits in (("baseline", []), ("Humble", ["Humble"]),
                          ("Arrogant", ["Arrogant"]), ("Ambitious", ["Ambitious"]),
                          ("Greedy", ["Greedy"])):
        wds = [roll(dict(s, visible_traits=traits))[1] for s in base_souls]
        res[label] = _tiers(wds)
    print("     mean (trim tier, fabric tier) over every owned garment: "
          + ", ".join(f"{k} ({v[0]:.3f}, {v[1]:.3f})" for k, v in res.items()))
    check("T3a Humble's mean trim tier is below baseline",
          res["Humble"][0] < res["baseline"][0] * 0.8,
          f"{res['baseline'][0]:.3f} -> {res['Humble'][0]:.3f}")
    check("T3b Arrogant's mean trim tier is above baseline",
          res["Arrogant"][0] > res["baseline"][0] * 1.2,
          f"{res['baseline'][0]:.3f} -> {res['Arrogant'][0]:.3f}")
    check("T3c Humble wears plainer cloth, Arrogant and Ambitious richer",
          res["Humble"][1] < res["baseline"][1] < min(res["Arrogant"][1], res["Ambitious"][1]),
          str({k: round(v[1], 3) for k, v in res.items()}))
    check("T3d Greedy's trim is the richest of all",
          res["Greedy"][0] > res["baseline"][0] * 1.2,
          f"{res['baseline'][0]:.3f} -> {res['Greedy'][0]:.3f}")


def t4_zealous():
    rng = random.Random(41)
    faiths = ("rel_catholic", "rel_orthodox", "rel_norse", "rel_tengri")
    rows = paired(lambda i: soul(i, LAY[i % len(LAY)], rng.choice(("Male", "Female")),
                                 rng.randint(18, 60), faith=rng.choice(faiths), tag="tdz"),
                  ["Zealous"])
    dev = set(OC.DEVOTIONAL)
    o_b = frac(any(x["g"] in dev for x in bwd) for _, bwd, _, _, _ in rows)
    o_t = frac(any(x["g"] in dev for x in twd) for _, _, _, twd, _ in rows)
    w_t = frac(any(x["g"] in dev for x in tw.values()) for _, _, tw, _, _ in rows)
    check("T4 Zealous own devotional pieces far more often",
          o_t >= 0.6 and o_t >= 2.5 * o_b,
          f"owns one: baseline {o_b:.1%} -> Zealous {o_t:.1%} (wears one {w_t:.1%})")


def t5_lunatic():
    rng = random.Random(51)
    rows = paired(lambda i: soul(i, LAY[i % len(LAY)], rng.choice(("Male", "Female")),
                                 rng.randint(18, 60), faith=rng.choice(FAITHS), tag="tdl"),
                  ["Lunatic"], n=4000)
    changed = [(bw, tw, s) for bw, _, tw, _, s in rows if bw != tw]
    f = len(changed) / len(rows)
    check("T5a a Lunatic's worn set misses or mismatches a piece, rarely",
          0.03 <= f <= 0.25, f"{f:.1%} of Lunatic souls ({len(changed)}/{len(rows)})")
    missing = sum(1 for bw, tw, _ in changed if set(tw) < set(bw))
    wrong = sum(1 for bw, tw, _ in changed
                if any(x["g"] in OC.LAPSE_WRONG for x in tw.values()))
    print(f"     lapses: {missing} missing a piece, {wrong} wearing one from the wrong place")
    check("T5b ... both kinds occur", missing > 0 and wrong > 0)
    only = all(set(tw) <= set(bw) | set(OC.LAPSE_WRONG.values())
               and sum(1 for k in set(bw) | set(tw) if bw.get(k) != tw.get(k)) == 1
               for bw, tw, _ in changed)
    check("T5c a lapse touches exactly one piece and nothing else moves", only)
    fits = all(OV.eligible(x["g"], OV._context(s)) and len(tw) <= max(OV.wardrobe_size(s), len(bw))
               for bw, tw, s in changed for x in tw.values())
    check("T5d a lapse stays within the filters and the wardrobe", fits)


def _law_ok(inst, stations):
    caps = OV.garment_caps(inst["g"], stations)
    t = OV.instance_tiers(inst)
    g = OC.CATALOGUE[inst["g"]]
    for axis in ("fabric", "dye", "trim"):
        if t[axis] > caps[axis]:
            return False, f"{inst['g']} {axis} {t[axis]} > {caps[axis]}"
    if t["pattern"] > caps["pattern"] and \
            any(OV._pat_tier(p) <= caps["pattern"] for p in g["patterns"]):
        return False, f"{inst['g']} pattern {t['pattern']} > {caps['pattern']}"
    return True, ""


def t6_law():
    rng = random.Random(61)
    all_dress = list(OC.TRAIT_DRESS)
    bad, misfit, over, n = [], [], [], 0
    for trait in all_dress + ["ALL"]:
        traits = [t for t in all_dress if t not in ("Humble", "Chaste")] \
            if trait == "ALL" else [trait]
        for i in range(700):
            st = list(STATION_SOULS)[i % len(STATION_SOULS)]
            s = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                     faith=rng.choice(FAITHS), traits=traits, tag=f"tdlaw{trait}")
            if st == "clergy":
                s["roles"] = ["Resident", rng.choice(["Priest", "Monk", "Nun", "Abbot"])]
            if rng.random() < 0.05:
                s["homeless"] = True
            primary, stations = OV.stations_of(s)
            ctx = OV._context(s)
            worn, wd = roll(s)
            n += 1
            for inst in wd:
                ok, why = _law_ok(inst, stations)
                if not ok:
                    bad.append((trait, why))
                if not OV.eligible(inst["g"], ctx):
                    misfit.append((trait, inst["g"]))
            cap = OC.HOMELESS_SIZE[1] if s.get("homeless") else max(OV.wardrobe_size(s), len(worn))
            if len(wd) > cap or len(worn) > max(OV.wardrobe_size(s), len(worn)):
                over.append((trait, len(wd), cap))
    check("T6a no trait ever breaches the sumptuary law", not bad,
          f"{len(bad)} breaches e.g. {bad[:3]} over {n} souls")
    check("T6b ... nor the sex / age / faith / role filters", not misfit, str(misfit[:3]))
    check("T6c ... nor the wardrobe's size", not over, str(over[:3]))
    # The headline: commoners, even Arrogant (and Greedy and Ambitious),
    # never own tier-3 cloth or anything over their law.
    top = {"fabric": 0, "dye": 0, "trim": 0}
    for i in range(2000):
        s = soul(i, "commoner", rng.choice(("Male", "Female")), rng.randint(16, 70),
                 faith=rng.choice(FAITHS), traits=["Arrogant", "Ambitious", "Greedy"],
                 tag="tdcom")
        for inst in roll(s)[1]:
            t = OV.instance_tiers(inst)
            for k in top:
                top[k] = max(top[k], t[k])
    law = OC.SUMPTUARY["commoner"]
    check("T6d an Arrogant commoner never owns tier-3 cloth (2000 rolls)",
          top["fabric"] < 3 and all(top[k] <= law[k] for k in top), str(top))


def t7_determinism():
    s = soul(1, "noble", "Female", 30, traits=["Lustful", "Greedy", "Eccentric", "Lunatic"],
             tag="tddet")
    a, b = roll(s), roll(dict(s))
    check("T7a a trait soul rolls the same worn set and wardrobe twice", a == b)
    c = roll(dict(s, visible_traits=list(reversed(s["visible_traits"]))))
    check("T7b the order of the traits does not matter", a == c)
    rng = random.Random(71)
    same = 0
    for i in range(1000):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        base = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                    faith=rng.choice(FAITHS), tag="tdneu")
        plain = roll(base)
        other = roll(dict(base, visible_traits=["Brave", "Calm", "Honest", "Genius",
                                                 "Possessed", "Heretic"]))
        same += plain == other
    check("T7c a soul with no dress trait rolls exactly as a soul with none",
          same == 1000, f"{same}/1000")
    p = OV.dress_profile(["Arrogant", "Ambitious", "Humble"], "m", "adult")
    check("T7d biases combine (Arrogant + Ambitious + Humble = +1) and clamp",
          p["fabric"] == 1 and OV.dress_profile(["Arrogant", "Ambitious", "Greedy"],
                                                  "m", "adult")["trim"] == 2)
    check("T7e Lustful does nothing below the adult band",
          OV.dress_profile(["Lustful"], "f", "youth") is None)


def t8_words():
    rng = random.Random(81)
    long_, ugly, words = [], [], set()
    all_dress = list(OC.TRAIT_DRESS)
    for i in range(4000):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        traits = rng.sample(all_dress, rng.randint(0, 3))
        if "Lustful" in traits and "Chaste" in traits:
            traits.remove("Chaste")
        s = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                 faith=rng.choice(FAITHS), traits=traits, tag="tdw")
        d = OV.describe_outfit(OV.roll_worn(s))
        if len(d) > OV.DESCRIBE_MAX:
            long_.append(len(d))
        if "  " in d or ",," in d or " ." in d or not d[0].isupper() or not d.endswith("."):
            ugly.append(d)
        for w in d.replace(",", " ").split():
            if w.endswith("-necked"):
                words.add(w)
    check("T8a 4000 trait souls' describes all fit 250 characters", not long_, str(long_[:3]))
    check("T8b ... and read clean", not ugly, str(ugly[:2]))
    check("T8c the neckline is said only as high-necked / low-necked (round unsaid)",
          words and words <= {"high-necked", "low-necked"}, str(sorted(words)))
    fitw = set()
    for i in range(1500):
        s = soul(i, LAY[i % len(LAY)], rng.choice(("Male", "Female")), rng.randint(16, 70),
                 faith=rng.choice(FAITHS), traits=["Lustful"], tag="tdwf")
        d = OV.describe_outfit(OV.roll_worn(s))
        fitw |= {w for w in d.replace(",", " ").split()
                 if w.endswith("-fitted") or w.startswith("loose")}
        if len(d) > OV.DESCRIBE_MAX:
            long_.append(len(d))
    check("T8g the fitting is said only as close-fitted (loose unsaid), within 250",
          fitw == {"close-fitted"} and not long_, f"{sorted(fitw)} {long_[:3]}")
    both = {"g": "kirtle", "slot": "body", "fabric": "wool", "pattern": "plain",
            "dye": "woad blue", "params": {"neckline": "low", "len": "floor",
                                           "fitting": "close"}}
    ph2 = OV.garment_phrase(both, detail=True)
    check("T8h neckline and fitting lead together",
          ph2 == "low-necked, close-fitted floor-length woad blue wool kirtle"
          and OV.garment_phrase(both) == "woad blue wool kirtle", ph2)
    inst = {"g": "kirtle", "slot": "body", "fabric": "wool", "pattern": "plain",
            "dye": "woad blue", "params": {"neckline": "low", "len": "floor"}}
    ph = OV.garment_phrase(inst, detail=True)
    check("T8d the neckline leads the garment like a length word",
          ph == "low-necked floor-length woad blue wool kirtle", ph)
    rnd = dict(inst, params={"neckline": "round", "len": "floor"})
    check("T8e a round neckline goes unsaid",
          OV.garment_phrase(rnd, detail=True) == "floor-length woad blue wool kirtle")
    check("T8f the short name (an ItemNode's) never says the neckline",
          OV.garment_phrase(inst) == "woad blue wool kirtle")


def t9_painter():
    check("T9a the old trait accent is gone from outfit_store",
          not any(hasattr(outfit_store, n) for n in
                  ("TRAIT_ACCENTS", "trait_accent", "trait_accent_of", "apply_trait_accent")))
    src = open(os.path.join(_HERE, "portrait.py"), encoding="utf-8").read()
    check("T9b portrait.py never calls apply_trait_accent",
          "apply_trait_accent(" not in src and "trait_accent_of(" not in src)
    from db import portrait
    clothing = "A crimson silk cotehardie with tight sleeves, worn with a pair of stockings."
    rec = {"id": "td_paint", "name": "Aldith", "gender": "Female",
           "roles": ["Resident", "Courtier"], "is_noble": True, "physique": None,
           "visible_traits": ["Lustful"], "clothing": clothing}
    text = portrait.compose(rec, 30, []).to_text()
    check("T9c the painter paints the derived sentence, no accent appended",
          "crimson silk cotehardie with tight sleeves, worn with a pair of stockings" in text
          and "neckline cut low" not in text and "fitted close" not in text)
    # The curated fallback (no clothing yet) rolls the same values as wear().
    rec2 = dict(rec, clothing="", age=30)
    want = OV.describe_outfit(OV.roll_worn({"id": "td_paint", "gender": "Female", "age": 30,
                                             "roles": ["Resident", "Courtier"],
                                             "is_noble": True, "title_tiers": [],
                                             "royal": False, "religion_id": None,
                                             "visible_traits": ["Lustful"]}))
    check("T9d the painter's fallback garb carries the traits (== the roll)",
          portrait.outfit_sentence(rec2) == want, want)


def t10_young():
    rng = random.Random(101)
    low = close = 0
    kid_fits = set()
    for i in range(3000):
        # Lustful and not: the fitting is now a base param, so every child is
        # rolled one (loose, the only value a child may take).
        s = soul(i, LAY[i % len(LAY)], ("Female", "Male")[i % 2 if i >= 2000 else 0],
                 rng.randint(3, 15), faith=rng.choice(FAITHS),
                 traits=["Lustful", "Arrogant"] if i % 2 else [], tag="tdyg")
        worn, wd = roll(s)
        low += sum(1 for x in list(worn.values()) + wd if neck(x) == "low")
        close += sum(1 for x in list(worn.values()) + wd
                     if (x.get("params") or {}).get("fitting") == "close")
        kid_fits |= {(x.get("params") or {}).get("fitting")
                     for x in list(worn.values()) + wd} - {None}
    check("T10 no child or youth is ever rolled a low neckline or a close fitting",
          low == 0 and close == 0 and kid_fits <= {"loose"},
          f"{low} low, {close} close found; fittings seen {sorted(kid_fits)}")


# The torso garment a viewer sees, by the probe's OWN reading (independent of
# OV.visible_torso, which it then checks): the outermost layer that is not a
# cloak, an apron, a shawl, a wrap skirt, an open robe or a scapular strip.
_SHOWS_UNDER = {"mantle", "travel_cloak", "fur_mantle", "mourning_cloak", "cope",
                "linen_apron", "work_apron", "apron_dress", "poneva", "lunar_mantlet",
                "jubba", "tallit", "scapular",
                "short_cloak", "robe_of_estate"}     # wardrobe variety 2026-12-10: both open at the front
_TORSO = ("outer", "over", "armour", "body", "shirt")
CLERGY_ROLES = ["Priest", "Monk", "Nun", "Abbot", "Priestess", "Perfecta", "Kam",
                "Rabbi", "High Priestess", "Udagan"]


def _seen(worn):
    present = [s for s in _TORSO if s in worn]
    for s in present:
        if worn[s]["g"] not in _SHOWS_UNDER:
            return s
    return present[-1] if present else None


def _segment(text, inst):
    """The garment's own phrase in the sentence's torso chain, or None."""
    noun = OC.CATALOGUE[inst["g"]]["noun"].lower()
    torso = text.rstrip(".").split(", worn with ")[0]
    return next((seg for seg in torso.split(" over ") if noun in seg.lower()), None)


def t11_cut_shows():
    from db import portrait
    rng = random.Random(111)
    stations = list(STATION_SOULS)
    for gender in ("Female", "Male"):
        sex = gender[0].lower()
        words = ("low-necked", "close-fitted") if sex == "f" else ("close-fitted",)
        n = vals = said = painted = agree = 0
        misses = []
        for i in range(480):               # 8 stations x 10 faiths x 6
            st = stations[i % len(stations)]
            faith = FAITHS[(i // len(stations)) % len(FAITHS)]
            s = soul(i, st, gender, rng.randint(16, 65), faith=faith,
                     traits=["Lustful"], tag=f"tdcut{sex}")
            if st == "clergy":
                s["roles"] = ["Resident", rng.choice(CLERGY_ROLES)]
            if rng.random() < 0.04:
                s["homeless"] = True
            worn = OV.roll_worn(s)
            slot = _seen(worn)
            n += 1
            agree += slot == OV.visible_torso(worn)
            if slot is None:
                misses.append((st, faith, "no torso"))
                continue
            inst = worn[slot]
            p = inst.get("params") or {}
            ok = (sex == "f" and p.get("neckline") == "low") or p.get("fitting") == "close"
            vals += ok
            text = OV.describe_outfit(worn)
            seg = _segment(text, inst)
            s_ok = bool(seg) and any(w in seg for w in words)
            said += s_ok
            rec = {"id": s["id"], "name": "Aldith", "gender": gender, "roles": s["roles"],
                   "is_noble": s["is_noble"], "physique": None,
                   "visible_traits": ["Lustful"], "clothing": text}
            prompt = portrait.compose(rec, s["age"], []).to_text().lower()
            # The painter says the fit in its own words (portrait.paintable_garb).
            painted += s_ok and portrait.paintable_garb(seg).lower() in prompt
            if not (ok and s_ok):
                misses.append((st, faith, inst["g"], p, text))
        label = "women" if sex == "f" else "men"
        check(f"T11a every adult Lustful {'woman' if sex == 'f' else 'man'}'s SEEN torso "
              f"garment carries the cut", vals == n,
              f"{vals}/{n}; e.g. {misses[:2]}")
        check(f"T11b ... the attire sentence says it on that garment ({label})",
              said >= 0.98 * n, f"{said}/{n} = {said / n:.1%}")
        check(f"T11c ... and so does the composed portrait prompt ({label})",
              painted >= 0.98 * n, f"{painted}/{n} = {painted / n:.1%}")
        check(f"T11d OV.visible_torso agrees with the probe's reading ({label})",
              agree == n, f"{agree}/{n}")
    # The report's own case: a Slavic noblewoman's rubakha (the faith's
    # essential body garment, no neckline of its own) over a low chemise.
    # Since wg-tweaks T5 a Lustful adult woman is not put in a garment with no
    # low neck when a general one offers it — so no rubakha, and what shows
    # is low-necked.
    rub = soul(0, "noble", "Female", 19, faith="rel_slavic", traits=["Lustful"],
               tag="tdelf")
    rubs = bad = 0
    for i in range(60):
        w = OV.roll_worn(dict(rub, id=f"tdelf_{i}"))
        rubs += (w.get("body") or {}).get("g") == "rubakha"
        vt = OV.visible_torso(w)
        bad += vt is None or "low-necked" not in \
            (_segment(OV.describe_outfit(w), w[vt]) or "")
    check("T11e a Lustful Slavic noblewoman is never in the rubakha (no low neck), and "
          "what shows is low-necked (60)", rubs == 0 and bad == 0,
          f"{rubs} rubakhas, {bad} not low-necked")


def _fit_of(x):
    return (x.get("params") or {}).get("fitting")


def _strip_fit(x):
    """A roll with every fitting taken off (and a params dict it leaves empty
    dropped) — what the roll would be had the fitting never been drawn."""
    if isinstance(x, dict):
        out = {k: _strip_fit(v) for k, v in x.items()
               if not (k == "fitting" and isinstance(v, str))}
        if out.get("params") == {}:
            out.pop("params")
        return out
    if isinstance(x, (list, tuple)):
        return [_strip_fit(v) for v in x]
    return x


def _fit_shares(gender, traits, n=2500):
    """Close share of the fitting-bearing garments an adult owns, and of the
    SPARES among them (the wardrobe's own fit stream), over n adult souls."""
    rng = random.Random(f"fs{gender}{traits}")
    tot = close = s_tot = s_close = 0
    for i in range(n):
        s = soul(i, LAY[i % len(LAY)], gender, rng.randint(18, 60),
                 faith=rng.choice(FAITHS), traits=traits, tag=f"tdfs{gender[0]}")
        worn, wd = roll(s)
        worn_ids = {x["item_id"] for x in worn.values()}
        for x in wd:
            f = _fit_of(x)
            if f is None:
                continue
            tot += 1
            close += f == "close"
            if x["item_id"] not in worn_ids:
                s_tot += 1
                s_close += f == "close"
    return close / max(1, tot), s_close / max(1, s_tot), tot


def _rolls_without_fitting(souls):
    """The same souls rolled with the fitting struck out of the CATALOGUE —
    so the fit stream is never drawn at all."""
    saved = {}
    for gid, g in OC.CATALOGUE.items():
        if "fitting" in g["params"]:
            saved[gid] = g["params"]
            g["params"] = {k: v for k, v in g["params"].items() if k != "fitting"}
    try:
        return [roll(s) for s in souls]
    finally:
        for gid, p in saved.items():
            OC.CATALOGUE[gid]["params"] = p


def t12_fitting():
    from db import dressing
    cw, sw, nw = _fit_shares("Female", [])
    cm, sm, nm = _fit_shares("Male", [])
    check("T12a a neutral adult draws the fitting at its BASE rate: close is about 1 in 8 "
          "of a woman's garments, 1 in 12 of a man's",
          0.10 <= cw <= 0.15 and 0.06 <= cm <= 0.11,
          f"women {cw:.1%} of {nw}, men {cm:.1%} of {nm}")
    check("T12b ... the spares draw it the same way (the wardrobe's own fit stream)",
          0.09 <= sw <= 0.16 and 0.05 <= sm <= 0.12,
          f"spares: women {sw:.1%}, men {sm:.1%}")
    cwc, _, _ = _fit_shares("Female", ["Chaste"])
    cmc, _, _ = _fit_shares("Male", ["Chaste"])
    check("T12c Chaste weighs a close cut down (x0.1) for either sex",
          cwc <= 0.25 * cw and cmc <= 0.25 * cm,
          f"women {cw:.1%} -> {cwc:.1%}, men {cm:.1%} -> {cmc:.1%}")
    lw, _, _ = _fit_shares("Female", ["Lustful"])
    lm, _, _ = _fit_shares("Male", ["Lustful"])
    lust = OC.TRAIT_DRESS["Lustful"]
    check("T12d Lustful keeps its weights (they now multiply the base rate) and still "
          "leans close",
          lust["f"]["params"]["fitting"] == {"close": 2.0}
          and lust["m"]["params"]["fitting"] == {"close": 6.0} and lust["show_cut"]
          and lw > 1.4 * cw and lm > 2.5 * cm,
          f"close share of owned garments: women {cw:.1%} -> {lw:.1%}, men {cm:.1%} -> {lm:.1%}")
    # Stream isolation: the fitting moves NO other field of any soul's roll. The
    # same souls, rolled with the fitting struck out of the catalogue, must
    # equal their real roll with the fitting taken off (a Lustful adult aside:
    # show_cut reads the fitting).
    rng = random.Random(122)
    others = [t for t in OC.TRAIT_DRESS if t != "Lustful"]
    souls = []
    for i in range(500):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        s = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                 faith=rng.choice(FAITHS), traits=rng.sample(others, rng.randint(0, 3)),
                 tag="tdiso")
        if st == "clergy":
            s["roles"] = ["Resident", rng.choice(["Priest", "Monk", "Nun", "Abbot"])]
        souls.append(s)
    real = [_strip_fit(list(roll(s))) for s in souls]
    bare = [_strip_fit(list(r)) for r in _rolls_without_fitting(souls)]
    moved = [s["id"] for s, a, b in zip(souls, real, bare) if a != b]
    check("T12e drawing the fitting moves no other field: 500 souls roll the same worn set "
          "and wardrobe with the fitting struck out of the catalogue", not moved,
          f"{len(moved)} moved, e.g. {moved[:3]}")
    # The chain-drop guard: a CLOSE (or low-necked) layer is kept in a long
    # sentence, a loose one is dropped like a layer with no fitting always was.
    def gar(g, slot, **params):
        inst = {"g": g, "slot": slot, "fabric": "wool", "pattern": "plain"}
        if OC.CATALOGUE[g]["dyeable"]:
            inst["dye"] = "woad blue"
        if params:
            inst["params"] = params
        return inst
    def chain_text(over):
        worn = {"outer": gar("mantle", "outer"), "over": over,
                "armour": gar("breastplate", "armour"), "body": gar("doublet", "body")}
        return OV._compose(worn, OV.NECK_LEVEL, 0, 3)
    tab = OC.CATALOGUE["tabard"]["noun"]
    mantle = OC.CATALOGUE["mantle"]["noun"]
    t_loose = chain_text(gar("tabard", "over", fitting="loose"))
    t_none = chain_text(gar("tabard", "over"))
    t_close = chain_text(gar("tabard", "over", fitting="close"))
    check("T12f a loose layer is dropped from a long chain (the cloak stays), exactly as "
          "one with no fitting always was",
          tab not in t_loose and mantle in t_loose and t_loose == t_none,
          f"{t_loose!r} / {t_none!r}")
    check("T12g ... a close-fitted layer is kept, the cloak over it goes first",
          tab in t_close and mantle not in t_close and "close-fitted" in t_close, t_close)
    # Loose is unsaid, in the sentence and on the wardrobe card.
    loose = gar("kirtle", "body", fitting="loose", len="floor")
    close = gar("kirtle", "body", fitting="close", len="floor")
    check("T12h loose is never said: the sentence, the phrase and the wardrobe card",
          "loose" not in OV.garment_phrase(loose, detail=True)
          and "loose" not in OV.describe_outfit({"body": loose})
          and dressing.card(loose)["cut"] == ["floor-length"]
          and dressing.card(close)["cut"] == ["close-fitted", "floor-length"],
          f"{dressing.card(loose)['cut']} {dressing.card(close)['cut']}")
    # The catalogue audit: every torso garment an adult may wear on an
    # ordinary day, that is not worn open, can carry the cut — a fitting, or
    # for a woman's garment a neckline; and no open garment carries a fitting.
    gaps, open_fit = [], []
    for gid, g in OC.CATALOGUE.items():
        if g["slot"] not in ("body", "over", "outer", "armour") or "adult" not in g["ages"]:
            continue
        if gid in OV.OCCASION or gid == "arba_kanfot":
            continue
        if gid in OC.OPEN_FRONT:
            if "fitting" in g["params"]:
                open_fit.append(gid)
            continue
        if "close" not in g["params"].get("fitting", ()):
            gaps.append(gid)
    check("T12i every adult daily torso garment that is not worn open can be close-fitted",
          not gaps, str(gaps))
    check("T12j no garment worn open carries a fitting", not open_fit, str(open_fit))
    check("T12k the fitting is adult-only (close), sex-weighted, and on a stream of its own",
          "fitting" in OC.OWN_STREAM_PARAMS and "close" in OC.ADULT_ONLY_PARAMS["fitting"]
          and set(OC.PARAM_BASE_WEIGHTS_SEX["fitting"]) == {"f", "m"}
          and not hasattr(OC, "TRAIT_ONLY_PARAMS"))


def _seen_cut(worn, sex):
    """Does the torso garment a viewer sees (this probe's own reading) show a
    low neck (a woman's) or a close fit? None when nothing is worn on the torso."""
    slot = _seen(worn)
    if slot is None:
        return None
    p = worn[slot].get("params") or {}
    return (sex == "f" and p.get("neckline") == "low") or p.get("fitting") == "close"


# ---------------------------------------------------------------------------
# T12l-T12r  the fitting's BASE rate stops at an office and at a harness
# (2026-09-29): nuns were written close-fitted 11-15% of the time with no dress
# trait, monks and priests 6-13%, a mail hauberk 7-12%. A garment that belongs
# to an office (CATALOGUE roles) or is body armour takes no base rate; only a
# trait that leans to close (Lustful) can cut it so, and a Lustful soul's cut
# still always SHOWS (show_cut).
# ---------------------------------------------------------------------------

# (label, station, gender, faith, role) — adults, 400 each.
OFFICE_GROUPS = (
    ("nun", "clergy", "Female", "rel_catholic", "Nun"),
    ("monk", "clergy", "Male", "rel_catholic", "Monk"),
    ("Catholic priest", "clergy", "Male", "rel_catholic", "Priest"),
    ("Orthodox priest", "clergy", "Male", "rel_orthodox", "Priest"),
    ("Cathar perfecta", "clergy", "Female", "rel_cathar", "Perfecta"),
    ("matriarchal priestess", "clergy", "Female", "rel_matriarchal", "Priestess"),
    ("armoured man", "martial", "Male", "rel_catholic", "Guard Sergeant"),
    ("armoured woman", "martial", "Female", "rel_catholic", "Guard Sergeant"),
)


def _office_souls(group, traits, n=400):
    """n adult souls of the group (the armoured groups: souls who WEAR armour)
    with their worn set and wardrobe; yields (soul, worn, wardrobe)."""
    label, st, gender, faith, role = group
    armoured = st == "martial"
    got = i = 0
    while got < n and i < 20 * n:
        s = soul(i, st, gender, 20 + (i * 7) % 40, faith=faith, traits=traits,
                 tag=f"tdof{label[:5]}{gender[0]}")
        s["roles"] = ["Resident", role]
        i += 1
        worn, wd = roll(s)
        if armoured and "armour" not in worn:
            continue
        got += 1
        yield s, worn, wd


def _is_exempt_garment(x, armoured):
    g = OC.CATALOGUE[x["g"]]
    return (g["slot"] in ("armour", "limb_armour")) if armoured else g["roles"] is not None


def t12_offices():
    # The rule is on the right garments, and only those.
    exempt = ("habit", "nun_habit", "cassock", "podryasnik", "rason", "cathar_robe",
              "lunar_gown", "shaman_coat", "hauberk", "haubergeon", "coat_of_plates",
              "brigandine", "breastplate", "cuir_bouilli")
    lay = ("kirtle", "cotehardie", "cote", "doublet", "tabard", "closed_surcoat",
           "rubakha", "kyrtill", "deel", "thobe", "houppelande", "gardecorps")
    check("T12l the base rate is lifted for every office garment and every body armour "
          "that carries the fitting, and for no lay garment",
          all("fitting" in OC.CATALOGUE[g]["params"] and OV.base_exempt(g) for g in exempt)
          and not any(OV.base_exempt(g) for g in lay)
          and OC.BASE_EXEMPT_PARAMS["fitting"] == ("close", "loose")
          and {"armour", "limb_armour"} <= set(OC.BASE_EXEMPT_SLOTS)
          and all(OV.base_exempt(g) for g, c in OC.CATALOGUE.items()
                  if c["slot"] in ("armour", "limb_armour")),
          str([g for g in exempt if not OV.base_exempt(g)]
              + [g for g in lay if OV.base_exempt(g)]))
    # No dress trait: 0% close, over 400 adults of each — the worn garment, the
    # spares, and the attire sentence (the clergy's whole sentence; an armoured
    # soul's surcoat is a lay layer and keeps its base rate).
    rows = []
    for grp in OFFICE_GROUPS:
        armoured = grp[1] == "martial"
        n = w_close = s_close = said = 0
        for s, worn, wd in _office_souls(grp, []):
            n += 1
            w_close += sum(1 for x in worn.values()
                           if _is_exempt_garment(x, armoured) and _fit_of(x) == "close")
            s_close += sum(1 for x in wd
                           if _is_exempt_garment(x, armoured) and _fit_of(x) == "close")
            said += (not armoured) and "close-fitted" in OV.describe_outfit(worn)
        rows.append((grp[0], n, w_close, s_close, said))
    check("T12m no dress trait: an office's garment or a harness is NEVER close-fitted "
          "(nun, monk, Catholic and Orthodox priest, Cathar perfecta, priestess, armoured "
          "man and woman; 400 adults each, worn, spare and the attire sentence)",
          all(n == 400 and w == 0 and sp == 0 and sd == 0 for _, n, w, sp, sd in rows),
          "; ".join(f"{lb} {w + sp + sd}/{n}" for lb, n, w, sp, sd in rows))
    # Chaste weighs it down and cannot raise it: still 0.
    chaste = [(grp[0], sum(1 for s, worn, wd in _office_souls(grp, ["Chaste"], n=150)
                           for x in list(worn.values()) + wd
                           if _is_exempt_garment(x, grp[1] == "martial") and _fit_of(x) == "close"))
              for grp in OFFICE_GROUPS]
    check("T12n Chaste offices and harnesses are never close either (a weight below one "
          "is not a lean)", all(c == 0 for _, c in chaste), str(chaste))
    # Lustful: the cut still SHOWS on the torso garment a viewer sees, 100%.
    shown = []
    for grp in OFFICE_GROUPS:
        sex = grp[2][0].lower()
        n = hit = 0
        for s, worn, wd in _office_souls(grp, ["Lustful"]):
            n += 1
            hit += bool(_seen_cut(worn, sex))
        shown.append((grp[0], hit, n))
    check("T12o Lustful clergy and armoured men and women still show the cut on the torso "
          "garment a viewer sees: 400 of 400 each",
          all(h == n == 400 for _, h, n in shown), str(shown))
    # ... and a trait still WEIGHS the garment: rolled directly (before show_cut),
    # a Lustful nun's habit and a Lustful man's hauberk are cut close at about the
    # rate they always were (women 2:7, men 6:11), Chaste and neutral never.
    def direct(gid, gender, traits, n=600):
        close = 0
        st = "martial" if gid == "hauberk" else "clergy"
        for i in range(n):
            s = soul(i, st, gender, 20 + i % 40, faith="rel_catholic", traits=traits,
                     tag="tdrd")
            ctx = OV._context(s)
            ctx["fit_rng"] = random.Random(f"outfit:fit:{ctx['cid']}")
            ctx["cut_rng"] = random.Random(f"outfit:cut:{ctx['cid']}")
            close += _fit_of(OV.roll_instance(random.Random(i), gid, ctx)) == "close"
        return close / n
    l_nun, n_nun, c_nun = (direct("nun_habit", "Female", ["Lustful"]),
                           direct("nun_habit", "Female", []),
                           direct("nun_habit", "Female", ["Chaste"]))
    l_hb, n_hb = direct("hauberk", "Male", ["Lustful"]), direct("hauberk", "Male", [])
    check("T12p a Lustful nun's habit and a Lustful man's hauberk are still cut close at the "
          "old trait-led rate; neutral and Chaste never",
          0.15 <= l_nun <= 0.30 and 0.25 <= l_hb <= 0.45 and n_nun == c_nun == n_hb == 0.0,
          f"Lustful habit {l_nun:.1%}, Lustful hauberk {l_hb:.1%}; neutral habit {n_nun:.1%}, "
          f"Chaste habit {c_nun:.1%}, neutral hauberk {n_hb:.1%}")
    # THE DRAW STAYS ON ITS OWN STREAM: with the exemption on or off the main rng,
    # the cut rng AND the fit rng end in the same state — the draw is not skipped,
    # so no other garment of the soul draws a different fit — and the instance
    # differs in nothing but the fitting.
    moved = []
    for gid, gender in (("nun_habit", "Female"), ("cassock", "Male"), ("hauberk", "Male"),
                        ("lunar_gown", "Female")):
        for i in range(120):
            s = soul(i, "martial" if gid == "hauberk" else "clergy", gender, 30,
                     faith="rel_catholic", tag="tdstr")
            outs = []
            for on in (True, False):
                saved = OV.base_exempt
                if not on:
                    OV.base_exempt = lambda g: False
                try:
                    ctx = OV._context(s)
                    ctx["fit_rng"] = random.Random(f"outfit:fit:{ctx['cid']}")
                    ctx["cut_rng"] = random.Random(f"outfit:cut:{ctx['cid']}")
                    rng = random.Random(i)
                    inst = OV.roll_instance(rng, gid, ctx)
                    outs.append((rng.getstate(), ctx["cut_rng"].getstate(),
                                 ctx["fit_rng"].getstate(), _strip_fit(inst)))
                finally:
                    OV.base_exempt = saved
            if outs[0] != outs[1]:
                moved.append((gid, i))
    check("T12q the exempt draw stays on the fitting's own stream: main, cut and fit rng "
          "states and every other field are identical with the exemption on or off "
          "(480 rolls)", not moved, str(moved[:3]))
    # NOTHING ELSE MOVED: 1500 souls of every station, faith, age, sex and trait
    # roll the same worn set and wardrobe with the exemption on or off, except
    # that an office's garment or a harness may turn from close to loose — never
    # the reverse, never any other garment, never any other field. So no lay
    # soul's roll changed.
    rng = random.Random(123)
    traits_pool = list(OC.TRAIT_DRESS)
    souls = []
    for i in range(1500):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        s = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                 faith=rng.choice(FAITHS), traits=rng.sample(traits_pool, rng.randint(0, 3)),
                 tag="tdnm")
        if st == "clergy":
            s["roles"] = ["Resident", rng.choice(CLERGY_ROLES)]
        souls.append(s)
    on_rolls = [roll(s) for s in souls]
    saved = OV.base_exempt
    OV.base_exempt = lambda g: False
    try:
        off_rolls = [roll(s) for s in souls]
    finally:
        OV.base_exempt = saved
    bad, flipped, lay_changed = [], 0, 0
    for s, (won, wdon), (woff, wdoff) in zip(souls, on_rolls, off_rolls):
        pairs = [(a, b) for a, b in zip(list(won.values()), list(woff.values()))]
        pairs += list(zip(wdon, wdoff))
        if len(won) != len(woff) or len(wdon) != len(wdoff) or set(won) != set(woff):
            bad.append((s["id"], "shape"))
            continue
        for a, b in pairs:
            if a == b:
                continue
            same_but_fit = _strip_fit(a) == _strip_fit(b)
            ok = same_but_fit and OV.base_exempt(a["g"]) \
                and _fit_of(a) == "loose" and _fit_of(b) == "close"
            if ok:
                flipped += 1
            else:
                bad.append((s["id"], a["g"]))
        if not any(OV.base_exempt(x["g"]) for x in list(won.values()) + wdon) \
                and (won, wdon) != (woff, wdoff):
            lay_changed += 1
    check("T12r nothing else moved: 1500 souls of every station, faith, age, sex and trait "
          "roll the same set with the exemption on or off, but for an office garment or a "
          "harness turning close -> loose; a soul who owns neither is byte-identical",
          not bad and lay_changed == 0 and flipped > 0,
          f"{flipped} garments turned loose, {lay_changed} lay souls changed, bad {bad[:3]}")


def _cut_rate(gender, traits, n=3000):
    rng = random.Random(f"t13{gender}{traits}")
    sex = gender[0].lower()
    hit = tot = 0
    for i in range(n):
        s = soul(i, LAY[i % len(LAY)], gender, rng.randint(18, 60),
                 faith=rng.choice(FAITHS), traits=traits, tag=f"t13{sex}")
        c = _seen_cut(OV.roll_worn(s), sex)
        if c is None:
            continue
        tot += 1
        hit += c
    return hit / max(1, tot)


def t13_rates():
    rw, rm = _cut_rate("Female", []), _cut_rate("Male", [])
    check("T13a a neutral soul's seen torso garment shows a low neck or a close fit in "
          "12-25% of women and 6-12% of men",
          0.12 <= rw <= 0.25 and 0.06 <= rm <= 0.12, f"women {rw:.1%}, men {rm:.1%}")
    lw, lm = _cut_rate("Female", ["Lustful"]), _cut_rate("Male", ["Lustful"])
    check("T13b Lustful stays 100% (3000 women, 3000 men)", lw == 1.0 and lm == 1.0,
          f"women {lw:.1%}, men {lm:.1%}")
    cw = _cut_rate("Female", ["Chaste"])
    check("T13c Chaste women stay under 5%", cw < 0.05, f"{cw:.1%}")


# ---------------------------------------------------------------------------
# T14 faith essentials are not always worn (2026-09-29)
# ---------------------------------------------------------------------------

def _worn_share(faith, gender, slot, gid, station="commoner", n=500, traits=(), roles=None):
    """Share of n souls (ids distinct per faith and sex) wearing `gid` in `slot`."""
    hits = 0
    for i in range(n):
        s = soul(i, station, gender, 20 + i % 30, faith=faith, traits=traits,
                 tag=f"tdfm{faith}{gender[0]}")
        if roles:
            s["roles"] = list(roles)
        hits += (OV.roll_worn(s).get(slot) or {}).get("g") == gid
    return hits / n


# A view of a roll that survives the fitting: its worn set, its wardrobe and its
# attire sentence, with every fitting taken off. The GOLDEN digest below was
# taken from the code as committed BEFORE the faith mix and the fitting's base
# rate (backend/db at 065c496) by this very function — Catholic, Orthodox,
# Cathar, Matriarchal and secular souls, laity and clergy, every age and
# station, homeless too, with the traits that never touch the cut. Such a soul
# has no faith essential of its own, so it must roll exactly as it did.
# A Lustful soul is out of it on purpose (show_cut reads the fitting).
GOLDEN_FAITHS = ("rel_catholic", "rel_orthodox", "rel_cathar", "rel_matriarchal", None)
GOLDEN_TRAITS = ([], [], [], ["Chaste"], ["Zealous"], ["Arrogant", "Greedy"],
                 ["Humble", "Shy"], ["Lunatic"], ["Eccentric"])
# 2026-12-07: re-pinned after commit 93e2ed8e (Epic 2 W1B: 10-faith pilgrimages widened
# pilgrim_badge["faiths"] from Catholic/Orthodox to None for all-faith wear); verified that
# restoring pilgrim_badge["faiths"] alone reproduces the prior digest byte-for-byte.
# 2026-12-10: re-pinned for the wardrobe variety epic (29 new garments widen the pools); verified
# that hiding the 29 from every roller (the SHOP_ONLY gate) reproduces the prior digest byte-for-byte.
# 2026-12-10 (diff review): re-pinned again -- a mail coif is rolled only bare-headed or under a helm
# (outfit_values.HELMS_OVER_COIF); verified that switching that filter off reproduces f40d20b3...
GOLDEN_DIGEST = "ac7d1a829905e399c2fb811d748705b4fbb0fc01829aa62cb51b2f9558ac21e7"


def golden_digest():
    rng = random.Random(20260929)
    h = hashlib.sha256()
    for i in range(700):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        s = soul(i, st, rng.choice(("Male", "Female")),
                 rng.choice((rng.randint(0, 15), rng.randint(16, 70), rng.randint(16, 70))),
                 faith=rng.choice(GOLDEN_FAITHS), traits=rng.choice(GOLDEN_TRAITS), tag="tdgld")
        if st == "clergy":
            s["roles"] = ["Resident", rng.choice(["Priest", "Monk", "Nun", "Abbot"])]
        if rng.random() < 0.04:
            s["homeless"] = True
        worn = OV.roll_worn(s)
        view = _strip_fit({"id": s["id"], "worn": worn, "wardrobe": OV.roll_wardrobe(s, worn=worn),
                           "sentence": OV.describe_outfit(_strip_fit(worn))})
        h.update(json.dumps(view, sort_keys=True).encode())
    return h.hexdigest()


# T15 (wg-tweaks T5, 2026-09-29): a Lustful adult WOMAN's rules (the faith tier
# with no low neck gives way to the general one; a closed over-layer with no
# neckline is not worn; a close-fitted garment still gets its low neck) touch
# her alone. This digest — every faith, station and age, every dress trait,
# Lustful men, girls and youths included, the fitting LEFT IN — was taken from
# the code just BEFORE that change by this very function; only the Lustful
# adult women of the cast are left out of it.
CUT_GOLDEN_TRAITS = ([], [], ["Lustful"], ["Lustful", "Arrogant"], ["Chaste"], ["Zealous"],
                     ["Lunatic"], ["Eccentric"], ["Humble", "Shy"], ["Greedy"])
# 2026-12-07: re-pinned after commit 93e2ed8e (pilgrim_badge widened to all faiths; verified
# restoring pilgrim_badge["faiths"] alone reproduces the prior digest byte-for-byte).
# 2026-12-10: re-pinned for the wardrobe variety epic (as GOLDEN_DIGEST; the same verification).
# 2026-12-10 (diff review): re-pinned again for the coif filter (as GOLDEN_DIGEST; off -> dd9a3964...).
CUT_GOLDEN_DIGEST = "8217c57b990d9bd0ea9f848a44ed261bd19a287fee8fc0df1675aee94ddb1aa7"


def cut_golden_digest():
    rng = random.Random(20260930)
    h = hashlib.sha256()
    for i in range(1200):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        gender = rng.choice(("Male", "Female"))
        age = rng.choice((rng.randint(0, 15), rng.randint(16, 70), rng.randint(16, 70)))
        traits = rng.choice(CUT_GOLDEN_TRAITS)
        s = soul(i, st, gender, age, faith=rng.choice(FAITHS), traits=traits, tag="tdcg")
        if st == "clergy":
            s["roles"] = ["Resident", rng.choice(CLERGY_ROLES)]
        if rng.random() < 0.04:
            s["homeless"] = True
        if "Lustful" in traits and gender == "Female" and OV.age_band(age) == "adult":
            continue
        worn = OV.roll_worn(s)
        view = {"id": s["id"], "worn": worn, "wardrobe": OV.roll_wardrobe(s, worn=worn),
                "sentence": OV.describe_outfit(worn)}
        h.update(json.dumps(view, sort_keys=True).encode())
    return h.hexdigest()


def t15_lustful_low_neck():
    rng = random.Random(150)
    stations = ("commoner", "servant", "merchant", "officer", "noble", "royal")
    n = low = hidden = 0
    misses = []
    for i in range(1200):
        st = stations[i % len(stations)]
        faith = FAITHS[(i // len(stations)) % len(FAITHS)]
        s = soul(i, st, "Female", rng.randint(18, 65), faith=faith, traits=["Lustful"],
                 tag="tdlow")
        if rng.random() < 0.05:
            s["homeless"] = True
        w = OV.roll_worn(s)
        n += 1
        vt = OV.visible_torso(w)
        seg = _segment(OV.describe_outfit(w), w[vt]) if vt else None
        ok = bool(seg) and "low-necked" in seg
        low += ok
        if not ok:
            misses.append((st, faith, w[vt]["g"] if vt else None))
        hidden += any(OV._hides_neck(w[sl]["g"]) for sl in ("over", "outer") if sl in w)
    check("T15a every lay Lustful adult woman's SEEN torso garment is said 'low-necked' "
          "(6 stations x 10 faiths, homeless too)", low == n, f"{low}/{n}; e.g. {misses[:3]}")
    check("T15b ... and she never wears a closed over-layer with no neckline (tabard, "
          "gardecorps, caftan ...)", hidden == 0, f"{hidden} of {n}")
    ctx_f = OV._context(soul(0, "noble", "Female", 30, traits=["Lustful"], tag="tdlk"))
    worn = {"body": {"g": "kirtle", "slot": "body",
                     "params": {"fitting": "close", "neckline": "round"}}}
    OV._ensure_cut(worn, ctx_f)
    ctx_m = OV._context(soul(0, "noble", "Male", 30, traits=["Lustful"], tag="tdlk"))
    worn_m = {"body": {"g": "cotehardie", "slot": "body", "params": {"fitting": "close"}}}
    OV._ensure_cut(worn_m, ctx_m)
    check("T15c a close-fitted kirtle is still cut low for her; a man's close cotehardie "
          "is left as it was",
          worn["body"]["params"] == {"fitting": "close", "neckline": "low"}
          and worn_m["body"]["params"] == {"fitting": "close"},
          f"{worn['body']['params']} / {worn_m['body']['params']}")
    nun = dict(soul(3, "clergy", "Female", 30, traits=["Lustful"], tag="tdln"),
               roles=["Resident", "Nun"])
    habits = sum((OV.roll_worn(dict(nun, id=f"tdln_{i}")).get("body") or {}).get("g")
                 == "nun_habit" for i in range(100))
    check("T15d a Lustful nun still wears her habit (an office garment is always worn)",
          habits == 100, f"{habits}/100")
    got = cut_golden_digest()
    check("T15e every soul but a Lustful adult woman — Lustful men, girls and youths, every "
          "faith, station, age and dress trait — rolls byte-for-byte as before T5 (worn set, "
          "wardrobe and sentence, fitting included)", got == CUT_GOLDEN_DIGEST, f"digest {got}")


def t14_faith_mix():
    ess = [("rel_slavic", "Female", "rubakha"), ("rel_slavic", "Male", "rubakha"),
           ("rel_norse", "Female", "kyrtill"), ("rel_norse", "Male", "kyrtill"),
           ("rel_tengri", "Female", "deel"), ("rel_tengri", "Male", "deel"),
           ("rel_sunni", "Male", "thobe"), ("rel_jewish", "Male", "jewish_tunic")]
    shares = {(f, g, gid): _worn_share(f, g, "body", gid) for f, g, gid in ess}
    check("T14a a faith's essential body garment is worn about 60% of the time "
          "(Slavic / Norse / Tengri commoners of both sexes, Sunni and Jewish men; "
          "500 each, band 50-70%)",
          all(0.5 <= v <= 0.7 for v in shares.values()),
          ", ".join(f"{f[4:]} {g[0]} {gid} {v:.1%}" for (f, g, gid), v in shares.items()))
    check("T14b ... a general body garment otherwise (never nothing, never another faith's)",
          all((OV.roll_worn(soul(i, "commoner", "Male", 30, faith="rel_sunni", tag="tdgen"))
               ["body"]["g"] in ("thobe", "cotehardie", "cote", "doublet", "peasant_tunic"))
              for i in range(200)))
    feet = {"sunni babouche": _worn_share("rel_sunni", "Female", "feet", "babouche"),
            "tengri gutul": _worn_share("rel_tengri", "Male", "feet", "gutul"),
            "slavic lapti": _worn_share("rel_slavic", "Female", "feet", "lapti"),
            "slavic sash": _worn_share("rel_slavic", "Male", "girdle", "cloth_sash"),
            "sunni sash": _worn_share("rel_sunni", "Female", "girdle", "cloth_sash")}
    check("T14c the faith's essential shoes and sash follow the same 60% (500 each)",
          all(0.5 <= v <= 0.7 for v in feet.values()),
          ", ".join(f"{k} {v:.1%}" for k, v in feet.items()))
    lapti_m = _worn_share("rel_slavic", "Male", "feet", "lapti", station="merchant", n=200)
    check("T14d ... a garment the soul's station may not wear stays out (no lapti on a "
          "Slavic merchant)", lapti_m == 0.0, f"{lapti_m:.1%}")
    offices = [("rel_catholic", "Male", "Monk", "habit"), ("rel_catholic", "Female", "Nun", "nun_habit"),
               ("rel_catholic", "Male", "Priest", "cassock"), ("rel_orthodox", "Male", "Priest", "podryasnik"),
               ("rel_cathar", "Female", "Perfecta", "cathar_robe"),
               ("rel_matriarchal", "Female", "Priestess", "lunar_gown")]
    bad = []
    for f, g, role, gid in offices:
        sh = _worn_share(f, g, "body", gid, station="clergy", n=300, roles=["Resident", role])
        if sh != 1.0:
            bad.append((f, role, gid, sh))
    monk = [soul(i, "clergy", "Male", 40, faith="rel_catholic", tag="tdmk") for i in range(300)]
    for s in monk:
        s["roles"] = ["Resident", "Monk"]
    mw = [OV.roll_worn(s) for s in monk]
    if not all((w.get("feet") or {}).get("g") == "monk_sandals"
               and (w.get("girdle") or {}).get("g") == "monastic_cord" for w in mw):
        bad.append(("monk feet/girdle", None, None, None))
    check("T14e an office garment is still ALWAYS worn: habit, nun's habit, cassock, "
          "podryasnik, Cathar robe, lunar gown, a monk's sandals and cord (300 each)",
          not bad, str(bad))
    zeal = _worn_share("rel_slavic", "Female", "body", "rubakha", n=300, traits=["Zealous"])
    check("T14f a Zealous soul leans to her faith's garment (faith_p 0.95)", zeal >= 0.9,
          f"{zeal:.1%}")
    # The coin: its own stream, and no other.
    rng = random.Random(141)
    agree = tot = 0
    for i in range(400):
        s = soul(i, "commoner", rng.choice(("Male", "Female")), 20 + i % 30,
                 faith="rel_slavic", tag="tdcoin")
        coin = random.Random(f"outfit:faithmix:{s['id']}:body").random()
        got = (OV.roll_worn(s).get("body") or {}).get("g") == "rubakha"
        tot += 1
        agree += got == (coin < OV.ESSENTIAL_FAITH_P)
    check("T14g the body coin IS the soul's outfit:faithmix:{cid}:body stream (400 of 400)",
          agree == tot, f"{agree}/{tot}")
    s = soul(1, "commoner", "Female", 30, faith="rel_slavic", tag="tdmix")
    ctx = OV._context(s)
    pools = OV._pools(ctx)
    cands = [g for g in pools["body"] if OC.CATALOGUE[g]["essential"] and OV._daily_ok(g, ctx)]
    r1, r2 = random.Random(5), random.Random(9)
    st1 = r1.getstate()
    a = OV._tiered(cands, ctx, r1, optional=False)
    b = OV._tiered(cands, ctx, r2, optional=False)
    check("T14h the main rng is never touched by the coin, and never decides it",
          r1.getstate() == st1 and a == b and a in (
              [g for g in cands if OC.CATALOGUE[g]["faiths"] is not None],
              [g for g in cands if OC.CATALOGUE[g]["faiths"] is None]),
          f"{a}")
    only = OV._tiered(["rubakha"], ctx, random.Random(5), optional=False)
    check("T14i with only faith garments to choose from, the faith garment is worn",
          only == ["rubakha"])
    # Every essential slot is still filled (the pools and eligible() leave none empty).
    rng = random.Random(142)
    missing = []
    for i in range(3000):
        st = list(STATION_SOULS)[i % len(STATION_SOULS)]
        s = soul(i, st, rng.choice(("Male", "Female")), rng.randint(0, 75),
                 faith=rng.choice(FAITHS), tag="tdfill")
        if st == "clergy":
            s["roles"] = ["Resident", rng.choice(CLERGY_ROLES)]
        ctx = OV._context(s)
        pools = OV._pools(ctx)
        worn = OV.roll_worn(s)
        for slot in OV.ESSENTIAL_ORDER:
            has = [g for g in pools[slot] if OC.CATALOGUE[g]["essential"] and OV._daily_ok(g, ctx)]
            if has and slot not in worn:
                missing.append((s["id"], st, s["religion_id"], slot))
    check("T14j every essential slot with an essential candidate is still filled "
          "(3000 souls, every faith, station and age)", not missing, str(missing[:3]))
    got = golden_digest()
    check("T14k a soul whose faith has no essential garment of its own (Catholic, Orthodox, "
          "Cathar, Matriarchal, secular; laity and clergy) rolls byte-for-byte as the "
          "committed code did: worn set, wardrobe and sentence (fitting aside)",
          got == GOLDEN_DIGEST, f"digest {got}")


def extras():
    rng = random.Random(111)
    mk = lambda i: soul(i, LAY[i % len(LAY)], rng.choice(("Male", "Female")),
                        rng.randint(18, 60), faith=rng.choice(FAITHS), tag="tdx")
    greedy = paired(mk, ["Greedy"], n=1500)
    pb = frac("purse" in bw for bw, *_ in greedy)
    pt = frac("purse" in tw for _, _, tw, _, _ in greedy)
    check("X1 Greedy wears a purse more often", pt > pb, f"baseline {pb:.1%} -> Greedy {pt:.1%}")
    ecc = paired(mk, ["Eccentric"], n=1500)
    pat = lambda wd: frac(x.get("pattern") in ("mi-parti", "striped", "checked") for x in wd)
    eb = sum(pat(bwd) for _, bwd, _, _, _ in ecc) / len(ecc)
    et = sum(pat(twd) for _, _, _, twd, _ in ecc) / len(ecc)
    check("X2 Eccentric owns more parti-colour and patterned cloth", et > 1.5 * eb,
          f"baseline {eb:.1%} -> Eccentric {et:.1%}")
    shy = paired(mk, ["Shy"], n=1500)
    hood = lambda w: any(OC.CATALOGUE[x["g"]].get("shape") in ("hood", "hooded_cloak")
                         for x in w.values())
    hb = frac(hood(bw) for bw, *_ in shy)
    ht = frac(hood(tw) for _, _, tw, _, _ in shy)

    def muted(worn):
        ds = [x.get("dye") for x in worn.values() if x.get("dye")]
        return sum(1 for d in ds if d in OV._FAMILY["muted"]) / max(1, len(ds))
    mb = sum(muted(bw) for bw, *_ in shy) / len(shy)
    mt = sum(muted(tw) for _, _, tw, _, _ in shy) / len(shy)
    check("X3 Shy wears hoods and muted colours more often", ht > hb and mt > mb,
          f"hood {hb:.1%} -> {ht:.1%}; muted dyes {mb:.1%} -> {mt:.1%}")


def samples():
    print("\n--- samples ---")
    cast = [
        ("a lustful noblewoman", soul(3, "noble", "Female", 26, traits=["Lustful"], tag="smp")),
        ("a chaste nun", dict(soul(4, "clergy", "Female", 44, traits=["Chaste", "Zealous"],
                                   tag="smp"), roles=["Resident", "Nun"])),
        ("an arrogant knight", dict(soul(5, "noble", "Male", 34, traits=["Arrogant"], tag="smp"),
                                    roles=["Resident", "Household Knight"])),
        ("a humble peasant", soul(6, "commoner", "Male", 41, traits=["Humble"], tag="smp")),
    ]
    for label, s in cast:
        print(f"{label}: {OV.describe_outfit(OV.roll_worn(s))}")
    # A lunatic whose lapse fires — one of each kind, beside the soul's sane roll.
    shown = set()
    for i in range(600):
        s = soul(i, "merchant", "Female" if i % 2 else "Male", 38, traits=["Lunatic"],
                 tag="smplun")
        w, sane = OV.roll_worn(s), OV.roll_worn(dict(s, visible_traits=[]))
        if w == sane:
            continue
        kind = "missing" if set(w) < set(sane) else "wrong"
        if kind in shown:
            continue
        shown.add(kind)
        print(f"a lunatic ({kind}): {OV.describe_outfit(w)}")
        print(f"   (the same soul sane: {OV.describe_outfit(sane)})")
        if len(shown) == 2:
            break


def main():
    if "--print-golden" in sys.argv:
        # Regenerate GOLDEN_DIGEST (run against the code you want to pin).
        print(golden_digest())
        return 0
    t1_lustful()
    t2_chaste()
    t3_humble_arrogant()
    t4_zealous()
    t5_lunatic()
    t6_law()
    t7_determinism()
    t8_words()
    t9_painter()
    t10_young()
    t11_cut_shows()
    t12_fitting()
    t12_offices()
    t13_rates()
    t14_faith_mix()
    t15_lustful_low_neck()
    extras()
    samples()
    print(f"\ntrait_dress_probe: {len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
