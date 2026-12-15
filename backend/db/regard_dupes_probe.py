"""
regard_dupes_probe.py - one edge per regard table, ever (10-23).

Pins:
  A. REGISTRY - the "regard-dupes" MIGRATION doctor (revision 15) is registered.
  B. INTEGRITY - the booted world holds no (a, b) pair with two edges in
     OPINION_OF / TRUST_OF / FEAR_OF / ATTRACTION_TO.
  C. SEEDER AFTER A GLANCE - a soul with a first glance but no opinion gets
     exactly one edge per table from seed_default_regard, and what the glance
     saw (FEAR_OF, ATTRACTION_TO) stands.
  D. BULK == POINT - bulk_reads.relations_to equals main.get_relations for her.
  E. DOCTOR - collapse_regard_dupes collapses a manufactured double to the
     point read's first row, and is idempotent.
  F. IDEMPOTENT - seeding again returns False and adds nothing.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe regard_dupes_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import bulk_reads, household_generator  # noqa: E402
from db import world_doctors as wd  # noqa: E402

PASSED, FAILED = [], []
SCORE_TABLES = ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO")
ALL_TABLES = SCORE_TABLES + ("ESTEEM_OF",)


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def edges(table, a, b):
    return [r[0] for r in rows(
        f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
        {"a": a, "b": b})]


def counts(a, b):
    return {t: len(edges(t, a, b)) for t in ALL_TABLES}


def run():
    # A. registry
    docs = [d for d in wd.REGISTRY if d.name == "regard-dupes"]
    check("A. regard-dupes doctor registered (MIGRATION, rev 15)",
          len(docs) == 1 and docs[0].phase == wd.MIGRATION and docs[0].revision == 15,
          str(docs))
    check("A. WORLD_REVISION >= 15", wd.WORLD_REVISION >= 15, str(wd.WORLD_REVISION))

    # B. integrity of the booted world
    bad = None
    for t in SCORE_TABLES:
        r = rows(f"MATCH (a:Character)-[r:{t}]->(b:Character) "
                 "WITH a.id AS x, b.id AS y, count(r) AS n WHERE n > 1 "
                 "RETURN x, y, n ORDER BY x, y LIMIT 1")
        if r:
            bad = (t, r[0][0], r[0][1], r[0][2], edges(t, r[0][0], r[0][1]))
            break
    check("B. no doubled regard edge in the booted world", bad is None, str(bad))

    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]

    # C. seeder after a glance
    soul_row = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.visible_traits, c.hidden_traits, c.dob ORDER BY c.id LIMIT 1")
    check("C. substrate: a living named soul", bool(soul_row))
    if not soul_row:
        return
    soul, vis, hid, dob = soul_row[0]
    gd = rows("MATCH (g:GameState) RETURN g.current_date")
    today = gd[0][0] if gd else None
    age = (today.year - dob.year) if (today and dob) else 30
    traits = (vis or []) + (hid or [])

    for t in ALL_TABLES:
        main.conn.execute(
            f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) DELETE r",
            {"a": soul, "b": pid})
    check("C. her edges toward the lord are cleared",
          all(n == 0 for n in counts(soul, pid).values()), str(counts(soul, pid)))

    household_generator.first_glance(main.conn, soul, pid)
    fear0, att0 = edges("FEAR_OF", soul, pid), edges("ATTRACTION_TO", soul, pid)
    check("C. the glance wrote exactly one FEAR_OF and one ATTRACTION_TO",
          len(fear0) == 1 and len(att0) == 1, f"fear={fear0} att={att0}")

    ret = main.seed_default_regard(main.conn, soul, pid, traits, age)
    check("C. seed_default_regard returned True", ret is True, str(ret))
    c = counts(soul, pid)
    check("C. exactly one edge in each of the five tables",
          all(n == 1 for n in c.values()), str(c))
    check("C. the glance's fear and attraction stand",
          edges("FEAR_OF", soul, pid) == fear0 and edges("ATTRACTION_TO", soul, pid) == att0,
          f"fear {fear0}->{edges('FEAR_OF', soul, pid)} "
          f"att {att0}->{edges('ATTRACTION_TO', soul, pid)}")

    # D. bulk == point
    bulk = bulk_reads.relations_to(main.conn, [soul], pid).get(soul)
    point = main.get_relations(main.conn, soul, pid)
    check("D. relations_to == get_relations for the soul", bulk == point,
          f"bulk={bulk} point={point}")

    # E. the doctor collapses a manufactured double
    pair = None
    for x, y in rows("MATCH (a:Character)-[r:FEAR_OF]->(b:Character) "
                     "WITH a.id AS x, b.id AS y, count(r) AS n WHERE n = 1 "
                     "RETURN x, y ORDER BY x, y LIMIT 5"):
        pair = (x, y)
        break
    check("E. substrate: a pair with one FEAR_OF edge", pair is not None)
    if pair:
        x, y = pair
        first = edges("FEAR_OF", x, y)[0]
        other = first + 7 if first + 7 <= 100 else first - 7
        main.conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:FEAR_OF {score: $s}]->(b)", {"a": x, "b": y, "s": other})
        check("E. the double was manufactured", len(edges("FEAR_OF", x, y)) == 2)
        keep = edges("FEAR_OF", x, y)[0]  # the point read's first row
        n1 = wd.collapse_regard_dupes(main.conn)
        after = edges("FEAR_OF", x, y)
        check("E. the doctor collapsed it to one edge at the point read's first row",
              n1 >= 1 and len(after) == 1 and after[0] == keep,
              f"n={n1} after={after} keep={keep}")
        n2 = wd.collapse_regard_dupes(main.conn)
        check("E. a second run collapses nothing", n2 == 0, str(n2))

    # F. idempotence
    ret2 = main.seed_default_regard(main.conn, soul, pid, traits, age)
    c2 = counts(soul, pid)
    check("F. seeding again returns False and adds nothing",
          ret2 is False and all(n == 1 for n in c2.values()), f"{ret2} {c2}")


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    try:
        run()
    finally:
        finish()
