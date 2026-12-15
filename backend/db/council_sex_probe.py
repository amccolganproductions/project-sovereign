"""
Council sex by faith (user, 2026-10-18). Pure checks, no world needed.

  A. the helper's four ratios + unknown/missing -> 45%
  B. a Catholic chaplain minted by council_engine is always male
  C. celibate clergy may not marry; the minted officer carries no household
  D. over many deterministic draws a 'no' faith's secular officers are ~5% women
  E. generate_court's nepotism and mint use the same share (static wiring check)
"""
import os
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import religion_catalog as cat  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


by_val = {}
for rid, e in cat.CATALOG.items():
    by_val.setdefault((e.get("doctrine") or {}).get("female_rulers"), rid)

for val, want in (("no", 0.05), ("grudging", 0.15), ("yes", 0.45), ("required", 0.75)):
    rid = by_val.get(val)
    check(f"A share[{val}]={want} via {rid}", rid and cat.female_officer_share(rid) == want)
check("A missing faith -> 45%", cat.female_officer_share(None) == 0.45)
check("A unknown faith -> 45%", cat.female_officer_share("rel_nonesuch") == 0.45)

# B/C: the catholic row and the real mint threshold
cath = "rel_catholic"
check("C catholic clergy may not marry", cat.clergy_may_marry(cath) is False)
check("C unknown faith clergy may marry", cat.clergy_may_marry("rel_nonesuch") is True)
check("C catholic chaplain restriction is male",
      cat.get(cath)["clergy"]["restriction"] == "male")

src = open(os.path.join(os.path.dirname(__file__), "council_engine.py"), encoding="utf-8").read()
check("B mint overrides the chaplain's sex by the clergy restriction",
      "gender = clergy_gender" in src and "role == chaplain_title" in src)
check("C council_engine mints no spouse/children (no generate_family call)",
      "generate_family" not in src and "MARRIED_TO\" ]" not in src
      and "CREATE (c)-[:MARRIED_TO" not in src)
check("C nepotism excludes households for a celibate chaplain",
      "_has_household" in src and "clergy_may_marry" in src)

# D: replay the mint's own deterministic gender rule over many seeds
def mint_gender(ruler, role, rid):
    h = zlib.crc32(f"council|{ruler}|{role}".encode()) & 0xFFFFFFFF
    return "Female" if (h % 1000) < int(round(cat.female_officer_share(rid) * 1000)) else "Male"


for val, want in (("no", 0.05), ("yes", 0.45)):
    rid = by_val[val]
    n = 20000
    women = sum(mint_gender(f"ch_{i:06d}", "Chancellor", rid) == "Female" for i in range(n))
    frac = women / n
    check(f"D '{val}' faith secular women ~{want} (got {frac:.3f})", abs(frac - want) < 0.015)
check("D draw is deterministic",
      mint_gender("ch_x", "Marshal", by_val["no"]) == mint_gender("ch_x", "Marshal", by_val["no"]))

pop = open(os.path.join(os.path.dirname(__file__), "population_engine.py"), encoding="utf-8").read()
check("E population_engine uses the same helper",
      "female_officer_share(liege.religion_id)" in pop and "nepotism_sex|" in pop)

print(f"{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
