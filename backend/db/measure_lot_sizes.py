"""Measure actual lot sizes from the Voronoi layout and compare to building dims."""
import sys, os, random
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db.test_tier3_voronoi import VoronoiLayoutGenerator
from db.tier3_map_generator import Tier3MapGenerator

def lot_bbox(lot_poly):
    """Return (width, length) of a lot polygon's bounding box."""
    minx, miny, maxx, maxy = lot_poly.bounds
    w = maxx - minx
    h = maxy - miny
    return (min(w, h), max(w, h))  # (shorter side, longer side)

def run_test(name, stype, etype, size, coast, river, seed):
    print(f"\n{'='*70}")
    print(f"  {name}  (seed={seed})")
    print(f"{'='*70}")

    terrain = Tier3MapGenerator(size=size, elevation_type=etype,
                                 has_coast=coast, has_river=river, seed=seed)
    hmap = terrain.generate()

    gen = VoronoiLayoutGenerator(heightmap=hmap, size=size,
                                  settlement_type=stype, has_coast=coast,
                                  has_river=river, elevation_type=etype, seed=seed)
    gen.generate()

    # Collect lot sizes
    lots = []
    for cell in gen.cells:
        if cell["lot"] is not None and not cell["lot"].is_empty:
            lot = cell["lot"]
            w, l = lot_bbox(lot)
            area = lot.area
            lots.append((w, l, area, cell["district"], cell["seed_type"]))

    if not lots:
        print("  No lots generated!")
        return

    widths  = [x[0] for x in lots]
    lengths = [x[1] for x in lots]
    areas   = [x[2] for x in lots]

    print(f"\n  --- LOT SIZE STATISTICS ({len(lots)} lots) ---")
    print(f"  Width  (short side): min={min(widths):.1f}m  median={sorted(widths)[len(widths)//2]:.1f}m  max={max(widths):.1f}m")
    print(f"  Length (long side):  min={min(lengths):.1f}m  median={sorted(lengths)[len(lengths)//2]:.1f}m  max={max(lengths):.1f}m")
    print(f"  Area:               min={min(areas):.0f}m2  median={sorted(areas)[len(areas)//2]:.0f}m2  max={max(areas):.0f}m2")

    # Count lots that can fit various building types
    thresholds = [
        ("Shrine (3x3 = 9m2)",              3,  3),
        ("Wellhouse (4x4 = 16m2)",           4,  4),
        ("Shepherd's Hut (4x6 = 24m2)",      4,  6),
        ("Fisherman's Hut (5x8 = 40m2)",     5,  8),
        ("Small House (5x8 = 40m2)",         5,  8),
        ("Bakery (7x10 = 70m2)",             7, 10),
        ("Blacksmith (8x12 = 96m2)",         8, 12),
        ("Large Farm House (10x18 = 180m2)", 10, 18),
        ("Big House (10x14 = 140m2)",       10, 14),
        ("Stables (10x18 = 180m2)",         10, 18),
        ("Inn (12x18 = 216m2)",             12, 18),
        ("Barracks (12x22 = 264m2)",        12, 22),
        ("Church (14x22 = 308m2)",          14, 22),
        ("Town Hall (15x25 = 375m2)",       15, 25),
        ("Market (30x30 = 900m2)",          30, 30),
        ("Cathedral (35x65 = 2275m2)",      35, 65),
    ]
    print(f"\n  --- BUILDING FIT CHECK (can min footprint fit in lot bbox?) ---")
    for label, min_w, min_l in thresholds:
        can_fit = sum(1 for w, l, a, d, st in lots if w >= min_w and l >= min_l)
        pct = can_fit / len(lots) * 100
        print(f"    {label:45s}  -> {can_fit:4d}/{len(lots)} lots ({pct:5.1f}%)")

    # Percentile breakdown
    print(f"\n  --- WIDTH (short side) PERCENTILES ---")
    sw = sorted(widths)
    for p in [5, 10, 25, 50, 75, 90, 95]:
        idx = min(int(len(sw) * p / 100), len(sw) - 1)
        print(f"    P{p:2d}: {sw[idx]:.1f}m")

    print(f"\n  --- AREA PERCENTILES ---")
    sa = sorted(areas)
    for p in [5, 10, 25, 50, 75, 90, 95]:
        idx = min(int(len(sa) * p / 100), len(sa) - 1)
        print(f"    P{p:2d}: {sa[idx]:.0f}m2")

    # Anchor lot sizes
    print(f"\n  --- ANCHOR LOT SIZES ---")
    for cell in gen.cells:
        if cell["seed_type"] == "anchor" and cell["lot"] is not None:
            w, l = lot_bbox(cell["lot"])
            a = cell["lot"].area
            print(f"    {cell['district']:20s}  {w:.1f}m x {l:.1f}m  (area={a:.0f}m2)")


# Run on the same scenarios as our test images
seed = random.randint(100000, 999999)
print(f"Master seed: {seed}")

tests = [
    ("Village Plains",       "Village", "plains", 800,  False, False),
    ("Village River",        "Village", "plains", 800,  False, True),
    ("Village Hills Forest",  "Village", "hills",  800,  False, True),
    ("Town Plains",          "Town",    "plains", 1000, False, False),
    ("Town River",           "Town",    "plains", 1000, False, True),
    ("Town Hills River",     "Town",    "hills",  1000, False, True),
    ("Town Coast",           "Town",    "plains", 1000, True,  False),
    ("City Coast River",     "City",    "plains", 2000, True,  True),
    ("City Hills River",     "City",    "hills",  2000, False, True),
    ("City Plains",          "City",    "plains", 1800, False, False),
]

for i, (name, st, etype, size, coast, river) in enumerate(tests):
    s = (seed * 7 + i + 1) % 999999
    run_test(name, st, etype, size, coast, river, s)
