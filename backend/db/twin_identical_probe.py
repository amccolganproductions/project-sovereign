"""
Identical-twins probe (wg-tweaks T4, 2026-09-29).

Souls of the SAME sex born together are identical 80% of the time: one roll
per same-sex set per birth on its own stream (`twin:identical:<sorted ids>`),
an ANCHOR (the lord when he is in the set, else the lowest id), and every
other member a FOLLOWER whose sheet is the anchor's, flagged `twin_anchor`
inside the sheet. What this pins:

  * the roll rate over many synthetic same-sex pairs is ~0.8, and an
    opposite-sex pair is never identical;
  * the lord anchors a set he is in; otherwise the lowest id does;
  * a follower's sheet equals its anchor's after EVERY harmoniser pass, in
    any order, with or without kept anchors — bar its own beard and the fixed
    marks of its own affliction (a Hunchbacked follower's sloped shoulders);
  * look traits copy, afflictions do not;
  * fraternal twins come out byte-identical to the code as it was (HEAD's
    physique.py, loaded from git, harmonises the same family the same way);
  * the forge marker (population_engine.mark_identical_twins), the prose
    order and gate (_twin_aware_batches / _enrich_batch: only an identical
    twin is handed its anchor's description);
  * the portrait seed: a follower's dynasty_seed is its anchor's (founder
    twins and a follower whose own face-sport roll fires included);
  * the in-play birth (lifecycle._give_birth) flags and locks a same-sex
    identical pair, leaves a fraternal one alone, and level_up at age 2 and
    every DB harmoniser pass keep the lock.

Run through the runner (pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe twin_identical_probe
"""
import datetime
import json
import os
import random
import subprocess
import sys
import types
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)

import kuzu  # noqa: E402

from db import physique as P  # noqa: E402
from db import world_paths  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def body(p, drop=()):
    """The sheet minus the follower's own keys (and any named fields)."""
    return {k: v for k, v in (p or {}).items()
            if k not in P._TWIN_OWN_KEYS and k not in drop}


def pair_ids(identical, prefix, sex_note=""):
    """A deterministic pair of ids whose roll comes out as asked."""
    for i in range(10000):
        ids = [f"{prefix}{i}a{sex_note}", f"{prefix}{i}b{sex_note}"]
        if P.identical_twin_roll(ids) == identical:
            return sorted(ids)
    raise RuntimeError("no pair found")


# ---------------------------------------------------------------------------
# 1. the roll and the plan
# ---------------------------------------------------------------------------
print("\n--- the roll ---")
rng = random.Random(7)
N = 6000
hits = sum(P.identical_twin_roll([f"{rng.getrandbits(64):x}", f"{rng.getrandbits(64):x}"])
           for _ in range(N))
rate = hits / N
check(f"same-sex pair roll rate ~0.8 (got {rate:.3f})", abs(rate - 0.8) < 0.02)
check("the roll is order-free (same set, any order)",
      all(P.identical_twin_roll(["x%d" % i, "y%d" % i])
          == P.identical_twin_roll(["y%d" % i, "x%d" % i]) for i in range(200)))
check("IDENTICAL_TWIN_P is 0.8", P.IDENTICAL_TWIN_P == 0.8)

mixed = 0
for i in range(2000):
    a, b = f"m{i}", f"f{i}"
    mixed += len(P.identical_twin_plan([[a, b]], {a: "Male", b: "Female"}))
check("an opposite-sex pair is never identical (2000 pairs)", mixed == 0)

# triplets two brothers + a sister: the sister is never in the plan
tri_hits, tri_bad = 0, 0
for i in range(500):
    ids = [f"t{i}a", f"t{i}b", f"t{i}c"]
    plan = P.identical_twin_plan([ids], {ids[0]: "Male", ids[1]: "Male", ids[2]: "Female"})
    tri_hits += bool(plan)
    tri_bad += (ids[2] in plan or ids[2] in plan.values())
check("mixed triplets: only the same-sex pair can be identical", tri_bad == 0 and tri_hits > 300)

