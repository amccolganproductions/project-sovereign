"""
Physique probe: backfill completeness + idempotence on a temp world copy,
trait->body coherence (Giants tall, Frail never brawny, weight tracks height),
child differentiation, deterministic re-rolls, distribution sanity over 2000
fresh rolls, and the Beautiful-vs-Hideous feature bias.

FACIAL HAIR (2026-09-26): women never carry it, nobody under 15 is said to have
any, 15-17 only the first down or clean-shaven, Latin clergy shave, Orthodox
clergy never do, the body stream is untouched (a frozen fingerprint of the
sheet as it was rolled BEFORE the beard existed), a secret faith never reaches
the face, a balding head greys its beard, and the stamp pass is write-once,
idempotent and touches no other field.

Run under the wrapper (temp world copy; safe while the server runs):
    powershell -File backend\\db\\run_probe.ps1 physique_probe.py
"""
import datetime
import hashlib
import json
import os
import sys
import uuid
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import physique as P  # noqa: E402
from db import world_paths  # noqa: E402
from db.physique import (  # noqa: E402
    describe_physique,
    ensure_physique,
    figure_of,
    get_physique,
    roll_physique,
)

# THE BODY STREAM IS FROZEN. sha256 over the 22 body/face fields roll_physique
# returned for the fixed soul set below, taken from the code AS IT WAS before
# facial hair existed. The beard draws from its own stream; if this moves, a
# draw was added to (or moved inside) roll_physique's stream and every soul in
# every existing world has been silently re-bodied. Appending a NEW field does
# not move it — only the 22 named keys are hashed.
BODY_KEYS = ("arms", "body_fat", "body_shape", "bust", "chest", "complexion",
             "eye_colour", "eye_shape", "face_shape", "feet", "hair_colour",
             "hair_length", "hair_texture", "height_cm", "hips", "jaw", "legs",
             "mouth", "nose", "shoulders", "waist", "weight_kg")
BODY_FINGERPRINT = "7c8b8c8aefce250286b33571b68b31f479c522ae469c8c3dda96694b61e989b2"
_FP_TRAITS = [[], ["Beautiful/Handsome"], ["Comely"], ["Homely"], ["Hideous"], ["Strong"],
              ["Frail"], ["Giant"], ["Dwarf"], ["Albino"], ["Hunchbacked"], ["Gluttonous"],
              ["Lazy"], ["Strong", "Gluttonous"], ["Frail", "Comely"]]
_FP_AGES = [0, 3, 8, 12, 13, 14, 15, 16, 17, 18, 19, 25, 30, 40, 45, 50, 55, 59, 60, 65, 70, 80]
BEARD_WORDS = ("beard", "moustache", "clean-shaven")


