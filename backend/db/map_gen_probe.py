"""
Headless map-generator probe — the wizard's realm counts are honoured.

The wizard sends num_counties/num_duchies/num_kingdoms all the way into
MapGenerator; generate() used to recompute duchies (counties//4) and hard-cap
kingdoms at min(5, duchies), so every world came out with 5 kingdoms no
matter what the player chose. Asserts, across seeds and wizard-legal combos:

  1. KINGDOMS  — kingdom node count == requested, exactly.
  2. DUCHIES   — duchy node count == requested, exactly.
  3. COUNTIES  — county node count within a small tolerance of requested
                 (rejection sampling overshoots ~3%; the 50px map-margin rule
                 can flip a few coastal cells to sea after the fact).
  4. LINEAGE   — every County has exactly one parent Duchy and every Duchy
                 exactly one parent Kingdom via CONTAINS (no orphans — the old
                 min-size dissolution could strand counties with no duchy).

Pure python, no world, no kuzu, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\map_gen_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.map_generator import MapGenerator  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# (counties, duchies, kingdoms, seeds) — wizard-legal corners and the defaults
COMBOS = [
    (150, 10, 2, (11, 1066)),   # the report from the wizard screenshot
    (100, 10, 2, (42,)),        # DEFAULT_MAP
    (20, 2, 1, (7,)),           # floor of MAP_LIMITS
    (300, 30, 5, (23,)),        # ceiling of MAP_LIMITS
]

for n_c, n_d, n_k, seeds in COMBOS:
    for seed in seeds:
        tag = f"c{n_c}/d{n_d}/k{n_k}/seed{seed}"
        print(f"--- generating {tag} ---")
        mg = MapGenerator(width=1600, height=900, num_counties=n_c,
                          num_duchies=n_d, num_kingdoms=n_k, seed=seed)
        nodes, edges = mg.generate()

        by_type = {}
        for n in nodes:
            by_type.setdefault(n["type"], []).append(n["id"])
        kingdoms = set(by_type.get("Kingdom", []))
        duchies = set(by_type.get("Duchy", []))
        counties = set(by_type.get("County", []))

        check(f"{tag}: kingdoms == {n_k}", len(kingdoms) == n_k)
        check(f"{tag}: duchies == {n_d}", len(duchies) == n_d)
        tol = max(2, round(n_c * 0.06))
        check(f"{tag}: counties {len(counties)} within +/-{tol} of {n_c}",
              abs(len(counties) - n_c) <= tol)

        county_parents = {}
        duchy_parents = {}
        for e in edges:
            if e["type"] != "CONTAINS":
                continue
            if e["to"] in counties and e["from"] in duchies:
                county_parents.setdefault(e["to"], []).append(e["from"])
            if e["to"] in duchies and e["from"] in kingdoms:
                duchy_parents.setdefault(e["to"], []).append(e["from"])

        check(f"{tag}: every county has exactly one duchy",
              all(len(county_parents.get(c, [])) == 1 for c in counties))
        check(f"{tag}: every duchy has exactly one kingdom",
              all(len(duchy_parents.get(d, [])) == 1 for d in duchies))
        check(f"{tag}: no empty duchies",
              {p[0] for p in county_parents.values()} == duchies)
        check(f"{tag}: no empty kingdoms",
              {p[0] for p in duchy_parents.values()} == kingdoms)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