# all-same triplets roll ONCE: all or none
allnone = True
for i in range(300):
    ids = [f"s{i}a", f"s{i}b", f"s{i}c"]
    plan = P.identical_twin_plan([ids], {c: "Female" for c in ids})
    allnone &= len(plan) in (0, 2)
check("same-sex triplets roll once (two followers or none)", allnone)

pair = pair_ids(True, "lord")
lord = pair[1]                         # NOT the lowest id
plan = P.identical_twin_plan([pair], {c: "Male" for c in pair}, lord_id=lord)
check("the lord anchors a set he is in (even when not the lowest id)",
      plan == {pair[0]: lord})
plan = P.identical_twin_plan([pair], {c: "Male" for c in pair})
check("otherwise the lowest id anchors", plan == {pair[1]: pair[0]})

check("look traits copy, afflictions stay the follower's own",
      P.twin_traits(["Beautiful/Handsome", "Blind", "Giant"], ["Homely", "Hunchbacked", "Clubfooted"])
      == ["Hunchbacked", "Clubfooted", "Beautiful/Handsome", "Giant"])

# ---------------------------------------------------------------------------
# 2. the harmoniser keeps a follower locked
# ---------------------------------------------------------------------------
print("\n--- the harmoniser ---")


def family(tw, sex="Female", age=20, tw_traits=(("Beautiful/Handsome",), ("Homely",)),
           prefix="fam"):
    """{cid: sheet}, parents, info for a couple, an elder child and twins `tw`."""
    fa, mo, el = f"{prefix}_fa", f"{prefix}_mo", f"{prefix}_el"
    info = {fa: {"sex": "Male", "age": 50, "traits": []},
            mo: {"sex": "Female", "age": 47, "traits": ["Comely"]},
            el: {"sex": "Male", "age": 24, "traits": []}}
    for c, t in zip(tw, tw_traits):
        info[c] = {"sex": sex, "age": age, "traits": list(t)}
    sheets = {c: P.roll_physique(c, i["sex"], i["age"], i["traits"])
              for c, i in info.items()}
    parents = {c: [fa, mo] for c in [el] + list(tw)}
    return sheets, parents, info


def mark(sheets, info, anchor, follower):
    info[follower]["traits"] = P.twin_traits(info[anchor]["traits"], info[follower]["traits"])
    P.lock_to_anchor(sheets[follower], sheets[anchor], anchor, info[follower]["traits"],
                     info[anchor]["traits"])


tw = pair_ids(True, "hz")
sheets, parents, info = family(tw)
a, f = tw
mark(sheets, info, a, f)
check("marked follower carries twin_anchor", P.twin_anchor_of(sheets[f]) == a)
check("marked follower took the anchor's look trait, lost its own",
      info[f]["traits"] == ["Beautiful/Handsome"])
ok_all = True
for n, (order, keep) in enumerate([(None, False), (sorted(sheets, reverse=True), False),
                                   (sorted(sheets), True), ([f, a], False)]):
    P.harmonise_sheets(sheets, parents, order=order, info=info, keep_anchors=keep)
    same = body(sheets[f]) == body(sheets[a])
    ok_all &= same
    if not same:
        diff = {k for k in set(body(sheets[f])) | set(body(sheets[a]))
                if body(sheets[f]).get(k) != body(sheets[a]).get(k)}
        print(f"   pass {n}: fields apart {sorted(diff)}")
check("follower == anchor after four harmoniser passes (orders, kept anchors)", ok_all)
check("the rolled map is copied too", sheets[f].get("rolled") == sheets[a].get("rolled"))
check("a settled family re-harmonises to no change (idempotent)",
      P.harmonise_sheets(sheets, parents, info=info) == set())
check("follower keeps the flag through the passes", P.twin_anchor_of(sheets[f]) == a)

# Only the follower in the pass, the anchor read-only (the DB's targeted form).
fixed = {c: s for c, s in sheets.items() if c != f}
fs = {f: json.loads(json.dumps(sheets[f]))}
P.harmonise_sheets(fs, parents, fixed=fixed, info=info, keep_anchors=True)
check("follower alone, anchor fixed: still the anchor's sheet", body(fs[f]) == body(sheets[a]))

