"""
THE FOOTPRINT LAW, measured (2026-10-18, the fourth placement attempt).

Furnishes a castle plan with no database (castle_plan._furnish_rooms, the very
pass emit_interior runs, lights left out) and counts what the player would see
wrong, each piece taken as its whole FOOTPRINT (room_catalog.FOOTPRINT, turned
to its facing) in its room's own frame:

  door      a piece whose footprint overlaps a doorway's keep-out (the opening
            plus 0.3 m a side, the door's clear radius deep into the room)
  outside   a piece whose footprint leaves its room's inner wall faces (a
            FLAT piece, a cell's straw: its outline — room_catalog.FLAT_PIECES)
  overlap   two pieces whose footprints overlap, bar THE FOOTPRINT LAW's
            designed co-locations (room_catalog.overlap_allowance)
  far       a piece shed from its group that stands more than SHED_REACH
            (1.5 m) from what is left of the group
  under_min a council, hall, chamber or dorm smaller than strips.role_min

`furnish(plan)` -> (pieces, shed): pieces [(name, x, y, room key, facing)] in
the PLAN frame; shed [(room key, name, gap)] for every piece placed apart from
its group. `measure(plan, pieces, shed)` -> a dict of counts and examples.
test_castle_plan.py runs both over its 250-plan sweep.
"""
import io
import math
import contextlib
from collections import Counter

from db import room_catalog as rc
# the sleepers fit as defined, held here: test_castle_plan.solve_pre_post and
# separate_chambers_probe stub castle_plan.fit_sleepers to see a plan before
# its fit, and beds_short (run inside that very solve) must still fit its copy
from db.castle_plan import fit_sleepers as _fit_sleepers

BED_NAMES = frozenset({"Lord's Bed", "Canopy Bed", "Bed", "Cot", "Trundle Bed",
                       "Bunk Bed", "Straw Pallet"})
SEAT_NAMES = frozenset({"Chair", "Bench", "Throne"})
# The plan-frame round trip (emit, turn back by the room's yaw) costs a few
# millimetres: the furnisher fits to FIT_TOL, the measure allows a centimetre more.
MEASURE_TOL = rc.FIT_TOL + 0.01


def furnish(plan, quiet=True):
    """Every piece the plan's rooms are furnished with (no lights), and the
    shed log. `quiet` swallows the per-room "nowhere clear" lines, returning
    them as a third value."""
    from db import castle_plan as cp
    pieces = []

    def emit(name, x, y, z, room_id, facing=None):
        pieces.append((name, float(x), float(y), room_id,
                       None if facing is None else (float(facing[0]), float(facing[1]))))

    shed = []
    old = getattr(cp, "SHED_LOG", None)
    cp.SHED_LOG = shed
    buf = io.StringIO()
    try:
        if quiet:
            with contextlib.redirect_stdout(buf):
                cp._furnish_rooms(plan, lambda k: k, cp._door_points_by_room(plan), emit,
                                  cp._MidDraws(), lights=False)
        else:
            cp._furnish_rooms(plan, lambda k: k, cp._door_points_by_room(plan), emit,
                              cp._MidDraws(), lights=False)
    finally:
        cp.SHED_LOG = old
    lines = [ln for ln in buf.getvalue().splitlines() if ln.startswith("[castle_plan]")]
    return pieces, shed, lines


def roster_size(manifest):
    """Every soul the manifest beds: requirement and pallet owners."""
    owners = set()
    for r in manifest["requirements"]:
        owners.update(r["owners"])
    for p in manifest["pallets"]:
        owners.update(p["owners"])
    return len(owners)


def placed_bed_capacity(pieces):
    """The sleepers the beds actually furnished hold (a Bunk Bed two)."""
    from db.castle_tier import BED_ASSET_CAPACITY
    got = Counter(name for name, *_ in pieces if name in BED_NAMES)
    return sum(BED_ASSET_CAPACITY.get(a, 1) * n for a, n in got.items())


