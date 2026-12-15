"""
Houses probe - heraldry plan P1a (db/houses.py): every noble and every titled
soul has a house in Character.dynasty; no commoner is given one.

  H1  house_from_name: particles kept, the last particle wins, a lowercase
      tail ("of the Hall") and a bare name name no house
  H2  the booted world: every living title holder has a dynasty; every living
      noble whose name names a house has one
  H3  the mint: a noble placeholder takes his name's house, a commoner named
      "X of Y" gets '', an explicit dynasty is kept - one at a time and batched
  H4  the `houses` doctor: restores a blanked noble, leaves a blanked commoner
      and a housed noble alone, and is idempotent
  H6  household nobles: a household knight ("Sir X of <keep>") and a lady-in-
      waiting are minted and backfilled with NO house (never the lord's); a
      courtier of a particle-less house ("MacAlpin") keeps it
  H5  titles.transfer (inside a transaction) founds "of <place>" for a
      commoner with a surname; a housed noble keeps his; a second title never
      renames a founded house; death_engine's succession grant uses the same door

Runs on a COPY of the world (the runner supplies SOVEREIGN_WORLD_DIR):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe houses_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - the live world must "
          "never be opened by a probe.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import houses as hs                      # noqa: E402
from db import titles                            # noqa: E402
from db import world_doctors as wd               # noqa: E402
from db.placeholder_generator import (           # noqa: E402
    insert_placeholder_char, insert_placeholder_chars)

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


def dyn(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.dynasty, '')",
             {"id": cid})
    return r[0][0] if r else None


DOB = datetime.date(1030, 3, 3)

# ---------------------------------------------------------------- H1
cases = {
    "Baldwin de Valerius": "de Valerius",
    "Count Baldwin of Fenwick": "of Fenwick",
    "Hugh of Ely de Lacy": "de Lacy",
    "Edith of the Hall": "",
    "Kenneth MacAlpin": "",
    "Aldric": "",
    "": "",
    None: "",
}
bad = {k: hs.house_from_name(k) for k, v in cases.items() if hs.house_from_name(k) != v}
check("H1 house_from_name on the fixed cases", not bad, str(bad))
check("H1 house_of_row: a commoner has no house even with a surname",
      hs.house_of_row("Miller", "Wat Miller", False) == "")
check("H1 house_of_row: a titled commoner's founded house stands",
      hs.house_of_row("of Fenwick", "Wat Miller", False, titled=True) == "of Fenwick")
check("H1 house_of_row: a noble with no dynasty falls back to his name",
      hs.house_of_row("", "Lady Edith of Oakhaven", True) == "of Oakhaven")

# ---------------------------------------------------------------- H2
holders = rows(
    "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
    "WHERE coalesce(c.is_dead, false) = false "
    "RETURN DISTINCT c.id, c.name, coalesce(c.dynasty, '')")
bare = [(cid, n) for cid, n, d in holders if not d]
check("H2 every living title holder has a house", holders and not bare,
      f"{len(bare)}/{len(holders)} bare, e.g. {bare[:3]}")
nobles = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_noble, false) = true "
    "AND coalesce(c.is_dead, false) = false "
    "RETURN c.id, c.name, coalesce(c.dynasty, ''), c.roles")
# a household knight's "of <keep>" names no house (H6): the household rule decides
unhoused = [(cid, n) for cid, n, d, roles in nobles if not d and (
    hs.household_house(n, roles or []) if hs.household_house(n, roles or []) is not None
    else hs.house_from_name(n))]
check("H2 every living noble whose name names a house has one", not unhoused,
      f"{len(unhoused)}/{len(nobles)}, e.g. {unhoused[:3]}")
print(f"  (nobles {len(nobles)}; with no house at all: "
      f"{sum(1 for _c, _n, d, _r in nobles if not d)})")

# ---------------------------------------------------------------- H3
insert_placeholder_char(conn, "probe-h3-noble", "Count Probe of Testford", DOB,
                        "Male", is_noble=True, roles=["Resident"])
insert_placeholder_char(conn, "probe-h3-common", "Wat of Testford", DOB,
                        "Male", is_noble=False, roles=["Resident"])
insert_placeholder_char(conn, "probe-h3-given", "Lady Probe of Testford", DOB,
                        "Female", is_noble=True, roles=["Resident"],
                        dynasty="de Probe")
check("H3 a noble placeholder takes his name's house", dyn("probe-h3-noble") == "of Testford",
      dyn("probe-h3-noble"))
check("H3 a commoner named 'X of Y' gets no house", dyn("probe-h3-common") == "",
      dyn("probe-h3-common"))
check("H3 an explicit dynasty is kept", dyn("probe-h3-given") == "de Probe",
      dyn("probe-h3-given"))
insert_placeholder_chars(conn, [
    dict(char_id="probe-h3-bn", name="Sir Probe de Batchley", dob=DOB,
         gender="Male", is_noble=True, roles=["Resident"]),
    dict(char_id="probe-h3-bc", name="Ann of Batchley", dob=DOB,
         gender="Female", is_noble=False, roles=["Resident"]),
])
check("H3 batched: the noble takes his house, the commoner none",
      dyn("probe-h3-bn") == "de Batchley" and dyn("probe-h3-bc") == "",
      f"{dyn('probe-h3-bn')!r} / {dyn('probe-h3-bc')!r}")

# ---------------------------------------------------------------- H4
conn.execute("MATCH (c:Character {id: 'probe-h3-noble'}) SET c.dynasty = ''")
conn.execute("MATCH (c:Character {id: 'probe-h3-common'}) SET c.dynasty = ''")
first = hs.backfill(conn)
check("H4 the doctor restores a blanked noble", dyn("probe-h3-noble") == "of Testford")
check("H4 the doctor leaves a blanked commoner alone", dyn("probe-h3-common") == "")
check("H4 the doctor leaves a housed noble alone", dyn("probe-h3-given") == "de Probe")
check("H4 idempotent: a second pass stamps nothing", hs.backfill(conn) == 0,
      f"first pass {first}")
check("H4 the doctor is registered at its revision",
      any(d.name == "houses" and d.revision == wd.HOUSES_REVISION for d in wd.REGISTRY)
      and wd.WORLD_REVISION >= wd.HOUSES_REVISION)

# ---------------------------------------------------------------- H6
from db import household_generator as hg  # noqa: E402
check("H6 a household knight is minted with no house",
      hg._member_house("household_knight", {"rank": "courtier"}, "Sir Hugh of Fenwick") == "")
check("H6 a lady-in-waiting is minted with no house",
      hg._member_house("lady_in_waiting", {"rank": "courtier"}, "Lady Ann Reeve") == "")
check("H6 a courtier keeps his drawn house, particle or none",
      hg._member_house("physician", {"rank": "courtier"}, "Aldric MacAlpin") == "MacAlpin"
      and hg._member_house("tutor", {"rank": "courtier"}, "Odo de Clare") == "de Clare")
check("H6 a commoner's house is left to the writer",
      hg._member_house("cook", {"rank": "servant"}, "Wat Baker") is None)
insert_placeholder_char(conn, "probe-h6-knight", "Sir Probe of Testford", DOB, "Male",
                        is_noble=True, roles=["Resident", "Household", "Household Knight"],
                        dynasty="")
insert_placeholder_char(conn, "probe-h6-court", "Probe MacAlpin", DOB, "Male",
                        is_noble=True, roles=["Resident", "Household", "Physician"],
                        dynasty="")
hs.backfill(conn)
check("H6 the doctor leaves an old world's household knight houseless",
      dyn("probe-h6-knight") == "", dyn("probe-h6-knight"))
check("H6 the doctor gives an old world's courtier his house",
      dyn("probe-h6-court") == "MacAlpin", dyn("probe-h6-court"))

# ---------------------------------------------------------------- H5
counties = rows("MATCH (t:TitleNode) WHERE t.tier = 'Count' "
                "RETURN t.id, t.name ORDER BY t.id LIMIT 2")
if len(counties) < 2:
    check("H5 the world has two counties to pass around", False)
else:
    (t1, n1), (t2, _n2) = counties
    place = n1.replace("County of ", "")
    insert_placeholder_char(conn, "probe-h5-wat", "Wat Miller", DOB, "Male",
                            is_noble=False, roles=["Resident"], dynasty="Miller")
    old_house_taken = hs._taken(conn, f"of {place}", "probe-h5-wat")
    want = f"Miller of {place}" if old_house_taken else f"of {place}"
    conn.execute("BEGIN TRANSACTION")
    titles.transfer(conn, t1, "probe-h5-wat", "probe", 0)
    conn.execute("COMMIT")
    check("H5 a commoner raised to a county founds his own house of the place",
          dyn("probe-h5-wat") == want, f"{dyn('probe-h5-wat')!r} vs {want!r}")
    check("H5 he never joins the dispossessed family's house",
          not hs._taken(conn, dyn("probe-h5-wat"), "probe-h5-wat"),
          f"'of {place}' taken before: {old_house_taken}")
    insert_placeholder_char(conn, "probe-h5-ann", "Ann Cooper", DOB, "Female",
                            is_noble=False, roles=["Resident"], dynasty="Cooper")
    hs.found_for_title(conn, "probe-h5-ann", "County of Nowhereham")
    check("H5 an unclaimed place's house is founded bare 'of <place>'",
          dyn("probe-h5-ann") == "of Nowhereham", dyn("probe-h5-ann"))
    conn.execute("BEGIN TRANSACTION")
    titles.transfer(conn, t2, "probe-h5-wat", "probe", 0)
    conn.execute("COMMIT")
    check("H5 a second title never renames his founded house",
          dyn("probe-h5-wat") == want, dyn("probe-h5-wat"))
    insert_placeholder_char(conn, "probe-h5-hob", "Hob Miller", DOB, "Male",
                            is_noble=False, roles=["Resident"], dynasty="Miller")
    hs.found_for_title(conn, "probe-h5-hob", n1)
    check("H5 an unrelated namesake founding at the same seat stays his own house",
          dyn("probe-h5-hob") not in ("", dyn("probe-h5-wat"), f"of {place}"),
          dyn("probe-h5-hob"))
    insert_placeholder_char(conn, "probe-h5-ofname", f"Wat of {place}", DOB, "Male",
                            is_noble=False, roles=["Resident"], dynasty="")
    hs.found_for_title(conn, "probe-h5-ofname", n1)
    check("H5 a commoner NAMED 'of <seat>' still never joins the family there",
          not old_house_taken or dyn("probe-h5-ofname") == f"Wat of {place}",
          dyn("probe-h5-ofname"))
    conn.execute("BEGIN TRANSACTION")
    titles.transfer(conn, t1, "probe-h3-given", "probe", 0)
    conn.execute("COMMIT")
    check("H5 a housed noble keeps his house", dyn("probe-h3-given") == "de Probe")
    import inspect
    from db import death_engine
    check("H5 death_engine's succession grant founds through the same door",
          "_houses.found_for_title(conn, succ, tname)" in inspect.getsource(death_engine))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
