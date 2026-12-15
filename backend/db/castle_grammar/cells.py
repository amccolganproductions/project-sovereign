"""The cell block (Realm Statecraft 2.4, W2-C): the gaol becomes a passage
with separate CELLS off it, each its own small room behind its own locked
grille.

Every archetype hand-places ONE ``gaol`` room behind a locked gate off its
guard room (or its corner chain). ``carve`` takes that room AFTER the
archetype has laid it and cuts it in place:

* the room keeps its key ``gaol``, its kind and its name, and becomes the
  gaol PASSAGE — the gaoler's lodge, still behind the same locked gate
  (``_Draft.door`` already names it; ``assemble.finish`` re-seats every door
  on the new geometry). It is stamped ``passage: True`` so the width law
  reads it as the corridor it now is;
* the rest of its rect is cut into ``n`` cells, kind ``cell``, keys
  ``gaol_cell_<i>`` (the blob then still CONTAINS 'gaol' — a reader that
  matched the gaol by text keeps matching), names "First Cell"... (the name
  law keeps the word Gaol on one room), each with its own locked ``gate``
  door off the passage, windowless, privacy 3.

Layouts, in order of preference, along the axis running AWAY from the
entry (the room the gaol's locked gate opens from):

* double comb — the passage down the middle, cells on both sides;
* single comb — the passage along one side, the cells along the other.

A comb is taken only when the passage still meets every OTHER room the gaol
had a door to (the H-plan's back door to its west passage), so no door is
ever broken. When the gaol is too short for the cells, it may GROW into one
named neighbour on its axis (a barracks, a guard room) that spans the same
wall, so long as that room keeps its own floor width — and the cell count
falls one at a time until the block fits. A block that cannot take even one
cell leaves the gaol exactly as it was.

Geometry only: not one rng draw, so the rest of the plan is the plan it was.
"""
from __future__ import annotations

from typing import Optional

from . import geometry as G

CELL_W_MIN = 2.0     # along the passage
CELL_W_PREF = 2.3
CELL_D_MIN = 2.25    # deep from the passage wall
CELL_D_MAX = 3.0
CELL_LONG_MAX = 4.6  # no side of a cell longer than this
PASS_MIN = 1.4       # the passage: a man and a lantern
PASS_PREF = 2.0
# The lobby (a short, wide gaol): a narrower passage and shallower cells,
# never under 2.0 x 2.0 — a tower's undercroft corner has no more to give.
LOBBY_PASS_MIN = 1.2
LOBBY_CELL_D_MIN = 2.0
LOCK_DC = 15
CELL_NAMES = ("First Cell", "Second Cell", "Third Cell", "Fourth Cell",
              "Fifth Cell", "Sixth Cell", "Seventh Cell", "Eighth Cell")

# The cell count by archetype (user, 10-14: "about 2 cells for a tower or
# manor, 3-4 for the courtyard and multi-ward plans, 6 for a palace").
CELLS_BY_ARCH = {
    "tower": 2, "manor": 2, "long_house": 2,
    "hall_tower": 3, "enclosure": 3, "h_plan": 3,
    "courtyard_house": 4, "double_court": 4, "multi_ward": 4,
    "palace": 6,
}


# The neighbours on the gaol's axis each archetype's block may take run from
# (a barracks beyond the gaol, or the guard room it opens from), when the
# gaol it laid is shorter than its cells want; the first that stands on the
# axis and spans the gaol's wall is used. Empty: the gaol as laid.
GROW_INTO = {
    "tower": (), "manor": (), "long_house": ("guard_room",),
    "hall_tower": ("guard_room",), "enclosure": ("barracks", "guard_room"),
    "h_plan": ("guard_room",), "courtyard_house": ("gate_lodge_e0",),
    "double_court": ("barracks", "guard_room"), "multi_ward": ("barracks", "barracks_2"),
    "palace": ("barracks", "guard_room"),
}


