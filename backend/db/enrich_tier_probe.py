"""
Enrichment tiers: who is written at genesis, who waits, and who writes them.

THE LAW UNDER TEST
------------------
  M1 THE SPLIT      — world-gen writes the cast the intro DRAWS (the player,
                      their blood, their own sworn council, the liege) and
                      nobody else. The liege's household and court are
                      generated whole and left thin. The gen-dead stay as they
                      have always been injected: never enriched, never thin.
  M2 THE COLUMN     — enrich_tier heals onto an old world and is idempotent.
  M3 KIN FROM EDGES — the lazy door reads kin from the KIN EDGES, not from
                      "who shares my building". A ruler's child two counties
                      away used to enrich with no family at all and wrote his
                      defining memories about passing servants.
  M4 THE ANCHOR     — a soul with no LOCATED_IN is given the home the boot
                      pass would have, instead of the silent `return` that
                      left them thin (and mute) for the life of the world.
  M5 STATION        — a noble is not written by the commoner prompt. This door
                      opened "who are commoners, peasants ... coarse wool,
                      undyed fabrics", which would have dressed the liege's
                      own mother as a scullion, against her painted portrait.
  M6 THE WARM CAST  — a fort's ruling family and sworn officers are the ones
                      warmed early; the scullery still waits to be spoken to.
  M7 EVERY COURT    — every ruler in the realm has a council, not only the one
                      whose sitting the player happened to convene.
  M8 NO FABRICATION — with no voice to build them with, the warm pass writes
                      NOTHING. An understudy sheet freezes a thin soul for good.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \\
        enrich_tier_probe.py -World archdom-of-many-arches-dbb2c8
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

from db import enrich_tier as et  # noqa: E402
from db import enrichment_warm as ew  # noqa: E402
from db import generate_rulers as gr  # noqa: E402

conn = main.conn
PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}{(' — ' + detail) if detail else ''}")


def one(query, params=None):
    r = conn.execute(query, params or {})
    return r.get_next() if r.has_next() else None


def rows(query, params=None):
    r = conn.execute(query, params or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


class _Soul:
    """The shape tier_for_entry reads off a realm entry."""
    def __init__(self, cid, council_of=None, gen_dead=False):
        self.id = cid
        self.council_of = council_of
        self.gen_dead = gen_dead


print("\n=== M1  THE SPLIT ===============================================")
_player = _Soul("p")
_liege = _Soul("l")
_cases = [
    ("the player is written at genesis",
     {"char": _player, "role": "Player", "relative_to": None}, et.TIER_EAGER),
    ("the liege himself is written at genesis",
     {"char": _liege, "role": "Liege", "relative_to": None}, et.TIER_EAGER),
    ("the player's own mother is written at genesis",
     {"char": _Soul("m"), "role": None, "relation": "Mother",
      "relative_to": _player}, et.TIER_EAGER),
    ("the player's own chancellor is written at genesis",
     {"char": _Soul("c1", council_of="p"), "role": "Chancellor",
      "relative_to": _player}, et.TIER_EAGER),
    ("the LIEGE's mother waits",
     {"char": _Soul("lm"), "role": None, "relation": "Mother",
      "relative_to": _liege}, et.TIER_APPROACH),
    ("the LIEGE's chancellor waits",
     {"char": _Soul("c2", council_of="l"), "role": "Chancellor",
      "relative_to": _liege}, et.TIER_APPROACH),
    ("a gen-dead parent is never thinned",
     {"char": _Soul("d", gen_dead=True), "role": None, "relation": "Father",
      "relative_to": _liege}, et.TIER_EAGER),
]
for label, entry, want in _cases:
    got = et.tier_for_entry(entry, "p")
    check(label, got == want,
          f"want {et.TIER_NAMES[want]}, got {et.TIER_NAMES.get(got, got)}")

# The runtime rule, for souls minted after genesis.
check("a crowned ruler is approach-tier",
      et.tier_for_roles(["Ruler", "Count"], is_noble=True) == et.TIER_APPROACH)
check("a scullion is speech-tier",
      et.tier_for_roles(["Resident", "Scullion"]) == et.TIER_SPEECH)

# THE BRANDING LAW, at injection. The world-gen batch salvages partial objects
# by id, so a soul can be logged "Batch Enriched" and land with no sheet at
# all — and nothing ever re-enriches a soul who is not a placeholder.
check("an eager soul the model actually wrote goes in written",
      et.injected_thin(et.TIER_EAGER, enrich_attempted=True, is_player=False,
                       has_prose=True) is False)
check("an eager soul the model wrote NO sheet for goes in thin",
      et.injected_thin(et.TIER_EAGER, enrich_attempted=True, is_player=False,
                       has_prose=False) is True)
check("the player is NEVER thinned, sheet or no sheet",
      et.injected_thin(et.TIER_EAGER, enrich_attempted=True, is_player=True,
                       has_prose=False) is False)
check("a soul the pass never attempted is left alone (gen-dead, shadows)",
      et.injected_thin(et.TIER_EAGER, enrich_attempted=False, is_player=False,
                       has_prose=False) is False)
check("an approach-tier soul goes in thin however they were written",
      et.injected_thin(et.TIER_APPROACH, enrich_attempted=False,
                       is_player=False, has_prose=True) is True)


print("\n=== M2  THE COLUMN ==============================================")
et.ensure_column(conn)
et.ensure_column(conn)  # idempotent — the second call must not raise
_col = one("MATCH (c:Character) RETURN coalesce(c.enrich_tier, -1) LIMIT 1")
check("enrich_tier reads back off the graph", _col is not None and _col[0] >= 0,
      f"got {_col}")


print("\n=== M3  KIN FROM EDGES ==========================================")
# A soul with kin who do NOT share their roof. Rulers' children are anchored at
# the seat, so build the case explicitly: a child moved elsewhere keeps a father.
_ruler = one("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
             "WHERE coalesce(c.is_dead, false) = false "
             "AND EXISTS { MATCH (c)-[:IS_PARENT_OF]->(:Character) } "
             "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
if not _ruler:
    check("a ruler with children exists to test against", False,
          "no ruler has IS_PARENT_OF in this world")
else:
    _kid = one("MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
               "RETURN k.id, k.name ORDER BY k.id LIMIT 1", {"p": _ruler[0]})
    # Move the child clean out of the parent's hall.
    _far = one("MATCH (l:LocationNode) WHERE l.type = 'Village' "
               "RETURN l.id ORDER BY l.id LIMIT 1")
    if _kid and _far:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
                     {"c": _kid[0]})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": _kid[0], "l": _far[0]})
        ctx = main._ondemand_context(conn, _kid[0])
        kin = [a["name"] for a in ctx["profile"]["relationships"]["close_associates"]] if ctx else []
        check("a child housed away from home still knows their parent",
              bool(ctx) and _ruler[1] in kin,
              f"close associates were {kin}")
    else:
        check("a ruler's child and a far village exist to test against", False)


print("\n=== M4  THE ANCHOR ==============================================")
_orphan = "ch_probe_unanchored"
conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": _orphan})
from db.placeholder_generator import insert_placeholder_char  # noqa: E402
import datetime as _dt  # noqa: E402
insert_placeholder_char(conn, _orphan, "Wulfric Probeson",
                        _dt.date(1030, 4, 2), "Male", roles=["Resident"])
check("the probe soul really has no roof",
      one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->() RETURN 1",
          {"id": _orphan}) is None)
_home = main._ensure_anchor(conn, _orphan)
check("an unanchored soul is given a home rather than silently dropped",
      bool(_home) and one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l) "
                          "RETURN l.id", {"id": _orphan}) is not None,
      f"anchor returned {_home}")


print("\n=== M5  STATION =================================================")
_noble_p = main._individual_adult_system("noble")
_common_p = main._individual_adult_system("commoner")
check("the noble prompt does not call the soul a peasant",
      "commoners, peasants" not in _noble_p)
check("the commoner prompt still does", "commoners, peasants" in _common_p)
check("the noble prompt does not demand peasant goals",
      "peasant/commoner appropriate" not in _noble_p)
# Clothes are values since 2026-09-28 (db/outfit_values): the model writes
# NO clothing in either prompt — the dress rule now says so.
check("neither prompt asks the model to write clothing",
      "say nothing of what they wear" in _noble_p
      and "say nothing of what they wear" in _common_p
      and '"clothing"' not in _noble_p and '"clothing"' not in _common_p)
_noble_c = main._individual_child_system("noble")
check("a noble child is not dressed in a stained collar",
      "stained collar" not in _noble_c)
check("a noble child is still protected by the innocence rule",
      "innocent and wholesome" in _noble_c)
# And the profile the door builds actually carries the station.
if _ruler:
    _rctx = main._ondemand_context(conn, _ruler[0])
    check("a ruler's profile is built at noble station",
          bool(_rctx) and _rctx["profile"].get("station") == "noble",
          f"station was {_rctx and _rctx['profile'].get('station')}")


print("\n=== M6  THE WARM CAST ===========================================")
_fort = one("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
            "AND EXISTS { MATCH (c:Character)-[:LOCATED_IN]->(f) } "
            "RETURN f.id ORDER BY f.id LIMIT 1") or \
        one("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
            "RETURN f.id ORDER BY f.id LIMIT 1")
if not _fort:
    check("a fortification exists to warm", False)
else:
    _cast = ew.thin_cast_of(conn, _fort[0], limit=12)
    _ranked = []
    for cid in _cast:
        r = one("MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
                "coalesce(c.is_noble,false), coalesce(c.council_of,'')",
                {"id": cid})
        _ranked.append(r)
    print(f"  ...warm cast for {_fort[0]}: "
          + ", ".join(f"{r[0]}" for r in _ranked if r) or "  ...(empty)")
    check("the warm cast is capped", len(_cast) <= 12, f"got {len(_cast)}")
    _bad = [r[0] for r in _ranked
            if r and not r[2] and not r[3]
            and not rows("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->() RETURN 1",
                         {"id": [c for c in _cast][_ranked.index(r)]})]
    check("no commoner scullion is warmed ahead of the household",
          not _bad, f"would have warmed {_bad}")
    check("every warmed soul is actually thin",
          all(one("MATCH (c:Character {id: $id}) RETURN "
                  "coalesce(c.is_placeholder,false)", {"id": c})[0] for c in _cast))


print("\n=== M7  EVERY COURT =============================================")
_before = len(rows("MATCH (c:Character) WHERE coalesce(c.council_of,'') <> '' "
                   "RETURN c.id"))
_seated = gr._seat_councils(conn)
_after = len(rows("MATCH (c:Character) WHERE coalesce(c.council_of,'') <> '' "
                  "RETURN c.id"))
print(f"  ...council seats: {_before} -> {_after} (minted {_seated})")
# Set arithmetic in Python, NOT a correlated subquery. Kuzu evaluates
# `NOT EXISTS { MATCH (o:Character) WHERE o.council_of = c.id }` — an EXISTS
# block with no relationship pattern binding the outer variable — differently
# on different worlds: it called all 36 rulers seated on one world and 34 of
# them courtless on another, with the SAME graph shape underneath. Same family
# as the ANY()/`*0..` unreliability this codebase already avoids.
_holders = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN DISTINCT c.id, c.name")
_served = {r[0] for r in rows(
    "MATCH (o:Character) WHERE coalesce(o.council_of, '') <> '' "
    "RETURN DISTINCT o.council_of")}
_courtless = [(cid, nm) for cid, nm in _holders if cid not in _served]
check("every living title holder has at least one officer",
      not _courtless, f"{len(_courtless)} of {len(_holders)} rulers still sit "
                      f"alone: {[r[1] for r in _courtless][:5]}")
_again = gr._seat_councils(conn)
check("a second pass mints nobody new (idempotent)", _again == 0,
      f"minted {_again} more")


print("\n=== M8  NO FABRICATION ==========================================")
check("SOVEREIGN_NO_LLM is set for this probe",
      os.environ.get("SOVEREIGN_NO_LLM") == "1")
_wrote = main.materialize_cast(conn, [_orphan], reason="probe")
check("with no voice to build them, the warm pass writes nothing",
      _wrote == 0, f"claimed to write {_wrote}")
check("...and the soul is still thin",
      bool(one("MATCH (c:Character {id: $id}) RETURN c.id "
               "", {"id": _orphan})) and
      one("MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder,false)",
          {"id": _orphan})[0] is True)


print("\n" + "=" * 66)
print(f"enrich_tier probe: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
