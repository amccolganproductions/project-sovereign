"""
Heraldry probe - plan P1b (db/heraldry_store.py, /api/arms, the letter seal).

  A1  the booted world is armed: every house of a living noble or title holder
      has a House row with valid arms, every title has valid arms, every
      string written non-null and under 1.5 KB
  A2  the shape rules over the WHOLE world (houses + titles): every pair
      scores >= heraldry.MIN_DISTANCE on the weighted shape distance; the neighbour
      preference's misses per kingdom are reported
  A3  idempotent (a second pass mints nothing) and deterministic (every coat
      blanked and minted again comes back identical)
  A4  a house founded in play has no arms until the pass, then exactly its own;
      the pass is wired into the midnight tick and the RUNTIME doctors
  A5  /api/arms's gate (faces: met AND named; declared: named or titled): a
      met, named noble yes; a named stranger in the room no; a noble he cannot name no; the
      lord himself yes; a commoner no; a masked figure no; titles always
  A6  the letter seal: a signed letter carries its writer's arms, named or not
      (the wax is seen, the house is not told); an unsigned one does not, even
      addressed to the lord; the lord's own does
  A7  the client's pigments and charge list mirror the generator's

Runs on a COPY of the world (the runner supplies SOVEREIGN_WORLD_DIR):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe heraldry_probe
"""
import datetime
import inspect
import itertools
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - the live world must "
          "never be opened by a probe.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import player_api      # noqa: E402
import post_api        # noqa: E402
import tick_engine     # noqa: E402
from db import heraldry as H                    # noqa: E402
from db import heraldry_store as HS             # noqa: E402
from db import titles                           # noqa: E402
from db import world_doctors as wd              # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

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


def world_coats():
    hs = {n: a for n, a in rows("MATCH (h:House) RETURN h.name, h.arms")}
    ts = {t: a for t, a in rows("MATCH (t:TitleNode) RETURN t.id, t.arms")}
    return hs, ts


DOB = datetime.date(1030, 3, 3)
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]

# ---------------------------------------------------------------- A1
HS.ensure_world_arms(conn)  # the RUNTIME doctor ran at boot; this is a no-op or a top-up
hs, ts = world_coats()
need = HS._houses_in_world(conn)
missing = sorted(set(need) - {n for n, a in hs.items() if a})
check("A1 every house of a living noble or holder has arms", need and not missing,
      f"{len(missing)}/{len(need)} missing, e.g. {missing[:3]}")
bad_t = [t for t, a in ts.items() if not a]
check("A1 every title has arms", ts and not bad_t, f"{len(bad_t)}/{len(ts)} bare")
specs = {f"h:{n}": json.loads(a) for n, a in hs.items() if a}
specs.update({f"t:{t}": json.loads(a) for t, a in ts.items() if a})
invalid = {k: H.is_valid(s)[1] for k, s in specs.items() if not H.is_valid(s)[0]}
check("A1 every stored coat is valid", not invalid, str(list(invalid.items())[:3]))
nulls = rows("MATCH (h:House) WHERE h.name IS NULL OR h.arms IS NULL RETURN count(*)")[0][0] \
    + rows("MATCH (t:TitleNode) WHERE t.arms IS NULL RETURN count(*)")[0][0]
check("A1 no NULL arms or house name anywhere", nulls == 0, str(nulls))
big = [k for k, s in specs.items() if len(json.dumps(s)) >= 1500]
check("A1 every coat under 1.5 KB", not big, str(big[:3]))
print(f"  ({len(need)} houses, {len(ts)} titles)")

# ---------------------------------------------------------------- A2
close = [(a, b) for (a, sa), (b, sb) in itertools.combinations(specs.items(), 2)
         if H.distance(sa, sb) < H.MIN_DISTANCE]
check("A2 every pair of coats in the world is told apart by SHAPE (score >= MIN_DISTANCE)",
      not close, f"{len(close)} close pairs, e.g. {close[:3]}")
by_k = {}
for h, k in need.items():
    s = specs.get(f"h:{h}")
    if k and s and s.get("charge"):
        by_k.setdefault(k, []).append(s["charge"]["kind"])
for k, kinds in sorted(by_k.items()):
    print(f"  kingdom {k}: {len(kinds)} charged houses, "
          f"{len(kinds) - len(set(kinds))} sharing a charge with a neighbour")

# ---------------------------------------------------------------- A3
again = HS.ensure_world_arms(conn)
check("A3 a second pass mints nothing", again["houses"] == 0 and again["titles"] == 0,
      str(again))
