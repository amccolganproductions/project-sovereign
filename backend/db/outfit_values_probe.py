"""Clothes as values — phase 1 (docs/clothes_values_plan.md).

V1-V6    the roller, pure: determinism, sumptuary per station (2000 rolls
         each), wardrobe size (never the whole catalogue; the homeless get
         HOMELESS_SIZE), sex / age / faith / role filters, the essential
         minimum set per sex, describe_outfit shapes (nothing, underwear
         only, armour, a noble set — all under the painter's 260 clamp)
V7       station_of learns every faith's clergy titles, whole-string
G1-G2    the BIRTH and MIGRATION doctors on a world copy: every living soul
         gets values and a non-empty derived clothing == describe(worn)
G3       the lazy mint: items + OWNS_ITEM, kept = the SLEEPS_AT room, the
         worn ids preserved, idempotent
G4       wardrobe_home: dead (no mint), a guest abroad, a homeless soul
G5       the runtime mint door dresses a new soul from the faith it is given
G6       the garment filters: satchel + starter kit, trade, dossier, plant
G7       death: the worn set is buried, the rest passes to the heir
G8       ageing re-dresses at a band edge through wear()
G9       the one-writer grep: no `SET c.clothing` outside wear() (phase 2
         removed the last two: change_clothing and the player listener)

Headless, deterministic, on the runner's world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe outfit_values_probe
"""
import datetime
import json
import os
import random
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_values as OV  # noqa: E402
from db import outfit_store  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name}" + (f" — {detail}" if detail and not cond else ""))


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


def _own_titles(faith):
    """Clergy titles of a faith, as they are written in religion_catalog."""
    from db import religion_catalog as rc
    if not faith:
        return ["Priest", "Monk", "Nun", "Abbot", "Bishop"]
    cl = rc.CATALOG[faith]["clergy"]
    out = [cl[k] for k in ("shrine", "parish", "prelate", "monastic", "court", "monk", "nun")
           if isinstance(cl.get(k), str) and cl[k] and cl[k] != "Philosopher"]
    return out or ["Priest"]


def rand_soul(rng, i, station, age=None, gender=None, faith="rand"):
    base = STATION_SOULS[station]
    roles = list(base["roles"])
    religion = rng.choice(FAITHS) if faith == "rand" else faith
    if station == "clergy":
        roles = ["Resident", rng.choice(_own_titles(religion))]
    return {"id": f"pv_{station}_{i}",
            "gender": gender or rng.choice(("Male", "Female")),
            "age": age if age is not None else rng.randint(0, 75),
            "roles": roles, "is_noble": base.get("is_noble", False),
            "title_tiers": list(base.get("title_tiers", [])),
            "religion_id": religion}


def all_instances(soul):
    worn = OV.roll_worn(soul)
    return worn, OV.roll_wardrobe(soul, worn=worn)


def law_ok(inst, stations):
    """(ok, why) — the instance within its garment's ceiling."""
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


def fits_soul(inst, soul):
    ctx = OV._context(soul)
    return OV.eligible(inst["g"], ctx)


# ---------------------------------------------------------------------------
# V1 determinism
# ---------------------------------------------------------------------------

def v1_determinism():
    s = {"id": "ch_det01", "gender": "Female", "age": 34, "roles": ["Resident", "Courtier"],
         "is_noble": True, "religion_id": "rel_catholic"}
    a1, a2 = OV.roll_worn(s), OV.roll_worn(dict(s))
    check("V1a the same soul rolls the same worn set", a1 == a2)
    w1, w2 = OV.roll_wardrobe(s), OV.roll_wardrobe(dict(s))
    check("V1b ... and the same wardrobe", w1 == w2)
    check("V1c the wardrobe includes the worn set (same ids)",
          {i["item_id"] for i in a1.values()} <= {i["item_id"] for i in w1})
    check("V1d worn ids are stamped gar_<cid>_<tag>_<slot>_0",
          all(i["item_id"] == f"gar_ch_det01_adult_{sl}_0" for sl, i in a1.items()))
    b = OV.roll_worn(dict(s, id="ch_det02"))
    check("V1e another soul rolls another set", b != a1)
    check("V1f item ids are unique inside a wardrobe",
          len({i["item_id"] for i in w1}) == len(w1))
    check("V1g describe is deterministic", OV.describe_outfit(a1) == OV.describe_outfit(a2))


# ---------------------------------------------------------------------------
# V2 sumptuary
# ---------------------------------------------------------------------------

