"""Towers are ROOMS, not stairways.

The user, 2026-09-21, looking at the floorplan sheets: *"these massive towers
are ONLY spiral stairs now, which is a shame and I don't think accurate.
There were stairs NEXT to these towers, or even in the tower but to one
side, but the towers are huge in comparison to the rooms."*

He is right. A corner drum at Bodiam or Bolton is four or five metres across
inside; the newel stair is a cell in the thickness of the wall or a turret
to one side, and the rest of every storey is a lodging, a wardrobe, an
armoury, a prison. A whole 40 m^2 drum labelled "Stairs" is a stairwell the
size of a hall.

This module holds the two operations that fix that, both of them
*validate-or-revert*: nothing is written to the draft until every door the
change touches has been shown to still sit on 0.9 m of shared wall.

``split_stair_drums(d)``
    Every whole-room ``kind="stairs"`` bigger than ``min_area`` becomes a
    2.6 m STAIR CELL (keeping the drum's key, so every ``d.stairs`` pair and
    every door that named it still resolves) plus a CHAMBER on the rest of
    the drum. The chamber's ``poly`` is the drum CUT BACK to the cell's inner
    edge line — never the drum with the cell subtracted as a hole, which
    shares no straight wall for a door to hang on (arch_enclosure's
    ``_keep_parts`` learned this the hard way).

``absorb_stair_into_drum(d, drum_keys, stair_keys)``
    For a tower that is already a room with its stair in a box bolted to the
    outside (the H-plan's and the palace's octagonal hinge): the stair moves
    INSIDE, to one side, as the same 2.6 m cell, and the tower rooms are cut
    back to it. Nobody's key changes.

``inscribed_box`` and ``stair_cells`` now live in ``polyrooms`` -- ONE copy
for the whole grammar -- and are re-exported here for the callers that knew
them by this name.
"""
from __future__ import annotations

from shapely.geometry import box as sbox  # noqa: F401  (used by _cut_back's callers)

from . import geometry as G
from .polyrooms import inscribed_box, stair_cells
from .strips import GRAMMAR_MIN_W

__all__ = ["inscribed_box", "stair_cells", "split_stair_drums",
           "absorb_stair_into_drum", "wall_span"]

STAIR_CELL = 2.6            # the newel cell: identical on every storey
# A great tower that can spare the room gets a real straight flight instead of
# a newel (the user, 2026-09-21: stairs should not all be spiral). 4 m across
# the tower by 5 m along its wall, the proportion of arch_palace's
# ``stairs_great``; emit reads any stair rect whose SHORT side clears 3.4 m as
# "straight", so the flight must be at least that in both directions.
STAIR_FLIGHT = (4.0, 5.0)   # (depth the cut eats, run along the cut wall)
MIN_DRUM_AREA = 25.0        # below this a drum really is just a stair tower
MIN_SPAN = 0.9              # assemble's door law
# what a chamber carved out of a drum is, storey by storey
GALLERY_KINDS = ("mural_passage", "long_gallery", "antechamber")


# --- the shared machinery ------------------------------------------------------

def wall_span(a: dict, b: dict) -> float:
    """The longest straight run two rooms of ANY shape share; 0.0 when none.
    assemble hangs a door only on 0.9 m or more of it."""
    from shapely.geometry import LineString, MultiLineString
    try:
        inter = G.shape_of(a).boundary.buffer(G.EPS).intersection(G.shape_of(b).boundary)
    except Exception:
        return 0.0
    if inter.is_empty:
        return 0.0
    if isinstance(inter, LineString):
        lines = [inter]
    elif isinstance(inter, MultiLineString):
        lines = list(inter.geoms)
    else:
        lines = [g for g in getattr(inter, "geoms", []) if isinstance(g, LineString)]
    if not lines:
        return 0.0
    return float(max(seg.length for seg in lines))


def _ring(shape) -> list[list[float]]:
    """A shapely polygon as a CCW ring of [x, y], no repeated closing point."""
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in coords]


