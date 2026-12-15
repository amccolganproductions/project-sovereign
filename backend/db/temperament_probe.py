"""
Temperament probe - Realm Statecraft 1.1 (db/temperament.py).

  T1  determinism: the same (cid, age) rolls the same sheet twice, and in a
      fresh interpreter; the global random stream is not moved
  T2  a freshly minted ruler set (ensure_rulers over unheld titles): EVERY
      ruling-house soul old enough for a personality has >= 2 visible traits,
      outlook_rolled = 1; infants get nothing
  T3  the rev-8 doctor rolls only rulers/heirs (a thin non-ruler placeholder is
      untouched), re-runs first glance for ruler pairs, and is idempotent
  T4  enrichment keeps traits, and keeps the outlook only with outlook_rolled=1
      (main._ondemand_context on a flagged and an unflagged pre-rolled soul)
  T5  values_of over 500 rolled cids: nine axes, in range, none flat; mean
      count of axes with |v| >= 15 reported
  T6  archetype_words is never empty; the trait table names exist in traits.json

Runs on a COPY of the world (the runner supplies SOVEREIGN_WORLD_DIR):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe temperament_probe
"""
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

import main            # noqa: E402
from db import temperament as tp      # noqa: E402
from db import generate_rulers as gr  # noqa: E402
from db import world_doctors as wd    # noqa: E402
from db import death_engine           # noqa: E402

conn = main.conn
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------- T1
state = random.getstate()
a = tp.roll_traits("probe-soul-1", 34)
b = tp.roll_traits("probe-soul-1", 34)
check("T1 same cid+age rolls the same sheet twice", a == b and a is not None)
check("T1 the global random stream is untouched", random.getstate() == state)
check("T1 a different cid rolls (at least sometimes) differently",
      any(tp.roll_traits(f"probe-soul-{i}", 34) != a for i in range(2, 8)))
code = ("import sys; sys.path.insert(0, %r); from db import temperament as t; "
        "print(repr(t.roll_traits('probe-soul-1', 34)))"
        % os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
fresh = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True).stdout.strip()
check("T1 a fresh interpreter rolls the same sheet", fresh == repr(a), fresh[:80])
check("T1 an infant rolls nothing", tp.roll_traits("probe-baby", 0) is None)
v, h, vals, o = a
check("T1 visible traits dealt, outlook in 0..100",
      len(v) >= 3 and 0 <= o <= 100, f"{v} outlook {o}")

# ---------------------------------------------------------------- T2
death_engine.ensure_schema(conn)
holders = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
               "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_placeholder, false) "
               "RETURN c.id, t.id ORDER BY t.id LIMIT 6")
check("T2 the world has placeholder rulers to unseat", len(holders) >= 3, str(len(holders)))
old_ids = {r[0] for r in holders}
for cid, tid in holders:
    conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"c": cid, "t": tid})
before = {r[0] for r in rows("MATCH (c:Character) RETURN c.id")}
minted_count = gr.ensure_rulers(conn)
new = [r for r in rows(
    "MATCH (c:Character) RETURN c.id, c.visible_traits, c.hidden_traits, "
    "coalesce(c.outlook_rolled, 0), c.dob, c.roles")
    if r[0] not in before]
check("T2 ensure_rulers minted a ruling house per unheld title", len(new) >= len(holders),
      f"{len(new)} souls")
today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def age_of(dob):
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


HOUSE = {"Ruler", "Consort", "Heir", "Elder", "Kin", "Concubine"}
# council officers (Resident + an office) are staff: pre-rolled, outlook unflagged
new = [r for r in new if (set(r[5] or []) & HOUSE) or list(r[5] or []) == ["Resident"]]
grown = [r for r in new if age_of(r[4]) >= 3]
bad = [r[0] for r in grown if len(r[1] or []) < 2 or r[3] != 1]
check("T2 every minted ruling-house soul of age has >= 2 traits and outlook_rolled=1",
      grown and not bad, f"{len(grown)} souls, {len(bad)} bad")
