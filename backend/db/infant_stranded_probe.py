"""
INFANT STRANDED - a babe in arms is where her carer is or in her cradle.

THE 11-30 REPORT (bugs/inbox/20261130-001040-is-this-a-baby-on-the-floor...):
the lord's 1-year-old Efa lay alone on the Long Gallery floor. The castle pass
skips infants, presence_seed seeded her beside her mother (in the gallery on
her afternoon role) and nothing ever moved her again. Fix: presence_seed seeds
an infant into her SLEEPS_AT (cradle) room first; _castle_pass ends with
presence_seed.settle_infants, carrying a babe left with no mother/nurse back to
her cradle room.

Census: for every castle hour 6..22, how many infants stand in a room holding
neither mother, nurse, nor their own SLEEPS_AT room - with settle_infants
stubbed out (the old behaviour) and with it live.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe infant_stranded_probe
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

import tick_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import noble_travel  # noqa: E402
from db import presence_seed  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db.sleep_assign import _infants_among  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""))


conn = main.conn
locs = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
fort = noble_travel._fort_of(pid[0][0]) if pid else None
if not fort:
    print("SKIP: no player fort in this world.")
    sys.exit(0)
from db.roster import fort_roster  # noqa: E402
res = fort_roster(conn, fort, with_beds=True, exclude_player=True)
infants = sorted(_infants_among(conn, [r["id"] for r in res]))
nurses = {r["id"] for r in res if "nurse" in str(r["roles"]).lower()}
print(f"[census] fort {fort}: {len(res)} residents, {len(infants)} infants, "
      f"{len(nurses)} nurses")
if not infants:
    print("SKIP: no infants in the player's household.")
    sys.exit(0)
bed = dict(rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                "WHERE c.id IN $ids RETURN c.id, r.id", {"ids": infants}))
mom = dict(rows("MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) "
                "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id",
                {"ids": infants}))
print(f"[census] infants with no SLEEPS_AT: "
      f"{[c for c in infants if c not in bed]}; with no mother: "
      f"{[c for c in infants if c not in mom]}")


def stranded():
    nroom = {locs.get(n) for n in nurses}
    return [c for c in infants if locs.get(c)
            and locs.get(c) != bed.get(c) and locs.get(c) not in nroom
            and locs.get(mom.get(c)) != locs.get(c)]


DAY = de.date_of_abs(de.now_abs(conn)).isoformat()
# Boot at 14:00 as in the report, each infant seeded the OLD way (beside her
# mother), so the census sees what the old code left behind as the day ran.
tick_engine._castle_pass(fort, 14, DAY, locs, set(), [], random.Random(0))
for _c in infants:
    if locs.get(mom.get(_c)):
        locs[_c] = locs[mom[_c]]
print(f"[census] 14:00 seed: infants {[locs.get(c) for c in infants]}, "
      f"cradle rooms {[bed.get(c) for c in infants]}")
start = dict(locs)


def census(label):
    locs.clear()
    locs.update(start)
    total = 0
    for h in list(range(15, 23)) + list(range(6, 15)):
        tick_engine._castle_pass(fort, h, DAY, locs, set(), [], random.Random(h))
        s = stranded()
        total += len(s)
        if s:
            print(f"[census {label}] {h:02d}:00 stranded {s} in "
                  f"{[locs.get(c) for c in s]}")
    print(f"[census {label}] infant-hours stranded: {total}")
    return total


_real = presence_seed.settle_infants
presence_seed.settle_infants = lambda *a, **k: 0
before = census("before")
presence_seed.settle_infants = _real
after = census("after")
check("no infant is left alone outside her cradle room over a day", after == 0,
      f"before={before} after={after}")

# The report's own shape: mother in a public room with her babe, then she leaves.
babe = next((c for c in infants if bed.get(c) and mom.get(c)), None)
if babe:
    gallery = next((r for (r,) in rows(
        "MATCH (f:LocationNode {id:$f})-[:CONTAINS*1..3]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id", {"f": fort}) if r != bed[babe]), None)
    locs[babe] = gallery
    locs[mom[babe]] = gallery
    n = presence_seed.settle_infants(conn, {babe}, locs, {gallery, bed[babe]})
    check("a babe with her mother stays", n == 0 and locs[babe] == gallery)
    locs[mom[babe]] = "elsewhere"
    n = presence_seed.settle_infants(conn, {babe}, locs, {gallery, bed[babe]})
    check("mother gone: the babe is carried to her cradle room",
          locs[babe] == bed[babe], f"at {locs[babe]}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
