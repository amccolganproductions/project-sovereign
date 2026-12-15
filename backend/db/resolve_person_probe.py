"""
Which Eadric did he mean?

`resolve_person` had no ranking at all. The test was `any(token in name)`, so
ONE token hitting anywhere qualified a soul exactly as much as one matching
every token, and `cl == want` was OR'd into the same boolean — a perfect
full-name match did not outrank a bare given-name hit. Two souls sharing a
given name therefore made the FULLY SPECIFIED form resolve to nobody:

    "Duke Eadric de Valerius"  ->  ties with Eadric Underhill on "eadric"
                               ->  ambiguous  ->  None, None

...and the surname that settles it was computed one line above and discarded.
(Worse, when only the wrong Eadric was in the fort query, the wrong man won
outright and errand_engine never re-checked the name against the cid.)

This probe pins the contract:

  1. A full name beats a bare given name that another soul also carries.
  2. Honorifics do not change the answer ("Duke Eadric de Valerius" is
     "Eadric de Valerius" to everyone but a herald).
  3. A bare given name shared by two souls is still AMBIGUOUS — it must bail
     to the picker rather than coin-flip. The fix must not turn a real tie
     into a confident wrong answer.
  4. A unique given name still resolves on its own.
  5. Pronouns and bare honorifics still name nobody.

No LLM: this is string resolution, a calculation.

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 resolve_person_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import order_engine, probe_fixtures, probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
proom = main.character_locations.get(pid)
from db import idle_engine as ie  # noqa: E402
FORT = ie.fort_of_room(conn, proom) if proom else None
if not FORT:
    # AFTER A BARE BOOT THE LORD STANDS NOWHERE (2026-09-22): the client puts
    # him in a room when it walks him into a building, and `import main` has
    # no client. This probe skipped on "the player stands nowhere" on every
    # run and the runner filed it green, so it guarded nothing. Only the FORT
    # is needed — the candidate pool — and the graph still says where he
    # lives; order_probe hands order_engine the same fort.
    FORT = probe_harness.world_ids(conn)[1]
if not FORT:
    print("SKIP: no fort around the player.")
    sys.exit(0)

# STAGE THE COLLISION. Two souls, one given name, different surnames — the
# exact shape that broke, minted here so the probe does not depend on a world
# happening to contain one.
#
# Names carry a probe-only nonce so they cannot collide with a soul the world
# already holds (larkhold really does keep an Eadric Underhill, and the first
# run of this probe was quietly resolving to HIM while none of the staged
# souls were in the candidate set at all).
TWIN_A = ("probe_eadric_a", "Eadricus de Valerius")
TWIN_B = ("probe_eadric_b", "Eadricus Underbourne")
SOLO = ("probe_wulfric", "Wulfricus Bracewell")
for cid, nm in (TWIN_A, TWIN_B, SOLO):
    probe_fixtures.ensure_node(conn, "Character", cid)  # not MERGE: Kuzu Law #10
    conn.execute(
        "MATCH (c:Character {id: $i}) SET c.name = $n, c.is_dead = false, "
        "c.is_placeholder = false, c.roles = ['Retainer']",
        {"i": cid, "n": nm})
    # LOCATED_IN the fort itself is candidate query #2. (SLEEPS_AT is only
    # read through `(fort)-[:CONTAINS*1..2]->(room)<-[:SLEEPS_AT]-`, so
    # hanging it off the fort node put them in no pool at all.)
    conn.execute(
        "MATCH (c:Character {id: $i}), (f:LocationNode {id: $f}) "
        "MERGE (c)-[:LOCATED_IN]->(f)", {"i": cid, "f": FORT})

print(f"[probe] fort {FORT}\n  staged: {TWIN_A[1]}, {TWIN_B[1]}, {SOLO[1]}")


def R(spoken):
    return order_engine.resolve_person(conn, spoken, FORT, speaker_cid=pid)


# 1 & 2 — the full name wins, honorific or not.
for spoken in ("Eadricus de Valerius", "Duke Eadricus de Valerius",
               "eadricus de valerius"):
    cid, nm = R(spoken)
    check(f"{spoken!r} resolves to the right Eadric",
          cid == TWIN_A[0], f"got {nm!r} ({cid})")

cid, nm = R("Eadricus Underbourne")
check("'Eadricus Underbourne' resolves to the other one",
      cid == TWIN_B[0], f"got {nm!r} ({cid})")

# 3 — a REAL tie must still bail. The fix must not trade a miss for a
#     confident wrong answer.
cid, nm = R("Eadricus")
check("a bare shared given name is still ambiguous",
      cid is None, f"picked {nm!r} out of two Eadrics instead of asking")

# 4 — a unique given name still resolves alone.
cid, nm = R("Wulfricus")
check("a unique given name still resolves",
      cid == SOLO[0], f"got {nm!r} ({cid})")

# 6 — A NAME SAID IN FULL AND MATCHED IN PART IS NOT A MATCH.
#     Straight from live play: "fetch Duke Eadric de Valerius" in a keep that
#     holds no Valerius bound to Eadric UNDERHILL — one token of two,
#     unopposed, and therefore "unambiguous". The speaker named a particular
#     man; a house that does not hold him holds nobody, never a stranger who
#     shares his given name.
cid, nm = R("Eadricus Farwater")
check("a full name nobody here carries resolves to NOBODY",
      cid is None,
      f"bound {nm!r} on a partial hit — the surname said 'not this man'")
cid, nm = R("Wulfricus Farwater")
check("a wrong surname does not fall back to the given name",
      cid is None, f"bound {nm!r} despite the surname naming someone else")

# 5 — the old guards survive.
for spoken in ("her", "him", "them", "someone"):
    cid, _n = R(spoken)
    check(f"the pronoun {spoken!r} names nobody", cid is None)
cid, _n = R("my lady")
check("a bare honorific names nobody", cid is None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
