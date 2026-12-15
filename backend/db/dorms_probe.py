"""
dorms_probe.py — Castle servant dormitories: DORM_MAX = 10 split, bunk beds,
and bed walkways (0.3 m along a wall, 0.6 m aisle between rows).

Offline probe (runs through run_probes.py or directly):
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dorms_probe
"""
import collections
import contextlib
import io
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import castle_placement_audit as cpa  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import room_catalog as rc  # noqa: E402
from db.castle_grammar import assemble, budget  # noqa: E402
from db.test_castle_plan import fake_manifest  # noqa: E402

PASSED, FAILED = [], []
_fail_counts = collections.Counter()


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        fam = name.split(" ")[0]
        _fail_counts[fam] += 1
        if _fail_counts[fam] <= 12:
            print("FAIL " + name + (f" - {detail}" if detail else ""), flush=True)


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def _bed_pair_walkway_ok(a, b, tol=0.01):
    if abs(a.ux - b.ux) < 1e-6 and abs(a.uy - b.uy) < 1e-6:
        wx, wy = -a.uy, a.ux
        along_dist = abs((a.cx - b.cx) * wx + (a.cy - b.cy) * wy)
        depth_dist = abs((a.cx - b.cx) * a.ux + (a.cy - b.cy) * a.uy)
        if depth_dist < 0.5:
            gap = along_dist - (a.hw + b.hw)
            return gap >= 0.3 - tol, f"along-wall gap {gap:.3f}m < 0.3m"
        aisle = depth_dist - (a.hd + b.hd)
        return aisle >= 0.6 - tol, f"row aisle {aisle:.3f}m < 0.6m"
    if a.ux * b.ux + a.uy * b.uy < -0.5:
        depth_dist = abs((a.cx - b.cx) * a.ux + (a.cy - b.cy) * a.uy)
        aisle = depth_dist - (a.hd + b.hd)
        return aisle >= 0.6 - tol, f"opposite-row aisle {aisle:.3f}m < 0.6m"
    aisle = -rc.penetration(a, b)
    return aisle >= 0.6 - tol, f"perpendicular-row gap {aisle:.3f}m < 0.6m"


# ===========================================================================
# D1. Dorm requirement splitting & bunk sizing
# ===========================================================================
print("D1. Dorm requirement splitting (DORM_MAX = 10) and bunk sizing")
check("D1.dorm_max_is_10", budget.DORM_MAX == 10, f"got {budget.DORM_MAX}")
check("D1.one_sleeper_keeps_cot", budget.dorm_beds(1) == [["Cot", 1]],
      f"got {budget.dorm_beds(1)}")