def beds_short(plan, manifest):
    """THE HOUSEHOLD BEDS (user 11-30): a layout whose rooms cannot stand the
    beds its household sleeps in is not a castle (T5 s40's enclosure:
    furnished 90 places for 115 souls, its dorms and barracks too narrow for
    their cots and bunks). The plan as solve_plan finishes it (lofts, the
    sleepers fit) on a copy, furnished, against the roster - the very check
    test_castle_plan's sweep makes. [] when it beds them all."""
    import copy
    from db import castle_lofts
    p = copy.deepcopy(plan)
    castle_lofts.loft_pass(p, grammar=True, log=lambda _m: None)
    _fit_sleepers(p, log=False)        # (the real fit says it, once, in solve_plan)
    got, need = placed_bed_capacity(furnish(p)[0]), roster_size(manifest)
    return [f"placed bed capacity {got} < roster {need}"] if got < need else []


def _to_local(r, x, y, facing):
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) < 1e-9:
        return x, y, facing
    rect = r["rect"]
    pvx, pvy = r.get("pivot") or ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
    th = math.radians(-yaw)
    c, s = math.cos(th), math.sin(th)
    lx = pvx + (x - pvx) * c - (y - pvy) * s
    ly = pvy + (x - pvx) * s + (y - pvy) * c
    if facing is not None:
        facing = (facing[0] * c - facing[1] * s, facing[0] * s + facing[1] * c)
    return lx, ly, facing


def measure(plan, pieces, shed=(), examples=3):
    from db import castle_plan as cp
    from db.castle_grammar import strips
    try:
        from db.keep_dims import _Classes
        classes = _Classes(plan)
    except Exception:
        classes = None
    rooms = {r["key"]: r for r in plan["rooms"]}
    keep = cp._door_keepouts_by_room(plan)
    by_room = {}
    for name, x, y, key, facing in pieces:
        by_room.setdefault(key, []).append((name, x, y, facing))
    out = Counter()
    ex = {"door": [], "outside": [], "overlap": [], "far": [], "under_min": []}
    kinds = {k: Counter() for k in ("door", "outside", "overlap")}

    def note(what, msg, kind):
        out[what] += 1
        kinds[what][kind] += 1
        if len(ex[what]) < examples:
            ex[what].append(msg)

    for key, items in by_room.items():
        r = rooms[key]
        rect = cp._furnish_rect(r, r["rect"], classes)
        bounds = rc.inner_bounds(rect)
        kos = cp._local_keepouts(r, r["rect"], keep.get(key, ()))
        shapes = []
        for name, x, y, facing in items:
            lx, ly, lf = _to_local(r, x, y, facing)
            s = rc.footprint(name, lx, ly, lf)
            shapes.append(s)
            out["pieces"] += 1
            if not rc.inside(s, rc.bounds_for(name, rect), tol=MEASURE_TOL):
                note("outside", f"{key}:{name}", r["kind"])
            if any(rc.door_blocks(s, k, tol=MEASURE_TOL) for k in kos):
                note("door", f"{key}:{name}", r["kind"])
        for i in range(len(shapes)):
            for j in range(i):
                a, b = shapes[i], shapes[j]
                if rc.penetration(a, b) > rc.overlap_allowance(a.name, b.name) + MEASURE_TOL - rc.FIT_TOL:
                    note("overlap", f"{key}:{a.name}/{b.name}", r["kind"])
    for rec in shed:
        gap = rec[2]
        if gap > rc.SHED_REACH:
            out["far"] += 1
            if len(ex["far"]) < examples:
                ex["far"].append(f"{rec[0]}:{rec[1]} {gap:.1f} m")
        out["shed"] += 1
    # beds and councils
    req = Counter()
    for r in plan["rooms"]:
        for a, n in r["beds"]:
            req[a] += n
    got = Counter(name for name, *_ in pieces if name in BED_NAMES)
    out["beds_requested"] = sum(req.values())
    out["beds_placed"] = sum(min(got[a], req[a]) for a in req)
    out["bed_capacity_placed"] = placed_bed_capacity(pieces)
    councils = []
    for r in plan["rooms"]:
        if r["kind"] == "council":
            its = by_room.get(r["key"], ())
            councils.append((sum(1 for p in its if p[0] in SEAT_NAMES),
                             sum(1 for p in its if "Table" in p[0])))
    out["_councils"] = councils
    # THE ROOMS' REASONS (review 2026-10-18): a horse stands IN a stall (its
    # centre inside a placed stall's footprint, turned the same way), the
    # solar keeps its Map Table (the trip planner opens from it), and every
    # cradle the plan asks for stands.
    for key, items in by_room.items():
        r = rooms[key]
        stalls = [rc.footprint(n, *_to_local(r, x, y, f))
                  for n, x, y, f in items if n == "Horse Stall"]
        used = set()
        for n, x, y, f in items:
            if n != "Horse":
                continue
            out["horses"] += 1
            lx, ly, lf = _to_local(r, x, y, f)
            home = None
            for i, st in enumerate(stalls):
                if i in used:
                    continue
                dx, dy = lx - st.cx, ly - st.cy
                along = abs(dx * st.ux + dy * st.uy)
                across = abs(dx * st.uy - dy * st.ux)
                same = lf is None or (lf[0] * st.ux + lf[1] * st.uy) > 0.99
                if along <= st.hd + 1e-6 and across <= st.hw + 1e-6 and same:
                    home = i
                    break
            if home is None:
                out["horse_out"] += 1
                if len(ex.setdefault("horse_out", [])) < examples:
                    ex["horse_out"].append(f"{key}:Horse at ({x:.2f}, {y:.2f})")
            else:
                used.add(home)
        out["stalls"] += len(stalls)
        out["stall_empty"] += len(stalls) - len(used)
    for r in plan["rooms"]:
        if r["key"] == "solar":
            out["solars"] += 1
            if not any(p[0] == "Map Table" for p in by_room.get("solar", ())):
                out["solar_no_map"] += 1
                if len(ex.setdefault("solar_no_map", [])) < examples:
                    ex["solar_no_map"].append(f"{plan.get('fort_id')}:solar")
        want = int(r.get("cradles", 0) or 0)
        if want:
            got_c = sum(1 for p in by_room.get(r["key"], ()) if p[0] == "Cradle")
            out["cradles_requested"] += want
            out["cradles_placed"] += min(want, got_c)
            if got_c < want and len(ex.setdefault("cradle_lost", [])) < examples:
                ex["cradle_lost"].append(f"{plan.get('fort_id')}:{r['key']} {got_c}/{want}")
    # role minimum (a diagnostic: never an audit failure)
    for r in plan["rooms"]:
        need = strips.role_min(r["kind"])
        if r["kind"] == "council" and strips.round_council(r):
            need = strips.role_min("council_round")     # (a drum's round board)
        if need is None:
            continue
        x1, y1, x2, y2 = r["rect"]
        short, long_ = sorted((x2 - x1, y2 - y1))
        if short + 1e-6 < need[0] or long_ + 1e-6 < need[1]:
            out["under_min"] += 1
            out["under_min:" + r["kind"]] += 1
            if len(ex["under_min"]) < examples:
                ex["under_min"].append(f"{r['key']}({r['kind']}) {short:.1f}x{long_:.1f} < {need}")
    return out, ex, kinds