# A world that has been played has its coats minted over years, house by house as they were founded, each
# against the coats then taken; a mint of the whole world at once sorts differently (northwatchmoor's war and
# founded houses are such a history). So determinism is tested from scratch twice: blank, mint, snapshot, blank,
# mint again, compare. (On a freshly generated world the first pass reproduces the booted coats as well.)
conn.execute("MATCH (h:House) DELETE h")
conn.execute("MATCH (t:TitleNode) SET t.arms = ''")
HS.ensure_world_arms(conn)
before = world_coats()
conn.execute("MATCH (h:House) DELETE h")
conn.execute("MATCH (t:TitleNode) SET t.arms = ''")
HS.ensure_world_arms(conn)
after = world_coats()
same = ({n: json.loads(a) for n, a in before[0].items() if a}
        == {n: json.loads(a) for n, a in after[0].items() if a}
        and {t: json.loads(a) for t, a in before[1].items() if a}
        == {t: json.loads(a) for t, a in after[1].items() if a})
check("A3 blanked and minted again, every coat comes back identical", same)

# ---------------------------------------------------------------- A4
county = rows("MATCH (t:TitleNode) WHERE t.tier = 'Count' RETURN t.id, t.name "
              "ORDER BY t.id LIMIT 1")[0]
insert_placeholder_char(conn, "probe-a4-wat", "Wat Thatcher", DOB, "Male",
                        is_noble=False, roles=["Resident"], dynasty="Thatcher")
conn.execute("BEGIN TRANSACTION")
titles.transfer(conn, county[0], "probe-a4-wat", "probe", 0)
conn.execute("COMMIT")
new_house = HS.houses_of(conn, ["probe-a4-wat"]).get("probe-a4-wat", "")
has_before = bool(HS.house_arms(conn, [new_house]))
got = HS.ensure_world_arms(conn)
check("A4 a founded house is armed by the next pass, and only it",
      " of " in f" {new_house}" and got["houses"] == 1 and got["titles"] == 0
      and not has_before
      and (has_before or HS.house_arms(conn, [new_house])),
      f"{new_house!r} {got}")
check("A4 the pass rides the midnight tick",
      "heraldry_store.ensure_world_arms(_conn, day_ord)" in inspect.getsource(tick_engine))
check("A4 the pass is a RUNTIME doctor",
      any(d.name == "arms" and d.phase == wd.RUNTIME for d in wd.REGISTRY))

# ---------------------------------------------------------------- A5
# The gate follows the room's rule for a NAME: a FACE needs met AND named; a
# DECLARED soul (a letter's seal, the Rulers roll) needs named, or a title.
# outside his family: kin are always named to him, met or not
_kin = player_api._family_ids(player_api._family_of(pid))
named_nobles = [r[0] for r in rows(
    "MATCH (p:Character {id: $p})-[:KNOWS_NAME]->(c:Character) "
    "WHERE coalesce(c.is_noble, false) = true AND c.id <> $p "
    "AND coalesce(c.dynasty, '') <> '' RETURN c.id ORDER BY c.id LIMIT 40", {"p": pid})
    if r[0] not in _kin][:3]
insert_placeholder_char(conn, "probe-a5-stranger", "Count Probe of Gatefield", DOB,
                        "Male", is_noble=True, roles=["Resident"])
insert_placeholder_char(conn, "probe-a5-common", "Ann Webster", DOB, "Female",
                        is_noble=False, roles=["Resident"], dynasty="Webster")
HS.ensure_world_arms(conn)
known = named_nobles[0] if named_nobles else None          # met + named
unmet = named_nobles[1] if len(named_nobles) > 1 else None  # named, never met
masked = named_nobles[2] if len(named_nobles) > 2 else None  # met + named, in the dark


def _met(cid, on):
    conn.execute("MATCH (a:Character {id: $p})-[r:HAS_MET]->(b:Character {id: $c}) DELETE r",
                 {"p": pid, "c": cid})
    conn.execute("MATCH (a:Character {id: $c})-[r:HAS_MET]->(b:Character {id: $p}) DELETE r",
                 {"p": pid, "c": cid})
    if on:
        conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $c}) "
                     "CREATE (a)-[:HAS_MET]->(b)", {"p": pid, "c": cid})


for c, on in ((known, True), (unmet, False), (masked, True)):
    if c:
        _met(c, on)
_real_mask = main.identity_masked
main.identity_masked = lambda p, c: c == masked
try:
    ids = ",".join(x for x in (known, unmet, masked, pid, "probe-a5-stranger",
                               "probe-a5-common") if x)
    res = player_api.arms_lookup(ids=ids, titles=county[0], declared=",".join(
        x for x in (unmet, masked, "probe-a5-stranger") if x),
        seal=",".join(x for x in (known, masked, "probe-a5-stranger") if x))