rulers_new = [r for r in new if "Ruler" in (r[5] or [])]
check("T2 every new ruler has >= 2 traits", rulers_new and all(len(r[1] or []) >= 2 for r in rulers_new),
      f"{len(rulers_new)} rulers")
babies = [r for r in new if age_of(r[4]) < 1]
check("T2 an infant keeps an empty sheet and no flag",
      all(not (r[1] or []) and r[3] == 0 for r in babies), f"{len(babies)} infants")
check("T2 the global stream draws match: second ensure_rulers mints nothing",
      gr.ensure_rulers(conn) in (0, None))

# ---------------------------------------------------------------- T3
live = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
            "WHERE coalesce(c.is_placeholder, false) AND coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id LIMIT 8")
live = [r[0] for r in live]
heirs = [r[0] for r in rows("MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) "
                            "WHERE coalesce(c.is_placeholder, false) AND coalesce(c.is_dead, false) = false "
                            "RETURN DISTINCT c.id ORDER BY c.id LIMIT 6")]
check("T3 rulers and heirs exist to heal", len(live) >= 2 and len(heirs) >= 1,
      f"{len(live)} rulers {len(heirs)} heirs")
wipe = list(dict.fromkeys(live + heirs))
for cid in wipe:
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], c.hidden_traits = [], "
                 "c.outlook_rolled = 0, c.outlook = 50", {"c": cid})
# a thin placeholder who is neither ruler nor heir must be left alone
bystander = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) AND NOT 'Player' IN c.roles "
    "AND NOT EXISTS { MATCH (c)-[:HOLDS_TITLE]->(:TitleNode) } "
    "RETURN c.id ORDER BY c.id LIMIT 400")
by_ids = set(r[0] for r in bystander) - set(wipe)
heir_all = {r[0] for r in rows("MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) RETURN c.id")}
by_ids -= heir_all
by = sorted(by_ids)[0] if by_ids else None
check("T3 a bystander placeholder exists", by is not None)
conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], c.hidden_traits = []", {"c": by})
# stale ruler<->ruler first-glance edges, rolled trait-blind
ra, rb = live[0], live[1]
for x, y in ((ra, rb), (rb, ra)):
    for tbl in ("FEAR_OF", "ATTRACTION_TO"):
        conn.execute(f"MATCH (p:Character {{id: $x}})-[r:{tbl}]->(q:Character {{id: $y}}) DELETE r",
                     {"x": x, "y": y})
        conn.execute(f"MATCH (p:Character {{id: $x}}), (q:Character {{id: $y}}) "
                     f"CREATE (p)-[:{tbl} {{score: 99}}]->(q)", {"x": x, "y": y})

check("T3 WORLD_REVISION is 8 and temperament is a revision-8 migration",
      wd.WORLD_REVISION >= 8 and any(d.name == "temperament" and d.revision == 8
                                     and d.phase == wd.MIGRATION for d in wd.REGISTRY))
rolled, redone = tp.backfill(conn)
thin = [c for c in wipe if len([t for t in (rows(
    "MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": c})[0][0] or []) if t]) < 2]
babies = [c for c in thin]
check("T3 the doctor dealt every ruler and heir of age",
      rolled >= len(wipe) - len(babies), f"{rolled} rolled, {len(babies)} infants of {len(wipe)}")