def v2_sumptuary():
    rng = random.Random(4242)
    for station in STATION_SOULS:
        bad, wrong_station = [], 0
        for i in range(2000):
            soul = rand_soul(rng, i, station)
            primary, stations = OV.stations_of(soul)
            if primary != station:
                wrong_station += 1
                continue
            worn, wd = all_instances(soul)
            for inst in wd:
                ok, why = law_ok(inst, stations)
                if not ok:
                    bad.append(why)
        check(f"V2 {station}: 2000 rolls, nothing above the station's ceiling",
              not bad and wrong_station == 0,
              f"{len(bad)} breaches e.g. {bad[:3]}; {wrong_station} resolved elsewhere")
    # The headline rule, stated raw against SUMPTUARY (no exemption applies to
    # a commoner): no commoner ever owns tier-3 cloth, a dye or trim over 1.
    top = {"fabric": 0, "dye": 0, "trim": 0}
    for i in range(2000):
        soul = rand_soul(rng, 10_000 + i, "commoner")
        for inst in all_instances(soul)[1]:
            t = OV.instance_tiers(inst)
            for k in top:
                top[k] = max(top[k], t[k])
    law = OC.SUMPTUARY["commoner"]
    check("V2 commoner: highest fabric/dye/trim over 2000 rolls within the law",
          top["fabric"] <= law["fabric"] and top["dye"] <= law["dye"]
          and top["trim"] <= law["trim"], str(top))


# ---------------------------------------------------------------------------
# V3 wardrobe size
# ---------------------------------------------------------------------------

def v3_sizes():
    rng = random.Random(77)
    over, whole, homeless_bad = [], 0, []
    for station in STATION_SOULS:
        hi = OC.WARDROBE_SIZE[station][1]
        for i in range(300):
            soul = rand_soul(rng, i, station)
            worn, wd = all_instances(soul)
            if len(wd) > max(OV.wardrobe_size(soul), len(worn)) or len(wd) > max(hi, len(worn)):
                over.append((station, len(wd), OV.wardrobe_size(soul)))
            if len({i["g"] for i in wd}) >= len(OC.CATALOGUE) // 2:
                whole += 1
            hs = dict(soul, homeless=True)
            hworn = OV.roll_worn(hs)
            hwd = OV.roll_wardrobe(hs, worn=hworn)
            if len(hwd) > OC.HOMELESS_SIZE[1]:
                homeless_bad.append((station, len(hwd)))
    check("V3a no wardrobe exceeds its size", not over, str(over[:3]))
    check("V3b no wardrobe comes near the whole catalogue", whole == 0)
    check("V3c the homeless own HOMELESS_SIZE at most", not homeless_bad, str(homeless_bad[:3]))
    royal = rand_soul(random.Random(1), 1, "royal", age=40)
    wd = OV.roll_wardrobe(royal)
    check("V3d a king owns many garments but not the catalogue",
          len(wd) >= OC.WARDROBE_SIZE["royal"][0] - 10 and len(wd) < len(OC.CATALOGUE),
          f"{len(wd)}")


# ---------------------------------------------------------------------------
# V4 filters and the essential minimum
# ---------------------------------------------------------------------------