def _cut_back(shape, axis: int, sign: int, cut: float):
    """``shape`` minus the band the stair cell stands in: everything on the
    far side of the cell's inner edge. A convex shape cut by a half-plane is
    convex, which the client's floor fan needs."""
    minx, miny, maxx, maxy = shape.bounds
    big = 1000.0
    if axis == 0:
        half = (sbox(minx - big, miny - big, cut, maxy + big) if sign > 0
                else sbox(cut, miny - big, maxx + big, maxy + big))
    else:
        half = (sbox(minx - big, miny - big, maxx + big, cut) if sign > 0
                else sbox(minx - big, cut, maxx + big, maxy + big))
    out = shape.intersection(half)
    if out.is_empty:
        return None
    if out.geom_type == "MultiPolygon":
        out = max(out.geoms, key=lambda g: g.area)
    return out if out.geom_type == "Polygon" else None


def _probe(rect, poly, z) -> dict:
    r = {"rect": [round(float(v), 3) for v in rect], "z": int(z)}
    if poly:
        r["poly"] = poly
    return r


def _doors_of(d, key: str) -> list[dict]:
    return [dd for dd in d.doors if dd["a"] == key or dd["b"] == key]


def _other(d, dd: dict, key: str):
    return d.by_key.get(dd["b"] if dd["a"] == key else dd["a"])


def _outer_letter(from_pt, to_pt) -> str:
    dx, dy = to_pt[0] - from_pt[0], to_pt[1] - from_pt[1]
    if abs(dx) >= abs(dy):
        return "E" if dx >= 0 else "W"
    return "N" if dy >= 0 else "S"


def _chamber_role(base: str, z: int) -> tuple[str, str]:
    """(name, kind) for the room carved out of a drum at storey ``z``. z0 is
    a store the garrison uses, above it a lodging: the drums house people."""
    if z < 0:
        return f"{base} Tower Cellar", "undercroft"
    if z == 0:
        return f"{base} Tower Armoury", "armoury"
    if z == 1:
        return f"{base} Tower Chamber", "guest_chamber"
    return f"{base} Tower Upper Chamber", "guest_chamber"


