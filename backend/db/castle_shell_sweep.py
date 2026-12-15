"""castle_shell_sweep.py — does the massing view follow the plan?

NOT a probe (run_probes never picks it up): no world, no conn, no Kuzu. Like
keep_dims_sweep it solves plans in memory — every archetype of every tier,
forced, for N fake rosters each — and optionally reads a world's cached plans
(plain JSON, read-only). Per plan it checks what db/keep_dims.serve_keep
serves the settlement tier and the keep's roof view against what the storey
views draw:

    windows  castle_windows.compute_windows' list; `placed` those the massing
             view can show (a block face within keep_dims.WINDOW_ON_FACE of
             the window's room edge), `on_face` those whose room edge IS that
             face's line (centre + normal * the face's growth lies on the
             served face within ON_FACE_TOL — the storey view's outward wall
             face and the massing view's are one plane), `no_block` /
             `no_face` the rest (curtain walks, stair cells inside a tower's
             parent polygon, rooms inside a bigger box)
    nan      served blocks with a non-finite number (want 0)
    ngon     towers served as their room polygon; `cyl` drums drawn as ever
    yawed    turned blocks served (authored, re-placed, derived) and how many
             of the derived ones house turned rooms; `turned_unhoused` turned
             rooms at or above grade in no block (upper-storey groups only)
    door     the keep door walked out through the served shell: on its grown
             outline (`door_on`, within ON_FACE_TOL of the union's boundary),
             and how far it moved from the door walked through the authored
             boxes (`door_moved_max`; the cached road still ends at the old
             one, ROAD_GAP short, so it may run under the wall by the rest)
    curtain  windows whose kind the curtain realism changed

Also pins the storey views' wall constants keep_dims mirrors (InteriorTier.ts
WALL_THICKNESS, WALL_INSET, the 0.35 probe; castleDress.ts CASTLE_WALL — the
outer, court and turret thicknesses and the turret apothem — the centred face
rule and the turret rule) and the window quad castleDress.ts mirrors
(WIN_PLAN_LEN), as keep_dims_probe pins LEVEL_HEIGHT.

Run from backend/ with the MAIN checkout's venv:

    ../backend/.venv/Scripts/python.exe -m db.castle_shell_sweep --n 20
        [--seed0 0] [--world <name or tier3 dir>] [--only h_plan,palace]
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import math
import os
import re
import sys

if __package__ in (None, ""):  # script mode
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import keep_dims as kd  # noqa: E402

ON_FACE_TOL = 0.05
HERE = os.path.dirname(os.path.abspath(__file__))
GAME_SRC = os.path.join(HERE, "..", "..", "game", "src")


def parity():
    """[(name, ok, detail)] — the mirrored constants against their sources."""
    out = []

    def read(rel):
        with open(os.path.join(GAME_SRC, rel), "r", encoding="utf-8") as f:
            return f.read()
    try:
        it = read(os.path.join("tiers", "InteriorTier.ts"))

        def num(name):
            m = re.search(rf"const {name} = ([0-9.]+);", it)
            return float(m.group(1)) if m else None
        out.append(("WALL_THICKNESS / WALL_INSET match InteriorTier.ts",
                    (num("WALL_THICKNESS"), num("WALL_INSET")) == (kd.WALL_THICKNESS, kd.WALL_INSET),
                    str((num("WALL_THICKNESS"), num("WALL_INSET")))))
        cd = read(os.path.join("render", "castleDress.ts"))
        # The castle's walls live in castleDress.ts CASTLE_WALL (the user's
        # 2026-09-24 decision: thinner, centred); InteriorTier builds from it.
        m = re.search(r"export const CASTLE_WALL = \{ outer: ([0-9.]+), court: ([0-9.]+), "
                      r"turret: ([0-9.]+), turretApothem: ([0-9.]+) \} as const;", cd)
        got = tuple(float(g) for g in m.groups()) if m else None
        out.append(("castleDress CASTLE_WALL outer / court / turret / turretApothem match",
                    got == (kd.OUTER_WALL, kd.COURT_WALL, kd.TURRET_WALL, kd.TURRET_APOTHEM), str(got)))
        m = re.search(r"turret \? CASTLE_WALL\.turret : cls === 'outer' \? CASTLE_WALL\.outer : CASTLE_WALL\.court", it)
        out.append(("InteriorTier's thicknessFor builds from CASTLE_WALL", bool(m), m.group(0) if m else "not found"))
        m = re.search(r"const cls = classifyAt\(x1 \+ \(x2 - x1\) \* t \+ nx \* ([0-9.]+),", it)
        out.append(("addWall's classifyAt probe matches CLASS_PROBE",
                    bool(m) and float(m.group(1)) == kd.CLASS_PROBE, m.group(1) if m else "not found"))
        # The outward face: a wall run's midpoint is inset WALL_INSET and its
        # box stood out by offsetFor, so its face is offset + thickness/2 -
        # inset = wallFaceOut(thickness) = keep_dims.wall_face, half of it.
        m = re.search(r"const face = w\.offset \+ w\.thickness / 2 - WALL_INSET;", it)
        m2 = re.search(r"const runOffset = offsetFor\(run\.cls, runThickness\);", it)
        m3 = re.search(r"\? WALL_INSET \+ wallFaceOut\(thickness\) - thickness / 2", it)
        m4 = re.search(r"export const wallFaceOut = \(thickness: number\): number => thickness / 2;", cd)
        faces = (kd.OUTER_FACE, kd.COURT_FACE, kd.TURRET_FACE)
        out.append(("the outward face rule (centred: offset + thickness/2 - inset = thickness/2) is InteriorTier's",
                    bool(m and m2 and m3 and m4)
                    and faces == (kd.OUTER_WALL / 2, kd.COURT_WALL / 2, kd.TURRET_WALL / 2),
                    f"{faces} {[bool(x) for x in (m, m2, m3, m4)]}"))
        m = re.search(r"const stair = role === 'stairs'[^\n]*\n\s*if \(!stair && ring\.length <= 4\) return false;\n"
                      r"\s*return Math\.round\(inscribedRadius\(ring\) \* 100\) / 100 < CASTLE_WALL\.turretApothem;", cd)
        import inspect
        src = inspect.getsource(kd.is_turret_room)
        py = ("if not stair and len(shape.exterior.coords) - 1 <= 4:" in src
              and "return round(inscribed_radius(shape), 2) < TURRET_APOTHEM" in src)
        out.append(("castleDress isTurretRoom is keep_dims.is_turret_room (a stair or > 4 corners, "
                    "inscribed radius to the cm under the apothem)",
                    bool(m) and py, f"ts {bool(m)} py {py}"))
        from db.castle_windows import WIN_LEN
        m = re.search(r"export const WIN_PLAN_LEN = ([0-9.]+);", cd)
        out.append(("castleDress WIN_PLAN_LEN is the plan's window quad",
                    bool(m) and float(m.group(1)) == WIN_LEN, m.group(1) if m else "not found"))
    except OSError as exc:
        out.append(("the TS sources are readable", False, str(exc)))
    return out


def _finite(b):
    for k, v in b.items():
        if isinstance(v, float) and not math.isfinite(v):
            return False
        if isinstance(v, list):
            for x in v:
                if isinstance(x, float) and not math.isfinite(x):
                    return False
    return True


def measure(plan):
    from shapely.ops import unary_union
    from db.castle_grammar.geometry import shape_of
    from db.castle_grounds import keep_exterior_door
    from db.castle_windows import _window_pass, compute_windows

    if not plan.get("massing"):
        return None
    sv = kd.serve_keep(plan)
    served, wins, pw = sv["massing"], sv["served_plan"], sv["plan_windows"]
    n = len(plan["massing"])
    row = {k: 0 for k in COLS}
    row["plans"] = 1
    row["windows"] = len(wins)
    for w in wins:
        if w.get("block") is None:
            row["no_block"] += 1
        elif w.get("off") is None:
            row["no_face"] += 1
        else:
            row["placed"] += 1
            b = served[w["block"]]
            g = (b.get("grow") or [0.0])
            gf = g[w["face"]] if len(g) == 4 and w.get("face") is not None and "sides" not in b else g[0]
            if abs(w["off"] - gf) <= ON_FACE_TOL:
                row["on_face"] += 1
    for b in served:
        if not _finite(b):
            row["nan"] += 1
        if b.get("kind") == "wall":
            continue
        if b.get("sides"):
            row["ngon"] += 1
        elif b.get("kind") == "tower" and b.get("shape") == "cyl":
            row["cyl"] += 1
        if b.get("yaw") is not None:
            row["yawed"] += 1
            if b.get("derived"):
                row["yawed_derived"] += 1
        if b.get("replaced"):
            row["replaced"] += 1
    row["derived"] = len(served) - n
    level_y, grade = kd.storey_heights(plan, kd.open_roof_rooms(plan))
    unhoused = set(sv["dims"].get("unhoused") or [])
    row["turned_unhoused"] = sum(1 for r in plan["rooms"] if r.get("key") in unhoused
                                 and kd.skew(r) > kd.DERIVED_SKEW)
    # curtain realism
    raw = _window_pass(plan)
    row["curtain"] = sum(1 for a, b in zip(raw, pw) if a["kind"] != b["kind"])
    # the door
    ent = plan.get("entrance") or {}
    if "x" in ent and "y" in ent:
        old = keep_exterior_door((ent["x"], ent["y"]), plan["massing"])
        new = keep_exterior_door((ent["x"], ent["y"]), served)
        if old and new:
            moved = math.hypot(new[0] - old[0], new[1] - old[1])
            row["door_moved_max"] = round(moved, 2)
            shapes = []
            for b in served:
                c = _outline(b)
                if c is not None:
                    shapes.append(c)
            u = unary_union(shapes) if shapes else None
            from shapely.geometry import Point
            covered = u is not None and u.distance(Point(ent["x"], ent["y"])) < 0.5
            if not covered:
                row["door_free"] += 1      # no block covers the entrance: a door in the open
            elif u.boundary.distance(Point(*new)) <= ON_FACE_TOL:
                row["door_on"] += 1
            else:
                row["door_off"] += 1
    return row


def _outline(b):
    from shapely.geometry import Point, Polygon, box
    from db.castle_grounds import _served_corners
    c = _served_corners(b)
    if c:
        return Polygon(c)
    if b.get("shape") == "cyl":
        r = min(b["x2"] - b["x1"], b["y2"] - b["y1"]) / 2.0
        return Point((b["x1"] + b["x2"]) / 2.0, (b["y1"] + b["y2"]) / 2.0).buffer(r, 32)
    return box(b["x1"], b["y1"], b["x2"], b["y2"])


COLS = ("plans", "windows", "placed", "on_face", "no_block", "no_face", "curtain", "nan", "ngon", "cyl",
        "yawed", "replaced", "derived", "yawed_derived", "turned_unhoused", "door_on", "door_off",
        "door_free", "door_moved_max")


def _add(tot, row):
    for c in COLS:
        if c == "door_moved_max":
            tot[c] = max(tot[c], row[c])
        else:
            tot[c] += row[c]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--world", default=None)
    ap.add_argument("--only", default=None, help="comma list of archetype names")
    ap.add_argument("--plans", default=None, help="a folder of solved plan JSONs instead of solving")
    a = ap.parse_args(argv)

    bad = 0
    for name, ok, detail in parity():
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" — {detail}"))
        bad += not ok
    only = set(a.only.split(",")) if a.only else None
    table = {}
    plans = []
    if a.plans:
        for path in sorted(glob.glob(os.path.join(a.plans, "*.json"))):
            with open(path, "r", encoding="utf-8") as f:
                p = json.load(f)
            if only and p.get("archetype") not in only:
                continue
            plans.append((f"T{p.get('tier')} {p.get('archetype')}", p))
    else:
        from db.castle_grammar import assemble
        from db.keep_dims_sweep import solve_forced
        from db.test_castle_plan import fake_manifest
        for tier in sorted(assemble.REGISTRY):
            for name, _w, fn in assemble.archetypes_for(tier):
                if only and name not in only:
                    continue
                for k in range(a.n):
                    seed = a.seed0 + k
                    with contextlib.redirect_stdout(io.StringIO()):
                        p = solve_forced(tier, fn, f"sweep_{tier}_{name}_{seed}", fake_manifest(tier, seed))
                    if p is not None:
                        plans.append((f"T{tier} {name}", p))
    if a.world:
        from db.castle_grammar.sketch import resolve_plan_dir
        for path in sorted(glob.glob(os.path.join(resolve_plan_dir(a.world), "*_plan.json"))):
            with open(path, "r", encoding="utf-8") as f:
                p = json.load(f)
            plans.append((f"world {os.path.basename(path)[:12]} {p.get('archetype')}", p))
    for key, p in plans:
        with contextlib.redirect_stdout(io.StringIO()):
            row = measure(p)
        if row is None:
            continue
        _add(table.setdefault(key, {c: 0 for c in COLS}), row)
    w = max((len(k) for k in table), default=10) + 2
    print("".ljust(w) + " ".join(c.rjust(max(6, len(c))) for c in COLS))
    tot = {c: 0 for c in COLS}
    for k, t in table.items():
        print(k.ljust(w) + " ".join(str(t[c]).rjust(max(6, len(c))) for c in COLS))
        _add(tot, t)
    print("ALL".ljust(w) + " ".join(str(tot[c]).rjust(max(6, len(c))) for c in COLS))
    placed = tot["placed"] or 1
    print(f"\n{tot['on_face']}/{tot['placed']} placed windows on their block's grown face "
          f"({100.0 * tot['on_face'] / placed:.1f}%), {tot['placed']}/{tot['windows']} placed; "
          f"{tot['nan']} non-finite blocks; {tot['yawed_derived']} derived blocks turned; "
          f"doors on the grown outline {tot['door_on']}, off {tot['door_off']}, "
          f"moved at most {tot['door_moved_max']} m")
    bad += tot["nan"] > 0
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