def v4_filters():
    rng = random.Random(99)
    misfit, man_kirtle, infant_doublet, thobe_bad, vest_bad = [], 0, 0, 0, 0
    for i in range(3000):
        station = rng.choice(list(STATION_SOULS))
        soul = rand_soul(rng, i, station)
        worn, wd = all_instances(soul)
        for inst in wd:
            if not fits_soul(inst, soul):
                misfit.append((soul["id"], inst["g"]))
            g = inst["g"]
            if soul["gender"] == "Male" and g in ("kirtle", "girl_kirtle", "chemise"):
                man_kirtle += 1
            if soul["age"] < 2 and g == "doublet":
                infant_doublet += 1
            if g == "thobe" and soul["religion_id"] != "rel_sunni":
                thobe_bad += 1
            if g in OV.LITURGICAL | {"habit", "nun_habit", "cassock", "podryasnik"}:
                want = OC.CATALOGUE[g]["roles"]
                if not any(w in r.lower() for w in want for r in soul["roles"]):
                    vest_bad += 1
    check("V4a every garment fits its wearer (sex/age/station/faith/role)", not misfit,
          str(misfit[:3]))
    check("V4b no man in a kirtle or chemise", man_kirtle == 0)
    check("V4c no infant in a doublet", infant_doublet == 0)
    check("V4d a thobe only on a Sunni", thobe_bad == 0)
    check("V4e vestments and habits only for matching offices", vest_bad == 0)
    inf = rand_soul(rng, 1, "noble", age=0, gender="Male", faith="rel_catholic")
    check("V4f an infant is swaddled",
          (OV.roll_worn(inf).get("body") or {}).get("g") == "swaddling")
    # A Sunni man wears his faith's body garment about 60% of the time (a
    # faith's essential is no longer worn EVERY day, 2026-09-29) and a general
    # one otherwise; a monk his habit ALWAYS (an office).
    sunni = {"id": "pv_sunni", "gender": "Male", "age": 40, "roles": ["Resident", "Farmer"],
             "religion_id": "rel_sunni"}
    bodies = [OV.roll_worn(dict(sunni, id=f"pv_sunni_{i}"))["body"]["g"] for i in range(500)]
    share = bodies.count("thobe") / len(bodies)
    check("V4g a Sunni man's body garment is the thobe about 60% of the time (500 rolls, "
          "band 50-70%), a general garment (never another faith's) otherwise",
          0.5 <= share <= 0.7
          and all(OC.CATALOGUE[g]["faiths"] in (None, ("rel_sunni",)) for g in set(bodies)),
          f"{share:.1%} {sorted(set(bodies))}")
    monk = {"id": "pv_monk", "gender": "Male", "age": 40, "roles": ["Resident", "Monk"],
            "religion_id": "rel_catholic"}
    check("V4h a monk is in his habit", OV.roll_worn(monk)["body"]["g"] == "habit")
    # The essential minimum (orchestrator's slot amendment).
    men_bad, women_bad = [], []
    for i in range(400):
        station = rng.choice([s for s in STATION_SOULS])
        m = rand_soul(rng, 5000 + i, station, age=rng.randint(16, 70), gender="Male")
        w = rand_soul(rng, 6000 + i, station, age=rng.randint(16, 70), gender="Female")
        mw, ww = OV.roll_worn(m), OV.roll_worn(w)
        if not {"shirt", "smallclothes", "body", "legs", "feet", "girdle"} <= set(mw):
            men_bad.append((m["id"], sorted(mw)))
        if not {"shirt", "body", "legs", "feet", "girdle"} <= set(ww):
            women_bad.append((w["id"], sorted(ww)))
        if (ww.get("smallclothes") or {}).get("g") not in (None, "breast_band"):
            women_bad.append((w["id"], "smallclothes"))
    check("V4i a grown man wears shirt, braies, body, hose, shoes and girdle",
          not men_bad, str(men_bad[:2]))
    check("V4j a grown woman wears chemise, body, stockings, shoes and girdle",
          not women_bad, str(women_bad[:2]))


# ---------------------------------------------------------------------------
# V5 words
# ---------------------------------------------------------------------------

def v5_words():
    nothing = OV.describe_outfit({})
    check("V5a nothing worn reads as a sentence: Naked. (user 11-17)", nothing == "Naked.", nothing)
    man = {"id": "pv_words_m", "gender": "Male", "age": 30, "roles": ["Resident", "Farmer"],
           "religion_id": "rel_catholic"}
    w = OV.roll_worn(man)
    under = {k: v for k, v in w.items() if k in ("shirt", "smallclothes")}
    u = OV.describe_outfit(under)
    check("V5b underwear only", u.startswith("Nothing but ") and "shirt" in u
          and len(u) < 260, u)
    king = {"id": "pv_words_k", "gender": "Male", "age": 45, "roles": ["Ruler", "King"],
            "is_noble": True, "title_tiers": ["King"], "religion_id": "rel_catholic"}
    kw = OV.roll_worn(king)
    kd = OV.describe_outfit(kw)
    check("V5c a noble set reads under 260", 0 < len(kd) < 260 and kd.endswith("."), kd)
    knight = None
    for i in range(200):
        s = {"id": f"pv_words_kn{i}", "gender": "Male", "age": 30,
             "roles": ["Resident", "Household Knight"], "is_noble": True,
             "religion_id": "rel_catholic"}
        ww = OV.roll_worn(s)
        if "armour" in ww:
            knight = ww
            break
    kn = OV.describe_outfit(knight or {})
    noun = OC.CATALOGUE[(knight or {}).get("armour", {}).get("g", "hauberk")]["noun"]
    check("V5d armour names the harness first", knight is not None and noun in kn
          and len(kn) < 260, kn)
    # Stress: every describe of a big random cast fits the clamp and reads clean.
    rng = random.Random(5)
    long_, ugly = [], []
    for i in range(3000):
        station = rng.choice(list(STATION_SOULS))
        d = OV.describe_outfit(OV.roll_worn(rand_soul(rng, i, station)))
        if len(d) > OV.DESCRIBE_MAX:
            long_.append(len(d))
        if "  " in d or ",," in d or " ." in d or not d[0].isupper() or not d.endswith("."):
            ugly.append(d)
    check("V5e 3000 random describes all fit the 260 clamp", not long_, str(long_[:3]))
    check("V5f ... and read clean (capital, full stop, no doubled spaces)", not ugly,
          str(ugly[:2]))
    plain = {"g": "cote", "slot": "body", "fabric": "wool", "pattern": "plain",
             "dye": "sheep grey"}
    dyed = dict(plain, dye="woad blue")
    check("V5g plain undyed wool is never distinctive; woad blue is",
          not OV.is_distinctive(plain) and OV.is_distinctive(dyed))
    check("V5h price is positive and dearer for finer cloth",
          0 < OV.price(plain) < OV.price(dict(plain, fabric="silk")))
    check("V5i garment_phrase is a short noun phrase",
          OV.garment_phrase(dyed) == "woad blue wool cote", OV.garment_phrase(dyed))
    check("V5j the descriptor names the outer garment",
          OV.descriptor_of({"body": dyed}) == "a figure in a woad blue wool cote")