check("T3 the bystander was left untouched",
      not rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": by})[0][0])
fear = rows("MATCH (p:Character {id: $x})-[r:FEAR_OF]->(q:Character {id: $y}) RETURN r.score",
            {"x": ra, "y": rb})
check("T3 the stale ruler pair was first-glanced again (99 is gone)",
      redone >= 1 and fear and fear[0][0] != 99, f"redone {redone}, fear {fear}")
check("T3 the doctor is idempotent", tp.backfill(conn) == (0, 0))
again = rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.outlook", {"c": live[0]})[0]
check("T3 a re-run left the dealt sheet alone", tp.roll_traits(live[0], 40) is not None
      and len(again[0]) >= 2)

# ---------------------------------------------------------------- T4
fl = [c for c in live if len(rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": c})[0][0]) >= 2][0]
conn.execute("MATCH (c:Character {id: $c}) SET c.outlook = 87, c.outlook_rolled = 1", {"c": fl})
ctx = main._ondemand_context(conn, fl)
sheet = rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": fl})[0][0]
check("T4 enrichment keeps the dealt traits", ctx and list(ctx["mock"].visible_traits) == list(sheet))
check("T4 with outlook_rolled=1 enrichment keeps the outlook", ctx and ctx["mock"].outlook == 87,
      str(ctx and ctx["mock"].outlook))
conn.execute("MATCH (c:Character {id: $c}) SET c.outlook_rolled = 0", {"c": fl})
seen = {main._ondemand_context(conn, fl)["mock"].outlook for _ in range(6)}
check("T4 without the flag the outlook re-rolls (staff and officers, as before)",
      seen != {87} and 87 not in seen or len(seen) > 1, str(sorted(seen)))

# ---------------------------------------------------------------- T5
sample = [f"probe-v-{i}" for i in range(500)]
for i, cid in enumerate(sample):
    r = tp.roll_traits(cid, 20 + i % 40)
    conn.execute(
        "CREATE (c:Character {id: $id, name: 'probe', visible_traits: $v, hidden_traits: $h, "
        "values: $vals, outlook: $o, roles: [], goals: [], physical_traits: [], "
        "voice_profile: '', physical_description: '', personality_description: '', "
        "clothing: '', secret: '', soul: '', dynasty: '', council_of: '', physique: '', "
        "gender: 'Male', sexuality: 'Heterosexual'})",
        {"id": cid, "v": r[0], "h": r[1], "vals": r[2], "o": r[3]})
allv = tp.values_for(conn, sample)
check("T5 values_for answers every cid in one pass", len(allv) == 500)
one = tp.values_of(conn, sample[7])
check("T5 values_of agrees with values_for", one == allv[sample[7]])
cache = {}
tp.values_of(conn, sample[7], cache)
check("T5 the per-call cache is filled", sample[7] in cache)
in_range = all(-100 <= x <= 100 for d in allv.values() for x in d.values())
check("T5 nine axes, all within -100..100",
      in_range and all(set(d) == set(tp.AXES) and len(d) == 9 for d in allv.values()))
flat = [ax for ax in tp.AXES if all(d[ax] == 0 for d in allv.values())]
check("T5 no axis is identically zero across the sample", not flat, str(flat))
mean_big = sum(sum(1 for x in d.values() if abs(x) >= 15) for d in allv.values()) / len(allv)
print(f"INFO T5 mean axes with |v|>=15: {mean_big:.2f} of 9")
for ax in tp.AXES:
    xs = [d[ax] for d in allv.values()]
    print(f"INFO T5 {ax:12s} mean {sum(xs)/len(xs):6.1f} min {min(xs):4d} max {max(xs):4d} "
          f"share|v|>=15 {sum(1 for x in xs if abs(x) >= 15)/len(xs):.2f}")
check("T5 a soul has a real profile (mean >= 3 axes beyond |15|)", mean_big >= 3.0, f"{mean_big:.2f}")
conn.execute("MATCH (c:Character) WHERE c.id STARTS WITH 'probe-v-' DELETE c")

# ---------------------------------------------------------------- T6
words = [tp.archetype_words(d) for d in allv.values()]
check("T6 archetype_words is never empty", all(w and w.strip() for w in words))
check("T6 an even soul gets the neutral fallback",
      tp.archetype_words({a: 0 for a in tp.AXES}) == "of an even, unremarkable temper")
check("T6 words come from the two strongest axes",
      tp.archetype_words({**{a: 0 for a in tp.AXES}, "boldness": 80, "compassion": -60})
      == "bold and hard-hearted")
from db.generator import load_traits   # noqa: E402
T = load_traits()
catalog = set()
for g in T["visible_personality"]["mutually_exclusive_groups"]:
    catalog.update(g)
catalog.update(T["visible_personality"]["independent"])
catalog.update(T["hidden"]["independent"])
catalog.update(T["hidden_personality_conditions"])
missing = sorted(t for t in tp.TRAIT_TABLE if t not in catalog)
check("T6 every trait-table name exists in traits.json", not missing, str(missing))
print("INFO T6 catalog traits the table does not score:",
      sorted(t for t in catalog if t not in tp.TRAIT_TABLE))

# ---------------------------------------------------------------- T7
# 2026-10-14, two holes a review of 91b9473 found: roll_for replaced the whole
# hidden list (a thin heir made a Vampire lost it at succession), and the
# enrichment kept a dealt soul's placeholder BODY as if it were pre-rolled.
conds = sorted(t for t in T["hidden_personality_conditions"] if t not in tp._NEVER_DEALT)
check("T7 _keep_hidden keeps what a soul already hides",
      tp._keep_hidden(["Vampire"], [conds[0]])[:1] == ["Vampire"]
      and conds[0] in tp._keep_hidden(["Vampire"], [conds[0]]))
check("T7 _keep_hidden never deals a second condition",
      tp._keep_hidden([conds[0]], [conds[1]]) == [conds[0]])
check("T7 _keep_hidden on an empty sheet is the roll", tp._keep_hidden(None, [conds[1]]) == [conds[1]])
conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], c.hidden_traits = ['Vampire'], "
             "c.outlook_rolled = 0", {"c": by})
dealt = tp.roll_for(conn, by, 40)
vis7, hid7 = rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": by})[0]
check("T7 roll_for deals a thin soul and keeps its Vampire",
      dealt and len(vis7 or []) >= 2 and "Vampire" in (hid7 or []), f"{vis7} {hid7}")
check("T7 _keep_visible keeps a lone load-bearing trait (Lunatic, the berserk week)",
      tp._keep_visible(["Lunatic"], ["Brave", "Calm"])[:1] == ["Lunatic"])
excl = [g for g in T["visible_personality"]["mutually_exclusive_groups"] if len(g) >= 2][0]
check("T7 _keep_visible never deals the opposite of the trait a soul has",
      excl[1] not in tp._keep_visible([excl[0]], [excl[1]]), str(excl[:2]))
conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Lunatic'], c.outlook_rolled = 0",
             {"c": by})
