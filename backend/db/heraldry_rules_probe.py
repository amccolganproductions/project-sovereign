"""
Heraldry rules probe (db/heraldry.py) - pure, needs no world.

  R1  determinism: same args -> same spec, in a fresh interpreter too; the
      global random stream is not moved by 1000 rolls
  R2  validity: 10,000 rolls all is_valid; hand-made bad specs are rejected
  R3  a simulated world: 110 house coats (4 kingdoms, neighbour preference)
      then 100 title coats, every pair at distance >= MIN_DISTANCE; crowded must be 0
  R4  field_tincture honoured in 500 rolls; the 12 palette colours map exactly
  R5  blazon / plain_words render for every valid combination
  R6  every spec json.dumps < 1500 bytes

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe heraldry_rules_probe
"""
import copy
import itertools
import json
import os
import random
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - the live world must "
          "never be opened by a probe.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import heraldry as h   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""))


# ---------------------------------------------------------------- R1
state = random.getstate()
a = h.roll_arms("house-7", field_tincture="gules", taken=[], avoid_charges=("eagle",))
b = h.roll_arms("house-7", field_tincture="gules", taken=[], avoid_charges=("eagle",))
check("R1 same arguments roll the same spec twice", a == b)
for i in range(1000):
    h.roll_arms(f"s{i}")
check("R1 the global random stream is untouched by 1000 rolls",
      random.getstate() == state)
code = ("import sys; sys.path.insert(0, %r); from db import heraldry as h; "
        "print(repr(h.roll_arms('house-7', field_tincture='gules', taken=[], "
        "avoid_charges=('eagle',))))"
        % os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
fresh = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True).stdout.strip()
check("R1 a fresh interpreter rolls the same spec", fresh == repr(a), fresh[:80])

# ---------------------------------------------------------------- R2
bad_rolls, ch, plain_n, dived = [], 0, 0, 0
for i in range(10000):
    ft = h.TINCTURES[i % 8] if i % 3 == 0 else None
    s = h.roll_arms(f"v{i}", field_tincture=ft)
    ok, why = h.is_valid(s)
    if not ok:
        bad_rolls.append((i, why))
    ch += 1 if s["charge"] else 0
    plain_n += 1 if s["field"]["div"] == "plain" else 0
check("R2 10,000 rolls are all valid", not bad_rolls, str(bad_rolls[:3]))
print(f"  info: charge share {ch / 100:.1f}%, plain-field share {plain_n / 100:.1f}%")


def mk(div="plain", t=("gules",), o=None, c=None):
    return {"v": 1, "field": {"div": div, "t": list(t)}, "ordinary": o, "charge": c,
            "diff": None}


def ch_(kind="lion_rampant", t="or", n=1, arr="centre"):
    return {"kind": kind, "t": t, "n": n, "arr": arr}


good = mk(c=ch_())
check("R2 a plain gules lion or is valid", h.is_valid(good)[0], h.is_valid(good)[1])
bads = {
    "colour on colour": mk(c=ch_(t="azure")),
    "metal on metal": mk(t=("or",), c=ch_(t="argent")),
    "busy field with a charge": mk("barry", ("argent", "azure"), c=ch_(t="gules")),
    "cross with a charge": mk(o={"kind": "cross", "t": "or"}, c=ch_(t="argent")),
    "chevron with n=2": mk(o={"kind": "chevron", "t": "or"},
                           c=ch_(t="argent", n=2, arr="pale")),
    "divided field with two metals": mk("per_pale", ("or", "argent"),
                                        o={"kind": "chief", "t": "gules"}),
    "divided field with two colours": mk("per_pale", ("gules", "azure"),
                                         o={"kind": "chief", "t": "or"}),
    "plain field with no mark": mk(),
    "unknown tincture": mk(t=("gules",), c=ch_(t="mauve")),
    "unknown charge": mk(c=ch_(kind="unicorn")),
    "divided: charge in a field tincture": mk("per_pale", ("or", "gules"),
                                              c=ch_(t="gules")),
    "charge repeats ordinary": mk(o={"kind": "fess", "t": "or"}, c=ch_(t="or", n=3, arr="2_1")),
    "ordinary on a busy field": mk("paly", ("or", "azure"),
                                   o={"kind": "fess", "t": "gules"}),
    "diff set": dict(good, diff={"x": 1}),
    "not a dict": "gules",
}
for name, sp in bads.items():
    check(f"R2 rejects: {name}", not h.is_valid(sp)[0])