# An affliction the follower has and the anchor lacks marks only the follower.
tw2 = pair_ids(True, "hb")
sheets2, parents2, info2 = family(tw2, sex="Male", age=30,
                                  tw_traits=(("Strong",), ("Hunchbacked",)), prefix="hb")
a2, f2 = tw2
mark(sheets2, info2, a2, f2)
P.harmonise_sheets(sheets2, parents2, info=info2)
check("Hunchbacked follower: its own sloped shoulders, else the anchor's sheet",
      sheets2[f2].get("shoulders") == "sloped"
      and body(sheets2[f2], ("shoulders", "rolled")) == body(sheets2[a2], ("shoulders", "rolled")))
check("Hunchbacked follower keeps its affliction and takes Strong",
      sorted(info2[f2]["traits"]) == ["Hunchbacked", "Strong"])
# The ANCHOR's affliction is not inherited: a hunchback's twin settles its own
# shoulders (inside its parents' band), and takes every other field.
hump_case = None
for i in range(400):
    ids = pair_ids(True, f"ha{i}_")
    s_, par_, inf_ = family(ids, sex="Male", age=30,
                            tw_traits=(("Hunchbacked",), ()), prefix=f"ha{i}")
    if s_[ids[1]].get("shoulders") != "sloped":
        hump_case = (ids, s_, par_, inf_)
        break
ids, s_, par_, inf_ = hump_case
mark(s_, inf_, ids[0], ids[1])
for _ in range(3):
    P.harmonise_sheets(s_, par_, info=inf_)
sc = P.ORDINAL_SCALES["shoulders"]
pv = [sc.index(s_[q]["shoulders"]) for q in par_[ids[1]]]
fv = sc.index(s_[ids[1]]["shoulders"])
check("Hunchbacked ANCHOR: the follower's shoulders are its own, in its parents' band",
      s_[ids[0]]["shoulders"] == "sloped" and s_[ids[1]]["shoulders"] != "sloped"
      and min(pv) - 1 <= fv <= max(pv) + 1, str((s_[ids[1]]["shoulders"], pv)))
check("Hunchbacked ANCHOR: every other field is the anchor's",
      body(s_[ids[1]], ("shoulders", "rolled")) == body(s_[ids[0]], ("shoulders", "rolled")))
snap_ = json.dumps(s_, sort_keys=True)
P.harmonise_sheets(s_, par_, info=inf_)
check("Hunchbacked ANCHOR: a further pass changes nothing",
      json.dumps(s_, sort_keys=True) == snap_)

# An ANCHORED anchor (the lord's father, pulled toward his son's picks): the
# twin copies the anchored map with the body, so the same fields are exempt.
sheets4, parents4, info4 = family(pair_ids(True, "an"), sex="Male", age=50,
                                  tw_traits=((), ()), prefix="an")
a4, f4 = sorted(c for c in sheets4 if c.startswith("an") and "_" not in c)
kid4 = "an_lordkid"
info4[kid4] = {"sex": "Male", "age": 25, "traits": []}
sheets4[kid4] = P.roll_physique(kid4, "Male", 25, [])
P.apply_picks(sheets4[kid4], {"body_shape": "slight", "height_cm": 186}, "Male", 25, [], cid=kid4)
parents4[kid4] = [a4, "an_wife"]
info4["an_wife"] = {"sex": "Female", "age": 48, "traits": []}
sheets4["an_wife"] = P.roll_physique("an_wife", "Female", 48, [])
mark(sheets4, info4, a4, f4)
for _ in range(2):
    P.harmonise_sheets(sheets4, parents4, info=info4)
check("anchored anchor: the follower carries the same anchored map and body",
      bool(sheets4[a4].get(P.ANCHORED_KEY))
      and sheets4[f4].get(P.ANCHORED_KEY) == sheets4[a4].get(P.ANCHORED_KEY)
      and body(sheets4[f4]) == body(sheets4[a4]))