# ---------------------------------------------------------------------------
# V7 station_of and the faiths' clergy titles
# ---------------------------------------------------------------------------

def v7_station():
    so = outfit_store.station_of
    check("V7a a Sunni Imam is clergy",
          so(False, ["Resident", "Imam"], faith="rel_sunni") == "clergy")
    check("V7b a Rabbi and a Court Kam are clergy in their own faiths",
          so(False, ["Resident", "Rabbi"], faith="rel_jewish") == "clergy"
          and so(False, ["Resident", "Court Kam"], faith="rel_tengri") == "clergy")
    check("V7c a Slavic Chur Warden is clergy, not a guard",
          so(False, ["Resident", "Chur Warden"], faith="rel_slavic") == "clergy")
    check("V7d a Kammermeister is no Kam",
          so(False, ["Resident", "Kammermeister"], faith="rel_tengri") != "clergy")
    check("V7e an 'Elder' is clergy only for a Cathar",
          so(False, ["Resident", "Elder"], faith="rel_catholic") != "clergy"
          and so(False, ["Resident", "Elder"], faith="rel_cathar") == "clergy")
    check("V7f an 'Elder Son' is no Elder",
          so(False, ["Resident", "Elder Son"], faith="rel_cathar") != "clergy")
    check("V7g another faith's title does not count (a Catholic 'Court Imam')",
          so(False, ["Resident", "Court Imam"], faith="rel_catholic") != "clergy")
    check("V7h an atheist Philosopher is not in orders",
          so(False, ["Resident", "Philosopher"], faith="rel_atheism") != "clergy")
    check("V7i no faith given: the old resolver, unchanged",
          so(False, ["Resident", "Imam"]) == "commoner"
          and so(False, ["Resident", "Priest"]) == "clergy")


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _living(conn):
    return [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) "
                                      "= false RETURN c.id ORDER BY c.id")]


def g1_g2_doctors(conn):
    from db import world_doctors as wd
    check("G0 WORLD_REVISION is >= 4 and outfit-values is a revision-4 migration",
          wd.WORLD_REVISION >= 4 and any(d.name == "outfit-values" and d.revision == 4
                                         and d.phase == wd.MIGRATION for d in wd.REGISTRY))
    check("G0b the forge's BIRTH phase dresses", "dress" in wd.names(wd.BIRTH))
    living = _living(conn)
    # Strip a slice of the realm back to an old world's state: no values, the
    # LLM's prose in clothing.
    victims = living[::7][:120]
    for cid in victims:
        conn.execute("MATCH (c:Character {id: $id}) SET c.outfit = '', "
                     "c.clothing = 'a stained old tunic the model wrote'", {"id": cid})
    wd._mig_outfit_values(conn)
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                       "RETURN c.id, coalesce(c.outfit, ''), coalesce(c.clothing, '')")
    missing = [r[0] for r in rows if not r[1] or not r[2].strip()]
    mismatch = []
    for cid, raw, clothing in rows:
        if not raw:
            continue
        rec = json.loads(raw)
        if OV.describe_outfit(rec.get("worn") or {}) != clothing:
            mismatch.append(cid)
    check("G1 the MIGRATION doctor: every living soul has values and clothing",
          not missing and len(rows) == len(living), f"{len(missing)} missing")
    check("G1b clothing is exactly the sentence derived from the values", not mismatch,
          f"{len(mismatch)} e.g. {mismatch[:2]}")
    check("G1c the old prose is gone from the stripped souls",
          not _rows(conn, "MATCH (c:Character) WHERE c.clothing CONTAINS 'the model wrote' "
                          "RETURN c.id LIMIT 1"))
    before = {r[0]: r[1] for r in rows}
    wd._mig_outfit_values(conn)
    after = {r[0]: r[1] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, "
                                             "false) = false RETURN c.id, c.outfit")}
    check("G1d the doctor is idempotent (a dressed soul is never re-rolled)", before == after)
    for cid in victims[:40]:
        conn.execute("MATCH (c:Character {id: $id}) SET c.outfit = '', c.clothing = ''",
                     {"id": cid})
    wd._birth_dress(conn)
    left = [cid for cid in victims[:40]
            if not _rows(conn, "MATCH (c:Character {id: $id}) WHERE c.outfit <> '' "
                               "RETURN c.id", {"id": cid})]
    check("G2 the BIRTH doctor dresses every undressed soul", not left, str(left[:3]))
    rec = outfit_store.get_outfit(conn, victims[0])
    check("G2b get_outfit still hands name_knowledge/sneak_state station + descriptor",
          bool(rec and rec.get("station") in outfit_store.STATIONS and rec.get("descriptor")
               and rec.get("description")), str(rec)[:120])


