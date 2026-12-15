"""Pick the eight sample souls out of a COPY of the Farrowdalefell world.

Run with the MAIN checkout's venv (it has kuzu 0.11.3):
    "C:\\Users\\afoot\\Documents\\Project Sovereign\\backend\\.venv\\Scripts\\python.exe" pick_souls.py

The live world is never opened. If the scratch copy is missing it is made by a
plain file copy first (copying a file does not open it), and the copy is opened
READ-ONLY, so even the copy's WAL is left alone (AGENTS.md, Kuzu law 7).

Writes picked_souls.json beside this file: one record per soul with everything
the bake and the before/after page need.
"""
import datetime
import json
import pathlib
import shutil

HERE = pathlib.Path(__file__).resolve().parent
LIVE = pathlib.Path(r"C:\Users\afoot\Documents\Project Sovereign\backend\worlds\farrowdalefell-ef6159")
COPY = pathlib.Path(r"C:\Users\afoot\Documents\sovereign-envs\scratch\world")

if not (COPY / "world.kuzu").exists():
    COPY.mkdir(parents=True, exist_ok=True)
    for name in ("world.kuzu", "world.kuzu.wal"):
        if (LIVE / name).exists():
            shutil.copy2(LIVE / name, COPY / name)

import kuzu  # noqa: E402

db = kuzu.Database(str(COPY / "world.kuzu"), read_only=True)
conn = kuzu.Connection(db)


