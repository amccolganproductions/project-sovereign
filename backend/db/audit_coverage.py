"""
M1 §8 — Building-type coverage audit.

For every building subcategory the game can produce (charter universe +
layout catalog), verify the three-part promise:
  (a) tier-3 exterior  — the client renders EVERY slot generically by
      district (body + roof), plus landmark extras; no per-type gap possible.
  (b) tier-4 interior  — dry-run generate_house_interior: rooms, windows,
      furnishings, an entrance edge to the parent.
  (c) occupants        — household (residential) or staff (OCCUPATIONS map);
      plus a sleep plan (bed asset, sleepable room name, or any-room fallback).

Writes backend/db/coverage_report.md and prints a summary. Pure dry-run — no
database is touched. Run:  .venv/Scripts/python.exe db/audit_coverage.py
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import io
import os
import random
import sys
from contextlib import redirect_stdout


from db.settlement_charter import SettlementCharter
from db.poi_generator import generate_house_interior
from db.placeholder_generator import OCCUPATIONS
from db.generate_on_demand import RESIDENTIAL_SLOTS
from db.sleep_assign import BED_ASSETS, BEDROOM_NAME_RE

REPORT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coverage_report.md")


def charter_universe():
    """Exhaustively sample the charter across all env-flag combinations."""
    subs = {}
    random.seed(4)
    for stype in ("Village", "Town", "City"):
        for flags in range(32):
            ch = SettlementCharter(
                stype,
                has_river=bool(flags & 1),
                has_sea=bool(flags & 2),
                has_mountain=bool(flags & 4),
                has_forest=bool(flags & 8),
                has_plains=bool(flags & 16),
            )
            for _ in range(3):
                for b in ch.generate_buildings():
                    entry = subs.setdefault(b["subcategory"], {"categories": set(), "types": set()})
                    entry["categories"].add(b["category"])
                    entry["types"].add(stype)
    return subs


def catalog_names():
    try:
        from db.test_tier3_voronoi import BUILDING_CATALOG

        return sorted(BUILDING_CATALOG.keys())
    except Exception as e:  # heavy optional deps may be absent
        print(f"NOTE: BUILDING_CATALOG unavailable ({e}); auditing charter subcategories only.")
        return []


def audit_interior(subcategory):
    nodes, edges = [], []
    random.seed(abs(hash(subcategory)) % 1_000_000)
    sink = io.StringIO()
    try:
        with redirect_stdout(sink):
            generate_house_interior(
                nodes, edges, "audit_struct", subcategory,
                0.0, 0.0, 9.0, 11.0, 0.0, 0.0, "audit_parent",
            )
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}

    rooms = [n for n in nodes if n["type"] == "Room"]
    windows = [n for n in nodes if n["type"] == "Window"]
    assets = [n for n in nodes if n["type"] == "AssetPoint"]
    beds = [a for a in assets if a["name"] in BED_ASSETS]
    sleepable_rooms = [r for r in rooms if BEDROOM_NAME_RE.search(r["name"] or "")]
    entrances = [e for e in edges if e["type"] == "CONNECTS_TO" and e["from"] == "audit_parent"]
    floors = sorted({r["z_level"] for r in rooms})
    return {
        "rooms": len(rooms),
        "floors": len(floors),
        "windows": len(windows),
        "assets": len(assets),
        "beds": len(beds),
        "sleepable_rooms": len(sleepable_rooms),
        "entrance": len(entrances) > 0,
    }


def occupancy_plan(subcategory, categories):
    if "Residential" in categories or subcategory in RESIDENTIAL_SLOTS:
        return "household (family)"
    if subcategory in OCCUPATIONS:
        role, n = OCCUPATIONS[subcategory]
        return f"staff: {role} x{n}"
    return "staff: Keeper x1 (generic fallback)"


def exterior_style(subcategory):
    s = subcategory.lower()
    extras = []
    if "windmill" in s:
        extras.append("mill blades")
    if any(k in s for k in ("keep", "hall", "manor", "palace", "cathedral", "temple")):
        extras.append("grand gold roof")
    base = "district body+roof"
    return base + (" + " + ", ".join(extras) if extras else "")


def main():
    subs = charter_universe()
    for name in catalog_names():
        subs.setdefault(name, {"categories": set(), "types": set()})
        subs[name]["types"].add("layout-lot")

    rows = []
    gaps = []
    for sub in sorted(subs.keys()):
        meta = subs[sub]
        interior = audit_interior(sub)
        if "error" in interior:
            gaps.append(f"{sub}: interior generation ERROR — {interior['error']}")
            rows.append((sub, meta, interior, occupancy_plan(sub, meta["categories"])))
            continue
        if interior["rooms"] == 0:
            gaps.append(f"{sub}: no rooms generated")
        if not interior["entrance"]:
            gaps.append(f"{sub}: no entrance edge to parent settlement")
        if interior["beds"] == 0 and interior["sleepable_rooms"] == 0:
            # Not a failure — sleep_assign falls back to any room — but list it.
            gaps.append(f"{sub}: no bed/sleepable room (any-room sleep fallback applies)")
        rows.append((sub, meta, interior, occupancy_plan(sub, meta["categories"])))

    lines = [
        "# Building-Type Coverage Matrix (M1 §8)",
        "",
        "Every subcategory must have: (a) a tier-3 exterior (always satisfied —",
        "the client renders all slots generically by district), (b) a tier-4",
        "interior, (c) an occupancy plan. Generated by `audit_coverage.py`.",
        "",
        "| Subcategory | Seen in | Interior rooms (floors) | Windows | Furnish. | Beds | Entrance | Exterior style | Occupancy plan |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for sub, meta, interior, occ in rows:
        seen = ", ".join(sorted(meta["types"])) or "-"
        if "error" in interior:
            lines.append(f"| {sub} | {seen} | ERROR: {interior['error']} | - | - | - | - | - | {occ} |")
            continue
        lines.append(
            f"| {sub} | {seen} | {interior['rooms']} ({interior['floors']}) | {interior['windows']} "
            f"| {interior['assets']} | {interior['beds']}+{interior['sleepable_rooms']}rm "
            f"| {'yes' if interior['entrance'] else 'NO'} | {exterior_style(sub)} | {occ} |"
        )

    lines += ["", "## Gaps / notes", ""]
    lines += [f"- {g}" for g in gaps] if gaps else ["- none — full coverage"]

    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    hard_gaps = [g for g in gaps if "fallback applies" not in g]
    print(f"Audited {len(rows)} subcategories -> {REPORT_PATH}")
    print(f"Hard gaps: {len(hard_gaps)}")
    for g in hard_gaps:
        print("  -", g)
    print(f"Soft notes (sleep fallback): {len(gaps) - len(hard_gaps)}")
    return 1 if hard_gaps else 0


if __name__ == "__main__":
    sys.exit(main())