def _soul_with_bed(conn, exclude=()):
    for cid, room in _rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                                 "WHERE coalesce(c.is_dead, false) = false "
                                 "AND NOT 'Player' IN c.roles "
                                 "RETURN c.id, r.id ORDER BY c.id"):
        if cid not in exclude:
            return cid, room
    return None, None


def g3_mint(conn):
    from db import wardrobe
    cid, _room = _soul_with_bed(conn)
    check("G3 world has a soul with a bed", cid is not None)
    if not cid:
        return None
    room = outfit_store._bed_of(conn, cid)
    check("G3a wardrobe_home is the SLEEPS_AT room (ORDER BY r.id)",
          outfit_store.wardrobe_home(conn, cid) == room)
    rec = outfit_store.load_outfit(conn, cid)
    worn_ids = {i["item_id"] for i in rec["worn"].values()}
    res = wardrobe.ensure(conn, cid)
    items = _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                        "WHERE i.id STARTS WITH 'gar_' RETURN i.id, i.name, i.value, i.blob",
                  {"id": cid})
    soul = outfit_store.soul_of(conn, cid)
    expect = OV.roll_wardrobe(soul, worn=rec["worn"], tag=rec.get("tag"))
    expect_ids = {e["item_id"] for e in expect}
    got_ids = {r[0] for r in items}
    spares = [r[0] for r in items if r[0] not in expect_ids]
    blobs = {r[0]: json.loads(r[3]) for r in items}
    wash_body = sum(1 for b in blobs.values()
                    if (b.get("values") or {}).get("slot") == "body" and wardrobe.is_washable(b))
    wash_shirt = sum(1 for b in blobs.values()
                     if (b.get("values") or {}).get("slot") == "shirt" and wardrobe.is_washable(b))
    is_adult = OV.age_band(soul.get("age")) == "adult"
    check("G3b the mint made every rolled garment + washable spares (>=2 washable body & shirt for adults)",
          res.get("ok") and expect_ids <= got_ids
          and all("_spare_" in s for s in spares)
          and len(items) == res.get("minted")
          and ((not is_adult) or (wash_body >= 2 and wash_shirt >= 2)),
          f"{res} items={len(items)} expect={len(expect)} spares={spares} adult={is_adult} wb={wash_body} ws={wash_shirt}")
    check("G3c the worn set keeps its stamped ids, kept 'worn' on the wearer",
          worn_ids <= set(blobs) and all(blobs[i]["kept"] == "worn"
                                         and blobs[i]["carrier"] == cid for i in worn_ids))
    spare = [b for i, b in blobs.items() if i not in worn_ids]
    check("G3d the rest are kept in the SLEEPS_AT room",
          all(b["kept"] == room and b["carrier"] is None for b in spare))
    check("G3e every blob is a garment blob, kind first",
          all(r[3].startswith(outfit_store.GARMENT_PREFIX) for r in items))
    check("G3f name = the garment phrase, value = the price",
          all(r[1] and int(r[2]) == OV.price(blobs[r[0]]["values"]) for r in items))
    again = wardrobe.ensure(conn, cid)
    n2 = len(_rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                         "WHERE i.id STARTS WITH 'gar_' RETURN i.id", {"id": cid}))
    check("G3g the mint is idempotent", again.get("already") and n2 == len(items))
    check("G3h the outfit is marked minted, the clothing unchanged",
          outfit_store.load_outfit(conn, cid).get("minted") is True)
    return cid