def carve_plan(plan: dict, arch: str) -> int:
    """assemble.solve's one call: carve the archetype's gaol into its cell
    block, in place. Returns the cells laid."""
    n = CELLS_BY_ARCH.get(arch, 0)
    if not n:
        return 0
    from db.castle_plan import _Draft
    d = _Draft()
    d.rooms = plan["rooms"]
    d.doors = plan["doors"]
    d.by_key = {r["key"]: r for r in plan["rooms"]}
    return carve(d, n, grow_into=GROW_INTO.get(arch, ()))


def block_run(n: int, depth: float) -> float:
    """The run (along the passage) a block of ``n`` cells wants in a gaol
    ``depth`` deep: what an archetype lays the gaol at when it sizes it
    itself. Double comb when the depth takes two rows, else single."""
    if n <= 0:
        return 0.0
    if n >= 2 and depth >= 2 * CELL_D_MIN + PASS_MIN:
        per_row = (n + 1) // 2
    else:
        per_row = n
    return round(per_row * CELL_W_PREF, 3)


def _entry_side(gaol: dict, entry: dict) -> Optional[str]:
    """Which side of the gaol the entry room's wall is on (W/E/S/N)."""
    se = G.shared_edge(gaol["rect"], entry["rect"])
    if se is None:
        return None
    axis, coord, _lo, _hi = se
    x1, y1, x2, y2 = gaol["rect"]
    if axis == "v":
        return "W" if abs(coord - x1) < G.EPS else "E"
    return "S" if abs(coord - y1) < G.EPS else "N"


def _rect(along: str, a0: float, a1: float, c0: float, c1: float) -> list:
    lo_a, hi_a = min(a0, a1), max(a0, a1)
    if along == "x":
        return [round(lo_a, 3), round(c0, 3), round(hi_a, 3), round(c1, 3)]
    return [round(c0, 3), round(lo_a, 3), round(c1, 3), round(hi_a, 3)]


def _floor_of(kind: str) -> float:
    from .strips import GRAMMAR_MIN_W, NARROW_EXEMPT, SMALL_KINDS, SMALL_MIN_W
    if kind in NARROW_EXEMPT:
        return 1.2
    return SMALL_MIN_W if kind in SMALL_KINDS else GRAMMAR_MIN_W


def _layouts(n: int, depth: float):
    """(name, cross bands) candidates: each band is (c_lo_frac..) given as a
    function of the gaol's cross extent. Yields (label, rows, passage_slot)
    where rows is a list of (cells_in_row, (c0, c1)) and passage (c0, c1),
    all measured from the gaol's low cross edge."""
    out = []
    if n >= 2 and depth >= 2 * CELL_D_MIN + PASS_MIN:
        cd = max(CELL_D_MIN, min(CELL_D_MAX, (depth - PASS_PREF) / 2.0))
        p = depth - 2 * cd
        if p >= PASS_MIN:
            k_lo = (n + 1) // 2
            out.append(("double", [(k_lo, (0.0, cd)), (n - k_lo, (depth - cd, depth))],
                        (cd, depth - cd)))
    if depth >= CELL_D_MIN + PASS_MIN:
        cd = max(CELL_D_MIN, min(CELL_D_MAX, depth - PASS_PREF))
        if depth - cd >= PASS_MIN:
            # passage on the HIGH side, cells low; then the mirror
            out.append(("single_hi", [(n, (0.0, cd))], (cd, depth)))
            out.append(("single_lo", [(n, (depth - cd, depth))], (0.0, depth - cd)))
    return out