# The follower's own beard stays its own.
sheets2[f2][P.FACIAL_HAIR_KEY] = "clean-shaven"
sheets2[a2][P.FACIAL_HAIR_KEY] = "long beard"
P.harmonise_sheets(sheets2, parents2, info=info2)
check("the follower's beard is its own",
      sheets2[f2].get(P.FACIAL_HAIR_KEY) == "clean-shaven")

# The lord as anchor: his picks shape his sheet; the follower copies the
# result but not the picks.
tw3 = pair_ids(True, "ld")
lord3, fol3 = tw3[1], tw3[0]
sheets3, parents3, info3 = family(tw3, sex="Male", age=22, tw_traits=((), ()), prefix="ld")
P.apply_picks(sheets3[lord3], {"hair_colour": "black", "eye_colour": "green"},
              "Male", 22, [], cid=lord3)
plan3 = P.identical_twin_plan([tw3], {c: "Male" for c in tw3}, lord_id=lord3)
check("lord case: the follower is the lower id", plan3 == {fol3: lord3})
mark(sheets3, info3, lord3, fol3)
for _ in range(2):
    P.harmonise_sheets(sheets3, parents3, info=info3)
check("lord anchor: follower == the lord's picked sheet after harmonising",
      body(sheets3[fol3]) == body(sheets3[lord3])
      and sheets3[fol3].get("hair_colour") == "black")
check("lord anchor: the follower carries no picks of its own",
      P.PICKED_KEY not in sheets3[fol3])

# ---------------------------------------------------------------------------
# 3. fraternal twins are untouched vs. the code as it was
# ---------------------------------------------------------------------------
print("\n--- fraternal twins vs HEAD ---")
repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
head_src = None
try:
    head_src = subprocess.run(
        ["git", "-C", repo, "show", "HEAD:backend/db/physique.py"],
        capture_output=True, check=True).stdout.decode("utf-8")
except Exception as exc:
    print(f"   (git show failed: {exc})")
check("HEAD physique.py read from git", bool(head_src))
if head_src:
    OLD = types.ModuleType("physique_head")
    exec(compile(head_src, "physique_head.py", "exec"), OLD.__dict__)
    twf = pair_ids(False, "fr")
    s_new, par, inf = family(twf, prefix="fr")
    s_old = json.loads(json.dumps(s_new))
    P.harmonise_sheets(s_new, par, info=inf)
    OLD.harmonise_sheets(s_old, par, info=inf)
    check("a fraternal family harmonises exactly as HEAD did", s_new == s_old)
    check("fraternal twins are not flagged",
          not any(P.twin_anchor_of(s) for s in s_new.values()))
    # the body stream: the roll itself is HEAD's
    same_roll = all(P.roll_physique(c, "Female", a_, t) == OLD.roll_physique(c, "Female", a_, t)
                    for c in ("x1", "ch_00ff00ff", "3f2a") for a_ in (0, 7, 30)
                    for t in ([], ["Albino"], ["Hunchbacked"]))
    check("roll_physique is HEAD's (the body stream untouched)", same_roll)

# ---------------------------------------------------------------------------
# 4. the forge marker and the prose gate
# ---------------------------------------------------------------------------
print("\n--- the forge (population_engine) ---")
from db import population_engine as PE  # noqa: E402


class Soul:
    def __init__(self, cid, gender, age, traits=(), twin_ids=()):
        self.id, self.gender, self.age = cid, gender, age
        self.name = cid
        self.physical_traits = list(traits)
        self.visible_traits = []
        self.twin_ids = list(twin_ids)
        self.physique = json.dumps(P.roll_physique(cid, gender, age, list(traits)))
        self.goals, self.secret = [], ""


class Realm:
    def __init__(self, souls):
        self.characters = [{"char": s} for s in souls]