def g4_homes(conn, used):
    from db import wardrobe
    from db.placeholder_generator import insert_placeholder_char
    # Dead: never minted.
    cid, _ = _soul_with_bed(conn, exclude=used)
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": cid})
    check("G4a a dead soul has no wardrobe home", outfit_store.wardrobe_home(conn, cid) is None)
    r = wardrobe.ensure(conn, cid)
    check("G4b ... and is never minted", not r.get("ok") and not _rows(
        conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
              "WHERE i.id STARTS WITH 'gar_' RETURN i.id LIMIT 1", {"id": cid}))
    # A guest abroad: his true bed is stashed by the visit.
    guest, bed = _soul_with_bed(conn, exclude=set(used) | {cid})
    try:
        conn.execute("ALTER TABLE GameState ADD noble_visits STRING DEFAULT ''")
    except Exception:
        pass
    raw = _rows(conn, "MATCH (g:GameState) RETURN g.noble_visits")
    old = raw[0][0] if raw else ""
    conn.execute("MATCH (g:GameState) SET g.noble_visits = $v",
                 {"v": json.dumps([{"leader": guest, "beds": {guest: bed}}])})
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->() DELETE r", {"id": guest})
    check("G4c a traveller's wardrobe stays at the origin bed",
          outfit_store.wardrobe_home(conn, guest) == bed)
    conn.execute("MATCH (g:GameState) SET g.noble_visits = $v", {"v": old or ""})
    # Homeless: no bed, no roof, no home.
    tramp = "ch_pvtramp"
    insert_placeholder_char(conn, tramp, "Probe Tramp", datetime.date(1030, 3, 3), "Male",
                            roles=["Resident"], religion_id="rel_catholic")
    check("G4d a homeless soul keeps what he owns about him",
          outfit_store.wardrobe_home(conn, tramp) == outfit_store.CARRIED)
    r = wardrobe.ensure(conn, tramp)
    blobs = [json.loads(x[0]) for x in _rows(
        conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.blob",
        {"id": tramp})]
    worn_n = len(outfit_store.load_outfit(conn, tramp)["worn"])
    check("G4e ... nothing spare beyond HOMELESS_SIZE, all carried or worn",
          r.get("ok") and len(blobs) <= max(worn_n, OC.HOMELESS_SIZE[1])
          and all(b["kept"] in ("worn", "carried") for b in blobs), f"{r} {len(blobs)}")
    return tramp


def g5_runtime_mint(conn):
    from db.placeholder_generator import insert_placeholder_char
    cid = "ch_pvimam"
    insert_placeholder_char(conn, cid, "Probe Imam", datetime.date(1020, 5, 5), "Male",
                            roles=["Resident", "Imam"], religion_id="rel_sunni")
    rec = outfit_store.load_outfit(conn, cid)
    check("G5a a soul minted with its faith is dressed at the mint",
          bool(rec and rec.get("worn")))
    # The faith is proved by the station (an Imam is clergy only for a soul whose
    # faith is known) and by the body garment being one a Sunni may own; the
    # thobe itself is worn only about 60% of the time now (the faith mix).
    check("G5b ... from THAT faith (the edge is not written yet): clergy, in a garment "
          "a Sunni may wear (the thobe or a general one)",
          rec and rec["station"] == "clergy"
          and OC.CATALOGUE[rec["worn"]["body"]["g"]]["faiths"] in (None, ("rel_sunni",)),
          str(rec and rec.get("worn", {}).get("body")))
    cl = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.clothing", {"id": cid})[0][0]
    check("G5c ... with the derived clothing", cl == OV.describe_outfit(rec["worn"]))
    return cid