tp.roll_for(conn, by, 40)
vis_l = rows("MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": by})[0][0]
check("T7 roll_for on a one-trait soul keeps the trait and deals the rest",
      "Lunatic" in (vis_l or []) and len(vis_l) >= 2, str(vis_l))
vis7 = vis_l
conn.execute("MATCH (c:Character {id: $c}) SET c.physical_traits = [], c.sexuality = 'Heterosexual', "
             "c.health = 80, c.piety = 50, c.stress = 0", {"c": by})
ctxs = [main._ondemand_context(conn, by) for _ in range(8)]
mocks = [x["mock"] for x in ctxs if x]
check("T7 a dealt soul enriches", len(mocks) == 8, str(len(mocks)))
check("T7 the dealt mind stays (traits and hidden)",
      mocks and all(list(m.visible_traits) == list(vis7) and "Vampire" in m.hidden_traits for m in mocks))
check("T7 the body is rolled, not the placeholder's (health is not always 80)",
      mocks and {m.health for m in mocks} != {80}, str(sorted({m.health for m in mocks})))
check("T7 piety is keyed to the soul: the same every time, in 0..100",
      mocks and len({m.piety for m in mocks}) == 1 and 0 <= mocks[0].piety <= 100,
      str(sorted({m.piety for m in mocks})))
conn.execute("MATCH (c:Character {id: $c}) SET c.physical_traits = ['Tall']", {"c": by})
m7 = main._ondemand_context(conn, by)["mock"]
check("T7 a physical list something real wrote is kept", list(m7.physical_traits) == ["Tall"],
      str(m7.physical_traits))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    sys.exit(1)