idp = pair_ids(True, "rid")
frp = pair_ids(False, "rfr")
mxp = pair_ids(True, "rmx")
lop = pair_ids(True, "rlo")
souls = [
    Soul(idp[0], "Female", 18, ["Comely"], [idp[1]]),
    Soul(idp[1], "Female", 18, ["Blind"], [idp[0]]),
    Soul(frp[0], "Male", 18, [], [frp[1]]),
    Soul(frp[1], "Male", 18, ["Strong"], [frp[0]]),
    Soul(mxp[0], "Male", 18, [], [mxp[1]]),
    Soul(mxp[1], "Female", 18, [], [mxp[0]]),
    Soul(lop[0], "Male", 30, [], [lop[1]]),
    Soul(lop[1], "Male", 30, ["Giant"], [lop[0]]),
]
by = {s.id: s for s in souls}
before = {s.id: s.physique for s in souls}
plan = PE.mark_identical_twins(Realm(souls), lord_id=lop[1])
check("forge plan: the identical pair and the lord's pair only",
      plan == {idp[1]: idp[0], lop[0]: lop[1]}, str(plan))
check("forge: the follower's sheet is the anchor's, flagged",
      body(json.loads(by[idp[1]].physique)) == body(json.loads(by[idp[0]].physique))
      and P.twin_anchor_of(json.loads(by[idp[1]].physique)) == idp[0])
check("forge: follower traits = its own affliction + the anchor's looks",
      by[idp[1]].physical_traits == ["Blind", "Comely"])
check("forge: the lord's twin takes his Giant",
      by[lop[0]].physical_traits == ["Giant"])
check("forge: fraternal and mixed-sex sheets untouched",
      all(by[c].physique == before[c] for c in frp + mxp))
check("forge: fraternal traits untouched", by[frp[1]].physical_traits == ["Strong"])

# harmonise_gen_skin keeps the lock (no parent links in this fake realm: a
# founder pass — the follower still copies its anchor).
PE._gen_parent_links = lambda realm: {}
PE.harmonise_gen_skin(Realm(souls))
check("forge: harmonise_gen_skin keeps the follower locked",
      body(json.loads(by[idp[1]].physique)) == body(json.loads(by[idp[0]].physique)))

# _twin_aware_batches puts the anchor first; _enrich_batch hands the look on
# to an identical twin only.
order_list = [{"char": by[idp[1]]}, {"char": by[idp[0]]},
              {"char": by[frp[0]]}, {"char": by[frp[1]]}]
batches = PE._twin_aware_batches(order_list, 1)
first_of = {tuple(sorted(e["char"].id for e in b)): b[0]["char"].id for b in batches}
check("prose: the anchor is written first in its cluster",
      first_of.get(tuple(idp)) == idp[0])

seen_look = {}


def _fake_call(client, entry, relationships_map, rules, is_child, twin_appearance=None):
    seen_look[entry["char"].id] = twin_appearance
    return "desc of " + entry["char"].id


def _fake_apply(char, data):
    char.physical_description = data


PE._whole_soul_call = _fake_call
PE._apply_whole_soul = _fake_apply
for b in batches:
    PE._enrich_batch(None, b, "", "", {}, whole_rules="rules", is_child=False)
check("prose: the identical follower is handed its anchor's description",
      seen_look.get(idp[1]) == "desc of " + idp[0])
check("prose: the anchor is handed nothing", seen_look.get(idp[0]) is None)
check("prose: fraternal twins are handed nothing",
      seen_look.get(frp[0]) is None and seen_look.get(frp[1]) is None)

# ---------------------------------------------------------------------------
# 5. the graph: the portrait seed, the in-play birth, level-up, the DB passes
# ---------------------------------------------------------------------------
print("\n--- the graph ---")
from db import lifecycle_engine as LE  # noqa: E402
from db import portrait as PT  # noqa: E402
from db.level_up import level_up_child  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

db = kuzu.Database(world_paths.db_file())
conn = kuzu.Connection(db)


def sheet_of(cid):
    res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.physique", {"id": cid})
    return P.get_physique(res.get_next()[0]) if res.has_next() else None


def traits_of(cid):
    res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.physical_traits", {"id": cid})
    return list(res.get_next()[0] or []) if res.has_next() else None


def parent_of(p, c):
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p, "k": c})
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": p, "k": c})


# Founder twins (no parents): the follower's seed is the anchor's.
fo = pair_ids(True, "tip_fo")
for c in fo:
    insert_placeholder_char(conn, c, "Twin " + c, datetime.date(1040, 3, 3), "Male")