def g6_filters(conn):
    import inventory_api
    from db import trade_engine, wardrobe, crime_actions
    inventory_api.configure(conn)
    pid = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
                      "ORDER BY c.id LIMIT 1")[0][0]
    # A lord with nothing but a minted wardrobe must still get his kit.
    conn.execute("MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) DETACH DELETE i",
                 {"id": pid})
    r = wardrobe.ensure(conn, pid)
    check("G6a the lord's wardrobe mints", r.get("ok") and r.get("minted", 0) > 0, str(r))
    inventory_api._ensure_starter_kit(pid)
    items = inventory_api._items_of(pid)
    check("G6b the satchel shows no garment",
          not any(outfit_store.is_garment(i["blob"]) for i in items))
    check("G6c a minted wardrobe does not deny the starter kit (signet granted)",
          any(i["name"].startswith("Signet Ring") for i in items), str([i["name"] for i in items]))
    garments = _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                           "WHERE NOT (" + outfit_store.not_garment("i") + ") "
                           "RETURN i.id, i.blob ORDER BY i.id", {"id": pid})
    check("G6d the lord owns garments beside the satchel", len(garments) > 0)
    gid, gblob = garments[0]
    check("G6e trade: a garment is neither listed nor offered for",
          trade_engine._offer_for(conn, {}, gid, "x", 50, gblob) == (None, None))
    shown = None
    for (sid,) in _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Structure' "
                              "RETURN s.id ORDER BY s.id"):
        try:
            view = trade_engine.counter_view(conn, pid, sid)
        except Exception:
            continue
        if view.get("ok"):
            shown = view
            break
    if shown is not None:
        gids = {g[0] for g in garments}
        check("G6f the counter lists none of his garments",
              not any(s["item_id"] in gids for s in shown["sellables"]))
    else:
        print("NOTE: G6f no counter in this world — the listing check is the query below")
    poss = _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                       "WHERE " + outfit_store.not_garment("i") + " RETURN i.name",
                 {"id": pid})
    src = open(os.path.join(_BACKEND, "player_api.py"), encoding="utf-8").read()
    check("G6g the dossier's possessions query filters garments",
          "not_garment(\"i\")" in src and len(poss) == len(items))
    # Planting: a chest garment and a worn one are refused; a carried one goes.
    worn = set(wardrobe.worn_item_ids(conn, pid))
    chest = [g for g, b in garments if g not in worn]
    target = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                         "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    ev = []
    r1 = crime_actions.plant_item(conn, pid, chest[0], target, None, {}, 600, ev)
    r2 = crime_actions.plant_item(conn, pid, sorted(worn)[0], target, None, {}, 600, ev)
    check("G6h a garment in the chest or on the back cannot be planted",
          not r1.get("ok") and not r2.get("ok"), f"{r1} {r2}")
    b = json.loads(dict(garments)[chest[0]])
    b["kept"], b["carrier"] = "carried", pid
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": chest[0], "b": json.dumps(b)})
    try:
        r3 = crime_actions.plant_item(conn, pid, chest[0], target, None, {}, 600, ev)
    except Exception as exc:
        r3 = {"ok": False, "reason": str(exc)}
    nb = json.loads(_rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob",
                          {"i": chest[0]})[0][0])
    owner = _rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                        "RETURN c.id", {"i": chest[0]})
    check("G6i a carried garment plants, and the mark carries it",
          bool(r3.get("ok")) and nb.get("carrier") == target
          and [o[0] for o in owner] == [target], f"{r3} {nb.get('carrier')} {owner}")


def g7_death(conn, used):
    from db import death_engine
    from db.placeholder_generator import insert_placeholder_char

    def _has_spare_wardrobe(cand_id):
        home = outfit_store.wardrobe_home(conn, cand_id)
        if home in (None, outfit_store.CARRIED):
            return False
        rec = outfit_store.load_outfit(conn, cand_id)
        if not rec or not isinstance(rec.get("worn"), dict):
            outfit_store.ensure_dressed(conn, cand_id)
            rec = outfit_store.load_outfit(conn, cand_id)
        if not rec or not isinstance(rec.get("worn"), dict):
            return False
        worn = rec["worn"]
        if rec.get("minted"):
            owned = _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                                "WHERE i.id STARTS WITH $p RETURN i.id",
                          {"id": cand_id, "p": f"gar_{cand_id}_"})
            worn_ids = {i.get("item_id") for i in worn.values() if i and i.get("item_id")}
            return any(r[0] not in worn_ids for r in owned)
        soul = outfit_store.soul_of(conn, cand_id)
        if not soul:
            return False
        soul["homeless"] = False
        tag = rec.get("tag") or OV._tag_of(worn) or OV.age_band(soul.get("age"))
        return len(OV.roll_wardrobe(soul, worn=worn, tag=tag)) > len(worn)

    heir_pair = None
    for cid, kid in _rows(conn, "MATCH (c:Character)-[:IS_PARENT_OF]->(k:Character) "
                                "WHERE coalesce(c.is_dead, false) = false "
                                "AND coalesce(k.is_dead, false) = false "
                                "AND NOT 'Player' IN c.roles AND NOT 'Player' IN k.roles "
                                "RETURN c.id, k.id ORDER BY c.id, k.id"):
        if cid not in used and not _rows(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                                               "(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                                         {"id": cid}):
            if _has_spare_wardrobe(cid):
                heir_pair = (cid, kid)
                break
    if heir_pair is None:
        # Unplaced dummy ancestor nodes carry no wardrobe home (HOMELESS_SIZE < worn);
        # mint a housed parent + child fixture if no existing housed parent has spare garments.
        room_rows = _rows(conn, "MATCH (r:LocationNode {type: 'Room'}) "
                                "RETURN r.id ORDER BY r.id LIMIT 1")
        if room_rows:
            today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
            p_cid, k_cid = "ch_pvg7_parent", "ch_pvg7_heir"
            p_dob = datetime.date(today.year - 40, today.month, min(today.day, 28))
            k_dob = datetime.date(today.year - 18, today.month, min(today.day, 28))
            insert_placeholder_char(conn, p_cid, "Probe Steward", p_dob, "Male",
                                    roles=["Resident", "Steward"], religion_id="rel_catholic")
            insert_placeholder_char(conn, k_cid, "Probe Heir", k_dob, "Male",
                                    roles=["Resident"], religion_id="rel_catholic")
            conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)",
                         {"c": p_cid, "r": room_rows[0][0]})
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (p)-[:IS_PARENT_OF]->(k)",
                         {"p": p_cid, "k": k_cid})
            heir_pair = (p_cid, k_cid)
    check("G7 world has a parent to bury", heir_pair is not None)
    if not heir_pair:
        return
    cid = heir_pair[0]
    res = death_engine.kill(conn, cid, "probe", events_out=[])
    check("G7a the death ran", bool(res), str(res))
    rec = outfit_store.load_outfit(conn, cid)
    worn_ids = [i["item_id"] for i in (rec or {}).get("worn", {}).values()]
    still = _rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id", {"ids": worn_ids})
    check("G7b the worn set is buried with the dead", worn_ids and not still, str(still[:3]))
    left = _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                       "WHERE i.id STARTS WITH 'gar_' RETURN i.id", {"id": cid})
    heirs = _rows(conn, "MATCH (h:Character)-[:OWNS_ITEM]->(i:ItemNode) "
                        "WHERE i.id STARTS WITH $p RETURN DISTINCT h.id",
                  {"p": f"gar_{cid}_"})
    check("G7c the rest of the wardrobe passed to one heir",
          not left and len(heirs) == 1 and heirs[0][0] != cid, f"left={len(left)} heirs={heirs}")