# ---------------------------------------------------------------- R3
palette = [(0.75, 0.29, 0.27), (0.83, 0.66, 0.25), (0.38, 0.6, 0.32), (0.3, 0.62, 0.61),
           (0.36, 0.51, 0.75), (0.6, 0.42, 0.72), (0.82, 0.51, 0.28), (0.78, 0.45, 0.58),
           (0.55, 0.6, 0.29), (0.44, 0.36, 0.65), (0.71, 0.56, 0.42), (0.35, 0.55, 0.47)]
world, crowded, misses = [], 0, 0
used = {k: set() for k in range(4)}
for i in range(110):
    k = i % 4
    s = h.roll_arms(f"house-{i}", taken=world, avoid_charges=tuple(used[k]))
    crowded += 1 if s.get("_crowded") else 0
    c = s["charge"]["kind"] if s["charge"] else None
    if c and c in used[k]:
        misses += 1
    if c:
        used[k].add(c)
    world.append(s)
for i in range(100):
    s = h.roll_arms(f"title-{i}",
                    field_tincture=h.tincture_of_rgb(palette[i % 12]), taken=world)
    crowded += 1 if s.get("_crowded") else 0
    world.append(s)
worst = 3
for i in range(len(world)):
    for j in range(i):
        worst = min(worst, h.distance(world[i], world[j]))
n_bad = sum(1 for i in range(len(world)) for j in range(i)
            if h.distance(world[i], world[j]) < h.MIN_DISTANCE)
print(f"  info: {len(world)} coats, "
      f"crowded {crowded}, neighbour-preference misses {misses}, "
      f"pairs under MIN_DISTANCE: {n_bad}")
check("R3 every pair of 210 coats is at distance >= MIN_DISTANCE", n_bad == 0, f"{n_bad} pairs")
check("R3 no coat came back _crowded", crowded == 0, f"crowded {crowded}")

# R3b: 400 coats against each other
w2, crowd2 = [], 0
for i in range(400):
    s_ = h.roll_arms(f"big-{i}", taken=w2)
    crowd2 += 1 if s_.get("_crowded") else 0
    w2.append(s_)
bad2 = sum(1 for i in range(len(w2)) for j in range(i)
           if h.distance(w2[i], w2[j]) < h.MIN_DISTANCE)
nochg = sum(1 for s_ in w2 if not s_["charge"])
print(f"  info: R3b 400 coats, crowded {crowd2}, pairs under MIN_DISTANCE {bad2}, "
      f"no-charge share {nochg / 4:.1f}%")
check("R3b 400 coats: every pair at distance >= MIN_DISTANCE, 0 crowded",
      crowd2 == 0 and bad2 == 0, f"crowded {crowd2}, bad {bad2}")

# ---------------------------------------------------------------- R4
miss = 0
for i in range(500):
    ft = h.TINCTURES[i % 8]
    s = h.roll_arms(f"f{i}", field_tincture=ft)
    if s["field"]["t"][0] != ft or not h.is_valid(s)[0]:
        miss += 1
check("R4 field_tincture honoured in 500 rolls", miss == 0, str(miss))
want = ["gules", "or", "vert", "azure", "azure", "purpure", "tenne", "purpure",
        "vert", "azure", "tenne", "vert"]
got = [h.tincture_of_rgb(p) for p in palette]
check("R4 the 12 palette colours map exactly", got == want, str(got))
check("R4 an off-palette colour maps to the nearest tincture",
      h.tincture_of_rgb((0.1, 0.1, 0.1)) == "sable")