finally:
    main.identity_masked = _real_mask
people, decl = res["people"], res["declared"]
check("A5 a FACE he has met and can name shows his arms", known in people, str(known))
check("A5 a FACE he can name but never met shows none (a stranger in the room)",
      unmet is None or unmet not in people, str(unmet))
check("A5 a DECLARED soul he can name shows his arms (a letter's seal)",
      unmet is None or unmet in decl, str(unmet))
check("A5 a noble he cannot name shows none, face or declared",
      "probe-a5-stranger" not in people and "probe-a5-stranger" not in decl)
player_house = HS.houses_of(conn, [pid]).get(pid)
check("A5 the lord himself shows his own arms", (pid in people) == bool(player_house),
      f"house {player_house!r}")
check("A5 a commoner shows none", "probe-a5-common" not in people)
check("A5 a masked figure shows none, face or declared",
      masked is None or (masked not in people and masked not in decl), str(masked))
check("A5 titles' arms are public", county[0] in res["titles"])
seal = res["seal"]
check("A5 a SEAL shows a stranger's arms (the wax is seen) but not his house",
      "probe-a5-stranger" in seal and seal["probe-a5-stranger"]["house"] == ""
      and seal["probe-a5-stranger"]["arms"], str(seal.get("probe-a5-stranger")))
check("A5 a SEAL names the house of a writer he can name",
      known in seal and seal[known]["house"] != "", str(seal.get(known)))
check("A5 a masked figure's SEAL shows nothing", masked is None or masked not in seal)
# A ruler is named on the Rulers roll: DECLARED, his arms show with no KNOWS_NAME;
# as a FACE (unmet in a room) they do not.
holder = rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1",
              {"p": pid})[0][0]
conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_NAME]->(c:Character {id: $c}) DELETE r",
             {"p": pid, "c": holder})
_met(holder, False)
got_h = player_api.arms_lookup(ids=holder, declared=holder)
check("A5 a title holder on the roll shows his arms though he cannot name him",
      holder in got_h["declared"], holder)
check("A5 the same title holder as an unmet FACE shows none", holder not in got_h["people"])
check("A5 an entry carries the house, the blazon and the plain words",
      known in people and all(people[known].get(k) for k in ("house", "arms", "blazon", "words")))

# ---------------------------------------------------------------- A6
if known:
    signed = post_api._sender_arms_payload({"sender_cid": known, "signed": True}, pid)
    unsigned = post_api._sender_arms_payload({"sender_cid": known, "signed": False}, pid)
    to_him = post_api._sender_arms_payload(
        {"sender_cid": known, "recipient_cid": pid, "signed": False}, pid)
    check("A6 a signed letter from a named writer carries his arms", "sender_arms" in signed)
    check("A6 an unsigned letter's wax tells nothing", unsigned == {})
    check("A6 an unsigned letter ADDRESSED TO HIM tells nothing either", to_him == {})
if player_house:
    mine = post_api._sender_arms_payload({"sender_cid": pid, "signed": False}, pid)
    check("A6 the lord's own letter carries his arms", "sender_arms" in mine)
stranger = post_api._sender_arms_payload(
    {"sender_cid": "probe-a5-stranger", "signed": True}, pid)
check("A6 a signed letter from a writer he cannot name: the wax still shows its arms",
      "sender_arms" in stranger)

# ---------------------------------------------------------------- A7
# The client's display pigments and charge library mirror the generator's.
import re  # noqa: E402
_ts_dir = os.path.join(os.path.dirname(__file__), "..", "..", "game", "src", "ui", "heraldry")
_ts = open(os.path.join(_ts_dir, "index.ts"), encoding="utf-8").read()
_block = _ts[_ts.index("TINCTURE_RGB"):_ts.index("};", _ts.index("TINCTURE_RGB"))]
ts_rgb = {k: tuple(float(x) for x in v.split(","))
          for k, v in re.findall(r"(\w+): \[([\d., ]+)\]", _block)}
check("A7 the client's tinctures mirror heraldry.TINCTURE_RGB",
      ts_rgb == {k: tuple(v) for k, v in H.TINCTURE_RGB.items()}, str(ts_rgb))
_ch = open(os.path.join(_ts_dir, "charges.ts"), encoding="utf-8").read()
_lib = _ch[_ch.index("export const CHARGES"):]
ts_charges = set(re.findall(r"^\s+(\w+): [A-Z_]+,$", _lib, re.M))
check("A7 the client draws every charge the generator rolls",
      ts_charges == set(H.CHARGES), str(set(H.CHARGES) ^ ts_charges))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