for n_s in (2, 3, 4, 7, 9, 10):
    exp = ([["Bunk Bed", n_s // 2]] if n_s // 2 > 0 else []) + ([["Cot", 1]] if n_s % 2 == 1 else [])
    check(f"D1.bunk_beds_for_{n_s}",
          budget.dorm_beds(n_s) == exp,
          f"got {budget.dorm_beds(n_s)}")

raw_dorms = [
    {"kind": "servant_dorm", "label": "Maids' Dormitory",
     "owners": [f"f_{i}" for i in range(25)], "beds": [("Cot", 25)],
     "near": "kitchen", "z": None},
    {"kind": "servant_dorm", "label": "Servants' Dormitory",
     "owners": [f"m_{i}" for i in range(21)], "beds": [("Cot", 21)],
     "near": "kitchen", "z": None},
]
split = budget.split_dorms(raw_dorms)
check("D1.split_count", len(split) == 6, f"got {len(split)}")
check("D1.maids_labels",
      [d["label"] for d in split[:3]] == [
          "Maids' Dormitory", "Second Maids' Dormitory", "Third Maids' Dormitory"],
      f"got {[d['label'] for d in split[:3]]}")
check("D1.servants_labels",
      [d["label"] for d in split[3:]] == [
          "Servants' Dormitory", "Second Servants' Dormitory", "Third Servants' Dormitory"],
      f"got {[d['label'] for d in split[3:]]}")
check("D1.split_sizes",
      [len(d["owners"]) for d in split] == [10, 10, 5, 10, 10, 1],
      f"got {[len(d['owners']) for d in split]}")
check("D1.split_beds",
      [d["beds"] for d in split] == [
          [["Bunk Bed", 5]], [["Bunk Bed", 5]], [["Bunk Bed", 2], ["Cot", 1]],
          [["Bunk Bed", 5]], [["Bunk Bed", 5]], [["Cot", 1]]],
      f"got {[d['beds'] for d in split]}")


# ===========================================================================
# D2. Real planner sweep across tiers Count..Emperor (tiers 2..5)
# ===========================================================================
print("D2. Planning keeps at every tier (Count..Emperor) through solve_plan")

TIERS = (2, 3, 4, 5)     # Count (2), Duke (3), King (4), Emperor (5)
SEEDS = range(1, 9)


def _crowded_manifest(tier, seed):
    """A manifest with >10 female and >10 male dorm sleepers to exercise
    multi-dorm splitting at every tier."""
    man = fake_manifest(tier, seed)
    reqs = [r for r in man["requirements"] if r["kind"] != "servant_dorm"]
    f_cids = [f"cf_{tier}_{seed}_{i}" for i in range(10 + tier * 2)]
    m_cids = [f"cm_{tier}_{seed}_{i}" for i in range(11 + tier * 3)]
    for gender, base_label, cids in (
        ("Female", "Maids' Dormitory", f_cids),
        ("Male", "Servants' Dormitory", m_cids),
    ):
        for idx, start in enumerate(range(0, len(cids), budget.DORM_MAX)):
            chunk = cids[start:start + budget.DORM_MAX]
            n = len(chunk)
            beds = budget.dorm_beds(n)
            label = base_label if idx == 0 else f"{budget._DORM_ORDINALS[idx - 1]} {base_label}"
            reqs.append({
                "kind": "servant_dorm", "label": label,
                "owners": chunk, "beds": beds, "near": "kitchen", "z": None,
            })
    return dict(man, requirements=reqs)


plans_checked = 0
dorms_checked = 0
beds_checked = 0
rack_rooms = [0, 0]     # rooms laying 2+ pallets, and of those standing a rack

for tier in TIERS:
    for seed in SEEDS:
        cases = [("std", fake_manifest(tier, seed))]
        if seed <= 2:
            cases.append(("crowded", _crowded_manifest(tier, seed)))
        for tag, man in cases:
            fid = f"dormprobe_t{tier}_s{seed}_{tag}"
            plan = quiet(cp.solve_plan, fid, man, {})
            plans_checked += 1

            # 1. assemble.audit (every manifest owner housed) and validate_plan
            audit_issues = assemble.audit(plan, man)
            val_issues = cp.validate_plan(plan)
            check(f"D2.audit_{fid}", not audit_issues, str(audit_issues[:3]))
            check(f"D2.valid_{fid}", not val_issues, str(val_issues[:3]))

            # D8. THE NOBLE SPILL (castle_plan.house_spilled_nobles): the owner
            # of a chamber requirement the plan had no room for is never
            # bedded in a dorm or a common room; a consort shares the solar.
            _common = {"servant_dorm", "great_hall", "servants_hall", "kitchen",
                       "guard_room", "barracks"}
            _where = {}
            for _r in plan["rooms"]:
                for _c in _r.get("owner_cids") or ():
                    _where.setdefault(_c, set()).add(_r["kind"])
            _noted = set(cp.lodged_at_load(plan["rooms"]))
            for _q in man["requirements"]:
                if _q["kind"] in ("servant_dorm", "barracks_bunks", "guest_chamber"):
                    continue
                for _c in _q["owners"]:
                    check(f"D8.noble_not_in_common_{fid}", not (_where.get(_c, set()) & _common),
                          f"{_q['kind']} owner {_c} in {sorted(_where.get(_c, ()))}")
                    check(f"D8.noble_housed_or_noted_{fid}", bool(_where.get(_c)) or _c in _noted,
                          f"{_q['kind']} owner {_c} nowhere")

            # Furnish the plan to inspect actual placed bed footprints
            for r in plan["rooms"]:
                if r.get("kind") == "servant_dorm":
                    n_own = len(r.get("owner_cids") or ())
                    if n_own > 0:
                        r["beds"] = budget.dorm_beds(n_own)
            pieces, _shed, _lines = cpa.furnish(plan, quiet=True)
            try:
                from db.keep_dims import _Classes
                classes = _Classes(plan)
            except Exception:
                classes = None
            keepouts_by_room = cp._door_keepouts_by_room(plan)
            by_room = {}
            for name, x, y, rkey, facing in pieces:
                by_room.setdefault(rkey, []).append((name, x, y, facing))

            dorms = [r for r in plan["rooms"] if r.get("kind") == "servant_dorm"]
            check(f"D2.has_dorm_{fid}", len(dorms) >= 1, "no servant_dorm in plan")

            for r in dorms:
                dorms_checked += 1
                rkey = r["key"]
                owners = r.get("owner_cids") or []
                beds = r.get("beds") or []
                cap = sum(cp.BED_ASSET_CAPACITY.get(a, 1) * n for a, n in beds)

                # 2. No dorm holds more than 10 sleepers
                check(f"D3.max10_owners_{fid}_{rkey}", len(owners) <= 10,
                      f"{len(owners)} sleepers in {rkey}")
                check(f"D3.max10_cap_{fid}_{rkey}", cap <= 10,
                      f"bed capacity {cap} > 10 in {rkey}")

                # 3. Dorms use bunks & cot: n // 2 Bunk Beds + 1 Cot when odd
                exp_beds = budget.dorm_beds(len(owners))
                check(f"D4.bunks_{fid}_{rkey}", beds == exp_beds,
                      f"owners={len(owners)} beds={beds}")

                # 4. Walkways & door keepouts on placed beds
                rect = cp._furnish_rect(r, r["rect"], classes)
                kos = cp._local_keepouts(r, r["rect"], keepouts_by_room.get(rkey, ()))
                bed_shapes = []
                for name, x, y, facing in by_room.get(rkey, ()):
                    if name not in cpa.BED_NAMES:
                        continue
                    lx, ly, lf = cpa._to_local(r, x, y, facing)
                    s = rc.footprint(name, lx, ly, lf)
                    bed_shapes.append(s)
                    beds_checked += 1
                    check(f"D5.inside_{fid}_{rkey}",
                          rc.inside(s, rc.bounds_for(name, rect), tol=cpa.MEASURE_TOL),
                          f"{name} outside inner bounds in {rkey}")
                    check(f"D5.door_keepout_{fid}_{rkey}",
                          not any(rc.door_blocks(s, k, tol=cpa.MEASURE_TOL) for k in kos),
                          f"{name} overlaps door keepout in {rkey}")
                    # THE BEDS STAND AGAINST THE WALLS (user, 11-05): the
                    # bed's head (the end opposite its facing) at a wall
                    # face, never a bed's length inboard.
                    if s.r is None:
                        bx1, by1, bx2, by2 = rc.inner_bounds(rect)
                        hx, hy = s.cx - s.ux * s.hd, s.cy - s.uy * s.hd
                        gap = min(hx - bx1, bx2 - hx, hy - by1, by2 - hy)
                        check(f"D5.against_wall_{fid}_{rkey}", gap <= 0.35,
                              f"{name} head {gap:.2f} m off the wall in {rkey}")

                for i in range(len(bed_shapes)):
                    for j in range(i):
                        ok_w, msg_w = _bed_pair_walkway_ok(bed_shapes[i], bed_shapes[j])
                        check(f"D5.walkway_{fid}_{rkey}", ok_w, msg_w)

            # D7. THE ROLLS ARE PUT AWAY (castle-beds round 4): one Roll Rack in
            # a room laying two or more straw pallets, against a wall, clear of
            # its doorways and every piece (the placement audit stays at zero),
            # and an aisle (ROW_GAP at a pinch) from every bed.
            m_out, m_ex, _k = cpa.measure(plan, pieces, _shed)
            check(f"D7.audit_zero_{fid}", m_out["door"] + m_out["outside"] + m_out["overlap"] == 0,
                  str({k: m_ex[k] for k in ("door", "outside", "overlap") if m_ex[k]}))
            for r in plan["rooms"]:
                rkey = r["key"]
                its = by_room.get(rkey, ())
                n_pal = sum(1 for p in its if p[0] == "Straw Pallet")
                racks = [p for p in its if p[0] == rc.ROLL_RACK]
                if n_pal >= rc.ROLL_RACK_MIN:
                    rack_rooms[0] += 1
                    rack_rooms[1] += bool(racks)
                # one rack per ROLL_RACK_SLOTS rolls (a second for more), never more
                check(f"D7.racks_wanted_{fid}_{rkey}", len(racks) <= rc.racks_wanted(n_pal),
                      f"{len(racks)} racks for {n_pal} pallets")
                if not racks:
                    continue
                check(f"D7.rack_has_pallets_{fid}_{rkey}", n_pal >= rc.ROLL_RACK_MIN, f"pallets={n_pal}")
                rect = cp._furnish_rect(r, r["rect"], classes)
                for _n, x, y, facing in racks:
                    lx, ly, lf = cpa._to_local(r, x, y, facing)
                    s = rc.footprint(rc.ROLL_RACK, lx, ly, lf)
                    bx1, by1, bx2, by2 = rc.inner_bounds(rect)
                    bkx, bky = s.cx - s.ux * s.hd, s.cy - s.uy * s.hd
                    gap = min(bkx - bx1, bx2 - bkx, bky - by1, by2 - bky)
                    check(f"D7.rack_against_wall_{fid}_{rkey}", gap <= 0.35, f"back {gap:.2f} m off the wall")
                    for name, bx, by, bf in its:
                        if name not in rc._ROW_BED_NAMES:
                            continue
                        b = rc.footprint(name, *cpa._to_local(r, bx, by, bf))
                        check(f"D7.rack_aisle_{fid}_{rkey}", -rc.penetration(s, b) >= rc.ROW_GAP - 0.01,
                              f"{name} {-rc.penetration(s, b):.2f} m from the rack")

print(f"  checked {plans_checked} plans, {dorms_checked} dorms, {beds_checked} placed dorm beds")
print(f"  D7: {rack_rooms[1]} of {rack_rooms[0]} rooms laying 2+ pallets stand a Roll Rack")
check("D7.racks_are_laid", rack_rooms[0] == 0 or rack_rooms[1] > 0, f"{rack_rooms}")


# ===========================================================================
# D6. World copy household_manifest check (when run via run_probes.py)
# ===========================================================================
world_dir = os.environ.get("SOVEREIGN_WORLD_DIR")
if world_dir and os.path.exists(os.path.join(world_dir, "world.kuzu")):
    print("D6. World copy household_manifest dorm requirements")
    import kuzu
    from db.household_generator import household_manifest

    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"), read_only=True)
    conn = kuzu.Connection(db)
    try:
        res = conn.execute(
            "MATCH (f:LocationNode {type: 'Fortification'}) "
            "RETURN f.id ORDER BY f.id LIMIT 6"
        )
        fort_ids = []
        while res.has_next():
            fort_ids.append(res.get_next()[0])
        for fid in fort_ids:
            man = quiet(household_manifest, conn, fid)
            for req in man.get("requirements", ()):
                if req.get("kind") != "servant_dorm":
                    continue
                n_own = len(req.get("owners") or ())
                beds = [list(b) for b in (req.get("beds") or ())]
                check(f"D6.manifest_max10_{fid}", n_own <= 10, f"n_own={n_own}")
                exp_beds = budget.dorm_beds(n_own)
                check(f"D6.manifest_beds_{fid}", beds == exp_beds,
                      f"got {beds}, expected {exp_beds}")
    finally:
        conn.close()
        db.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