def _fingerprint_cases():
    """~500 souls across both id shapes, ages, sexes and traits."""
    out = []
    for i in range(520):
        if i % 3 == 0:
            cid = str(uuid.UUID(int=(i * 2654435761) % (1 << 128), version=4))
        elif i % 3 == 1:
            cid = "ch_%08x" % zlib.crc32(f"snap-{i}".encode())
        else:
            cid = f"snap-{i}"
        out.append((cid, ("Male", "Female", "male", "female", "M")[i % 5],
                    _FP_AGES[i % len(_FP_AGES)], _FP_TRAITS[(i // 2) % len(_FP_TRAITS)]))
    return out


def _body_fingerprint(**beard_kw):
    h = hashlib.sha256()
    for cid, sex, age, traits in _fingerprint_cases():
        p = roll_physique(cid, sex, age, traits, **beard_kw)
        h.update(json.dumps({k: p[k] for k in BODY_KEYS}, sort_keys=True).encode() + b"\n")
    return h.hexdigest()

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main():
    print("=== physique probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    # --- backfill completeness + idempotence --------------------------------
    first = ensure_physique(conn)
    print(f"  backfill pass 1 rolled {first} bodies")
    empty = rows(conn, "MATCH (c:Character) WHERE coalesce(c.physique,'') = '' RETURN count(c)")[0][0]
    check("backfill leaves no empty sheets", empty == 0, f"({empty} empty)")
    second = ensure_physique(conn)
    check("backfill is idempotent (second run rolls 0)", second == 0, f"({second})")

    # --- world coherence ------------------------------------------------------
    today_r = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = today_r[0][0] if today_r else datetime.date(1066, 1, 1)

    def age_of(dob):
        if not dob:
            return 30
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

    people = rows(conn, "MATCH (c:Character) RETURN c.id, c.dob, c.gender, "
                        "c.physical_traits, c.physique LIMIT 4000")
    bad_giant = bad_dwarf = bad_strong = bad_frail = bad_bmi = 0
    bad_child = bad_bust = 0
    n_checked = 0
    for cid, dob, gender, traits, raw in people:
        p = get_physique(raw)
        if not p:
            continue
        n_checked += 1
        t = list(traits or [])
        a = age_of(dob)
        h, w = p.get("height_cm", 0), p.get("weight_kg", 0)
        if h and w:
            bmi = w / ((h / 100.0) ** 2)
            if not (13.5 <= bmi <= 41):
                bad_bmi += 1
        if "Giant" in t and a >= 19 and h < 190:
            bad_giant += 1
        if "Dwarf" in t and a >= 19 and h > 145:
            bad_dwarf += 1
        if "Strong" in t and (p.get("arms") == "thin" or p.get("body_shape") in ("slight", "lean")):
            bad_strong += 1
        if "Frail" in t and (p.get("arms") == "brawny" or p.get("shoulders") == "massive"
                             or p.get("body_shape") in ("stout", "broad")):
            bad_frail += 1
        if a < 13:
            if p.get("bust"):
                bad_bust += 1
            # An albino child's hair is white by the trait (it is the colour it was born with, not greying)
            if p.get("hair_colour") in ("grey", "white", "balding") and "Albino" not in t:
                bad_child += 1
            if h > 175:
                bad_child += 1
    print(f"  checked {n_checked} stored sheets")
    check("weight tracks height (BMI 13.5-41 everywhere)", bad_bmi == 0, f"({bad_bmi})")
    check("adult Giants stand >= 190 cm", bad_giant == 0, f"({bad_giant})")
    check("adult Dwarfs stand <= 145 cm", bad_dwarf == 0, f"({bad_dwarf})")
    check("the Strong are never thin-armed or slight", bad_strong == 0, f"({bad_strong})")
    check("the Frail are never brawny, massive or stout", bad_frail == 0, f"({bad_frail})")
    check("children carry no bust", bad_bust == 0, f"({bad_bust})")
    check("children: no grey hair, child heights", bad_child == 0, f"({bad_child})")

    # --- determinism ------------------------------------------------------------
    a1 = roll_physique("probe-cid-1", "Female", 28, ["Comely"])
    a2 = roll_physique("probe-cid-1", "Female", 28, ["Comely"])
    check("same soul rolls the same body", a1 == a2)
    a3 = roll_physique("probe-cid-2", "Female", 28, ["Comely"])
    check("different souls differ", a1 != a3)

    # --- distribution sanity over 2000 fresh rolls ------------------------------
    N = 2000
    shapes = {}
    pretty_hits = plain_hits = 0
    pretty_n = plain_n = 0
    for i in range(N):
        sex = "Female" if i % 2 else "Male"
        traits = ["Beautiful/Handsome"] if i % 4 == 0 else (["Hideous"] if i % 4 == 1 else [])
        p = roll_physique(f"dist-{i}", sex, 30, traits)
        shapes[p["body_shape"]] = shapes.get(p["body_shape"], 0) + 1
        pleasing = int(p["eye_shape"] in ("almond", "wide-set")) + \
            int(p["face_shape"] in ("oval", "heart")) + \
            int(p["complexion"] in ("fair", "freckled"))
        if i % 4 == 0:
            pretty_hits += pleasing
            pretty_n += 1
        elif i % 4 == 1:
            plain_hits += pleasing
            plain_n += 1
    print(f"  shapes over {N}: {shapes}")
    check("all six shapes occur", len(shapes) == 6, f"({sorted(shapes)})")
    check("no shape dominates (>60%)", max(shapes.values()) / N <= 0.60,
          f"(max {max(shapes.values()) / N:.2f})")
    pretty_rate = pretty_hits / max(1, pretty_n)
    plain_rate = plain_hits / max(1, plain_n)
    print(f"  pleasing-feature score: Beautiful {pretty_rate:.2f} vs Hideous {plain_rate:.2f}")
    check("beauty biases features (clearly separated)", pretty_rate > plain_rate + 0.25)

    # --- Beautiful hard-veto: NO blemished skin or gaunt face, at any age -------
    blemished = []
    for i in range(3000):
        a = 14 + (i % 66)  # youths through elders — the weathered/gaunt bands included
        p = roll_physique(f"veto-{i}", "Female" if i % 2 else "Male", a, ["Beautiful/Handsome"])
        if p["complexion"] in ("pocked", "blotchy") or p["face_shape"] == "gaunt":
            blemished.append((i, a, p["complexion"], p["face_shape"]))
    check("the Beautiful never bear pocked/blotchy skin or a gaunt face",
          not blemished, f"({len(blemished)} e.g. {blemished[:3]})")

    # --- Strong is a beefcake: thick/brawny arms, never sinewy/thin ------------
    sinewy_strong = 0
    for i in range(3000):
        p = roll_physique(f"beef-{i}", "Female" if i % 2 else "Male", 20 + (i % 45), ["Strong"])
        if p["arms"] in ("sinewy", "thin"):
            sinewy_strong += 1
    check("the Strong are a beefcake (thick/brawny arms, never sinewy)", sinewy_strong == 0,
          f"({sinewy_strong})")

    # --- complexion is EARNED BY AGE: no weathered under 35, no pox under 16 ---
    too_young = []
    for i in range(3000):
        a = 13 + (i % 22)  # 13..34 — weathered must never appear here
        p = roll_physique(f"agecomp-{i}", "Female" if i % 2 else "Male", a, [])
        if p["complexion"] == "weathered":
            too_young.append((a, "weathered"))
        if a < 16 and p["complexion"] in ("pocked", "blotchy"):
            too_young.append((a, p["complexion"]))
    check("complexion is earned by age (no weathered <35, no pox/blotch <16)",
          not too_young, f"({too_young[:3]})")

    # --- the Comely are never blotchy (pocked stays possible but rare) ---------
    blotchy_comely = 0
    for i in range(3000):
        p = roll_physique(f"comely-{i}", "Female" if i % 2 else "Male", 16 + (i % 60), ["Comely"])
        if p["complexion"] == "blotchy":
            blotchy_comely += 1
    check("the Comely are never blotchy", blotchy_comely == 0, f"({blotchy_comely})")

    # --- the face follows the body: no gaunt face on a fleshy body -------------
    gaunt_on_fat = 0
    for i in range(4000):
        p = roll_physique(f"fatface-{i}", "Female" if i % 2 else "Male", 20 + (i % 50), [])
        if p["body_fat"] in ("soft", "stout-fat") and p["face_shape"] == "gaunt":
            gaunt_on_fat += 1
    check("no gaunt face on a soft/stout body", gaunt_on_fat == 0, f"({gaunt_on_fat})")

    # --- elders weather; the young never do ------------------------------------
    old_weathered = sum(
        1 for i in range(2000)
        if roll_physique(f"elder-{i}", "Male", 70, [])["complexion"] == "weathered")
    check("elders lean weathered (a 70yo well over a quarter of rolls)",
          old_weathered > 500, f"({old_weathered}/2000)")

    # --- consumers ---------------------------------------------------------------
    line = describe_physique(a1, "Female", 28)
    print(f"  describe: {line}")
    check("describe carries the metrics", "cm" in line and "kg" in line and "hair" in line)
    fig = figure_of(a1, "Female", 28, ["Comely"])
    check("figure_of carries the silhouette fields",
          all(k in fig for k in ("sex", "age_bucket", "height_cm", "shape",
                                 "shoulders", "waist", "hips", "bust", "body_fat")))
    check("figure_of never leaks exact age", "age" not in fig or fig.get("age_bucket") in
          ("child", "youth", "adult", "elder"))
    kid = roll_physique("probe-kid", "Male", 8, [])
    check("an eight-year-old is small", kid["height_cm"] < 140, f"({kid['height_cm']}cm)")
    fig_kid = figure_of(kid, "Male", 8, [])
    check("child bucket", fig_kid["age_bucket"] == "child")
    check("stored sheets parse as JSON", get_physique(json.dumps(a1)) == a1)

    facial_hair_checks(conn)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return 1 if FAIL else 0


def _says_beard(line):
    return any(w in (line or "") for w in BEARD_WORDS)


def facial_hair_checks(conn):
    print("  --- facial hair ---")
    STYLES = set(P.FACIAL_HAIR_STYLES)

    # --- the body stream is untouched ---------------------------------------
    check("body fingerprint unchanged (no faith passed)",
          _body_fingerprint() == BODY_FINGERPRINT)
    check("body fingerprint unchanged (faith + clergy passed, beard stamped)",
          _body_fingerprint(religion_id="rel_orthodox", roles=["Priest"],
                            is_noble=True) == BODY_FINGERPRINT)
    stamped_ok = True
    for cid, sex, age, traits in _fingerprint_cases():
        plain = roll_physique(cid, sex, age, traits)
        withb = roll_physique(cid, sex, age, traits, religion_id="rel_sunni",
                              roles=["Resident"], is_noble=False)
        fem = sex.lower().startswith("f")
        if "facial_hair" in plain or (fem and "facial_hair" in withb) \
                or (not fem and withb.get("facial_hair") not in STYLES):
            stamped_ok = False
        withb.pop("facial_hair", None)
        if withb != plain:
            stamped_ok = False
    check("roll_physique stamps men only, only when the faith is given, "
          "and every other field is identical", stamped_ok)

    # --- women never; boys never; youths only the down --------------------------
    fem_key = fem_phrase = 0
    for i in range(2000):
        faith = ("rel_orthodox", "rel_jewish", "rel_norse", "rel_catholic", P.SECULAR)[i % 5]
        p = roll_physique(f"fh-f-{i}", "Female", 15 + i % 60, [], religion_id=faith,
                          roles=["Priestess"] if i % 3 == 0 else ["Resident"])
        fem_key += "facial_hair" in p
        fem_phrase += _says_beard(describe_physique(p, "Female", 15 + i % 60, cid=f"fh-f-{i}"))
        p["facial_hair"] = "full beard"   # even a corrupted sheet says nothing of a woman
        fem_phrase += _says_beard(describe_physique(p, "Female", 30, cid=f"fh-f-{i}"))
    check("no woman carries facial_hair", fem_key == 0, f"({fem_key})")
    check("no woman is described with a beard or a shave", fem_phrase == 0, f"({fem_phrase})")

    boy_phrase = youth_bad = 0
    for i in range(2000):
        a = i % 18
        p = roll_physique(f"fh-b-{i}", "Male", a, [], religion_id="rel_orthodox")
        line = describe_physique(p, "Male", a, cid=f"fh-b-{i}")
        style = P.beard_of(p, "Male", a, f"fh-b-{i}")
        if a < 15:
            boy_phrase += _says_beard(line) or style is not None
        else:
            head = line.split("; ")[2]
            ok = (style in ("downy", "clean-shaven")
                  and (("the first down of a beard" in head) != ("clean-shaven" in head))
                  and "moustache" not in head
                  and head.count("beard") == int("first down" in head))
            youth_bad += not ok
        # The same boy grows it on his own: stamped young, read as a man.
        if a < 15 and p.get("facial_hair") not in STYLES:
            boy_phrase += 1
        if a < 15 and P.beard_of(p, "Male", 30, f"fh-b-{i}") != p.get("facial_hair"):
            boy_phrase += 1
    check("nobody under 15 is said to have facial hair (but carries his destiny)",
          boy_phrase == 0, f"({boy_phrase})")
    check("15-17: only 'the first down of a beard' or 'clean-shaven'",
          youth_bad == 0, f"({youth_bad})")

    # --- clergy -----------------------------------------------------------------
    cath = sum(P.roll_facial_hair(f"fh-cc-{i}", 30 + i % 50, "rel_catholic",
                                  ["Resident", ("Priest", "Chaplain", "Bishop", "Monk")[i % 4]])
               == "clean-shaven" for i in range(2000))
    check("Catholic clergy >= 85% clean-shaven over 2000 rolls", cath >= 1700,
          f"({cath}/2000)")
    orth = [P.roll_facial_hair(f"fh-oc-{i}", 25 + i % 60, "rel_orthodox",
                               ["Resident", ("Priest", "Court Priest", "Monk")[i % 3]])
            for i in range(2000)]
    check("Orthodox clergy 100% bearded (full or long) over 2000 rolls",
          all(s in ("full beard", "long beard") for s in orth),
          f"({sorted(set(orth))})")
    # FAITH-AWARE CLERGY: his own faith's catalog titles count, whole-role and
    # any case; another faith's never do; an empty faith checks none.
    sunni_clergy = list(P._BEARD_ROWS["rel_sunni"][1])
    check("a Sunni 'Court Imam' rolls from the Sunni clergy row",
          P._beard_weights("rel_sunni", ["Resident", "Court Imam"]) == sunni_clergy
          and P._beard_weights("rel_sunni", ["court imam"]) == sunni_clergy
          and P._beard_weights("rel_sunni", ["Resident"]) != sunni_clergy)
    imams = [P.roll_facial_hair(f"fh-im-{i}", 40, "rel_sunni", ["Resident", "Court Imam"])
             for i in range(2000)]
    check("...and never wears a style that row forbids (2000 rolls)",
          set(imams) <= {"short beard", "full beard", "long beard"}, f"({sorted(set(imams))})")
    others = all(P._beard_is_clergy([t], False, f) for f, t in (
        ("rel_jewish", "Rabbi"), ("rel_jewish", "Court Rabbi"),
        ("rel_orthodox", "Metropolitan"), ("rel_orthodox", "Hegumen"),
        ("rel_sunni", "Muezzin"), ("rel_sunni", "Grand Mufti"),
        ("rel_cathar", "Perfect"), ("rel_cathar", "Grand Perfect")))
    check("Rabbi / Metropolitan / Hegumen / Muezzin / Perfect count for their own faith",
          others)
    cath_elder = sum(P.roll_facial_hair(f"fh-ce-{i}", 45, "rel_cathar", ["Resident", "Elder"])
                     == "clean-shaven" for i in range(2000))
    check("a Cathar 'Elder' is clergy (>= 85% clean-shaven)", cath_elder >= 1700,
          f"({cath_elder}/2000)")
    elder_lay = sum(P.roll_facial_hair(f"fh-ke-{i}", 45, faith, ["Resident", "Elder"])
                    == P.roll_facial_hair(f"fh-ke-{i}", 45, P.SECULAR, ["Resident"])
                    for i in range(1000) for faith in ("rel_catholic", P.SECULAR, "", None))
    check("an 'Elder' is NOT clergy for a Catholic, secular or faithless soul",
          elder_lay == 4000, f"({elder_lay}/4000)")
    foreign = sum(P.roll_facial_hair(f"fh-fo-{i}", 40, "rel_catholic", ["Resident", title])
                  == P.roll_facial_hair(f"fh-fo-{i}", 40, "rel_catholic", ["Resident"])
                  for i in range(500) for title in ("Court Imam", "Rabbi", "Perfect", "Hegumen"))
    check("another faith's titles never count (a Catholic 'Court Imam' is laity)",
          foreign == 2000, f"({foreign}/2000)")
    check("a title must be the WHOLE role ('Imam's Nephew' is not an Imam)",
          not P._beard_is_clergy(["Imam's Nephew"], False, "rel_sunni"))

    lay = sum(P.roll_facial_hair(f"fh-cl-{i}", 30, "rel_catholic", ["Resident"])
              == P.roll_facial_hair(f"fh-cl-{i}", 30, P.SECULAR) for i in range(3000))
    check("Catholic laity rolls exactly the secular row", lay == 3000, f"({lay}/3000)")
    unk = sum(P.roll_facial_hair(f"fh-u-{i}", 30, faith, ["Priest"])
              == P.roll_facial_hair(f"fh-u-{i}", 30, P.SECULAR, ["Priest"])
              for i in range(1000) for faith in ("", None, "rel_nonsense"))
    check("an empty or unknown faith reads the SECULAR row, never Catholic clergy",
          unk == 3000, f"({unk}/3000)")
    old_long = sum(P.roll_facial_hair(f"fh-e-{i}", 65, P.SECULAR) == "long beard"
                   for i in range(4000))
    young_long = sum(P.roll_facial_hair(f"fh-e-{i}", 40, P.SECULAR) == "long beard"
                     for i in range(4000))
    check("an elder stamped at 60+ is ~3x as likely to wear the long beard",
          old_long > 2 * young_long, f"({old_long} vs {young_long})")

    # --- determinism --------------------------------------------------------------
    det = all(P.roll_facial_hair(f"fh-d-{i}", 40, "rel_jewish", ["Rabbi"])
              == P.roll_facial_hair(f"fh-d-{i}", 40, "rel_jewish", ["Rabbi"])
              and roll_physique(f"fh-d-{i}", "Male", 40, [], religion_id="rel_norse")
              == roll_physique(f"fh-d-{i}", "Male", 40, [], religion_id="rel_norse")
              for i in range(500))
    check("same inputs -> same style (determinism)", det)
    bare = {k: v for k, v in roll_physique("fh-fb", "Male", 40, []).items()}
    check("a keyless sheet derives the secular style from the cid",
          P.beard_of(bare, "Male", 40, "fh-fb") == P.roll_facial_hair("fh-fb", 40, P.SECULAR)
          and P.beard_of(bare, "Male", 40) is None)

    # --- balding greys the beard ---------------------------------------------------
    bald = dict(roll_physique("fh-bald", "Male", 65, []), hair_colour="balding",
                hair_length="shorn", facial_hair="full beard")
    b65 = describe_physique(bald, "Male", 65, cid="fh-bald").split("; ")[2]
    b75 = describe_physique(bald, "Male", 75, cid="fh-bald").split("; ")[2]
    check("balding under 70 -> a grey beard, kept after 'balding'",
          b65.startswith("balding, a full grey beard, "), f"({b65})")
    check("balding from 70 -> a white beard", b75.startswith("balding, a full white beard, "),
          f"({b75})")
    grey = dict(bald, hair_colour="grey", hair_length="collar", facial_hair="forked beard")
    g50 = describe_physique(grey, "Male", 50, cid="fh-bald").split("; ")[2]
    check("45-59 grey hair -> the beard is 'greying X' like the hair",
          ", a forked greying " in g50 and g50.split(" hair, ")[0].split(" greying ")[-1]
          == g50.split(", a forked greying ")[1].split(" beard")[0], f"({g50})")

    # --- the world: a secret faith never reaches the face; the pass is write-once --
    def rows(q, p=None):
        res = conn.execute(q, p or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out

    def sheets():
        return {cid: raw for cid, raw in rows(
            "MATCH (c:Character) RETURN c.id, coalesce(c.physique, '')")}

    gender = {cid: g for cid, g in rows("MATCH (c:Character) RETURN c.id, c.gender")}
    faiths = P._public_faiths(conn)
    nodes = {r[0] for r in rows("MATCH (r:ReligionNode) RETURN r.id")}
    men = sorted(c for c, g in gender.items() if not P._is_female(g))
    # Give up to 200 men a SECRET faith whose row differs from their public one.
    secret_of = {}
    for cid in men:
        if len(secret_of) >= 200:
            break
        pub = P._beard_faith(faiths.get(cid))
        alt = "rel_orthodox" if pub not in ("rel_orthodox", "rel_jewish") else "rel_tengri"
        if alt not in nodes:
            continue
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)", {"c": cid, "r": alt})
        secret_of[cid] = alt
    # Simulate a world forged before the beard: strip every man's key.
    stripped = 0
    for cid, raw in sheets().items():
        p = get_physique(raw)
        if p and "facial_hair" in p:
            p.pop("facial_hair")
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": cid, "p": json.dumps(p)})
            stripped += 1
    before = sheets()
    print(f"  stripped {stripped} keys; {len(secret_of)} men given a secret faith")
    ensure_physique(conn)      # the boot doctor — its beard pass must run with no body missing
    after = sheets()
    touched_women = touched_other = unkeyed = 0
    for cid, raw in before.items():
        pb, pa = get_physique(raw), get_physique(after[cid])
        if P._is_female(gender.get(cid)):
            touched_women += after[cid] != raw
            continue
        if pb is None:
            touched_other += after[cid] != raw
            continue
        unkeyed += "facial_hair" not in pa
        rest = dict(pa)
        rest.pop("facial_hair", None)
        touched_other += rest != pb
    check("the stamp pass (via ensure_physique) keys every man's sheet",
          unkeyed == 0 and len(men) > 0, f"({unkeyed} unkeyed of {len(men)} men)")
    check("the stamp pass never touches a woman's sheet", touched_women == 0,
          f"({touched_women})")
    check("the stamp pass touches no other field", touched_other == 0, f"({touched_other})")
    second = P.ensure_facial_hair(conn)
    check("the stamp pass is idempotent (second run stamps 0, sheets unchanged)",
          second == 0 and sheets() == after, f"({second})")

    today = P._game_today(conn)
    info = {r[0]: r[1:] for r in rows(
        "MATCH (c:Character) RETURN c.id, c.dob, c.roles, coalesce(c.is_noble, false)")}
    public_ok = secret_bites = 0
    for cid, alt in secret_of.items():
        dob, roles, noble = info[cid]
        age = P._age_of(dob, today)
        got = (get_physique(after[cid]) or {}).get("facial_hair")
        want = P.roll_facial_hair(cid, age, faiths.get(cid) or P.SECULAR, list(roles or []), noble)
        public_ok += got == want
        secret_bites += P.roll_facial_hair(cid, age, alt, list(roles or []), noble) != want
    check("a secret faith changes nothing: every stamp follows the PUBLIC faith",
          public_ok == len(secret_of) and len(secret_of) > 0,
          f"({public_ok}/{len(secret_of)})")
    check("...and the check has teeth (the secret faith would have changed some)",
          secret_bites > 0, f"({secret_bites})")

    # A SECRET faith's clergy titles never count: a publicly non-Sunni man who
    # holds the post 'Court Imam' and secretly follows Sunni Islam is stamped
    # from his PUBLIC faith's LAITY row.
    if "rel_sunni" in nodes:
        imam_men = [c for c in men if P._beard_faith(faiths.get(c)) != "rel_sunni"
                    and c not in secret_of][:60]
        same_public = teeth = 0
        for cid in imam_men:
            dob, roles, noble = info[cid]
            new_roles = list(roles or []) + ["Court Imam"]
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                         {"id": cid, "r": new_roles})
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: 'rel_sunni'}) "
                         "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)", {"c": cid})
            p = get_physique(sheets()[cid])
            p.pop("facial_hair", None)
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": cid, "p": json.dumps(p)})
            P.stamp_facial_hair(conn, cid)
            got = (get_physique(sheets()[cid]) or {}).get("facial_hair")
            age = P._age_of(dob, today)
            want = P.roll_facial_hair(cid, age, faiths.get(cid) or P.SECULAR,
                                      list(roles or []), noble)
            same_public += got == want
            teeth += P.roll_facial_hair(cid, age, "rel_sunni", new_roles, noble) != want
        check("a secret faith's clergy title never counts (public laity row kept)",
              same_public == len(imam_men) and len(imam_men) > 0,
              f"({same_public}/{len(imam_men)})")
        check("...and that check has teeth (the Sunni clergy row would differ)",
              teeth > 0, f"({teeth})")

    # Write once: an already-stamped sheet survives a stamp attempt untouched.
    if men:
        cid = men[0]
        raw = sheets()[cid]
        p = get_physique(raw)
        if p is not None:
            p["facial_hair"] = "forked beard"
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": cid, "p": json.dumps(p)})
            wrote = P.stamp_facial_hair(conn, cid)
            kept = (get_physique(sheets()[cid]) or {}).get("facial_hair")
            check("write once: a stamped beard is never overwritten",
                  not wrote and kept == "forked beard", f"({wrote}, {kept})")


if __name__ == "__main__":
    sys.exit(main())
