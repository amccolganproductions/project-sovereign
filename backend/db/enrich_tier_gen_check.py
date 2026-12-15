"""
The tier split, checked against a FRESHLY GENERATED world.

enrich_tier_probe.py tests the rules and the runtime doors on a world copy;
this one answers the question only a real genesis can: did world-gen actually
write the cast the intro draws, leave the rest whole-but-thin, and brand
nobody with an empty sheet?

    backend\\.venv\\Scripts\\python.exe backend\\db\\enrich_tier_gen_check.py <world_dir>

<world_dir> is the directory holding world.kuzu — a world just built by
`population_engine.py --params ...`. Never point it at the live world: opening
a Kuzu database read-write MUTATES it.
"""
import os
import sys

import kuzu

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db import lieges  # noqa: E402

if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(2)
WORLD = sys.argv[1]
DB = WORLD if WORLD.endswith("world.kuzu") else os.path.join(WORLD, "world.kuzu")
if not os.path.exists(DB):
    print(f"no world database at {DB}")
    sys.exit(2)

conn = kuzu.Connection(kuzu.Database(DB))
fails = []


def rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def law(label, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + label
          + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        fails.append(label)


print("=== tier / placeholder distribution ===")
for t, thin, n in sorted(rows(
        "MATCH (c:Character) RETURN coalesce(c.enrich_tier, -1), "
        "coalesce(c.is_placeholder,false), count(*)")):
    print(f"  enrich_tier={t:>2}  thin={str(thin):<5}  {n}")

print("\n=== the Turn-0 cast ===")
cast = rows(
    "MATCH (c:Character) WHERE coalesce(c.enrich_tier, 2) <= 1 "
    "RETURN c.name, c.roles, coalesce(c.is_placeholder,false), "
    "coalesce(c.enrich_tier,-1), size(coalesce(c.personality_description,'')) "
    "ORDER BY coalesce(c.enrich_tier,-1), c.name")
for r in cast:
    print(f"  {'thin ' if r[2] else 'WRIT'} tier={r[3]} prose={r[4]:>4}  {r[0]:<34} {r[1]}")
print(f"\n  written at genesis: {sum(1 for r in cast if not r[2])}"
      f"   left thin: {sum(1 for r in cast if r[2])}")

print("\n=== the laws ===")
player = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
              "RETURN c.id, coalesce(c.is_placeholder,false), "
              "size(coalesce(c.personality_description,''))")
law("the player is written", bool(player) and not player[0][1] and player[0][2] > 0)

_lg = lieges.player_liege(conn)  # derived from the title chain
liege = rows("MATCH (c:Character {id: $id}) "
             "RETURN c.id, coalesce(c.is_placeholder,false), "
             "size(coalesce(c.personality_description,''))", {"id": _lg}) if _lg else []
if liege:
    law("the liege himself is written", not liege[0][1] and liege[0][2] > 0)
    lid = liege[0][0]
    lkin = rows("MATCH (c:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                "(l:Character {id: $id}) "
                "RETURN c.name, coalesce(c.is_placeholder,false)", {"id": lid})
    law("the liege's kin are generated but thin",
        bool(lkin) and all(r[1] for r in lkin),
        f"{[r[0] for r in lkin if not r[1]]} were written")
    lcourt = rows("MATCH (c:Character) WHERE c.council_of = $id "
                  "RETURN c.name, coalesce(c.is_placeholder,false)", {"id": lid})
    law("the liege's court is generated but thin",
        bool(lcourt) and all(r[1] for r in lcourt),
        f"{[r[0] for r in lcourt if not r[1]]} were written")
else:
    print("  ....(a King-tier world has no liege; those two laws do not apply)")

if player:
    pid = player[0][0]
    pkin = rows("MATCH (c:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                "(p:Character {id: $id}) "
                "RETURN c.name, coalesce(c.is_placeholder,false)", {"id": pid})
    law("the player's own kin are all written",
        bool(pkin) and not any(r[1] for r in pkin),
        f"{[r[0] for r in pkin if r[1]]} were left thin")
    pcourt = rows("MATCH (c:Character) WHERE c.council_of = $id "
                  "RETURN c.name, coalesce(c.is_placeholder,false)", {"id": pid})
    law("the player's own council is all written",
        bool(pcourt) and not any(r[1] for r in pcourt),
        f"{[r[0] for r in pcourt if r[1]]} were left thin")

    # THE SOUL-SHEET LAW. The sheet (likes, dislikes, the wound, the reaction
    # ladder) is normally written lazily on a soul's first parley — too late
    # for the chronicle's "you" slide and the post-boot memory pass, which
    # both read it before anybody has spoken. World-gen writes the intro
    # cast's sheets itself, in the window after enrichment and before the
    # painters take the GPU. An empty `soul` here means that pass did not run.
    soulless = rows(
        "MATCH (c:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
        "(p:Character {id: $id}) WHERE size(coalesce(c.soul,'')) = 0 "
        "AND coalesce(c.is_dead,false) = false RETURN c.name", {"id": pid})
    soulless += rows(
        "MATCH (c:Character) WHERE c.council_of = $id "
        "AND size(coalesce(c.soul,'')) = 0 "
        "AND coalesce(c.is_dead,false) = false RETURN c.name", {"id": pid})
    law("the player carries a soul sheet from the forge",
        bool(rows("MATCH (c:Character {id: $id}) "
                  "WHERE size(coalesce(c.soul,'')) > 0 RETURN c.name",
                  {"id": pid})))
    law("every intro-cast soul carries a sheet from the forge",
        not soulless, str(soulless[:6]))

# THE BRANDING LAW: nothing is ever marked written while carrying no sheet.
# A soul who is not a placeholder is never re-enriched by anything, so an
# empty sheet on a written soul is permanent.
bad = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder,false) = false "
           "AND size(coalesce(c.personality_description,'')) = 0 "
           "AND coalesce(c.is_dead,false) = false "
           "AND NOT 'Shadow' IN c.roles "
           "RETURN c.name, c.roles")
law("no living soul is marked written with an empty sheet", not bad, str(bad[:6]))

law("no thin soul carries prose",
    not rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder,false) = true "
             "AND size(coalesce(c.personality_description,'')) > 0 RETURN c.name"))

# THE WHOLENESS LAW: thin is not the same as unfinished. Every soul world-gen
# left thin still has the mechanical identity the lazy door must not re-roll.
for what, q in (
    ("a faith", "AND NOT EXISTS { MATCH (c)-[:FOLLOWS_RELIGION]->(:ReligionNode) }"),
    ("a body sheet", "AND size(coalesce(c.physique,'')) = 0"),
    ("traits", "AND size(coalesce(c.visible_traits, [])) = 0"),
):
    missing = rows("MATCH (c:Character) WHERE coalesce(c.enrich_tier,-1) = 1 "
                   + q + " RETURN c.name")
    law(f"every soul left thin still has {what}", not missing, str(missing[:6]))

print()
print(f"enrich_tier gen check: {'ALL LAWS HELD' if not fails else str(len(fails)) + ' FAILED'}")
sys.exit(1 if fails else 0)