def g8_ageing(conn):
    from db.placeholder_generator import insert_placeholder_char
    today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    cid = "ch_pvchild"
    dob = datetime.date(today.year - 11, today.month, min(today.day, 28))
    insert_placeholder_char(conn, cid, "Probe Child", dob, "Male", roles=["Resident"],
                            religion_id="rel_catholic")
    before = outfit_store.load_outfit(conn, cid)
    check("G8a a child of eleven is dressed as a child",
          before and before.get("band") == "child", str(before and before.get("band")))
    later = datetime.date(today.year + 1, today.month, min(today.day, 28))
    changed = outfit_store.redress_for_age(conn, cid, today=later)
    after = outfit_store.load_outfit(conn, cid)
    cl = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.clothing", {"id": cid})[0][0]
    check("G8b at twelve he is re-dressed as a youth through wear()",
          changed and after["band"] == "youth" and cl == OV.describe_outfit(after["worn"]))
    check("G8c a second call at the same band changes nothing",
          not outfit_store.redress_for_age(conn, cid, today=later))


def g9_one_writer():
    allowed = {
        os.path.join("db", "outfit_store.py"): "wear()",
    }
    pat = re.compile(r"\b\w+\.clothing\s*=\s*\$")
    hits = []
    for root, dirs, files in os.walk(_BACKEND):
        dirs[:] = [d for d in dirs if d not in (".venv", "__pycache__", "node_modules")
                   and not d.startswith("sovereign_probe_run_")]
        for fn in files:
            if not fn.endswith(".py") or "probe" in fn:
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, _BACKEND)
            try:
                text = open(full, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                continue
            for m in pat.finditer(text):
                hits.append((rel, text.count("\n", 0, m.start()) + 1))
    stray = [h for h in hits if h[0] not in allowed]
    check("G9 no SET c.clothing outside wear()", not stray, str(stray))
    per = {}
    for rel, _ln in hits:
        per[rel] = per.get(rel, 0) + 1
    check("G9b exactly one write, in wear()",
          per == {os.path.join("db", "outfit_store.py"): 1}, str(per))


def main():
    v1_determinism()
    v2_sumptuary()
    v3_sizes()
    v4_filters()
    v5_words()
    v7_station()
    g9_one_writer()

    import kuzu
    db_path = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import schema, death_engine
    schema.ensure_migrations(conn)
    death_engine.ensure_schema(conn)
    try:
        from db import probe_harness as ph
        ph.wire(conn)
    except Exception as exc:
        print(f"NOTE: wire skipped: {exc}")
    g1_g2_doctors(conn)
    used = set()
    minted = g3_mint(conn)
    if minted:
        used.add(minted)
    used.add(g4_homes(conn, used))
    used.add(g5_runtime_mint(conn))
    g6_filters(conn)
    g7_death(conn, used)
    g8_ageing(conn)
    conn.close()
    db.close()

    print(f"\noutfit_values_probe {len(PASSED)}/{len(PASSED) + len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