plan = P.lock_identical_twins_db(conn, fo)
check("graph: founder twins locked", plan == {fo[1]: fo[0]})
check("graph: founder follower's seed is the anchor's (not its own)",
      PT.dynasty_seed(conn, fo[1]) == PT.dynasty_seed(conn, fo[0]) == PT.portrait_seed(fo[0])
      and PT.portrait_seed(fo[1]) != PT.portrait_seed(fo[0]))
check("graph: twin_anchor_db names the anchor, None for the anchor itself",
      P.twin_anchor_db(conn, fo[1]) == fo[0] and P.twin_anchor_db(conn, fo[0]) is None)

# Twins with parents, the follower's own face-sport roll firing.
sport = None
for i in range(20000):
    ids = sorted([f"tip_sp{i}a", f"tip_sp{i}b"])
    if (P.identical_twin_roll(ids)
            and random.Random(f"face-sport:{ids[1]}").random() < PT._FACE_MUTATION_P
            and random.Random(f"face-sport:{ids[0]}").random() >= PT._FACE_MUTATION_P):
        sport = ids
        break
insert_placeholder_char(conn, "tip_sp_fa", "Father Sp", datetime.date(1010, 1, 1), "Male")
insert_placeholder_char(conn, "tip_sp_mo", "Mother Sp", datetime.date(1015, 1, 1), "Female")
for c in sport:
    insert_placeholder_char(conn, c, "Twin " + c, datetime.date(1045, 5, 5), "Female")
    parent_of("tip_sp_fa", c)
    parent_of("tip_sp_mo", c)
P.lock_identical_twins_db(conn, sport)
check("graph: a follower whose own face-sport fires still wears the anchor's seed",
      PT.dynasty_seed(conn, sport[1]) == PT.dynasty_seed(conn, sport[0])
      and PT.dynasty_seed(conn, sport[0]) != PT.portrait_seed(sport[1]))
check("graph: parented follower == anchor after the lock",
      body(sheet_of(sport[1])) == body(sheet_of(sport[0])))

# The in-play birth: a mother, a father, a due day that makes same-sex twins.
insert_placeholder_char(conn, "tip_mum", "Aelfgifu Tipper", datetime.date(1040, 1, 1), "Female")
insert_placeholder_char(conn, "tip_dad", "Wulfric Tipper", datetime.date(1036, 1, 1), "Male")


def kid(seed):
    return f"ch_{zlib.crc32(('birth|' + seed).encode()) & 0xFFFFFFFF:08x}"


def find_due(identical, start):
    for d in range(start, start + 400000):
        seed = f"tip_mum|{d}"
        if LE.h01(f"twins|{seed}") >= LE.TWINS_P:
            continue
        s1 = LE.h01(f"sex|{seed}") < 0.5
        s2 = LE.h01(f"sex|{seed}|t2") < 0.5
        if s1 != s2:
            continue
        if P.identical_twin_roll([kid(seed), kid(seed + "|t2")]) == identical:
            return d
    raise RuntimeError("no due day found")


day0 = datetime.date(1066, 6, 1).toordinal()
d_id = find_due(True, day0)
d_fr = find_due(False, d_id + 1)


def birth(d):
    mother = {"cid": "tip_mum", "name": "Aelfgifu Tipper",
              "due": datetime.date.fromordinal(d), "by": "tip_dad",
              "noble": False, "placeholder": True, "roles": ["Player"]}
    LE._give_birth(conn, mother, d, None, {})
    return sorted([kid(f"tip_mum|{d}"), kid(f"tip_mum|{d}|t2")])


ib = birth(d_id)
check("in-play: both identical twins delivered", all(sheet_of(c) for c in ib))
ia, ifo = ib
check("in-play: the follower is flagged to the lowest id",
      P.twin_anchor_of(sheet_of(ifo)) == ia and P.twin_anchor_of(sheet_of(ia)) is None)
check("in-play: follower == anchor", body(sheet_of(ifo)) == body(sheet_of(ia)))
check("in-play: the follower's seed is the anchor's",
      PT.dynasty_seed(conn, ifo) == PT.dynasty_seed(conn, ia))