def _base_name(stair_name: str) -> str:
    base = (stair_name or "Tower").strip()
    for suffix in (" Stairs", " Stair"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if base.startswith("The "):
        base = base[4:]
    if base.endswith(" Tower"):
        base = base[: -len(" Tower")]
    return base.strip() or "Tower"


def _candidate_splits(shape, cell: float, min_room_w: float, flight: bool = True):
    """Every stair placement that leaves a chamber wide enough to live in.

    A STRAIGHT FLIGHT is tried first, in both orientations, and only where the
    tower can spare it; a tower that cannot keeps the newel cell. Within each
    class the widest chamber wins, so the choice is deterministic."""
    shapes = []
    if flight:
        shapes.append(STAIR_FLIGHT)
        shapes.append((STAIR_FLIGHT[1], STAIR_FLIGHT[0]))
    shapes.append((cell, cell))
    out = []
    for tier_i, (side, across) in enumerate(shapes):
        tier_out = []
        for rect, axis, sign, cut in stair_cells(shape, side=side, across=across):
            chamber = _cut_back(shape, axis, sign, cut)
            if chamber is None or chamber.area < 6.0:
                continue
            c_rect = inscribed_box(chamber)
            if c_rect is None:
                continue
            if min(c_rect[2] - c_rect[0], c_rect[3] - c_rect[1]) < min_room_w - 1e-6:
                continue
            tier_out.append((chamber.area, rect, chamber, c_rect))
        tier_out.sort(key=lambda o: -o[0])
        out.extend((tier_i, *o) for o in tier_out)
    return [o[1:] for o in out]


def _door_plan(d, rooms: list[dict], cell_rect, chamber, c_rect,
               keep_on: str = "chamber", chamber_only=None):
    """Where every door that names one of ``rooms`` goes once the room is cut
    in two. ``keep_on`` says which half inherits a door that BOTH halves
    could carry. ``chamber_only``, when given, is the set of rooms allowed to
    end up on the stair cell instead; a door to anything else that ONLY the
    cell could carry rejects the placement (the H-plan put its cell on the
    face the lord's garderobe hangs off, and the garderobe would have opened
    off the stairwell). Returns ``{id(door): "stairs"|"chamber"}`` or None
    when some door would be left hanging on no wall at all — the caller then
    tries the next cell, or gives up and leaves the drum alone."""
    ring = _ring(chamber)
    plan: dict[int, str] = {}
    for r in rooms:
        z = r["z"]
        st = _probe(cell_rect, None, z)
        ch = _probe(c_rect, ring, z)
        for dd in _doors_of(d, r["key"]):
            other = _other(d, dd, r["key"])
            if other is None or int(other["z"]) != int(z):
                continue        # a cross-storey door is not ours to move
            on_st = wall_span(st, other) >= MIN_SPAN
            on_ch = wall_span(ch, other) >= MIN_SPAN
            if on_st and on_ch:
                plan[id(dd)] = keep_on
            elif on_st:
                if chamber_only is not None and not any(other is x for x in chamber_only):
                    return None
                plan[id(dd)] = "stairs"
            elif on_ch:
                plan[id(dd)] = "chamber"
            else:
                return None
    return plan


def _stacks(d, min_area: float) -> list[list[dict]]:
    """Stair rooms grouped by IDENTICAL geometry: one drum, every storey it
    serves. The split must be the same on all of them or assemble's stair-pair
    law ("identical rect AND poly on adjacent z") fails."""
    groups: dict[tuple, list[dict]] = {}
    for r in d.rooms:
        if r.get("kind") != "stairs" or r.get("yaw"):
            continue
        try:
            shape = G.shape_of(r)
        except Exception:
            continue
        if shape.area <= min_area:
            continue
        sig = (tuple(round(float(v), 3) for v in r["rect"]),
               tuple((round(float(x), 3), round(float(y), 3)) for x, y in (r.get("poly") or ())))
        groups.setdefault(sig, []).append(r)
    return list(groups.values())


def _flight_rank(d, rooms: list[dict]) -> int:
    """How much this drum deserves the castle's ONE straight flight: the great
    stair stood by the hall, every other tower had a newel. 0 = doored to the
    hall or its screens, 1 = doored to a gallery or passage, 2 = neither."""
    best = 2
    for r in rooms:
        for dd in _doors_of(d, r["key"]):
            other = _other(d, dd, r["key"])
            if other is None:
                continue
            if other.get("kind") == "great_hall":
                return 0
            if other.get("kind") in GALLERY_KINDS:
                best = min(best, 1)
    return best


def split_stair_drums(d, min_area: float = MIN_DRUM_AREA, cell: float = STAIR_CELL,
                      min_room_w: float = GRAMMAR_MIN_W, flights: int = 1) -> list[str]:
    """Turn every oversized whole-room stair into a stair CELL plus a CHAMBER.

    The cell keeps the drum's key (so ``d.stairs`` and every existing door
    still resolve); the chamber is a new room ``<drum>_room_<z>`` carrying the
    drum cut back to the cell's edge as its ``poly`` and the largest inscribed
    box as its furnishing ``rect``. A drum too small to split, or one where no
    cell placement keeps every door on a wall, stays a stair tower.

    ``flights`` drums -- the ones nearest the hall -- get a straight flight
    where the tower can spare it; every other tower keeps its newel.

    Returns the keys of the chambers it added."""
    added: list[str] = []
    stacks = _stacks(d, min_area)
    ranked = sorted(range(len(stacks)), key=lambda i: (_flight_rank(d, stacks[i]), i))
    may_fly = set(ranked[:max(0, int(flights))])
    for idx, rooms in enumerate(stacks):
        shape = G.shape_of(rooms[0])
        chosen = None
        for _area, cell_rect, chamber, c_rect in _candidate_splits(
                shape, cell, min_room_w, flight=(idx in may_fly)):
            plan = _door_plan(d, rooms, cell_rect, chamber, c_rect, keep_on="chamber")
            if plan is not None:
                chosen = (cell_rect, chamber, c_rect, plan)
                break
        if chosen is None:
            continue
        cell_rect, chamber, c_rect, plan = chosen
        ring = _ring(chamber)
        cell_c = ((cell_rect[0] + cell_rect[2]) / 2.0, (cell_rect[1] + cell_rect[3]) / 2.0)
        cham_c = (chamber.centroid.x, chamber.centroid.y)
        outer = _outer_letter(cell_c, cham_c)
        base = _base_name(rooms[0].get("name") or "")
        for r in rooms:
            z = int(r["z"])
            stem = r["key"]
            if stem.endswith(f"_{z}"):
                stem = stem[: -len(f"_{z}")]
            room_key = f"{stem}_room_{z}"
            name, kind = _chamber_role(base, z)
            beds = [("Bed", 2)] if kind == "guest_chamber" else []
            ch = d.room(room_key, name, z, c_rect, kind, "outer", beds=beds,
                        reserved=(kind == "guest_chamber"),
                        privacy=2 if kind == "guest_chamber" else 1, outer=outer)
            ch["poly"] = [list(p) for p in ring]
            # the drum itself is now only the newel cell
            r["rect"] = [round(float(v), 3) for v in cell_rect]
            r.pop("poly", None)
            d.door(r["key"], room_key)
            added.append(room_key)
            # the chamber also opens onto the gallery or passage it backs onto
            for other in d.rooms:
                if other is ch or int(other["z"]) != z:
                    continue
                if other.get("kind") not in GALLERY_KINDS:
                    continue
                if any((dd["a"], dd["b"]) in ((room_key, other["key"]), (other["key"], room_key))
                       for dd in d.doors):
                    continue
                if wall_span(ch, other) >= MIN_SPAN:
                    d.door(room_key, other["key"])
        # re-hang the doors the drum used to carry
        for dd in d.doors:
            side = plan.get(id(dd))
            if side != "chamber":
                continue
            for end in ("a", "b"):
                key = dd[end]
                r = d.by_key.get(key)
                if r is None or not any(r is x for x in rooms):
                    continue
                z = int(r["z"])
                stem = key[: -len(f"_{z}")] if key.endswith(f"_{z}") else key
                dd[end] = f"{stem}_room_{z}"
    return added


def absorb_stair_into_drum(d, drum_keys, stair_keys, cell: float = STAIR_CELL,
                           min_room_w: float = GRAMMAR_MIN_W) -> bool:
    """Move a tower's stair from a box bolted on the OUTSIDE to a cell inside
    it, to one side, and cut the tower's rooms back to it.

    ``drum_keys`` are the tower's rooms (one per storey, all on the same
    footprint); ``stair_keys`` are the stair rooms that serve them. Nobody's
    key, kind, name or owners change — only the geometry — so every door,
    stair pair and roster line stands. Returns False, having changed nothing,
    when no cell placement keeps every door on a wall."""
    drums = [d.by_key[k] for k in drum_keys if k in d.by_key]
    stairs = [d.by_key[k] for k in stair_keys if k in d.by_key]
    if not drums or not stairs:
        return False
    shape = G.shape_of(drums[0])
    if shape.area <= MIN_DRUM_AREA:
        return False
    for _area, cell_rect, chamber, c_rect in _candidate_splits(shape, cell, min_room_w):
        # the drum rooms keep every door they can; the stair keeps only the
        # ones that reach the cell (it is doored to its own tower rooms)
        # only the tower's own stair may end up doored off the cell
        plan_d = _door_plan(d, drums, cell_rect, chamber, c_rect,
                            keep_on="chamber", chamber_only=stairs)
        if plan_d is None:
            continue
        ring = _ring(chamber)
        ok = True
        for st in stairs:
            probe = _probe(cell_rect, None, st["z"])
            for dd in _doors_of(d, st["key"]):
                other = _other(d, dd, st["key"])
                if other is None or int(other["z"]) != int(st["z"]):
                    continue
                if any(other is x for x in drums):
                    continue        # the cut line is their shared wall
                if wall_span(probe, other) < MIN_SPAN:
                    ok = False
                    break
            if not ok:
                break
        if not ok:
            continue
        for r in drums:
            r["rect"] = [round(float(v), 3) for v in c_rect]
            r["poly"] = [list(p) for p in ring]
        for st in stairs:
            st["rect"] = [round(float(v), 3) for v in cell_rect]
            st.pop("poly", None)
        return True
    return False