def carve(d, n: int, *, gaol_key: str = "gaol", grow_into=(),
          entry_key: Optional[str] = None) -> int:
    """Cut the drafted gaol into a passage and up to ``n`` cells. Returns the
    number of cells laid (0: the gaol is left exactly as it was).

    ``grow_into``: neighbour keys on the gaol's axis (either end, the entry
    room included) the block may take run from; the first that qualifies is
    used. ``entry_key``: the room
    the gaol's locked gate opens from; found from the doors when omitted."""
    gaol = d.by_key.get(gaol_key)
    if gaol is None or n <= 0 or gaol.get("poly") or gaol.get("yaw"):
        return 0
    gdoors = [dd for dd in d.doors if gaol_key in (dd["a"], dd["b"])]
    if entry_key is None:
        gate = next((dd for dd in gdoors if dd.get("kind") == "gate"), None)
        if gate is None:
            return 0
        entry_key = gate["b"] if gate["a"] == gaol_key else gate["a"]
    entry = d.by_key.get(entry_key)
    if entry is None or entry.get("poly") or entry.get("yaw"):
        return 0
    side = _entry_side(gaol, entry)
    if side is None:
        return 0
    along = "x" if side in ("W", "E") else "y"
    x1, y1, x2, y2 = (float(v) for v in gaol["rect"])
    if along == "x":
        a_entry, a_far = (x1, x2) if side == "W" else (x2, x1)
        c_lo, c_hi = y1, y2
    else:
        a_entry, a_far = (y1, y2) if side == "S" else (y2, y1)
        c_lo, c_hi = x1, x2
    depth = c_hi - c_lo
    sign = 1.0 if a_far > a_entry else -1.0
    other_rooms = []
    for dd in gdoors:
        o = dd["b"] if dd["a"] == gaol_key else dd["a"]
        if o != entry_key and o in d.by_key:
            other_rooms.append(d.by_key[o])

    # The neighbours the block may grow into, at most one at each end
    # (True: beyond the far wall; False: the entry side), and what each gives.
    grows = {}
    if isinstance(grow_into, str):
        grow_into = (grow_into,)
    from .strips import ASPECT_EXEMPT, ASPECT_MIN
    for gk in grow_into or ():
        if gk not in d.by_key or gk == gaol_key:
            continue
        nb = d.by_key[gk]
        se = G.shared_edge(gaol["rect"], nb["rect"])
        if (se is None or nb.get("poly") or nb.get("yaw")
                or nb["z"] != gaol["z"]):
            continue
        axis, coord, lo, hi = se
        on_axis = (axis == "v") == (along == "x")
        spans = abs(lo - c_lo) < G.EPS and abs(hi - c_hi) < G.EPS
        nx1, ny1, nx2, ny2 = (float(v) for v in nb["rect"])
        nb_lo_c, nb_hi_c = (ny1, ny2) if along == "x" else (nx1, nx2)
        same_band = abs(nb_lo_c - c_lo) < G.EPS and abs(nb_hi_c - c_hi) < G.EPS
        if not (on_axis and spans and same_band):
            continue
        nb_run = (nx2 - nx1) if along == "x" else (ny2 - ny1)
        keep = _floor_of(nb["kind"])
        if nb["kind"] not in ASPECT_EXEMPT:
            keep = max(keep, ASPECT_MIN * depth)     # the proportion law
        slack = nb_run - keep - 0.05
        at_far = abs(coord - a_far) < G.EPS
        if slack > 0.05 and (grows.get(at_far) is None or slack > grows[at_far][2]):
            grows[at_far] = (nb, at_far, slack)
    total_slack = sum(g[2] for g in grows.values())

    def _split(extra):
        """extra metres of run -> (from the far neighbour, from the entry
        side), the far end first: the room the gaol opens from keeps what
        it can."""
        e_far = min(extra, grows[True][2]) if True in grows else 0.0
        e_ent = min(extra - e_far, grows[False][2]) if False in grows else 0.0
        return e_far, e_ent

    run_now = abs(a_far - a_entry)
    for k in range(n, 0, -1):
        cands = [(label, rows, pslot,
                  max(rk for rk, _b in rows if rk) * CELL_W_PREF,
                  max(rk for rk, _b in rows if rk) * CELL_W_MIN)
                 for label, rows, pslot in _layouts(k, depth)]
        # THE LOBBY: the passage runs along the entry wall itself and the
        # cells stand side by side beyond it, each the gaol's run deep — the
        # shape a short, wide gaol takes (a tower's undercroft corner).
        if depth / k >= CELL_W_MIN - 1e-6:
            cands.append(("lobby", None, None, PASS_PREF + CELL_D_MAX - 0.4,
                          LOBBY_PASS_MIN + LOBBY_CELL_D_MIN))
        for label, rows, pslot, need, need_min in cands:
            run = run_now
            extra = 0.0
            if run < need_min - 1e-6:
                extra = min(total_slack, need - run)
                if run + extra < need_min - 1e-6:
                    continue
            elif run < need:
                extra = min(total_slack, need - run)
            # the passage after any growth
            e_far, e_ent = _split(extra) if extra > 0 else (0.0, 0.0)
            new_far = a_far + sign * e_far
            new_entry = a_entry - sign * e_ent
            run_len = abs(new_far - new_entry)
            if label == "lobby":
                p = max(LOBBY_PASS_MIN, min(run_len - LOBBY_CELL_D_MIN,
                                            max(PASS_PREF, run_len - CELL_D_MAX)))
                p_end = new_entry + sign * p
                p_rect = _rect(along, new_entry, p_end, c_lo, c_hi)
                cell_rects = []
                step = depth / k
                for j in range(k):
                    b0 = c_lo + step * j
                    b1 = c_hi if j == k - 1 else c_lo + step * (j + 1)
                    cell_rects.append(_rect(along, p_end, new_far, b0, b1))
            else:
                p_rect = _rect(along, new_entry, new_far, c_lo + pslot[0], c_lo + pslot[1])
                cell_rects = []
                for rk, (b0, b1) in rows:
                    if not rk:
                        continue
                    step = run_len / rk
                    for j in range(rk):
                        s0 = new_entry + sign * step * j
                        s1 = new_far if j == rk - 1 else new_entry + sign * step * (j + 1)
                        cell_rects.append(_rect(along, s0, s1, c_lo + b0, c_lo + b1))
            # a cell, not a ward: an odd count's short row of a double comb
            # (one cell the whole run long) or an over-deep lobby is refused,
            # and the next layout tried
            if any(max(G.w_of(c), G.l_of(c)) > CELL_LONG_MAX for c in cell_rects):
                continue
            # every door of the gaol must still meet the passage - the gate
            # from the entry room too, which may span only part of the
            # gaol's wall (an enclosure's guard room)
            ok = True
            entry_now = dict(entry)
            if e_ent > 0 and grows[False][0] is entry:
                entry_now = dict(entry, rect=_moved(grows[False], e_ent, along, sign,
                                                     a_entry, a_far))
            for o in other_rooms + [entry_now]:
                if G.has_shape(o):
                    meets = G.shared_segment_point({"rect": p_rect}, o,
                                                   min_span=1.0) is not None
                else:
                    se = G.shared_edge(p_rect, o["rect"])
                    meets = se is not None and se[3] - se[2] >= 1.0
                if not meets:
                    ok = False
                    break
            if not ok:
                continue
            if e_far > 0:
                _apply(grows[True], e_far, along, sign, a_entry, a_far)
            if e_ent > 0:
                _apply(grows[False], e_ent, along, sign, a_entry, a_far)
            gaol["rect"] = p_rect
            gaol["passage"] = True
            gaol["cells_layout"] = label
            for i, rect in enumerate(cell_rects):
                key = f"{gaol_key}_cell_{i + 1}"
                d.room(key, CELL_NAMES[i % len(CELL_NAMES)], gaol["z"], rect,
                       "cell", "none", privacy=3)
                d.door(gaol_key, key, locked=True, dc=LOCK_DC, kind="gate")
            return len(cell_rects)
    return 0


def _apply(grow, extra, along, sign, a_entry, a_far):
    """Take ``extra`` metres of run from a grow neighbour (moving its wall
    that meets the gaol)."""
    grow[0]["rect"] = _moved(grow, extra, along, sign, a_entry, a_far)


def _moved(grow, extra, along, sign, a_entry, a_far):
    """The grow neighbour's rect with ``extra`` metres of run given up."""
    nb, at_far, _slack = grow
    r = [float(v) for v in nb["rect"]]
    if along == "x":
        i_lo, i_hi = 0, 2
    else:
        i_lo, i_hi = 1, 3
    wall = a_far if at_far else a_entry
    moved = wall + sign * extra if at_far else wall - sign * extra
    if abs(r[i_lo] - wall) < G.EPS:
        r[i_lo] = moved
    else:
        r[i_hi] = moved
    return [round(v, 3) for v in r]