# A PRIVATE chamber: a named person's own room (the solar, a wife's, a
# concubine's, the children's, a kinsman's, an officer's, a courtier's
# lodging). THE SLEEPERS FIT never puts a stranger in one and never takes its
# owner out of it.
PRIVATE_KINDS = frozenset({"family_chamber", "officer_chamber", "lodging"})


def owner_law(pre, post, examples=3):
    """Compare a plan before and after castle_plan.fit_sleepers, room by room
    (by key): `gained` a private chamber that owned someone before and owns
    someone NEW after; `lost_owner` a private chamber whose first owner (its
    master: the lord, the lady, the officer) is no longer on its roll.
    Returns (Counter, examples)."""
    out = Counter()
    ex = {"gained": [], "lost_owner": []}
    after = {r["key"]: r for r in post["rooms"]}
    for r in pre["rooms"]:
        owners = list(r.get("owner_cids") or [])
        if not owners or not (r["kind"] in PRIVATE_KINDS or r["key"] == "solar"):
            continue
        out["private"] += 1
        a = after.get(r["key"])
        now = list((a or {}).get("owner_cids") or [])
        new = [c for c in now if c not in owners]
        if new:
            out["gained"] += 1
            if len(ex["gained"]) < examples:
                ex["gained"].append(f"{pre.get('fort_id')}:{r['key']} +{len(new)}")
        if owners[0] not in now:
            out["lost_owner"] += 1
            if len(ex["lost_owner"]) < examples:
                ex["lost_owner"].append(f"{pre.get('fort_id')}:{r['key']} lost {owners[0]}")
    return out, ex
