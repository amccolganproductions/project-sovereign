"""Export ~16 deliberately diverse souls of a world COPY as JSON snapshots.

    C:\\Users\\afoot\\Documents\\Project Sovereign\\backend\\.venv\\Scripts\\python.exe \\
        spikes/mannequin/gamemap/export_snapshots.py [--world sedgemoor-8e0d06] [--keep]

Run with the BACKEND venv from the MAIN checkout (a worktree has no venv); this is
the one gamemap script that imports backend code, and only here, to read the world.

NEVER opens a world in place (opening a Kuzu DB read-write MUTATES it): it copies
backend/worlds/<world>/world.kuzu into
C:\\Users\\afoot\\Documents\\sovereign-envs\\scratch\\gamemap_world\\ and opens the COPY
read-only; the copy is deleted when done unless --keep. It refuses the world named in
backend/worlds/active_world.json.

Writes spikes/mannequin/out/gamemap/snapshots.json (a list of snapshots, see
adapter.py): cid, name, gender, age, shown_age, physical_traits, roles, titles, is_noble,
religion_id, station, band, physique (the whole sheet: hair_length / hair_colour /
hair_texture / facial_hair ...), outfit {worn: {slot: instance}}, `why` (what the pick is for).
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sys

MAIN = pathlib.Path(r"C:\Users\afoot\Documents\Project Sovereign")
SCRATCH = pathlib.Path(r"C:\Users\afoot\Documents\sovereign-envs\scratch\gamemap_world")
HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "out" / "gamemap" / "snapshots.json"


def bmi(p):
    try:
        return float(p["weight_kg"]) / (float(p["height_cm"]) / 100.0) ** 2
    except Exception:
        return None


def main():
    argv = sys.argv[1:]
    world = argv[argv.index("--world") + 1] if "--world" in argv else "sedgemoor-8e0d06"
    keep = "--keep" in argv
    active = json.loads((MAIN / "backend" / "worlds" / "active_world.json").read_text(encoding="utf-8")).get("world_id")
    if world == active:
        raise SystemExit(f"{world} is the ACTIVE world: pick another")
    src = MAIN / "backend" / "worlds" / world / "world.kuzu"
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    for f in src.parent.glob("world.kuzu*"):
        shutil.copy2(f, SCRATCH / f.name)
    print(f"copied {src.name}* -> {SCRATCH}")

    sys.path.insert(0, str(MAIN / "backend"))
    import kuzu
    try:
        db = kuzu.Database(str(SCRATCH / "world.kuzu"), read_only=True)
    except Exception as e:                          # a WAL beside it needs a read-write open (of the COPY)
        print("read-only open failed (", e, "): opening the copy read-write")
        db = kuzu.Database(str(SCRATCH / "world.kuzu"))
    conn = kuzu.Connection(db)
    from db import outfit_store, physique

    today = outfit_store._today(conn)
    faiths = physique._public_faiths(conn)
    dead_clause = ("AND coalesce(c.is_dead, false) = false " if outfit_store.has_column(conn, "Character", "is_dead") else "")
    res = conn.execute("MATCH (c:Character) WHERE coalesce(c.outfit,'') <> '' " + dead_clause +
                       "RETURN c.id, c.name, c.gender, c.dob, c.roles, coalesce(c.is_noble,false), "
                       "c.physical_traits, c.physique, c.outfit ORDER BY c.id")
    pool = []
    while res.has_next():
        cid, name, gender, dob, roles, noble, traits, phys, outfit = res.get_next()
        try:
            p = json.loads(phys) if phys else {}
            o = json.loads(outfit)
        except Exception:
            continue
        if not p.get("height_cm") or not o.get("worn"):
            continue
        age = outfit_store._age_on(dob, today)
        if age is None:
            continue
        pool.append({"cid": cid, "name": name, "gender": gender, "age": age, "roles": list(roles or []),
                     "is_noble": bool(noble), "physical_traits": list(traits or []), "physique": p,
                     "outfit": {"worn": o["worn"]}, "station": o.get("station"), "band": o.get("band"),
                     "religion_id": faiths.get(cid), "bmi": bmi(p)})
    print(f"{len(pool)} dressed souls in the copy (game date {today})")

    def worn(s):
        return {i["g"] for i in s["outfit"]["worn"].values()}

    def fem(s):
        return str(s["gender"]).lower().startswith("f")

    def adult(s):
        return s["age"] >= 18

    picks, used = [], set()

    def pick(why, pred, score=lambda s: 0, fallback=None):
        c = [s for s in pool if s["cid"] not in used and pred(s)]
        if not c and fallback:
            c = [s for s in pool if s["cid"] not in used and fallback(s)]
        if not c:
            print("  NO CANDIDATE for:", why)
            return
        c.sort(key=lambda s: (-score(s), s["cid"]))
        s = c[0]
        used.add(s["cid"])
        picks.append(dict(s, why=why))
        print(f"  {why:42s} {s['name'][:24]:24s} {s['gender'][:1]} {s['age']:>3}  {s['station']:9s} {s['religion_id']}  "
              f"bmi {s['bmi'] and round(s['bmi'], 1)}")

    n = lambda s, names: len(worn(s) & set(names))
    HEAVY = ("houppelande", "fur_mantle", "mantle", "cotehardie", "surcoat_sideless", "closed_surcoat", "chain",
             "kirtle", "girdle", "veil_wimple", "crispinette", "fillet")
    pick("noble woman, layered court dress", lambda s: fem(s) and adult(s) and s["station"] == "noble",
         lambda s: n(s, HEAVY) * 3 + n(s, ("fur_mantle", "houppelande", "surcoat_sideless")) * 5)
    pick("noble man, fur and gown", lambda s: not fem(s) and adult(s) and s["station"] == "noble",
         lambda s: n(s, ("fur_mantle", "houppelande", "cotehardie", "chain", "mantle", "feather_hat")) * 3
         + n(s, ("fur_mantle",)) * 5)
    pick("officer (household)", lambda s: adult(s) and s["station"] == "officer" and not fem(s),
         lambda s: len(worn(s)))
    pick("martial in mail: hauberk, jupon, sword", lambda s: adult(s) and s["station"] == "martial",
         lambda s: n(s, ("hauberk", "haubergeon", "jupon", "arming_sword", "bascinet", "arming_cap", "riding_boots")) * 3
         + n(s, ("hauberk",)) * 5)
    pick("man in harness: brigandine / plate / helm", lambda s: adult(s) and not fem(s) and
         n(s, ("coat_of_plates", "brigandine", "breastplate", "cuir_bouilli", "vambraces", "mail_voiders", "great_helm",
               "bascinet", "kettle_hat")),
         lambda s: n(s, ("coat_of_plates", "brigandine", "breastplate", "vambraces", "mail_voiders", "bascinet",
                         "kettle_hat", "great_helm", "mail_chausses", "greaves", "sabatons", "jupon", "arming_sword")) * 3
         + len(worn(s)))
    pick("Catholic priest / cleric (man)", lambda s: s["station"] == "clergy" and s["religion_id"] == "rel_catholic" and not fem(s) and adult(s),
         lambda s: n(s, ("cassock", "alb", "chasuble", "cope", "dalmatic", "mitre", "priests_cap", "pendant_cross")) * 3 + len(worn(s)))
    pick("Norse godi (a priestess, woman)", lambda s: s["station"] == "clergy" and fem(s) and adult(s) and
         n(s, ("veil_wimple", "veil", "wimple")),
         lambda s: n(s, ("veil_wimple", "veil", "wimple", "kyrtill", "kirtle", "cotehardie", "thor_hammer")) * 3 + len(worn(s)))
    pick("Orthodox clergy", lambda s: s["station"] == "clergy" and s["religion_id"] == "rel_orthodox" and not fem(s) and adult(s),
         lambda s: n(s, ("podryasnik", "rason", "klobuk", "phelonion", "habit", "monk_cowl", "alb")) * 3 + len(worn(s)))
    pick("Sunni man in thobe", lambda s: s["religion_id"] == "rel_sunni" and not fem(s) and adult(s) and "thobe" in worn(s),
         lambda s: n(s, ("jubba", "turban", "thobe", "scimitar", "cloth_sash", "babouche")) * 3 + len(worn(s)),
         fallback=lambda s: s["religion_id"] == "rel_sunni" and not fem(s) and adult(s))
    pick("Tengri: kam or deel", lambda s: s["religion_id"] == "rel_tengri" and adult(s) and n(s, ("shaman_coat", "kam_hat", "deel")),
         lambda s: n(s, ("shaman_coat", "kam_hat", "deel", "gutul", "caftan")) * 3 + len(worn(s)),
         fallback=lambda s: s["religion_id"] == "rel_tengri" and adult(s))
    pick("servant", lambda s: s["station"] == "servant" and adult(s), lambda s: len(worn(s)))
    pick("commoner man, Norse", lambda s: s["station"] == "commoner" and not fem(s) and adult(s) and s["religion_id"] == "rel_norse",
         lambda s: n(s, ("kyrtill", "seax", "thor_hammer", "peasant_tunic")) * 3 + len(worn(s)),
         fallback=lambda s: s["station"] == "commoner" and not fem(s) and adult(s))
    pick("commoner woman, Slavic", lambda s: s["station"] == "commoner" and fem(s) and adult(s) and s["religion_id"] == "rel_slavic",
         lambda s: n(s, ("rubakha", "poneva", "soroka", "slavic_lunnitsa", "apron_dress", "linen_apron")) * 3 + len(worn(s)),
         fallback=lambda s: s["station"] == "commoner" and fem(s) and adult(s))
    pick("child (about 8)", lambda s: 5 <= s["age"] <= 10, lambda s: len(worn(s)))
    pick("elder (70+)", lambda s: s["age"] >= 70 and adult(s), lambda s: len(worn(s)))
    pick("heaviest adult (BMI)", lambda s: adult(s) and s["bmi"], lambda s: s["bmi"])
    pick("thinnest adult (BMI)", lambda s: adult(s) and s["bmi"], lambda s: -s["bmi"])

    # ---- a synthetic one: the stripped soul (a real body, nothing but a nightcap and a chemise or shirt)
    base = next((s for s in picks if s["why"].startswith("commoner woman")), picks[0])
    stripped = json.loads(json.dumps(base))
    stripped["why"] = "SYNTHETIC: undressed -- only a nightcap and a shift (real body, worn set stripped)"
    stripped["cid"] = base["cid"] + "__stripped"
    stripped["name"] = base["name"] + " (undressed)"
    keep_slots = {}
    inst_cap = {"g": "nightcap", "slot": "head", "fabric": "wool", "pattern": "plain", "item_id": "synthetic_nightcap"}
    keep_slots["head"] = inst_cap
    ch = {"g": "chemise", "slot": "shirt", "fabric": "linen", "pattern": "plain", "dye": "bleached linen",
          "params": {"len": "knee", "neckline": "round"}, "item_id": "synthetic_chemise"}
    keep_slots["shirt"] = ch
    stripped["outfit"] = {"worn": keep_slots}
    picks.append(stripped)

    # ---- a synthetic nun (this world rolls no Christian woman clergy): a real woman's body, the nun's dress
    gb = next((s for s in picks if s["why"].startswith("Norse godi")), None)
    if gb is not None:
        nun = json.loads(json.dumps(gb))
        nun["why"] = "SYNTHETIC: a nun -- a real woman's body in nun_habit, wimple, cord, sandals"
        nun["cid"] = gb["cid"] + "__nun"
        nun["name"] = gb["name"] + " (as a nun)"
        nun["religion_id"] = "rel_catholic"
        nun["roles"] = ["Nun"]
        nun["station"] = "clergy"
        nun["outfit"] = {"worn": {
            "shirt": {"g": "chemise", "slot": "shirt", "fabric": "linen", "pattern": "plain", "dye": "bleached linen",
                      "params": {"len": "ankle", "neckline": "high"}, "item_id": "synthetic_chemise"},
            "body": {"g": "nun_habit", "slot": "body", "fabric": "wool", "pattern": "plain", "dye": "sheep black",
                     "params": {"fitting": "loose", "len": "floor", "sleeve": "wide"}, "item_id": "synthetic_nun_habit"},
            "head_under": {"g": "wimple", "slot": "head_under", "fabric": "linen", "pattern": "plain",
                           "dye": "bleached linen", "item_id": "synthetic_wimple"},
            "head": {"g": "monk_cowl", "slot": "head", "fabric": "wool", "pattern": "plain", "dye": "sheep black",
                     "params": {"wear": "down"}, "item_id": "synthetic_cowl"},
            "feet": {"g": "monk_sandals", "slot": "feet", "fabric": "leather", "pattern": "plain",
                     "item_id": "synthetic_sandals"},
            "girdle": {"g": "monastic_cord", "slot": "girdle", "fabric": "linen", "pattern": "plain",
                       "dye": "undyed fawn", "item_id": "synthetic_cord"},
            "neck": {"g": "pendant_cross", "slot": "neck", "fabric": "linen", "pattern": "plain",
                     "item_id": "synthetic_cross"}}}
        picks.append(nun)

    # ---- more synthetic worn sets on real bodies: the three the real world does not roll
    def inst(g, slot, fabric="wool", dye=None, params=None, trim=None):
        d = {"g": g, "slot": slot, "fabric": fabric, "pattern": "plain", "item_id": "synthetic_" + g}
        if dye:
            d["dye"] = dye
        if params:
            d["params"] = params
        if trim:
            d["trim"] = trim
        return d

    def synth(why_prefix, tag, label, why, worn, **over):
        b = next((s for s in picks if s["why"].startswith(why_prefix)), None)
        if b is None:
            return
        x = json.loads(json.dumps(b))
        x.update(over)
        x["why"] = "SYNTHETIC: " + why
        x["cid"] = b["cid"] + "__" + tag
        x["name"] = b["name"] + " (" + label + ")"
        x["outfit"] = {"worn": worn}
        picks.append(x)

    synth("martial in mail", "harness", "in full harness",
          "a knight in full harness -- breastplate, vambraces, greaves, mail chausses, bascinet, sabatons, sword",
          {"shirt": inst("shirt", "shirt", "linen", "bleached linen"), "body": inst("arming_gambeson", "body", "fustian", "woad blue"),
           "armour": inst("breastplate", "armour", "plate"), "over": inst("cyclas", "over", "fine wool", "kermes scarlet", params={"len": "knee"}),
           "head_under": inst("arming_cap", "head_under", "fustian"), "head": inst("bascinet", "head", "plate", params={"visor": "open"}),
           "legs": inst("mail_chausses", "legs", "mail"), "limb_armour": inst("full_limb_harness", "limb_armour", "plate"),
           "feet": inst("sabatons", "feet", "plate", params={"toe": "pointed"}),
           "girdle": inst("knightly_belt", "girdle", "leather", "walnut brown"),
           "blade": inst("arming_sword", "blade", "leather", "walnut brown")},
          station="martial")
    synth("Catholic priest", "bishop", "as a bishop",
          "a bishop -- alb, dalmatic, cope, mitre, cross on a cord",
          {"shirt": inst("shirt", "shirt", "linen", "bleached linen"),
           "body": inst("alb", "body", "linen", "bleached linen", params={"len": "floor", "sleeve": "tight"}),
           "over": inst("dalmatic", "over", "silk", "crimson", params={"len": "knee", "sleeve": "wide"}),
           "outer": inst("cope", "outer", "silk", "royal purple", params={"len": "floor"}, trim="embroidered hem"),
           "head": inst("mitre", "head", "silk", "chalk white"), "feet": inst("turnshoes", "feet", "leather"),
           "legs": inst("hose", "legs", "wool", "sheep black"), "neck": inst("pendant_cross", "neck", "linen")},
          religion_id="rel_catholic", roles=["Bishop"], station="clergy")
    synth("noble woman", "houppelande", "in a houppelande",
          "a noblewoman in a houppelande over a kirtle, veil and wimple, jewelled girdle",
          {"shirt": inst("chemise", "shirt", "linen", "bleached linen", params={"len": "ankle", "neckline": "high"}),
           "body": inst("kirtle", "body", "silk", "deep green", params={"len": "floor", "sleeve": "tight"}),
           "outer": inst("houppelande", "outer", "velvet", "murrey", params={"len": "floor", "sleeve": "funnel"}, trim="ermine"),
           "head": inst("veil_wimple", "head", "silk", "bleached linen"), "feet": inst("poulaines", "feet", "leather", "sheep black"),
           "girdle": inst("girdle", "girdle", "silk", "weld yellow"), "neck": inst("chain", "neck", "silk")},
          station="noble")

    for s in picks:
        p = s["physique"]
        s["shown_age"] = physique.shown_age(p, s["age"])
        s["titles"] = []
        if s["cid"].endswith("__stripped"):
            continue
        soul = outfit_store.soul_of(conn, s["cid"], today=today)
        if soul:
            s["titles"] = soul.get("title_tiers") or []
        s.pop("bmi", None)
        s["bmi"] = round(bmi(p) or 0, 1)
    for s in picks:
        s["bmi"] = round(bmi(s["physique"]) or 0, 1)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(picks, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(picks)} snapshots -> {OUT}")

    del conn, db
    if not keep:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        print("deleted the world copy")


if __name__ == "__main__":
    main()