fb = birth(d_fr)
check("in-play: fraternal same-sex twins delivered and NOT flagged",
      all(sheet_of(c) for c in fb) and not any(P.twin_anchor_of(sheet_of(c)) for c in fb))
# a replay converges (idempotent)
snap = {c: sheet_of(c) for c in ib}
birth(d_id)
check("in-play: a replay of the birth changes nothing",
      all(sheet_of(c) == snap[c] for c in ib))

# Level-up at two, both twins: still locked.
lvl_day = datetime.date.fromordinal(d_id).replace(year=datetime.date.fromordinal(d_id).year + 2).toordinal()
for c in ib:
    level_up_child(conn, c, day_ord=lvl_day, events=None, dress=False)
check("level-up: follower still == anchor after both turn two",
      body(sheet_of(ifo)) == body(sheet_of(ia)) and P.twin_anchor_of(sheet_of(ifo)) == ia)

# Every DB harmoniser pass: the anchor alone targeted, the follower alone,
# then the whole world.
P.harmonise_skin_lines_db(conn, [ia])
ok1 = body(sheet_of(ifo)) == body(sheet_of(ia))
P.harmonise_skin_lines_db(conn, [ifo])
ok2 = body(sheet_of(ifo)) == body(sheet_of(ia))
P.harmonise_skin_lines_db(conn)
ok3 = all(body(sheet_of(f_)) == body(sheet_of(a_))
          for a_, f_ in ((ia, ifo), (fo[0], fo[1]), (sport[0], sport[1])))
check("DB passes: anchor targeted / follower targeted / whole world keep the lock",
      ok1 and ok2 and ok3, f"{ok1} {ok2} {ok3}")

# The targeted pass on an ANCHOR writes its follower with it.
p_a = sheet_of(ia)
new_len = "collar" if p_a.get("hair_length") != "collar" else "cropped"
p_a["hair_length"] = new_len       # a new ROLL for the anchor (no rolled entry)
conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
             {"id": ia, "p": json.dumps(p_a)})
P.harmonise_skin_lines_db(conn, [ia])
check("DB: an anchor re-settled on its own carries its follower with it",
      sheet_of(ia).get("hair_length") == new_len
      and body(sheet_of(ifo)) == body(sheet_of(ia)))

# #9: Deaf trait removed from worldgen/wizard, while legacy saves tolerate it.
from db import world_params as WP, generator as G, portrait as PT, edge_memory_engine as EM
check("#9: Deaf absent from pickable_physical",
      "Deaf" not in (WP.pickable_physical().get("independent") or []))
deaf_rejected = False
try:
    WP.WorldGenParams.from_json({"player": {"physical_traits": ["Deaf"]}}).validate()
except ValueError:
    deaf_rejected = True
check("#9: WorldGenParams rejects Deaf with ValueError", deaf_rejected)
_rng_state = random.getstate()
random.seed(9001)
_emitted_deaf = any("Deaf" in (G.generate_character(f"Roll{i}", 24, "Male", "Guard", current_date=datetime.date(1066, 1, 1)).physical_traits or []) for i in range(250))
random.setstate(_rng_state)
check("#9: generate_character never emits Deaf over 250 rolls", not _emitted_deaf)
_legacy_sheet = P.roll_physique("legacy_deaf", "Female", 26, ["Deaf"])
_legacy_ok = bool(
    P.describe_physique(_legacy_sheet, "Female", 26, cid="legacy_deaf", physical_traits=["Deaf"])
    and P.physique_rows(_legacy_sheet, "Female", 26, cid="legacy_deaf", physical_traits=["Deaf"])
    and PT.compose({"id": "legacy_deaf", "name": "Legacy Test", "gender": "Female", "physique": _legacy_sheet, "physical_traits": ["Deaf"], "visible_traits": ["Calm"]}, 26, [])
    and EM.trait_with_desc("Deaf") == "Deaf"
)
check("#9: legacy character with Deaf renders cleanly in physique/portrait/edge_memory", _legacy_ok)

conn.close()
db.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for n in FAILED:
    print("  FAILED: " + n)
sys.exit(1 if FAILED else 0)