def rows(q, params=None):
    r = conn.execute(q, params or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


cur = rows("MATCH (g:GameState) RETURN g.current_date ORDER BY g.id")[0][0]

religion = {cid: rid for cid, rid in rows(
    "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN c.id, r.id ORDER BY c.id")}
titles = {}
for cid, tname, tier in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id, t.name, t.tier ORDER BY c.id, t.name"):
    titles.setdefault(cid, []).append({"name": tname, "tier": tier})

COLS = ["id", "name", "gender", "dob", "is_noble", "is_placeholder", "roles", "physical_traits",
        "physique", "clothing", "physical_description", "gold", "pregnant_due", "is_dead"]
souls = []
for r in rows("MATCH (c:Character) RETURN " + ", ".join(f"c.{c}" for c in COLS) + " ORDER BY c.id"):
    d = dict(zip(COLS, r))
    if d["is_dead"] or not d["physique"]:
        continue
    try:
        d["physique"] = json.loads(d["physique"])
    except Exception:
        continue
    d["age"] = int((cur - d["dob"]).days // 365.2425) if d["dob"] else None
    d["roles"] = list(d["roles"] or [])
    d["physical_traits"] = list(d["physical_traits"] or [])
    d["female"] = str(d["gender"] or "").lower().startswith("f")
    p = d["physique"]
    d["bmi"] = p["weight_kg"] / (p["height_cm"] / 100.0) ** 2
    d["prose"] = bool((d["clothing"] or "").strip())
    souls.append(d)

conn.close()
db.close()


def has_role(d, *names):
    return any(r in names for r in d["roles"])


# A soul who is REAL (not a placeholder) and already has clothing prose makes the
# better sample: the page can show today's text beside the new values.
def fidelity(d):
    return (0 if not d["is_placeholder"] else 1, 0 if d["prose"] else 1)


MARTIAL = ("Household Knight", "Marshal", "Captain of the Guard", "Guard Sergeant", "Guard")
OFFICER = ("Steward", "Chamberlain", "Castellan", "Butler", "Pantler", "Chancellor")
CHRISTIAN_CLERGY = ("Chaplain", "Castle Chaplain", "Court Priest")
ANY_CLERGY = CHRISTIAN_CLERGY + ("Court Volkhv", "Court Godi", "Court Kam", "Court Imam",
                                  "Court Rabbi", "Perfect")
CHRISTIAN = ("rel_catholic", "rel_orthodox")
adult = lambda d: d["age"] is not None and d["age"] >= 18
giant_dwarf = lambda d: bool({"Giant", "Dwarf"} & set(d["physical_traits"]))

picks = []   # (category, soul, why)
taken = set()


def take(category, pool, key, why):
    pool = [d for d in pool if d["id"] not in taken]
    if not pool:
        print(f"!! no candidate for {category}")
        return None
    d = sorted(pool, key=key)[0]
    taken.add(d["id"])
    picks.append((category, d, why))
    return d


# 1. lord -- a noble man; the realm's liege if he has a sheet (heaviest real lord)
take("lord", [d for d in souls if adult(d) and not d["female"] and d["is_noble"]
              and has_role(d, "Liege", "Ruler", "King", "Duke", "Count", "Player")],
     key=lambda d: (fidelity(d), not has_role(d, "Liege"), -d["bmi"]),
     why="noble man, the liege; heaviest real lord, so the stout end of the male range")
# 2. lady -- a noble woman of the player's own house, real and dressed in prose
take("lady", [d for d in souls if adult(d) and d["female"] and d["is_noble"]],
     key=lambda d: (fidelity(d), -(d["gold"] or 0)),
     why="noble woman with prose, the richest real lady in the castle")
# 3. martial -- a Giant/Dwarf holder if one is martial (covers the trait AND the class)
take("martial", [d for d in souls if adult(d) and not d["female"] and has_role(d, *MARTIAL)],
     key=lambda d: (not giant_dwarf(d), not d["prose"], -d["physique"]["height_cm"]),
     why="martial man; a Giant, so the tall extreme and the trait holder in one soul")
# 4. household officer -- the castle's own steward
take("officer", [d for d in souls if adult(d) and has_role(d, *OFFICER)],
     key=lambda d: (fidelity(d), not has_role(d, "Steward")),
     why="the castle's own steward, a real soul with prose")
# 5. clergy -- a CHRISTIAN cleric first: the era is now 1300-1400 England
take("clergy", [d for d in souls if adult(d) and not d["female"] and has_role(d, *ANY_CLERGY)],
     key=lambda d: (not (has_role(d, *CHRISTIAN_CLERGY) and religion.get(d["id"]) == "rel_catholic"),
                    not has_role(d, *CHRISTIAN_CLERGY), fidelity(d), -d["bmi"]),
     why="Catholic chaplain (fourteenth-century England); the stoutest one, for BMI spread")
# 6. commoner woman -- pregnant if anyone is, else the stoutest adult commoner woman
take("commoner_woman", [d for d in souls if adult(d) and d["female"] and not d["is_noble"]
                        and not has_role(d, *(MARTIAL + OFFICER + ANY_CLERGY), "Spymaster",
                                         "Concubine", "Lady-in-waiting")],
     key=lambda d: (d["pregnant_due"] is None, -d["bmi"]),
     why="nobody in the world is pregnant, so the stoutest adult commoner woman")
# 7. thin commoner / servant man -- gaunt, real, with prose
take("thin_man", [d for d in souls if adult(d) and not d["female"] and not d["is_noble"]
                  and d["physique"]["body_fat"] == "gaunt"],
     key=lambda d: (fidelity(d), d["bmi"]),
     why="gaunt commoner man, a real soul with prose")
# 8. child 4-12 -- a girl near eight of average build, with prose
take("child", [d for d in souls if d["age"] is not None and 4 <= d["age"] <= 12],
     key=lambda d: (not d["female"], not d["prose"], d["physique"]["body_shape"] != "average",
                    abs(d["age"] - 8), d["name"]),
     why="a girl of eight, average build; balances the sexes (kirtle on three bodies)")

out = []
for category, d, why in picks:
    out.append({
        "cid": d["id"], "category": category, "why": why,
        "name": d["name"], "age": d["age"], "gender": d["gender"],
        "is_noble": bool(d["is_noble"]), "is_placeholder": bool(d["is_placeholder"]),
        "roles": d["roles"], "titles": titles.get(d["id"], []), "gold": d["gold"],
        "religion_id": religion.get(d["id"]), "physical_traits": d["physical_traits"],
        "pregnant": d["pregnant_due"] is not None,
        "physique": d["physique"], "clothing": d["clothing"] or "",
        "physical_description": d["physical_description"] or "",
    })

(HERE / "picked_souls.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"world date {cur}; {len(souls)} living souls with sheets")
for o in out:
    p = o["physique"]
    print(f"  {o['category']:15s} {o['name'][:28]:28s} {o['gender'][:1]} {o['age']:>3} "
          f"{p['height_cm']:>4}cm {p['weight_kg']:>5}kg BMI {p['weight_kg']/(p['height_cm']/100)**2:4.1f} "
          f"{p['body_shape']}/{p['body_fat']} roles={o['roles']} traits={o['physical_traits']} "
          f"rel={o['religion_id']} placeholder={o['is_placeholder']} prose={len(o['clothing'])}")