# ---------------------------------------------------------------- R5
combos = 0
bad_text = []
samples = []
for div in h.DIVISIONS:
    for ok in (None,) + h.ORDINARIES:
        for opt in ((None,) + tuple(h._charge_opts(div, ok))):
            for kind in (("lion_rampant", "wolf", "fleur", "eagle", "annulet", "fish")
                         if opt else (None,)):
                t = ("gules",) if div == "plain" else ("gules", "argent")
                o = {"kind": ok, "t": "or"} if ok else None
                c = None
                if opt:
                    c = ch_(kind, "argent" if div == "plain" else "sable",
                            opt[0], opt[1])
                sp = mk(div, t, o, c)
                if not h.is_valid(sp)[0]:
                    continue
                combos += 1
                try:
                    bl, pw = h.blazon(sp), h.plain_words(sp)
                except Exception as e:
                    bad_text.append((div, ok, opt, repr(e)))
                    continue
                if (not bl or not pw or "None" in bl or "None" in pw
                        or "_" in bl or "_" in pw):
                    bad_text.append((div, ok, opt, bl, pw))
                if len(samples) < 12 and h.roll_arms(f"smp{len(samples)}") and False:
                    pass
check("R5 blazon/plain_words render for every valid combination",
      not bad_text and combos > 500, f"{combos} combos, bad {bad_text[:2]}")
for kind in h.CHARGES:
    sp = mk(c=ch_(kind, "argent"))
    sp3 = mk(c=ch_(kind, "argent", 3, "2_1"))
    for s in (sp, sp3):
        if not h.blazon(s) or "_" in h.blazon(s) or not h.plain_words(s):
            bad_text.append(kind)
check("R5 every charge has a name", not bad_text, str(bad_text[:3]))
print("  samples:")
for i in range(12):
    s = h.roll_arms(f"sample-{i}")
    print(f"    {h.blazon(s)}   |   {h.plain_words(s)}")
print("  fixed examples:")
for sp in (mk(c=ch_()),
           mk("per_pale", ("argent", "azure"), {"kind": "chevron", "t": "gules"},
              ch_("mullet", "or", 3, "2_1")),
           mk("barry", ("argent", "azure"), {"kind": "chief", "t": "gules"}),
           mk(t=("sable",), c=ch_("martlet", "or", 2, "pale")),
           mk(t=("azure",), o={"kind": "bend", "t": "argent"},
              c=ch_("crescent", "or", 2, "sides")),
           mk("quarterly", ("or", "gules"), {"kind": "bordure", "t": "sable"})):
    print(f"    {h.blazon(sp)}   |   {h.plain_words(sp)}")

# ---------------------------------------------------------------- R7
def pair(c1, c2, o1=None, o2=None, d1="plain", d2="plain"):
    t1 = ("gules",) if d1 == "plain" else ("gules", "argent")
    t2 = ("gules",) if d2 == "plain" else ("gules", "argent")
    oo1 = {"kind": o1, "t": "or"} if o1 else None
    oo2 = {"kind": o2, "t": "or"} if o2 else None
    cc1 = ch_(c1, "argent") if c1 else None
    cc2 = ch_(c2, "argent") if c2 else None
    return h.distance(mk(d1, t1, oo1, cc1), mk(d2, t2, oo2, cc2))


check("R7 lion vs eagle on identical fields = 2", pair("lion_rampant", "eagle") == 2)
check("R7 lion vs griffin on identical fields = 1 (fails)",
      pair("lion_rampant", "griffin") == 1)
check("R7 lion vs griffin with a different ordinary = 2",
      pair("lion_rampant", "griffin", None, "chief") == 2)
check("R7 two uncharged coats, ordinary only differs = 1 (fails)",
      pair(None, None, "fess", "chevron") == 1)
check("R7 two uncharged coats, division and ordinary differ = 2",
      pair(None, None, "fess", "chevron", "plain", "per_pale") == 2)
check("R7 tinctures never count",
      h.distance(mk(c=ch_("wolf", "argent")), mk(t=("azure",), c=ch_("wolf", "or"))) == 0)
check("R7 every charge has a family", set(h.CHARGE_FAMILY) == set(h.CHARGES))

# ---------------------------------------------------------------- R6
big = max(len(json.dumps(s)) for s in world)
check("R6 every spec json.dumps < 1500 bytes", big < 1500, f"max {big}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
