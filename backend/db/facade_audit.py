"""facade_audit.py — what a keep's OUTSIDE shows, face by face and storey by storey.

NOT a probe (run_probes never picks it up): no world, no conn, no Kuzu. A
DIAGNOSTIC for the user's report (2026-09-25) on the new castle exteriors: "in
some cases the windows are too squished together, and in other cases there
are big sections of the wall where there are no windows at all — whole
floors with windows not present."

db/castle_windows_sweep.py measures the windows on the ROOMS' edges, where
they are decided. This audit measures what the settlement tier and the roof
view DRAW: each keep block's visible faces, storey band by storey band, the
openings on them and the rooms that stand behind each stretch of wall.

THE OUTSIDE AS SERVED. keep_dims.serve_keep(plan) — the one call world_api
makes for a plan keep's lot — gives the served massing (grown outlines,
`floors`, `deck`, derived blocks) and the served window list (`block`,
`face`, `off`, `fy`); keep_dims.shell gives the same pass's outlines. Nothing
is re-derived. The client's placement is MIRRORED from
game/src/render/settlementBuildings.ts (keepMassing / keepBlock /
servedWindows) and castleWindows.ts (fitWindowSpacing):

- a served window stands on its block's body face: its room-edge point
  moved out by `off`, less half the block's inset (blockInset) on a box; it
  is dropped when its head is within 0.25 of the block's body top
  (OVER_TOP), when the point 0.3 out lies inside another solid block taller
  than its sill (BURIED), within 2.2 m of the keep door below 3.8 m
  (KEEP_DOOR), or in a gate's arch (GATE_ARCH); fitWindowSpacing narrows
  neighbours whose dressed stone meets (`narrowed`);
- THE FACADE FILL (since 2026-09-25): the Keep lot's `facade_windows`
  (keep_dims.facade_windows: lights where no room behind a face decided —
  above the rooms' deck, a VOID stretch, a room with no wall along the face)
  stand ON their grown face (`off` 0, less half the inset on a box) and go
  through the same four client tests as the plan windows. They are drawn
  in their own colour and counted as openings. THE ROLLED ROWS the client
  laid on a served keep's storeys above the deck are RETIRED (the fill
  replaces them): `rolled` stays empty and every band above the deck is an
  'above' band — the old rolled-row counters print 0 for the before/after;
- the keep door: plan entrance walked out through the served massing
  (castle_grounds.keep_exterior_door), snapped to the nearest OPEN face of a
  non-round block (snapToRect, margin 1.6; a gate only its outer face,
  gateOut); a gate's arch on its outer face.

FACES: a box block's four sides (its body: the served outline less the
inset); a round tower (a served polygon `sides`, or a drum) is ONE face, its
perimeter UNROLLED from its first corner, facets marked. Faces under 3 m are
skipped. VISIBLE: sampled every 0.25 m, a sample is covered at a band when
the point 0.3 m out lies inside another block — solid or curtain `wall`, as a
box — whose body top stands over the band floor + 0.9 m (a sill). This is an
approximation: a curtain run is its boxes, and the rolled rows' own test
(0.6 out, any height) is kept apart as their drop reason.

BANDS: the block's served `floors` (storey z = grade + i, up to the next
floor or the deck), then the ladder above the deck (rolled rows on a box,
none on a gate or a round tower: ABOVE_DECK), or the whole body for a block
with no rooms (NO_ROOMS).

ROOMS BEHIND: every roofed plan room of the band's storey (open-air roles
left out) is sampled at depths 0.1..0.9 m in from the face; a sample's room
is the nearest one. D = 1.0 m (2.0 on a drum drawn round): the measured
room-edge to drawn-face distance is ~0.3 (court) or ~0.5 (outer) plus half
the inset (0.02-0.06) on a box, a polygon tower or a turned range (all
under 1.0 on the A/B castles), up to 1.9 on a drum (its rooms' polygon
inside the circle); printed per run as `D check`. Spans no room reaches are
VOID.

BLANK STRETCHES: maximal runs of a visible band with no opening (face or
visible edge, or dressed stone — castle_windows.window_stone, the wider of
round and pointed, sill pad included — to the next opening; a door or gate
arch counts as an opening). Those over 1.5 x BAY_PITCH are classified per
room behind, from the pass's own rules (castle_windows._Pass, rebuilt here
exactly as run() builds it — lines, runs, bays, pre-pier candidates — and
checked against compute_windows' count):

    NO_WINDOW     the room's kind has no windows (NO_WINDOW_ROOMS)
    TOWER         a tower room (the tower rule: <= TOWER_MAX lights, facets 60 deg apart)
    SHAPE         the room has no wall along this face (a rect room in a polygon tower, a
                  facet over a room's corner): the outside is drawn round another shape
    MODE          the room's `windows` mode does not ask for this wall (no pass edge there)
    ROOFED        the pass thinks a roofed room of the storey stands beyond the wall
    DOOR          the bays there fall in a door's (or a portal's) keep-clear
    ONE_PER_WALL  a 'centred'/'one' room: its one (two) window(s) stand elsewhere on the wall
    CLIENT_DROP   the pass placed a window there; the massing view drops it (reason kept)
    VOID          no room behind at this storey (block deeper/longer than its rooms)
    ABOVE_DECK    above the rooms' deck with no fill light (buried, a door, a plan
                  window's stone, a round tower's cap; the fill's own drop reason kept)
    NO_ROOMS      a block with no rooms at all (porch, gate or stair tower)
    FURNITURE     (R6) the room's window there stands behind a piece of furniture
    ROLLED_SKIP   the rolled grid's own 15 % hash01 skip
    OTHER:*       CORNER (bay too near the room corner), PIERS (dropped by _piers: stone
                  or pitch), GRID (no bay of the run falls on this wall), SIZE, PLAN_CLEAR
                  (a rolled light kept clear of a plan window), BURIED (rolled), PITCH

CROWDING: adjacent openings of one face band whose dressed stone leaves a
pier under 0.9 m, or under 0.6 x the narrower window's dressed width.

RHYTHM: per face, each band's windows against the band below (aligned within
0.05 m; overlapping stone but not aligned = `off`); half-bay windows; fill
lights against the plan windows' columns on the same face.

TAGGED GROUPS (R5, castle_windows.tag_groups): consecutive drawn plan windows
of a band carrying one `group` — what the outside draws as ONE composed
window — counted by size and room, bracketed on the sheets in dark green,
one bracket per group. A crowded pair inside one is classed as such.

GROUPING CANDIDATES (the user likes a great hall's tightly packed windows
from inside and wants the outside to draw such a run as ONE composed piece):
runs of consecutive drawn openings of one face band that belong to the SAME
room, are the SAME kind and stand in ADJACENT bays of one pass run (bay index
+1, same facade line and run: no skipped bay; a tower's facet lights and the
rolled lights are never grouped). Counted by length (2, 3, 4, 5+), by span
(the first opening's dressed-stone edge to the last's) and by room kind; each
crowded pair is classed as inside such a run, same room and adjacent bays but
another kind (the looser runs, also counted), same room but not bay-adjacent,
different rooms, or a fill light. The sheets bracket the candidates no tag
covers in pale green.

Run from backend/ with the MAIN checkout's venv:

    ../backend/.venv/Scripts/python.exe -m db.facade_audit --plans <dir of *_plan.json>
        [--plans <dir> ...] [--only loc_2ac3fb16,loc_14e58d5e] [--synthetic N]
        [--out <dir>] [--png] [--name loc_2ac3fb16=Nessford ...] [--arch round|pointed]

READ-ONLY on the plan directories: every output goes to --out.
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import math
import os
import sys
from collections import Counter, defaultdict

if __package__ in (None, ""):  # script mode
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from db import castle_windows as cw  # noqa: E402
from db import keep_dims as kd  # noqa: E402

# ---- MIRROR game/src/render/settlementBuildings.ts ----------------------------
STOREY_H = 3.4            # keepBlock storeyH (the ladder)
ROLLED_BAY = 3.6          # keepBlock rolled bays: floor(len / 3.6) ...
ROLLED_BAY_TOWER = 3.2    # ... 3.2 on a tower
ROLLED_HASH = 0.15        # hash01(...) < 0.15 skips a rolled light
ROLLED_WIN = ("single", 0.7, 0.9, 2.5)   # ROLLED_LIGHT through WINDOW_SIZES
ROLLED_TOP = 0.6          # line + head > bodyH - 0.6: no light on that line
LADDER_TOP = 1.5          # lines while y < bodyH - 1.5
ROLLED_BURY_OUT = 0.6     # facePoint(..., 0.6) buried
SERVED_BURY_OUT = 0.3     # servedWindows' q = p + n * 0.3
SERVED_TOP = 0.25         # floor + head > bodyTop - 0.25
DOOR_CLEAR = 2.2          # servedWindows: |p - door| < 2.2 ...
DOOR_CLEAR_Y = 3.8        # ... and floor + sill < 3.8
DOOR_W, DOOR_LIFT = 1.9, 0.9   # keepBlock's door (arch 1.9 / 0.7 tall, 0.9 up)
DOOR_MARGIN = 1.6         # snapToRect margin for a non-gate block
TOWER_LIFT = 1.2          # a tower's body is h + 1.2
FACE_N = [(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)]
KEEP_TOWER_FACETED = True
# castleWindows.ts
CW_SILL_PAD = cw.CW_SILL_PAD
CW_SILL_H = cw.CW_SILL_H

# ---- the audit ----------------------------------------------------------------
STEP = 0.25               # face sample pitch (m)
MIN_FACE = 3.0            # faces under this are skipped
MIN_BAND_VIS = 1.5        # a band with less visible wall than this is not a face-storey
D_BOX = 1.0               # rooms-behind reach from the drawn face (m)
D_CYL = 2.0               # a drum drawn round its rooms' polygon: measured up to 1.92
DEPTHS = (0.1, 0.3, 0.5, 0.7, 0.9)
DEPTHS_CYL = DEPTHS + (1.1, 1.3, 1.5, 1.7, 1.9)
VIS_SILL = 0.9            # a block covers a band when its top is over floor + this
BLANK_MIN = 1.5 * cw.BAY_PITCH
PIER_MIN = 0.9
PIER_SHARE = 0.6
ALIGN = 0.05

GRAND = cw.GREAT_ROOMS | cw.CHAPEL_ROOMS | cw.TWO_LIGHT_ROOMS | {"oratory"}
OPEN_AIR = cw.OPEN_ROLES | {"plaza"}

CAUSES = ("NO_WINDOW", "ONE_PER_WALL", "DOOR", "ROOFED", "VOID", "TOWER", "SHAPE", "MODE", "CLIENT_DROP",
          "FURNITURE", "ABOVE_DECK", "NO_ROOMS", "ROLLED_SKIP", "OTHER")
_PRIO = {"DOOR": 0, "ROOFED": 1, "CLIENT_DROP": 2, "FURNITURE": 3, "OTHER:PIERS": 4, "ONE_PER_WALL": 5,
         "OTHER:CORNER": 6, "OTHER:SIZE": 7, "OTHER:GRID": 8}


def hash01(x, z):
    """settlementBuildings.ts hash01."""
    n = math.sin(x * 12.9898 + z * 78.233) * 43758.5453
    return n - math.floor(n)


def room_class(kind):
    """The sheet's colour class of a room kind."""
    k = kind or ""
    if k in cw.NO_WINDOW_ROOMS:
        return "none"
    if k in GRAND:
        return "grand"
    if k in cw.SLIT_ROOMS:
        return "slit"
    if k in cw.SERVICE_ROOMS:
        return "service"
    return "chamber"


def compass(nx, ny):
    """Bearing of an outward normal in the plan frame (+y = N, +x = E)."""
    b = (math.degrees(math.atan2(nx, ny)) + 360.0) % 360.0
    names = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return b, names[int((b + 22.5) // 45) % 8]


# ---- the served blocks as the client draws them ------------------------------

class Block:
    """One served massing block: its drawing frame and the client's tests."""

    def __init__(self, i, b, si):
        self.i = i
        self.b = b
        self.si = si              # index in `solid` (None for a curtain wall)
        self.kind = b.get("kind")
        self.wall = self.kind == "wall"
        self.poly = bool(b.get("sides") and b["sides"] >= 3 and b.get("centre") and b.get("radius"))
        self.cyl = self.kind == "tower" and b.get("shape") == "cyl"
        self.round = self.poly or self.cyl
        self.turned = (not self.poly and b.get("yaw") is not None and bool(b.get("centre"))
                       and bool(b.get("length")) and bool(b.get("depth")))
        self.h = float(b.get("h", 0.0))
        self.top = self.h + TOWER_LIFT if self.kind == "tower" else self.h
        self.floors = b.get("floors")
        self.deck = b.get("deck")
        c = b.get("centre")
        self.cx = float(c[0]) if c else (b["x1"] + b["x2"]) / 2.0
        self.cy = float(c[1]) if c else (b["y1"] + b["y2"]) / 2.0
        self.inset = 0.04 + hash01(self.cx * 3.1, self.cy * 2.3) * 0.08   # blockInset
        if self.turned:
            psi = math.radians(float(b["yaw"]))
            self.c, self.s = math.cos(psi), math.sin(psi)
            self.ox, self.oz = 0.0, 0.0
            self.W, self.L = float(b["length"]), float(b["depth"])
        else:
            self.c, self.s = 1.0, 0.0
            self.ox, self.oz = (b["x1"] + b["x2"]) / 2.0, (b["y1"] + b["y2"]) / 2.0
            self.W, self.L = b["x2"] - b["x1"], b["y2"] - b["y1"]

    # frame
    def to_plan(self, lx, lz):
        if self.turned:
            return (self.cx + lx * self.c - lz * self.s, self.cy + lx * self.s + lz * self.c)
        return (lx, lz)

    def to_local(self, px, pz):
        if self.turned:
            dx, dz = px - self.cx, pz - self.cy
            return (dx * self.c + dz * self.s, -dx * self.s + dz * self.c)
        return (px, pz)

    def dir_plan(self, lx, lz):
        return (lx * self.c - lz * self.s, lx * self.s + lz * self.c)

    def dir_in(self, px, pz):
        """keepMassing BlockGeo.dirIn: a plan direction in the block frame."""
        return (px * self.c + pz * self.s, -px * self.s + pz * self.c)

    def inside(self, x, y):
        """keepMassing `inside` (a curtain wall: its box)."""
        b = self.b
        if self.poly:
            n = int(b["sides"])
            a = float(b["radius"]) * math.cos(math.pi / n)
            rot = math.radians(float(b.get("rot") or 0.0))
            dx, dz = x - self.cx, y - self.cy
            for k in range(n):
                th = rot + math.pi / n + 2 * math.pi * k / n
                if dx * math.cos(th) + dz * math.sin(th) >= a:
                    return False
            return True
        if self.cyl:
            r = min(b["x2"] - b["x1"], b["y2"] - b["y1"]) / 2.0
            return math.hypot(x - (b["x1"] + b["x2"]) / 2.0, y - (b["y1"] + b["y2"]) / 2.0) < r
        if self.turned:
            u, v = self.to_local(x, y)
            return abs(u) < self.W / 2 and abs(v) < self.L / 2
        return b["x1"] < x < b["x2"] and b["y1"] < y < b["y2"]


def face_point(k, lcx, lcz, W, L, along, out=0.0):
    """settlementBuildings.ts facePoint (frame-local)."""
    nx, nz = FACE_N[k]
    off = (W / 2 if k < 2 else L / 2) + out
    return (lcx + nx * off, lcz + along) if k < 2 else (lcx + along, lcz + nz * off)


def face_len(k, W, L):
    return L if k < 2 else W


class Face:
    """A drawn face, unrolled: facets [(ax, ay, tx, ty, nx, ny, len, s_off)]
    in the plan frame, s running along t = (-ny, nx) — left to right as seen
    from outside."""

    def __init__(self, blk, k, facets, label):
        self.blk = blk
        self.k = k
        self.facets = facets
        self.len = sum(f[6] for f in facets)
        self.label = label
        self.round = blk.round

    def facet_at(self, s):
        for f in self.facets:
            if s <= f[7] + f[6] + 1e-9:
                return f
        return self.facets[-1]

    def point(self, s):
        f = self.facet_at(s)
        u = s - f[7]
        return f[0] + f[2] * u, f[1] + f[3] * u, f[4], f[5]

    def project(self, x, y, nx=None, ny=None, tol_along=0.15):
        """(s, distance out of the face) of a plan point, on the facet whose
        normal matches (nx, ny) and whose span holds it; None if none."""
        best = None
        for f in self.facets:
            if nx is not None and f[4] * nx + f[5] * ny < 0.9:
                continue
            u = (x - f[0]) * f[2] + (y - f[1]) * f[3]
            if u < -tol_along or u > f[6] + tol_along:
                continue
            d = (x - f[0]) * f[4] + (y - f[1]) * f[5]
            if best is None or abs(d) < abs(best[1]):
                best = (f[7] + min(max(u, 0.0), f[6]), d)
        return best


def block_faces(blk):
    """The block's drawn faces (see the module docstring)."""
    b = blk.b
    if blk.poly or blk.cyl:
        if blk.poly:
            n = int(b["sides"])
            R = float(b["radius"])
            rot = math.radians(float(b.get("rot") or 0.0))
            label = f"{n}-gon"
        else:
            n = 24
            r = ((b["x2"] - b["x1"]) + (b["y2"] - b["y1"])) / 4.0   # drumTower d / 2
            R = r / math.cos(math.pi / n)
            rot = 0.0
            label = "drum"
        pts = [(blk.cx + R * math.cos(rot + 2 * math.pi * k / n), blk.cy + R * math.sin(rot + 2 * math.pi * k / n))
               for k in range(n)]
        facets, s = [], 0.0
        for k in range(n):
            (ax, ay), (bx, by) = pts[k], pts[(k + 1) % n]
            ln = math.hypot(bx - ax, by - ay)
            tx, ty = (bx - ax) / ln, (by - ay) / ln
            facets.append((ax, ay, tx, ty, ty, -tx, ln, s))
            s += ln
        return [Face(blk, 0, facets, label)]
    W, L = blk.W - blk.inset, blk.L - blk.inset
    out = []
    for k in range(4):
        ln = face_len(k, W, L)
        sign = 1.0 if k in (0, 3) else -1.0
        ax, ay = blk.to_plan(*face_point(k, blk.ox, blk.oz, W, L, -sign * ln / 2))
        nx, ny = blk.dir_plan(*FACE_N[k])
        tx, ty = -ny, nx
        out.append(Face(blk, k, [(ax, ay, tx, ty, nx, ny, ln, 0.0)], "box"))
    return out


def s_of_along(k, ln, along):
    return (1.0 if k in (0, 3) else -1.0) * along + ln / 2


# ---- castleWindows.ts mirrors -------------------------------------------------

def stone(kind, w, sill, head, lights=None, arch=None):
    """(half-width incl. the sill pad, top) of a window's dressed stone:
    castle_windows.window_stone (the wider of round and pointed) or, with an
    arch, window_stone_arch."""
    if arch is None:
        return cw.window_stone(kind, w, sill, head, lights)
    return cw.window_stone_arch(kind, w, sill, head, lights if lights is not None else cw.LIGHTS.get(kind, 1), arch)


def fit_window_spacing(items, arch):
    """castleWindows.ts fitWindowSpacing: items [(x, y, nx, ny, fy, win[,
    group])], win {kind, w, sill, head, lights}; two of one group (a 7th
    element, not None) are never narrowed against each other (one piece,
    addGroup). Returns the widths after narrowing."""
    GAP = cw.STONE_GAP
    lays = [stone(it[5]["kind"], it[5]["w"], it[5]["sill"], it[5]["head"], it[5]["lights"], arch) for it in items]
    halves = [lay[0] for lay in lays]
    allow = [math.inf] * len(items)

    def rect(it, h):
        # castle_windows.stone_rect is fitWindowSpacing's rect (half + GAP / 2)
        return cw.stone_rect(it[0], it[1], it[2], it[3], h)

    for i in range(len(items)):
        a = items[i]
        for j in range(i + 1, len(items)):
            b = items[j]
            if len(a) > 6 and len(b) > 6 and a[6] and a[6] == b[6]:
                continue
            if math.hypot(b[0] - a[0], b[1] - a[1]) > halves[i] + halves[j] + 1.5:
                continue
            a0, a1 = a[4] + a[5]["sill"] - CW_SILL_H, a[4] + lays[i][1]
            b0, b1 = b[4] + b[5]["sill"] - CW_SILL_H, b[4] + lays[j][1]
            if a1 <= b0 or b1 <= a0:
                continue
            if not cw._rects_meet(rect(a, halves[i]), rect(b, halves[j])):
                continue
            lo, hi = 0.1, max(halves[i], halves[j])
            for _ in range(20):
                mid = (lo + hi) / 2
                if cw._rects_meet(rect(a, min(halves[i], mid)), rect(b, min(halves[j], mid))):
                    hi = mid
                else:
                    lo = mid
            allow[i] = min(allow[i], lo)
            allow[j] = min(allow[j], lo)
    out = []
    for i, it in enumerate(items):
        win = it[5]
        if halves[i] <= allow[i]:
            out.append(win["w"])
            continue
        lo, hi = 0.1, win["w"]
        for _ in range(18):
            mid = (lo + hi) / 2
            if stone(win["kind"], mid, win["sill"], win["head"], win["lights"], arch)[0] <= allow[i]:
                lo = mid
            else:
                hi = mid
        out.append(lo)
    return out


# ---- the pass, rebuilt ------------------------------------------------------------

class PassState:
    """castle_windows._Pass with run()'s lines, runs, bays, the pre-pier
    candidates of every room and the windows the furniture hid (R6) — built
    by the pass's own stages (prepare, candidates, run), checked against
    compute_windows' count."""

    def __init__(self, plan, dims, final):
        with contextlib.redirect_stdout(io.StringIO()):
            P = cw._Pass(plan, dims)
            again = P.run()                 # prepare() + candidates + piers + R6 + groups
            cands = P.candidates()          # the pre-pier candidates, afresh
        self.P = P
        self.rooms = P.rooms
        self.edges, self.by_room, self.towers, self.lines = P.edges_, P.by_room, P.towers, P.lines
        pre = {}
        for w in cands:
            pre.setdefault(w["room_index"], []).append(w)
        self.pre = pre
        self.furn = {}
        for w, nm in P.furniture_dropped:
            self.furn.setdefault(w["room_index"], []).append((w["x"], w["y"], nm))
        self.check = (len(again), len(final))
        self.final_at = {}
        for wi, w in enumerate(final):
            self.final_at.setdefault(w["room_index"], []).append((w["x"], w["y"], wi))

    def furn_at(self, ri, x, y):
        return any(abs(fx - x) < 0.06 and abs(fy - y) < 0.06 for fx, fy, _n in self.furn.get(ri, ()))

    def pre_at(self, ri, x, y):
        return any(abs(w["x"] - x) < 0.06 and abs(w["y"] - y) < 0.06 for w in self.pre.get(ri, ()))

    def final_idx(self, ri, x, y):
        for fx, fy, wi in self.final_at.get(ri, ()):
            if abs(fx - x) < 0.06 and abs(fy - y) < 0.06:
                return wi
        return None


# ---- one castle ---------------------------------------------------------------------

class Castle:
    def __init__(self, label, plan, idx=0, entrance=None, arch="round", served_gate=True):
        from db.castle_grammar import geometry as geo

        self.label = label
        self.plan = plan
        self.idx = idx
        self.arch = arch
        self.served_gate = served_gate
        sv = kd.serve_keep(plan)
        if sv is None:
            raise ValueError("no massing: the client draws a plain keep")
        self.sv = sv
        self.dims = sv["dims"]
        self.massing = sv["massing"]
        # (FW9) THE ONE LIST as served (db/window_list.py: culled, spaced,
        # grouped), index for index with the plan's: one it left out, or
        # drew inside only, stands faceless here
        one = {w["id"]: w for w in sv["windows"] if not w.get("fill") and not w.get("interior_only")}
        self.win = [one.get(f"p{i}") or {**w, "off": None} for i, w in enumerate(sv["served_plan"])]
        self.pwin = sv["plan_windows"]
        with contextlib.redirect_stdout(io.StringIO()):
            _served, self.info = kd.shell(plan, self.dims)
        self.level_y, self.grade = self.info["level_y"], self.info["grade"]
        self.blocks = []
        si = 0
        for i, b in enumerate(self.massing):
            if b.get("kind") == "wall":
                self.blocks.append(Block(i, b, None))
            else:
                self.blocks.append(Block(i, b, si))
                si += 1
        self.solid = [bl for bl in self.blocks if not bl.wall]
        self.rooms = plan.get("rooms") or []
        self.shapes = {}
        for ri, r in enumerate(self.rooms):
            try:
                self.shapes[ri] = geo.shape_of(r)
            except Exception:
                continue
        self.courts = []
        for c in plan.get("courts") or []:
            try:
                self.courts.append(geo.court_shape(c))
            except Exception:
                continue
        self.courts += [self.shapes[ri] for ri, r in enumerate(self.rooms)
                        if ri in self.shapes and (r.get("kind") or "") in cw.COURT_ROLES]
        self.region = cw.defended_region(plan) if cw.is_walled(plan) else None
        self.ps = PassState(plan, self.dims, self.pwin)
        ent = entrance if entrance is not None else (
            [plan["entrance"]["x"], plan["entrance"]["y"]] if (plan.get("entrance") or {}).get("x") is not None else None)
        self.entrance = ent
        self._door()
        self._fit()
        self._place()
        self._fill()

    # ---- the keep door and the gate arches (keepMassing) ----
    def _buried_except(self, blk, x, y):
        return any(o is not blk and o.inside(x, y) for o in self.solid)

    def _face_open(self, blk, k, along=0.0):
        q = blk.to_plan(*face_point(k, blk.ox, blk.oz, blk.W, blk.L, along, 0.6))
        return not self._buried_except(blk, *q)

    def _gate_out(self, blk):
        opn = [self._face_open(blk, k) for k in range(4)]
        for k in range(4):
            if not opn[k] and opn[k ^ 1]:
                return k ^ 1
        # keepMassing's mx, mz: the mean of the solid blocks' centres (centreOf)
        mx = sum(o.cx for o in self.solid) / max(1, len(self.solid))
        my = sum(o.cy for o in self.solid) / max(1, len(self.solid))
        lx, lz = blk.dir_in(blk.cx - mx, blk.cy - my)
        ln = math.hypot(lx, lz) or 1.0
        d = (lx / ln, lz / ln)
        any_open = any(opn)
        best, score = 0, -math.inf
        for k in range(4):
            if any_open and not opn[k]:
                continue
            sc = FACE_N[k][0] * d[0] + FACE_N[k][1] * d[1]
            if sc > score:
                score, best = sc, k
        return best

    def _door(self):
        from db.castle_grounds import keep_exterior_door
        self.door_block, self.door_at, self.door_p = None, None, None
        self.gate_face = {}
        for blk in self.solid:
            if blk.kind == "gate" and not blk.round:
                self.gate_face[blk.i] = self._gate_out(blk)
        dp = None
        if self.entrance is not None:
            out = keep_exterior_door(self.entrance, self.massing)
            dp = out if out is not None else tuple(self.entrance)
        if dp is not None:
            best = math.inf
            for blk in self.solid:
                if blk.round:
                    continue
                allow = [self.gate_face[blk.i]] if blk.kind == "gate" else [0, 1, 2, 3]
                margin = max(blk.W, blk.L) if blk.kind == "gate" else DOOR_MARGIN
                px, pz = blk.to_local(*dp)
                dx, dz = px - blk.ox, pz - blk.oz
                for k in range(4):
                    ln = face_len(k, blk.W, blk.L)
                    nx, nz = FACE_N[k]
                    off = blk.W / 2 if k < 2 else blk.L / 2
                    along_raw = dz if k < 2 else dx
                    across = dx * nx if k < 2 else dz * nz
                    lim = max(0.0, ln / 2 - margin)
                    along = max(-lim, min(lim, along_raw))
                    if k not in allow or not self._face_open(blk, k, along):
                        continue
                    dist = math.hypot(across - off, along_raw - along) + (2 if across < off - 0.5 else 0)
                    if dist < best:
                        best = dist
                        self.door_block, self.door_at = blk, (k, along)
        if self.door_block is not None:
            blk = self.door_block
            k, along = self.door_at
            self.door_p = blk.to_plan(*face_point(k, blk.ox, blk.oz, blk.W - blk.inset, blk.L - blk.inset, along))
        # the gate arches (keepMassing `arches`)
        self.arches = {}
        for blk in self.solid:
            if blk.kind != "gate" or blk.round:
                continue
            k = self.gate_face[blk.i]
            W, L = blk.W - blk.inset, blk.L - blk.inset
            along = self.door_at[1] if (self.door_block is blk and self.door_at[0] == k) else 0.0
            ax, az = blk.to_plan(*face_point(k, blk.ox, blk.oz, W, L, along))
            nx, nz = blk.dir_plan(*FACE_N[k])
            aw = min(3.4, face_len(k, W, L) * 0.62)
            self.arches[blk.i] = {"px": ax, "pz": az, "nx": nx, "nz": nz, "half": aw / 2, "k": k, "along": along,
                                  "aw": aw, "top": min(blk.h * 0.62, aw / 0.72),
                                  "ah": min(blk.top * 0.62, aw / 0.72)}

    # ---- fitWindowSpacing over the served list ----
    def _fit(self):
        # (G8) the served widths as served: the one list spaced them once
        # (its groups and culls known); never re-fitted here
        from db.window_list import face_xy
        self.fit_w = [float(w["w"]) for w in self.win]
        # clearOfPlan's list: each served window on its grown face
        self.plan_clear = []
        for wi, w in enumerate(self.win):
            if w.get("off") is None:
                continue
            half, top = stone(w["kind"], self.fit_w[wi], w["sill"], w["head"], w.get("lights"), self.arch)
            fy = w.get("fy") or 0.0
            self.plan_clear.append(face_xy(w) + (half - CW_SILL_PAD, fy + w["sill"] - 0.1, fy + top))

    def _on_face(self, w, blk):
        """(G8) (nx, ny, px, py): a served window's normal (its snap's face
        normal `fnx` where it has one) and its point on its block's body face
        (window_list face_xy, less half the inset on a box)."""
        from db.window_list import face_xy
        nl = math.hypot(w["nx"], w["ny"]) or 1.0
        nx, ny = (w["fnx"], w["fny"]) if w.get("fnx") is not None else (w["nx"] / nl, w["ny"] / nl)
        fx, fy = face_xy(w)
        ins = 0.0 if blk.round else blk.inset / 2
        return nx, ny, fx - nx * ins, fy - ny * ins

    def _clear_of_plan(self, x, y, y0, y1, half):
        return not any(math.hypot(px - x, py - y) < ph + half + 0.3 and py1 > y0 and py0 < y1
                       for px, py, ph, py0, py1 in self.plan_clear)

    # ---- the served windows placed as servedWindows places them ----
    def _place(self):
        self.placed = []    # dicts: wi, blk, x, y, nx, ny, fy, kind, w, sill, head, status
        self.no_face = 0
        blk_of = {bl.i: bl for bl in self.blocks}
        offs = []
        for wi, w in enumerate(self.win):
            pw = self.pwin[wi]
            rec = {"wi": wi, "pw": pw, "kind": cw.normalize_kind(w["kind"]), "w": self.fit_w[wi], "w0": w["w"],
                   "sill": w["sill"], "head": w["head"], "fy": w.get("fy") or 0.0, "z": w["z"],
                   "lights": w.get("lights") or 1, "room": pw["room_index"], "rolled": False}
            if w.get("off") is None or w.get("block") is None:
                rec["status"] = "NO_FACE"
                self.no_face += 1
                self.placed.append(rec)
                continue
            blk = blk_of.get(w["block"])
            if blk is None or blk.wall:
                rec["status"] = "NO_FACE"
                self.placed.append(rec)
                continue
            nx, ny, px, py = self._on_face(w, blk)
            out = w["off"] - (0.0 if blk.round else blk.inset / 2)
            offs.append(out)
            rec.update({"blk": blk, "x": px, "y": py, "nx": nx, "ny": ny, "d_edge": out})
            rec["status"] = self._client_status(blk, rec, px, py, nx, ny)
            self.placed.append(rec)
        self.d_edge = offs

    def _client_status(self, blk, rec, px, py, nx, ny):
        """servedWindows' tests on a window put on its face: 'drawn', or why
        it is left out (OVER_TOP, BURIED, KEEP_DOOR, GATE_ARCH)."""
        floor = rec["fy"]
        if floor + rec["head"] > blk.top - SERVED_TOP:
            return "OVER_TOP"
        qx, qy = px + nx * SERVED_BURY_OUT, py + ny * SERVED_BURY_OUT
        if any(o is not blk and o.inside(qx, qy) and o.top > floor + rec["sill"] for o in self.solid):
            return "BURIED"
        if (self.door_p is not None and math.hypot(px - self.door_p[0], py - self.door_p[1]) < DOOR_CLEAR
                and floor + rec["sill"] < DOOR_CLEAR_Y):
            return "KEEP_DOOR"
        a = self.arches.get(blk.i)
        if a is not None:
            outer = stone(rec["kind"], rec["w"], rec["sill"], rec["head"], rec["lights"], self.arch)[0] - CW_SILL_PAD
            if (nx * a["nx"] + ny * a["nz"] > 0.9
                    and abs((px - a["px"]) * -a["nz"] + (py - a["pz"]) * a["nx"]) < a["half"] + outer + 0.3
                    and floor + rec["sill"] < a["top"] + 0.3):
                return "GATE_ARCH"
        return "drawn"

    # ---- the facade fill (keep_dims.facade_windows), placed as servedWindows places it ----
    def _fill(self):
        """The Keep lot's `facade_windows` on their faces (off 0: on the
        grown face, less half the block's inset on a box), through the same
        client tests as the plan windows. The served keep's ROLLED rows are
        retired (the fill replaces them): `rolled` stays empty, and every
        band above the deck is an 'above' band."""
        self.rolled = []
        self.ladders = {}
        self.filled = []
        blk_of = {bl.i: bl for bl in self.blocks}
        for w in [w for w in self.sv["windows"] if w.get("fill")]:
            rec = {"pw": w, "kind": w["kind"], "w": w["w"], "w0": w["w"], "sill": w["sill"], "head": w["head"],
                   "fy": w.get("fy") or 0.0, "z": w["z"], "lights": w.get("lights") or 1,
                   # (G8) a fill light on a room's wall is that room's (FW3)
                   "room": next((i for i, r in enumerate(self.rooms) if w.get("room") and r.get("key") == w["room"]), None),
                   "rolled": False, "fill": True, "why": w.get("fill_why")}
            blk = blk_of.get(w.get("block"))
            if blk is None or blk.wall:
                rec["status"] = "NO_FACE"
                self.filled.append(rec)
                continue
            nx, ny, px, py = self._on_face(w, blk)
            rec.update({"blk": blk, "x": px, "y": py, "nx": nx, "ny": ny})
            rec["status"] = self._client_status(blk, rec, px, py, nx, ny)
            self.filled.append(rec)

# ---- the audit of one castle ---------------------------------------------------------

def _bay_adjacent(a, b):
    """Two drawn plan windows of one room in adjacent bays of one pass run."""
    if a["rolled"] or b["rolled"] or a.get("fill") or b.get("fill") or a["room"] != b["room"]:
        return False
    pa, pb = a["pw"], b["pw"]
    if pa.get("bay") is None or pb.get("bay") is None or pa.get("tower") or pb.get("tower"):
        return False
    if pa.get("line") != pb.get("line") or pa.get("run") != pb.get("run"):
        return False
    return abs(abs(float(pb["bay"]) - float(pa["bay"])) - 1.0) < 1e-6


def group_runs(wins, same_kind=True):
    """Runs (lists, >= 2) of consecutive windows (by s) that are bay-adjacent
    in one room - and, with `same_kind`, of one kind."""
    out, cur = [], []
    for w in wins:
        if cur and _bay_adjacent(cur[-1], w) and (not same_kind or cur[-1]["kind"] == w["kind"]):
            cur.append(w)
            continue
        if len(cur) >= 2:
            out.append(cur)
        cur = [w]
    if len(cur) >= 2:
        out.append(cur)
    return out


def crowd_class(a, b):
    """Where a crowded pair stands against the grouping runs."""
    if a["rolled"] or b["rolled"]:
        return "a rolled light"
    if a.get("fill") or b.get("fill"):
        return "a fill light"
    if a["pw"].get("group") and a["pw"].get("group") == b["pw"].get("group"):
        return "inside a tagged group (drawn as one piece)"
    if _bay_adjacent(a, b):
        if a["kind"] == b["kind"]:
            return "inside a run (same room, kind, adjacent bays)"
        return "same room, adjacent bays, other kind"
    if a["room"] == b["room"]:
        return "same room, not bay-adjacent"
    return "different rooms"


def _run_span(run):
    return (run[-1]["s"] + run[-1]["half"]) - (run[0]["s"] - run[0]["half"])


def tagged_groups(wins):
    """The R5 groups (castle_windows.tag_groups' `group` tag) among a band's
    drawn plan windows, in order: [[window, ...]] of two or more — what the
    outside draws as ONE composed window."""
    out, cur = [], []
    for w in wins:
        g = None if (w["rolled"] or w.get("fill")) else w["pw"].get("group")
        if cur and g is not None and cur[-1]["pw"].get("group") == g:
            cur.append(w)
            continue
        if len(cur) >= 2:
            out.append(cur)
        cur = [w] if g is not None else []
    if len(cur) >= 2:
        out.append(cur)
    return out


def _runs(mask):
    """[(j0, j1)] of the True runs of a boolean list (j1 inclusive)."""
    out, j0 = [], None
    for j, m in enumerate(mask):
        if m and j0 is None:
            j0 = j
        elif not m and j0 is not None:
            out.append((j0, j - 1))
            j0 = None
    if j0 is not None:
        out.append((j0, len(mask) - 1))
    return out


def _subtract(seg, ivs):
    """seg (a, b) minus the union of ivs: [(a, b)]."""
    a, b = seg
    out = []
    cur = a
    for lo, hi in sorted(ivs):
        if hi <= cur:
            continue
        if lo >= b:
            break
        if lo > cur:
            out.append((cur, min(lo, b)))
        cur = max(cur, hi)
        if cur >= b:
            break
    if cur < b:
        out.append((cur, b))
    return out


class Audit:
    def __init__(self, castle):
        import shapely
        self.c = castle
        c = castle
        self.faces = []
        room_by_z = defaultdict(list)
        for ri, r in enumerate(c.rooms):
            if ri not in c.shapes or (r.get("kind") or "") in OPEN_AIR:
                continue
            room_by_z[r.get("z", 0)].append(ri)
        self.room_by_z = room_by_z
        occluders = c.blocks
        self.hidden_faces = 0
        for blk in c.solid:
            for face in block_faces(blk):
                if face.len < MIN_FACE:
                    continue
                f = self._face(face, occluders, shapely)
                if max(bd["vis_len"] for bd in f["bands"]) < MIN_BAND_VIS:
                    self.hidden_faces += 1      # built against other blocks at every height
                    continue
                self.faces.append(f)
        self.faces.sort(key=lambda f: -f["len"])

    # ---- per face ----
    def _face(self, face, occluders, shapely):
        c = self.c
        blk = face.blk
        n = max(1, int(math.ceil(face.len / STEP)))
        ss = (np.arange(n) + 0.5) * (face.len / n)
        step = face.len / n
        pts = [face.point(float(s)) for s in ss]
        px = np.array([p[0] for p in pts])
        py = np.array([p[1] for p in pts])
        pnx = np.array([p[2] for p in pts])
        pny = np.array([p[3] for p in pts])
        # coverage: the tallest other block over each sample (0.3 out)
        qx, qy = px + pnx * SERVED_BURY_OUT, py + pny * SERVED_BURY_OUT
        cover = np.zeros(n)
        cover_by = [None] * n
        for o in occluders:
            if o is blk:
                continue
            for j in range(n):
                if o.top > cover[j] and o.inside(float(qx[j]), float(qy[j])):
                    cover[j] = o.top
                    cover_by[j] = o.i
        # side: field / court / ward, probed 1.5 m out
        from shapely.geometry import Point
        sides = Counter()
        for j in range(0, n, max(1, n // 12)):
            if cover[j] > 0:
                continue
            p = Point(float(px[j] + pnx[j] * 1.5), float(py[j] + pny[j] * 1.5))
            if any(ct.contains(p) for ct in c.courts):
                sides["court"] += 1
            elif c.region is not None and c.region.contains(p):
                sides["ward"] += 1
            else:
                sides["field"] += 1
        side = sides.most_common(1)[0][0] if sides else "covered"
        # the bands
        bands = []
        top = blk.top
        if blk.floors:
            fl = [float(v) for v in blk.floors]
            for i, fy in enumerate(fl):
                y1 = fl[i + 1] if i + 1 < len(fl) else (float(blk.deck) if blk.deck is not None else top)
                if fy >= top - 0.5:
                    continue
                bands.append({"kind": "plan", "z": c.grade + i, "y0": fy, "y1": min(y1, top), "label": f"z{c.grade + i}"})
            ladder = c.ladders.get(blk.i)
            if ladder is None and blk.deck is not None:
                ladder, y = [], float(blk.deck)
                while y < top - LADDER_TOP:
                    ladder.append((y, False))
                    y += STOREY_H
            for li, (ln, has) in enumerate(ladder or []):
                rolls = has and not blk.round and blk.kind != "gate"
                bands.append({"kind": "rolled" if rolls else "above", "z": None, "y0": ln,
                              "y1": min(ln + STOREY_H, top), "label": f"R{li}" if rolls else f"A{li}"})
        else:
            bands.append({"kind": "noroom", "z": None, "y0": 0.0, "y1": top, "label": "--"})
        D = D_CYL if (blk.cyl and not blk.poly) else D_BOX
        depths = DEPTHS_CYL if D == D_CYL else DEPTHS
        for bd in bands:
            vis = cover <= bd["y0"] + VIS_SILL
            bd["vis"] = vis
            bd["vis_len"] = float(vis.sum() * step)
            bd["owner"] = [None] * n
            if bd["kind"] == "plan":
                cand = self.room_by_z.get(bd["z"], [])
                if cand:
                    xs, ys = [], []
                    for d in depths:
                        xs.append(px - pnx * d)
                        ys.append(py - pny * d)
                    X = np.concatenate(xs)
                    Y = np.concatenate(ys)
                    x0, x1_, y0_, y1_ = X.min(), X.max(), Y.min(), Y.max()
                    best_depth = np.full(n, 99)
                    owner = [None] * n
                    for ri in cand:
                        shp = c.shapes[ri]
                        bx0, by0, bx1, by1 = shp.bounds
                        if bx1 < x0 or bx0 > x1_ or by1 < y0_ or by0 > y1_:
                            continue
                        hit = shapely.contains_xy(shp, X, Y).reshape(len(depths), n)
                        for di in range(len(depths)):
                            m = hit[di] & (best_depth > di)
                            if m.any():
                                for j in np.nonzero(m)[0]:
                                    owner[j] = ri
                                best_depth[m] = di
                    bd["owner"] = owner
        # the openings on this face
        opens = []
        for rec in c.placed:
            if rec.get("blk") is not blk:
                continue
            pr = face.project(rec["x"], rec["y"], rec["nx"], rec["ny"])
            if pr is None:
                rec.setdefault("face_miss", True)
                continue
            opens.append({**rec, "s": pr[0]})
        for rec in c.rolled:
            if rec["blk"] is not blk or rec["k"] != face.k:
                continue
            opens.append(dict(rec))
        for rec in c.filled:
            if rec.get("blk") is not blk:
                continue
            pr = face.project(rec["x"], rec["y"], rec["nx"], rec["ny"])
            if pr is None:
                continue
            opens.append({**rec, "s": pr[0]})
        for o in opens:
            o["half"] = stone(o["kind"], o["w"], o["sill"], o["head"], o["lights"])[0]
            o["band"] = None
            for bi, bd in enumerate(bands):
                if o["rolled"] and bd["kind"] == "rolled" and abs(bd["y0"] - o["fy"]) < 1e-6:
                    o["band"] = bi
                    break
                # (a fill light above the deck: its band by its floor — the
                # ladder's sums and the fill's rounded floors differ in the
                # last bits)
                if o.get("fill") and bd["kind"] != "plan" and abs(bd["y0"] - o["fy"]) < 1e-3:
                    o["band"] = bi
                    break
                if not o["rolled"] and bd["kind"] == "plan" and bd["z"] == o["z"]:
                    o["band"] = bi
                    break
            if o["band"] is None:
                for bi, bd in enumerate(bands):
                    if bd["y0"] - 1e-3 <= o["fy"] < bd["y1"] - 1e-3:
                        o["band"] = bi
                        break
        # doors: the keep door, a gate's arch, the plan doors on the face
        doors = []
        if c.door_block is blk and not blk.round and blk.kind != "gate":
            k, along = c.door_at
            if k == face.k:
                ln = face_len(k, blk.W - blk.inset, blk.L - blk.inset)
                doors.append({"kind": "keep_door", "s": s_of_along(k, ln, along), "half": DOOR_W / 2 + 0.3,
                              "w": DOOR_W, "y0": DOOR_LIFT, "y1": DOOR_LIFT + DOOR_W / 0.7, "drawn": True})
        a = c.arches.get(blk.i)
        if a is not None and a["k"] == face.k:
            ln = face_len(a["k"], blk.W - blk.inset, blk.L - blk.inset)
            doors.append({"kind": "gate_arch", "s": s_of_along(a["k"], ln, a["along"]), "half": a["aw"] / 2 + 0.45,
                          "w": a["aw"], "y0": 0.02, "y1": 0.02 + a["ah"], "drawn": True})
        from db.castle_grammar import doors as _doors
        room_z = {r.get("key"): r.get("z", 0) for r in c.rooms}
        pdoors = list(c.plan.get("doors") or [])
        ent = c.plan.get("entrance") or {}
        if "x" in ent:
            pdoors.append({"x": ent["x"], "y": ent["y"], "kind": ent.get("kind", "portal"), "a": ent.get("room"),
                           "b": None, "entrance": True})
        for dd in pdoors:
            try:
                x, y = float(dd["x"]), float(dd["y"])
            except (KeyError, TypeError, ValueError):
                continue
            pr = face.project(x, y)
            if pr is None or pr[1] > 0.2 or pr[1] < -(D + 0.1):
                continue
            zs = {room_z.get(dd.get("a")), room_z.get(dd.get("b"))} - {None}
            kind = dd.get("kind") or "normal"
            hw = _doors.half_w(kind)
            for z in zs:
                bdi = next((i for i, bd in enumerate(bands) if bd["kind"] == "plan" and bd["z"] == z), None)
                if bdi is None:
                    continue
                y0 = bands[bdi]["y0"]
                doors.append({"kind": "plan_" + kind, "s": pr[0], "half": hw, "w": 2 * hw, "y0": y0,
                              "y1": y0 + _doors.JAMB_H.get(kind, 2.34), "drawn": False, "band": bdi,
                              "clear_r": _doors.clear_r(kind)})
        f = {"face": face, "blk": blk, "len": face.len, "n": n, "ss": ss, "step": step, "cover": cover,
             "cover_by": cover_by, "side": side, "bands": bands, "opens": opens, "doors": doors, "D": D,
             "px": px, "py": py, "pnx": pnx, "pny": pny}
        self._analyse(f)
        return f

    # ---- blanks, crowding and rhythm on one face ----
    def _analyse(self, f):
        bands = f["bands"]
        n, step = f["n"], f["step"]
        f["blanks"], f["crowd"], f["groups"], f["groups_loose"], f["tagged"] = [], [], [], [], []
        for bi, bd in enumerate(bands):
            wins = sorted((o for o in f["opens"] if o["band"] == bi and o["status"] == "drawn"), key=lambda o: o["s"])
            bd["wins"] = wins
            bd["n_open"] = len(wins)
            # the rooms-behind spans
            spans = []
            owner = bd["owner"]
            j0 = 0
            for j in range(1, n + 1):
                if j == n or owner[j] != owner[j0]:
                    spans.append((j0 * step, min(f["len"], j * step), owner[j0]))
                    j0 = j
            bd["spans"] = spans
            vis_segs = [(j0 * step, min(f["len"], (j1 + 1) * step)) for j0, j1 in _runs(list(bd["vis"]))]
            bd["vis_segs"] = vis_segs
            bd["roomed_len"] = float(sum(step for j in range(n) if bd["vis"][j] and owner[j] is not None))
            # openings as stone intervals (+ doors reaching the band)
            ivs = [(o["s"] - o["half"], o["s"] + o["half"]) for o in wins]
            for d in f["doors"]:
                if d["drawn"] and d["y0"] < bd["y1"] and d["y1"] > bd["y0"]:
                    ivs.append((d["s"] - d["half"], d["s"] + d["half"]))
            for seg in vis_segs:
                for u0, u1 in _subtract(seg, ivs):
                    if u1 - u0 > BLANK_MIN:
                        f["blanks"].append({"band": bi, "u0": u0, "u1": u1, "len": u1 - u0,
                                            "parts": self._classify(f, bd, bi, u0, u1)})
            # the R5 groups as tagged (one piece each), then the candidates
            for run in tagged_groups(wins):
                f["tagged"].append({"band": bi, "wins": run, "n": len(run), "span": _run_span(run),
                                    "room": self.c.rooms[run[0]["room"]].get("kind") or "?",
                                    "kind": "/".join(sorted({w["kind"] for w in run}))})
            for strict, key in ((True, "groups"), (False, "groups_loose")):
                for run in group_runs(wins, same_kind=strict):
                    kinds = run[0]["kind"] if strict else "/".join(sorted({w["kind"] for w in run}))
                    f[key].append({"band": bi, "wins": run, "n": len(run), "span": _run_span(run),
                                   "room": self.c.rooms[run[0]["room"]].get("kind") or "?", "kind": kinds})
            # crowding
            for a, b in zip(wins, wins[1:]):
                # (one over the other in a tall band — a roomless block's
                # fill storeys — is no crowding)
                if a["fy"] + a["head"] <= b["fy"] + b["sill"] or b["fy"] + b["head"] <= a["fy"] + a["sill"]:
                    continue
                pier = (b["s"] - b["half"]) - (a["s"] + a["half"])
                narrow = min(2 * a["half"], 2 * b["half"])
                if pier < PIER_MIN or pier < PIER_SHARE * narrow:
                    ka = a["kind"] + ("(R)" if a["rolled"] else "(F)" if a.get("fill") else "")
                    kb = b["kind"] + ("(R)" if b["rolled"] else "(F)" if b.get("fill") else "")
                    f["crowd"].append({"band": bi, "a": a, "b": b, "pier": pier,
                                       "pair": " + ".join(sorted((ka, kb))),
                                       "rooms": (self._room_kind(a), self._room_kind(b)),
                                       "group": crowd_class(a, b)})
        # rhythm
        order = sorted(range(len(bands)), key=lambda i: bands[i]["y0"])
        rh = Counter()
        for lo_i, hi_i in zip(order, order[1:]):
            lo, hi = bands[lo_i]["wins"], bands[hi_i]["wins"]
            if not lo or not hi:
                continue
            for w in hi:
                best = min(lo, key=lambda o: abs(o["s"] - w["s"]))
                ds = abs(best["s"] - w["s"])
                tag = "rolled" if w["rolled"] else "fill" if w.get("fill") else "plan"
                if ds < ALIGN:
                    rh[f"{tag}_aligned"] += 1
                elif ds < best["half"] + w["half"]:
                    rh[f"{tag}_off"] += 1
                else:
                    rh[f"{tag}_clear"] += 1
        plan_s = [o for o in f["opens"] if not o["rolled"] and not o.get("fill") and o["status"] == "drawn"]
        for w in (o for o in f["opens"] if (o["rolled"] or o.get("fill")) and o["status"] == "drawn"):
            tag = "rolled" if w["rolled"] else "fill"
            if not plan_s:
                rh[f"{tag}_nocol"] += 1
                continue
            best = min(plan_s, key=lambda o: abs(o["s"] - w["s"]))
            ds = abs(best["s"] - w["s"])
            rh[f"{tag}_col_aligned" if ds < ALIGN else f"{tag}_col_off" if ds < best["half"] + w["half"]
               else f"{tag}_col_clear"] += 1
        for w in plan_s:
            if w["pw"].get("half"):
                rh["half_bay"] += 1
                # a half-bay window against the windows over and under it on the face
                others = [o for o in f["opens"] if o["status"] == "drawn" and o is not w and o["band"] is not None
                          and o["band"] != w["band"]
                          and abs(bands[o["band"]]["y0"] - bands[w["band"]]["y0"]) < 6.0]
                if others:
                    best = min(others, key=lambda o: abs(o["s"] - w["s"]))
                    ds = abs(best["s"] - w["s"])
                    rh["half_aligned" if ds < ALIGN else "half_off" if ds < best["half"] + w["half"] else "half_clear"] += 1
        f["rhythm"] = rh

    def _room_kind(self, o):
        if o.get("rolled"):
            return "(rolled)"
        if o.get("fill"):
            return "(fill)"
        return self.c.rooms[o["room"]].get("kind") or "?"

    # ---- why is this stretch blank ----
    def _classify(self, f, bd, bi, u0, u1):
        n, step = f["n"], f["step"]
        j0 = max(0, int(math.floor(u0 / step)))
        j1 = min(n - 1, int(math.ceil(u1 / step)) - 1)
        if bd["kind"] == "noroom":
            return [(u0, u1, "NO_ROOMS", "", None)]
        if bd["kind"] == "above":
            drops = Counter(o["status"] for o in f["opens"]
                            if o.get("fill") and o["band"] == bi and u0 <= o["s"] <= u1 and o["status"] != "drawn")
            return [(u0, u1, "ABOVE_DECK", ("fill " + drops.most_common(1)[0][0]) if drops else
                     "no fill column (buried, a door, a plan window's stone, a tower's cap)", None)]
        if bd["kind"] == "rolled":
            reasons = Counter(o["status"] for o in f["opens"]
                              if o["rolled"] and o["band"] == bi and u0 <= o["s"] <= u1 and o["status"] != "drawn")
            if not reasons:
                return [(u0, u1, "OTHER:PITCH", "rolled pitch", None)]
            st = reasons.most_common(1)[0][0]
            return [(u0, u1, {"R_HASH": "ROLLED_SKIP", "R_BURIED": "OTHER:BURIED", "R_PLAN": "OTHER:PLAN_CLEAR"}[st],
                     "", None)]
        # a plan band: split by the room behind
        parts = []
        owner = bd["owner"]
        cur, a = owner[j0], u0
        for j in range(j0, j1 + 2):
            o = owner[j] if j <= j1 else "__end__"
            if o != cur:
                b = u1 if j > j1 else j * step
                if b - a > 1e-6:
                    parts.append((a, b, cur))
                cur, a = o, j * step
        out = []
        for a, b, ri in parts:
            if ri is None:
                out.append((a, b, "VOID", "", None))
                continue
            cause, sub = self._room_cause(f, bd, ri, a, b)
            out.append((a, b, cause, sub, ri))
        return out

    def _room_cause(self, f, bd, ri, a, b):
        c = self.c
        ps = c.ps
        P = ps.P
        r = c.rooms[ri]
        rule = cw.room_rule(r)
        if rule is None:
            return "NO_WINDOW", r.get("kind") or ""
        if ri in ps.towers:
            return "TOWER", ""
        face = f["face"]
        sm = (a + b) / 2
        fx, fy, fnx, fny = face.point(sm)
        es = []
        for e in ps.by_room.get(ri, []):
            if e["nx"] * fnx + e["ny"] * fny < 0.995:
                continue
            pa = face.project(e["ax"], e["ay"])
            pb = face.project(e["bx"], e["by"])
            if pa is None or pb is None:
                continue
            if not (-f["D"] - 0.3 <= pa[1] <= 0.1):
                continue
            lo, hi = min(pa[0], pb[0]), max(pa[0], pb[0])
            if hi < a - 0.1 or lo > b + 0.1:
                continue
            es.append(e)
        if not es:
            # No pass edge here. The room has no wall along this face at all
            # (a rect room in a polygon tower, a drum's facet over a room
            # corner): SHAPE. Else a roofed room beyond it, or its mode.
            shp = c.shapes[ri]
            coords = list(shp.exterior.coords)
            ccw = shp.exterior.is_ccw
            parallel = False
            for (ax_, ay_), (bx_, by_) in zip(coords, coords[1:]):
                ln = math.hypot(bx_ - ax_, by_ - ay_)
                if ln < 1e-6:
                    continue
                enx, eny = (by_ - ay_) / ln, -(bx_ - ax_) / ln
                if not ccw:
                    enx, eny = -enx, -eny
                if enx * fnx + eny * fny < 0.995:
                    continue
                pa, pb = face.project(ax_, ay_), face.project(bx_, by_)
                if pa is None or pb is None or not (-f["D"] - 0.3 <= pa[1] <= 0.1):
                    continue
                if max(pa[0], pb[0]) >= a - 0.1 and min(pa[0], pb[0]) <= b + 0.1:
                    parallel = True
                    if ln < cw.MIN_EDGE:
                        return "MODE", f"wall under MIN_EDGE ({ln:.2f} m)"
                    mx, my = (ax_ + bx_) / 2, (ay_ + by_) / 2
                    if P.roofed_beyond(r, mx, my, enx, eny):
                        return "ROOFED", "no pass edge; a roofed room beyond"
            if not parallel:
                return "SHAPE", "the room has no wall along this face"
            return "MODE", f"windows={r.get('windows')}"
        mode, base = rule
        st = P.storey(r)
        if base == "two_light" and st["tall"]:
            base = "great"
        reasons = Counter()
        for e in es:
            if e.get("run") is None:
                continue
            ckind = "single" if mode == "chapel" else base
            cands = P._cands(ri, r, e, ckind, st, chapel_side=(mode == "chapel"))
            cand_s = [t[1] for t in cands]
            for cb in e["run"]["bays"]:
                if cb < e["s0"] - 1e-6 or cb > e["s1"] + 1e-6:
                    continue
                x = e["d"] * e["nx"] + cb * e["tx"]
                y = e["d"] * e["ny"] + cb * e["ty"]
                pr = face.project(x, y)
                if pr is None or not (a <= pr[0] <= b):
                    continue
                wi = ps.final_idx(ri, x, y)
                if wi is not None:
                    stt = c.placed[wi]["status"]
                    reasons["CLIENT_DROP:" + stt if stt != "drawn" else "OTHER:DRAWN"] += 1
                    continue
                if ps.furn_at(ri, x, y):
                    reasons["FURNITURE"] += 1
                    continue
                if ps.pre_at(ri, x, y):
                    reasons["OTHER:PIERS"] += 1
                    continue
                if cb - e["s0"] < cw.CORNER_CLEAR or e["s1"] - cb < cw.CORNER_CLEAR:
                    reasons["OTHER:CORNER"] += 1
                    continue
                if P.spot_class(r, e, x, y) is None:
                    reasons["ROOFED"] += 1
                    continue
                if any(abs(s - cb) < 1e-6 for s in cand_s):
                    reasons["ONE_PER_WALL" if mode in ("centred", "one", "chapel") else "OTHER:PIERS"] += 1
                    continue
                w_, sill_, head_ = cw.SIZE[ckind]
                half_ = cw.window_stone(ckind, w_, sill_, head_)[0]
                if P.door_blocked(r.get("z", 0), x, y, half_, sill_):
                    reasons["DOOR"] += 1
                    continue
                cc = max(cw.CORNER_CLEAR, w_ / 2 + cw.JAMB_MIN, half_)
                if cb - e["s0"] < cc or e["s1"] - cb < cc:
                    reasons["OTHER:CORNER"] += 1
                    continue
                reasons["OTHER:SIZE"] += 1
        if not reasons:
            return ("ONE_PER_WALL", "no bay of the run here") if mode in ("centred", "one", "chapel") else \
                ("OTHER:GRID", "no bay of the run falls here")
        best = sorted(reasons.items(), key=lambda kv: (-kv[1], _PRIO.get(kv[0].split(":")[0] if kv[0].startswith("CLIENT") else kv[0], 9)))[0][0]
        if best.startswith("CLIENT_DROP:"):
            return "CLIENT_DROP", best.split(":", 1)[1]
        return best, ",".join(f"{k}x{v}" for k, v in reasons.most_common())

    # ---- totals ----
    def totals(self):
        t = Counter()
        blank_m = Counter()
        blank_sub = Counter()
        crowd = Counter()
        crowd_rooms = Counter()
        rh = Counter()
        dark_causes = Counter()
        blank_plan = Counter()
        dark_list = []
        crowd_group = Counter()
        g_len, g_span, g_room, g_win = Counter(), Counter(), Counter(), Counter()
        tg_len, tg_span, tg_room, tg_win = Counter(), Counter(), Counter(), Counter()
        gl_len, gl_span, gl_room, gl_win = Counter(), Counter(), Counter(), Counter()
        for f in self.faces:
            for bi, bd in enumerate(f["bands"]):
                if bd["vis_len"] < MIN_BAND_VIS:
                    continue
                t["face_storeys"] += 1
                t[f"fs_{bd['kind']}"] += 1
                if bd["kind"] == "plan":
                    t["vis_m_plan"] += bd["vis_len"]
                    t["roomed_m"] += bd["roomed_len"]
                    if bd["roomed_len"] >= 1.0:
                        t["fs_roomed"] += 1
                        if bd["n_open"] == 0:
                            t["fs_roomed_dark"] += 1
                            # what stands behind a dark roomed band, by metres
                            for blk in (x for x in f["blanks"] if x["band"] == bi):
                                for a, b, cause, _sub, _ri in blk["parts"]:
                                    dark_causes[cause] += b - a
                    else:
                        t["fs_void"] += 1
                if bd["n_open"] == 0:
                    t[f"fs_dark_{bd['kind']}"] += 1
            for blk in f["blanks"]:
                t["blanks"] += 1
                plan_band = f["bands"][blk["band"]]["kind"] == "plan"
                for a, b, cause, sub, _ri in blk["parts"]:
                    top = cause.split(":")[0] if cause.startswith("OTHER") else cause
                    blank_m[top] += b - a
                    if plan_band:
                        blank_plan[top] += b - a
                    blank_sub[cause + (f" [{sub}]" if cause in ("CLIENT_DROP",) else "")] += b - a
            for bi, bd in enumerate(f["bands"]):
                if bd["kind"] == "plan" and bd["vis_len"] >= MIN_BAND_VIS and bd["roomed_len"] >= 1.0                         and bd["n_open"] == 0:
                    cz = Counter()
                    kinds = Counter()
                    for blk in (x for x in f["blanks"] if x["band"] == bi):
                        for a, b, cause, _sub, ri in blk["parts"]:
                            cz[cause] += b - a
                            if ri is not None:
                                kinds[self.c.rooms[ri].get("kind")] += b - a
                    dark_list.append((bd["vis_len"], face_title(f).split("  ")[0] + " " + face_title(f).split("  ")[1]
                                      if not f["face"].round else face_title(f).split("  ")[0],
                                      bd["label"], dict(cz), dict(kinds)))
            for cr in f["crowd"]:
                crowd[cr["pair"]] += 1
                crowd_rooms[" | ".join(sorted(cr["rooms"]))] += 1
                crowd_group[cr["group"]] += 1
            for key, (glen, gspan, groom, gwin) in (("groups", (g_len, g_span, g_room, g_win)),
                                                    ("groups_loose", (gl_len, gl_span, gl_room, gl_win)),
                                                    ("tagged", (tg_len, tg_span, tg_room, tg_win))):
                for g in f[key]:
                    glen["5+" if g["n"] >= 5 else str(g["n"])] += 1
                    gspan[round(g["span"], 1)] += 1
                    groom[f"{g['room']} ({g['kind']})"] += 1
                    gwin["windows"] += g["n"]
            rh.update(f["rhythm"])
        c = self.c
        t["windows_served"] = len(c.win)
        t["windows_no_face"] = sum(1 for p in c.placed if p["status"] == "NO_FACE")
        for p in c.placed:
            t["plan_" + p["status"]] += 1
            if p["status"] == "drawn" and p["w"] < p["w0"] - 1e-3:
                t["plan_narrowed"] += 1
            if p["status"] == "drawn" and p["pw"].get("half"):
                t["plan_half"] += 1
        for p in c.rolled:
            t["rolled_" + p["status"]] += 1
        for p in c.filled:
            t["fill_" + p["status"]] += 1
            if p["status"] == "drawn":
                t["fill_why_" + str(p.get("why"))] += 1
                t["fill_kind_" + p["kind"]] += 1
        return {"t": t, "blank_m": blank_m, "blank_sub": blank_sub, "crowd": crowd, "crowd_rooms": crowd_rooms,
                "rhythm": rh, "dark_causes": dark_causes, "blank_plan": blank_plan,
                "crowd_group": crowd_group, "g_len": g_len, "g_span": g_span, "g_room": g_room, "g_win": g_win,
                "gl_len": gl_len, "gl_span": gl_span, "gl_room": gl_room, "gl_win": gl_win,
                "tg_len": tg_len, "tg_span": tg_span, "tg_room": tg_room, "tg_win": tg_win,
                "dark_list": sorted(dark_list, key=lambda d: -d[0])}


# ---- text ---------------------------------------------------------------------------------

def face_title(f):
    blk = f["blk"]
    face = f["face"]
    if face.round:
        head = f"B{blk.i} {blk.kind} ({face.label}, unrolled from its first corner)"
        return head + f"  {f['len']:.1f} m round  {f['side']} side"
    b, name = compass(*face.facets[0][4:6])
    der = " derived" if blk.b.get("derived") else ""
    return (f"B{blk.i} {blk.kind}{der} face {face.k}  faces {name} ({b:.0f} deg)  {f['len']:.1f} m  "
            f"{f['side']} side")


def dump_faces(audit, out):
    c = audit.c
    for f in audit.faces:
        out(face_title(f))
        for bi, bd in sorted(enumerate(f["bands"]), key=lambda t: -t[1]["y0"]):
            if bd["vis_len"] < MIN_BAND_VIS:
                out(f"   {bd['label']:>4} {bd['y0']:5.1f}-{bd['y1']:5.1f}  (hidden: {bd['vis_len']:.1f} m visible)")
                continue
            spans = []
            for s0, s1, ri in bd["spans"]:
                if bd["kind"] != "plan":
                    break
                spans.append(f"{s0:.1f}-{s1:.1f}:{c.rooms[ri].get('kind') if ri is not None else 'VOID'}")
            wins = [f"{o['kind']}{'(R)' if o['rolled'] else '(F)' if o.get('fill') else ''}@{o['s']:.2f}"
                    f"{'/h' if (not o['rolled'] and o['pw'].get('half')) else ''}" for o in bd["wins"]]
            out(f"   {bd['label']:>4} {bd['y0']:5.1f}-{bd['y1']:5.1f} vis {bd['vis_len']:5.1f} m  "
                f"open {bd['n_open']:2d}: " + " ".join(wins))
            if spans:
                out("          behind: " + " ".join(spans))
            drops = Counter(o["status"] for o in f["opens"] if o["band"] == bi and o["status"] != "drawn")
            if drops:
                out("          dropped: " + ", ".join(f"{k} {v}" for k, v in drops.items()))
            for x in f["blanks"]:
                if x["band"] != bi:
                    continue
                parts = "; ".join(f"{a:.1f}-{b:.1f} {cause}"
                                  + (f" [{c.rooms[ri].get('kind')}]" if ri is not None else "")
                                  + (f" ({sub})" if sub else "")
                                  for a, b, cause, sub, ri in x["parts"])
                out(f"          BLANK {x['u0']:.1f}-{x['u1']:.1f} ({x['len']:.1f} m): {parts}")
            for cr in f["crowd"]:
                if cr["band"] != bi:
                    continue
                out(f"          CROWD {cr['pair']} at {cr['a']['s']:.2f}/{cr['b']['s']:.2f} pier {cr['pier']:.2f} m "
                    f"[{cr['rooms'][0]} | {cr['rooms'][1]}] ({cr['group']})")
            for g in f["tagged"]:
                if g["band"] != bi:
                    continue
                bays = ",".join(str(w["pw"].get("bay")) for w in g["wins"])
                out(f"          GROUP {g['room']} {g['kind']} x{g['n']} at {g['wins'][0]['s']:.2f}-"
                    f"{g['wins'][-1]['s']:.2f} span {g['span']:.1f} m (bays {bays})")
        if f["rhythm"]:
            out("   rhythm: " + ", ".join(f"{k} {v}" for k, v in sorted(f["rhythm"].items())))


def summary_lines(label, tot, extra=None, extra_total=False):
    t = tot["t"]
    L = []
    fs = t["face_storeys"]
    fr = t["fs_roomed"]
    L.append(f"== {label}")
    if extra:
        L.append("   " + extra)
    L.append(f"   face-storeys {fs} (plan {t['fs_plan']}, rolled {t['fs_rolled']}, above-deck no row {t['fs_above']}, "
             f"no-room blocks {t['fs_noroom']})")
    L.append(f"   plan face-storeys with rooms behind {fr}: ZERO openings {t['fs_roomed_dark']} "
             f"({100.0 * t['fs_roomed_dark'] / max(1, fr):.0f}%); VOID (no room behind) {t['fs_void']} "
             f"({100.0 * t['fs_void'] / max(1, t['fs_plan']):.0f}% of plan face-storeys); "
             f"VOID metres {t['vis_m_plan'] - t['roomed_m']:.0f} of {t['vis_m_plan']:.0f} visible "
             f"({100.0 * (t['vis_m_plan'] - t['roomed_m']) / max(1.0, t['vis_m_plan']):.0f}%)")
    L.append(f"   dark bands (zero openings): plan {t['fs_dark_plan']}, rolled {t['fs_dark_rolled']}, "
             f"above {t['fs_dark_above']}, no-room {t['fs_dark_noroom']}")
    tb = sum(tot["blank_m"].values())
    L.append(f"   blank stretches > {BLANK_MIN:.1f} m: {t['blanks']}, {tb:.0f} m: "
             + ", ".join(f"{k} {v:.0f} m ({100.0 * v / max(1.0, tb):.0f}%)" for k, v in tot["blank_m"].most_common()))
    tp = sum(tot["blank_plan"].values())
    L.append(f"   ...of them on the rooms' own storeys (plan bands) {tp:.0f} m: "
             + ", ".join(f"{k} {v:.0f} m ({100.0 * v / max(1.0, tp):.0f}%)" for k, v in tot["blank_plan"].most_common()))
    other = {k: v for k, v in tot["blank_sub"].items() if k.startswith("OTHER") or k.startswith("CLIENT")}
    if other:
        L.append("      of which: " + ", ".join(f"{k} {v:.0f} m" for k, v in sorted(other.items(), key=lambda kv: -kv[1])))
    if tot["dark_causes"]:
        dc = sum(tot["dark_causes"].values())
        L.append("   behind the roomed-but-dark face-storeys (m): "
                 + ", ".join(f"{k} {v:.0f} ({100.0 * v / max(1.0, dc):.0f}%)" for k, v in tot["dark_causes"].most_common()))
    if tot.get("dark_list") and not extra_total:
        L.append("   longest roomed storeys with ZERO openings: " + "; ".join(
            f"{name} {lab} {vl:.0f} m ({', '.join(f'{k} {v:.0f}' for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:3])})"
            for vl, name, lab, _cz, kinds in tot["dark_list"][:5]))
    nc = sum(tot["crowd"].values())
    L.append(f"   crowded pairs {nc}: " + ", ".join(f"{k} {v}" for k, v in tot["crowd"].most_common()))
    if tot["crowd_rooms"]:
        L.append("      by rooms: " + ", ".join(f"{k} {v}" for k, v in tot["crowd_rooms"].most_common(8)))
    for tag, pre in (("strict", "g"), ("looser", "gl"), ("tagged", "tg")):
        ln, sp, rm = tot[pre + "_len"], tot[pre + "_span"], tot[pre + "_room"]
        nr = sum(ln.values())
        spans = sorted(v for v, c in sp.items() for _ in range(c))
        if tag == "tagged":
            line = (f"   TAGGED GROUPS (R5, drawn as one piece): {nr} groups holding {tot[pre + '_win']['windows']} "
                    f"windows (2: {ln['2']}, 3: {ln['3']}, 4: {ln['4']}, 5+: {ln['5+']})")
        else:
            what = "same room, same kind, adjacent bays" if tag == "strict" else "same room, any kind, adjacent bays"
            line = (f"   grouping candidates ({what}): {nr} runs of >= 2 holding {tot[pre + '_win']['windows']} windows "
                    f"(2: {ln['2']}, 3: {ln['3']}, 4: {ln['4']}, 5+: {ln['5+']})")
        if spans:
            line += (f"; span stone to stone min {spans[0]:.1f} / median {spans[len(spans) // 2]:.1f} / "
                     f"max {spans[-1]:.1f} m")
        L.append(line)
        if rm:
            L.append("      by room: " + ", ".join(f"{k} {v}" for k, v in rm.most_common(10)))
    cg = tot["crowd_group"]
    if cg:
        ncg = sum(cg.values())
        L.append("   crowded pairs against the runs: " + ", ".join(
            f"{k} {v} ({100.0 * v / ncg:.0f}%)" for k, v in cg.most_common()))
    rh = tot["rhythm"]
    L.append(f"   rhythm (vs the band below): plan aligned {rh['plan_aligned']}, off {rh['plan_off']}, clear "
             f"{rh['plan_clear']}; rolled aligned {rh['rolled_aligned']}, off {rh['rolled_off']}, clear {rh['rolled_clear']}")
    L.append(f"   rolled vs the plan columns on the face: aligned {rh['rolled_col_aligned']}, off "
             f"{rh['rolled_col_off']}, clear {rh['rolled_col_clear']}, face without plan windows {rh['rolled_nocol']}")
    L.append(f"   half-bay windows {rh['half_bay']}: aligned with a window over/under {rh['half_aligned']}, "
             f"overlapping off-column {rh['half_off']}, clear {rh['half_clear']}")
    L.append(f"   served windows {t['windows_served']}: drawn {t['plan_drawn']}, no face {t['plan_NO_FACE']}, "
             f"over top {t['plan_OVER_TOP']}, buried {t['plan_BURIED']}, keep door {t['plan_KEEP_DOOR']}, "
             f"gate arch {t['plan_GATE_ARCH']}; narrowed by fitWindowSpacing {t['plan_narrowed']}")
    L.append(f"   rolled lights: drawn {t['rolled_drawn']}, hash-skipped {t['rolled_R_HASH']}, buried "
             f"{t['rolled_R_BURIED']}, kept clear of plan windows {t['rolled_R_PLAN']}")
    nf = sum(v for k, v in t.items() if k.startswith("fill_") and not k.startswith(("fill_why_", "fill_kind_")))
    L.append(f"   FACADE FILL (keep_dims.facade_windows) {nf}: drawn {t['fill_drawn']} (above the deck "
             f"{t['fill_why_above']}, void {t['fill_why_void']}, shape {t['fill_why_shape']}, no face "
             f"{t['fill_why_no_face']}, roomless {t['fill_why_no_rooms']}; single {t['fill_kind_single']}, slit "
             f"{t['fill_kind_slit']}), over top {t['fill_OVER_TOP']}, buried {t['fill_BURIED']}, keep door "
             f"{t['fill_KEEP_DOOR']}, gate arch {t['fill_GATE_ARCH']}")
    L.append(f"   fill vs the band below: aligned {rh['fill_aligned']}, off {rh['fill_off']}, clear {rh['fill_clear']}; "
             f"vs the plan columns on the face: aligned {rh['fill_col_aligned']}, off {rh['fill_col_off']}, clear "
             f"{rh['fill_col_clear']}, face without plan windows {rh['fill_nocol']}")
    ops = t["plan_drawn"] + t["rolled_drawn"] + t["fill_drawn"]
    L.append(f"   DRAWN OPENINGS {ops} (plan {t['plan_drawn']}, rolled {t['rolled_drawn']}, fill {t['fill_drawn']})")
    return L


# ---- PNG ------------------------------------------------------------------------------------

PX = 20                   # px per metre
COL = {
    "none": (205, 205, 205), "grand": (246, 222, 140), "service": (232, 212, 178), "chamber": (190, 212, 240),
    "slit": (206, 226, 204), "wall": (238, 233, 222), "above": (244, 241, 234), "covered": (150, 150, 150),
    "plan": (25, 50, 130), "rolled": (220, 110, 0), "drop": (170, 60, 170), "door": (120, 72, 30),
    "blank": (220, 20, 20), "crowd": (220, 0, 0), "course": (120, 115, 105), "text": (20, 20, 20),
    "group": (0, 150, 40), "group_loose": (140, 205, 140), "fill": (0, 150, 160), "tagged": (0, 110, 30),
}


def _font(size, bold=False):
    from PIL import ImageFont
    for name in (("arialbd.ttf" if bold else "arial.ttf"),
                 os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "arialbd.ttf" if bold else "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _hatch(draw, x0, y0, x1, y1, color, gap=8, width=1):
    if x1 - x0 < 1 or y1 - y0 < 1:
        return
    h = y1 - y0
    k = -h
    while k < x1 - x0:
        ax, ay = x0 + k, y1
        bx, by = x0 + k + h, y0
        # clip the diagonal to the box
        if ax < x0:
            ay -= (x0 - ax)
            ax = x0
        if bx > x1:
            by += (bx - x1)
            bx = x1
        if ay > y0 and by < y1 and bx > ax:
            draw.line([(ax, ay), (bx, by)], fill=color, width=width)
        k += gap


def _draw_window(draw, X, Y, o, color, outline_only=False, dash=False):
    """An opening to scale: w x sill..head, an arched head (round) on the
    lit kinds, mullions on a group."""
    w = o["w"]
    s = o["s"]
    kind = o["kind"]
    x0, x1 = X(s - w / 2), X(s + w / 2)
    ys, yh = Y(o["fy"] + o["sill"]), Y(o["fy"] + o["head"])
    fill = None if outline_only else color
    if kind in ("slit", "square") or o["head"] - o["sill"] < w / 2 + 0.1:
        draw.rectangle([x0, yh, x1, ys], fill=fill, outline=color, width=1)
    else:
        r = w / 2
        ysp = Y(o["fy"] + o["head"] - r)
        draw.rectangle([x0, ysp, x1, ys], fill=fill, outline=color, width=1)
        draw.chord([x0, yh, x1, yh + (ysp - yh) * 2], 180, 360, fill=fill, outline=color, width=1)
        if not outline_only and kind in ("two_light", "great"):
            nl = 2 if kind == "two_light" else 3
            for i in range(1, nl):
                xm = X(s - w / 2 + w * i / nl)
                draw.line([(xm, ysp + 2), (xm, ys - 1)], fill=(255, 255, 255), width=2)
            if o.get("pw", {}).get("transom"):
                yt = Y(o["fy"] + o["sill"] + (o["head"] - o["sill"]) * 0.5)
                draw.line([(x0 + 1, yt), (x1 - 1, yt)], fill=(255, 255, 255), width=1)
    if dash:
        return
    # the dressed stone's width, under the sill
    hx0, hx1 = X(s - o["half"]), X(s + o["half"])
    yb = ys + 3
    draw.line([(hx0, yb), (hx1, yb)], fill=(90, 90, 90), width=2)


def draw_face(f, audit, fonts):
    """One face's elevation as an image."""
    from PIL import Image, ImageDraw
    c = audit.c
    blk = f["blk"]
    top_m = max([blk.top] + [o["fy"] + o["head"] for o in f["opens"]] + [bd["y1"] for bd in f["bands"]])
    small, mid, big = fonts
    ML, MR, MT, MB = 64, 24, 58, 30
    title = face_title(f)
    Wp = max(int(f["len"] * PX) + ML + MR, int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(title, font=big)) + 16)
    Hp = int(top_m * PX) + MT + MB
    im = Image.new("RGB", (Wp, Hp), (255, 255, 255))
    d = ImageDraw.Draw(im)
    X = lambda s: ML + s * PX  # noqa: E731
    Y = lambda y: MT + (top_m - y) * PX  # noqa: E731
    # the wall
    d.rectangle([X(0), Y(blk.top), X(f["len"]), Y(0)], fill=COL["wall"], outline=(80, 80, 80))
    n, step = f["n"], f["step"]
    for bi, bd in enumerate(f["bands"]):
        y0p, y1p = Y(bd["y1"]), Y(bd["y0"])
        if bd["kind"] == "plan":
            for s0, s1, ri in bd["spans"]:
                if ri is None:
                    d.rectangle([X(s0), y0p + 1, X(s1), y1p - 1], fill=(255, 255, 255))
                    _hatch(d, X(s0), y0p + 1, X(s1), y1p - 1, (200, 200, 200), gap=10)
                    continue
                kind = c.rooms[ri].get("kind") or "?"
                d.rectangle([X(s0), y0p + 1, X(s1), y1p - 1], fill=COL[room_class(kind)])
                d.line([(X(s0), y0p + 1), (X(s0), y1p - 1)], fill=(150, 150, 150), width=1)
        else:
            d.rectangle([X(0), y0p + 1, X(f["len"]), y1p - 1], fill=COL["above"])
        # covered by another block
        for j0, j1 in _runs([not v for v in bd["vis"]]):
            s0, s1 = j0 * step, min(f["len"], (j1 + 1) * step)
            d.rectangle([X(s0), y0p + 1, X(s1), y1p - 1], fill=(185, 185, 185))
            _hatch(d, X(s0), y0p + 1, X(s1), y1p - 1, (120, 120, 120), gap=6)
            by = f["cover_by"][j0]
            if X(s1) - X(s0) > 70:
                d.text((X(s0) + 3, y1p - 16), f"behind B{by}", fill=(40, 40, 40), font=small)
        # band notes and room labels, on their visible part (after the covered hatch)
        if bd["kind"] != "plan":
            j_in = [j for j in range(n) if bd["vis"][j]]
            if j_in:
                note = {"rolled": "above the rooms: rolled row", "above": "above the rooms' deck",
                        "noroom": "no rooms in this block"}[bd["kind"]]
                d.text((X(j_in[0] * step) + 4, y0p + 3), note, fill=(110, 110, 110), font=small)
        if bd["kind"] == "plan":
            for s0, s1, ri in bd["spans"]:
                j_in = [j for j in range(int(s0 / step), min(n, int(math.ceil(s1 / step)))) if bd["vis"][j]]
                if not j_in:
                    continue
                v0 = max(s0, j_in[0] * step)
                v1 = min(s1, (j_in[-1] + 1) * step)
                label = "VOID" if ri is None else (c.rooms[ri].get("kind") or "?")
                wpx = X(v1) - X(v0) - 4
                txt = label
                while txt and d.textlength(txt, font=small) > wpx:
                    txt = txt[:-1]
                if len(txt) >= 3:
                    d.text((X(v0) + 3, y0p + 3), txt, fill=(60, 60, 60), font=small)
        # the band line and its label
        d.line([(X(0), y1p), (X(f["len"]), y1p)], fill=COL["course"], width=2)
        d.text((6, (y0p + y1p) / 2 - 7), f"{bd['label']} {bd['y0']:.1f}", fill=COL["text"], font=small)
    d.line([(X(0), Y(blk.top)), (X(f["len"]), Y(blk.top))], fill=(60, 60, 60), width=2)
    # facets of an unrolled tower
    if f["face"].round:
        for fc in f["face"].facets[1:]:
            d.line([(X(fc[7]), Y(blk.top)), (X(fc[7]), Y(0))], fill=(160, 150, 140), width=1)
    # doors
    for dr in f["doors"]:
        x0, x1 = X(dr["s"] - dr["w"] / 2), X(dr["s"] + dr["w"] / 2)
        if not dr["drawn"]:
            j = min(n - 1, max(0, int(dr["s"] / step)))
            if not f["bands"][dr["band"]]["vis"][j]:
                continue
        if dr["drawn"]:
            d.rectangle([x0, Y(dr["y1"]), x1, Y(dr["y0"])], fill=COL["door"])
            d.text((x0, Y(dr["y1"]) - 15), dr["kind"].replace("_", " "), fill=COL["door"], font=small)
        else:
            d.rectangle([x0, Y(dr["y1"]), x1, Y(dr["y0"])], outline=COL["door"], width=2)
            d.text((x0 + 2, Y(dr["y0"]) - 15), "door", fill=COL["door"], font=small)
    # openings: dropped ones hollow, drawn ones solid
    for o in f["opens"]:
        if o["status"] == "drawn":
            continue
        if o["rolled"] and o["status"] == "R_HASH":
            continue
        if o.get("fill"):
            _draw_window(d, X, Y, o, COL["fill"], outline_only=True, dash=True)
            continue
        _draw_window(d, X, Y, o, COL["drop"], outline_only=True, dash=True)
    for o in f["opens"]:
        if o["status"] != "drawn":
            continue
        _draw_window(d, X, Y, o, COL["rolled"] if o["rolled"] else COL["fill"] if o.get("fill") else COL["plan"])
        tag = ""
        if not o["rolled"] and not o.get("fill"):
            if o["pw"].get("half"):
                tag = "1/2"
            elif o["pw"].get("high"):
                tag = "hi"
            if o["w"] < o["w0"] - 1e-3:
                tag += "n"
        if tag:
            d.text((X(o["s"]) - 8, Y(o["fy"] + o["head"]) - 15), tag, fill=(0, 0, 0), font=small)
    # blanks and crowding
    for x in f["blanks"]:
        bd = f["bands"][x["band"]]
        y0p, y1p = Y(bd["y1"]) + 3, Y(bd["y0"]) - 3
        d.rectangle([X(x["u0"]) + 1, y0p, X(x["u1"]) - 1, y1p], outline=COL["blank"], width=3)
        causes = Counter()
        for a, b, cause, _sub, _ri in x["parts"]:
            causes[cause] += b - a
        txt = f"{x['len']:.1f}m " + "/".join(k.replace("OTHER:", "") for k, _v in causes.most_common(2))
        wpx = X(x["u1"]) - X(x["u0"]) - 8
        while txt and d.textlength(txt, font=small) > wpx:
            txt = txt[:-1]
        d.text((X(x["u0"]) + 5, y1p - 17), txt, fill=COL["blank"], font=small)
    for cr in f["crowd"]:
        a, b = cr["a"], cr["b"]
        ym = Y(a["fy"] + (a["sill"] + a["head"]) / 2)
        d.line([(X(a["s"]), ym), (X(b["s"]), ym)], fill=COL["crowd"], width=3)
        for o in (a, b):
            d.ellipse([X(o["s"]) - 4, ym - 4, X(o["s"]) + 4, ym + 4], fill=COL["crowd"])
        d.text(((X(a["s"]) + X(b["s"])) / 2 - 12, ym + 5), f"{cr['pier']:.2f}", fill=COL["crowd"], font=small)
    # grouping candidates: a thin green bracket over each run (one room, one
    # kind, adjacent bays); pale green over a run that mixes kinds
    # THE TAGGED GROUPS (R5): one thick bracket over each, the stone of its
    # first light to its last's — the one piece the outside draws
    in_group = set()
    for g in f["tagged"]:
        in_group.update(id(w) for w in g["wins"])
        x0 = X(g["wins"][0]["s"] - g["wins"][0]["half"])
        x1 = X(g["wins"][-1]["s"] + g["wins"][-1]["half"])
        yb = Y(max(w["fy"] + w["head"] for w in g["wins"]) + 0.15)
        d.rectangle([x0, yb - 2, x1, yb + 3], fill=COL["tagged"])
        d.line([(x0, yb), (x0, yb + 12)], fill=COL["tagged"], width=4)
        d.line([(x1, yb), (x1, yb + 12)], fill=COL["tagged"], width=4)
        d.text((x1 + 3, yb - 9), f"G{g['n']}", fill=COL["tagged"], font=small)
    # ...and the old grouping candidates no tag covers (thin, pale)
    for g, col, lift in [(g, COL["group_loose"], 0.4) for g in f["groups"] + f["groups_loose"]
                         if not all(id(w) in in_group for w in g["wins"])]:
        x0 = X(g["wins"][0]["s"] - g["wins"][0]["half"])
        x1 = X(g["wins"][-1]["s"] + g["wins"][-1]["half"])
        yb = Y(max(w["fy"] + w["head"] for w in g["wins"]) + lift)
        d.line([(x0, yb), (x1, yb)], fill=col, width=3)
        d.line([(x0, yb), (x0, yb + 8)], fill=col, width=3)
        d.line([(x1, yb), (x1, yb + 8)], fill=col, width=3)
        d.text((x1 + 3, yb - 8), f"x{g['n']}", fill=col, font=small)
    # the s scale
    for s in range(0, int(f["len"]) + 1, 5):
        d.line([(X(s), Y(0)), (X(s), Y(0) + 6)], fill=(0, 0, 0))
        d.text((X(s) - 6, Y(0) + 8), f"{s}", fill=(60, 60, 60), font=small)
    # title
    nd = sum(1 for o in f["opens"] if o["status"] == "drawn" and not o["rolled"] and not o.get("fill"))
    nr = sum(1 for o in f["opens"] if o["status"] == "drawn" and o.get("fill"))
    ndrop = sum(1 for o in f["opens"] if o["status"] != "drawn" and not o["rolled"] and not o.get("fill"))
    d.text((6, 4), title, fill=(0, 0, 0), font=big)
    sub = (f"plan windows {nd} (+{ndrop} dropped), fill {nr}, groups {len(f['tagged'])}, blanks {len(f['blanks'])}, "
           f"crowded {len(f['crowd'])}; seen from outside")
    while sub and d.textlength(sub, font=mid) > Wp - 12:
        sub = sub[:-1]
    d.text((6, 30), sub, fill=(70, 70, 70), font=mid)
    return im


def legend(fonts, width):
    from PIL import Image, ImageDraw
    small, mid, big = fonts
    im = Image.new("RGB", (width, 78), (255, 255, 255))
    d = ImageDraw.Draw(im)
    x = 8
    items = [("grand room", COL["grand"], "box"), ("chamber", COL["chamber"], "box"),
             ("service", COL["service"], "box"), ("stair/garderobe", COL["slit"], "box"),
             ("no-window kind", COL["none"], "box"), ("VOID (no room)", (255, 255, 255), "hatch"),
             ("covered by a block", (185, 185, 185), "hatch2"), ("above the rooms", COL["above"], "box"),
             ("plan window", COL["plan"], "box"), ("facade fill light", COL["fill"], "box"),
             ("dropped window", COL["drop"], "outline"), ("door / gate arch", COL["door"], "box"),
             ("blank > 5.4 m", COL["blank"], "outline3"), ("crowded pair", COL["crowd"], "line"),
             ("tagged group (R5): ONE composed window", COL["tagged"], "bracket"),
             ("grouping candidate not tagged", COL["group_loose"], "bracket")]
    y = 8
    for name, col, style in items:
        tw = d.textlength(name, font=mid)
        if x + 30 + tw > width - 10:
            x, y = 8, y + 30
        if style == "box":
            d.rectangle([x, y, x + 22, y + 18], fill=col, outline=(90, 90, 90))
        elif style == "hatch":
            d.rectangle([x, y, x + 22, y + 18], fill=col, outline=(90, 90, 90))
            _hatch(d, x, y, x + 22, y + 18, (190, 190, 190), gap=6)
        elif style == "hatch2":
            d.rectangle([x, y, x + 22, y + 18], fill=col, outline=(90, 90, 90))
            _hatch(d, x, y, x + 22, y + 18, (120, 120, 120), gap=5)
        elif style == "outline":
            d.rectangle([x, y, x + 22, y + 18], outline=col, width=1)
        elif style == "outline3":
            d.rectangle([x, y, x + 22, y + 18], outline=col, width=3)
        elif style == "bracket":
            d.line([(x, y + 5), (x + 22, y + 5)], fill=col, width=3)
            d.line([(x, y + 5), (x, y + 13)], fill=col, width=3)
            d.line([(x + 22, y + 5), (x + 22, y + 13)], fill=col, width=3)
        else:
            d.line([(x, y + 9), (x + 22, y + 9)], fill=col, width=3)
            d.ellipse([x - 3, y + 6, x + 3, y + 12], fill=col)
            d.ellipse([x + 19, y + 6, x + 25, y + 12], fill=col)
        d.text((x + 28, y + 1), name, fill=(0, 0, 0), font=mid)
        x += 28 + tw + 22
    d.text((8, y + 30), "Bands: zN = plan storey N (its floor over grade, m); AN = a storey above the rooms' deck "
           "(the fill's ladder). Grey bar under a window = its dressed stone. "
           "1/2 = half-bay window, hi = high light, n = narrowed by fitWindowSpacing.", fill=(60, 60, 60), font=small)
    return im


def draw_sheets(audit, outdir, stem, page_w=2800, page_h=3600):
    from PIL import Image, ImageDraw
    fonts = (_font(13), _font(15), _font(19, bold=True))
    panels = [draw_face(f, audit, fonts) for f in audit.faces]
    if not panels:
        return []
    page_w = max(page_w, max(p.width for p in panels) + 20)
    pages, cur, x, y, row_h = [], [], 10, 0, 0
    for p in panels:
        if x + p.width > page_w - 10 and cur:
            x, y, row_h = 10, y + row_h + 16, 0
        if y + p.height > page_h and cur:
            pages.append(cur)
            cur, x, y, row_h = [], 10, 0, 0
        cur.append((p, x, y))
        x += p.width + 16
        row_h = max(row_h, p.height)
    if cur:
        pages.append(cur)
    paths = []
    leg = legend(fonts, page_w)
    for pi, items in enumerate(pages):
        H = max(y + p.height for p, _x, y in items)
        head = 44
        im = Image.new("RGB", (page_w, H + leg.height + head + 20), (255, 255, 255))
        d = ImageDraw.Draw(im)
        d.text((10, 8), f"{audit.c.label}: the keep's faces as the settlement tier draws them "
               f"(sheet {pi + 1} of {len(pages)}, 20 px per metre, largest face first)", fill=(0, 0, 0), font=fonts[2])
        im.paste(leg, (0, head))
        for p, x0, y0 in items:
            im.paste(p, (x0, y0 + head + leg.height + 10))
            ImageDraw.Draw(im).rectangle([x0 - 1, y0 + head + leg.height + 9, x0 + p.width, y0 + head + leg.height + 10 + p.height],
                                         outline=(170, 170, 170))
        path = os.path.join(outdir, f"{stem}_facades_{pi + 1}.png")
        im.save(path)
        paths.append(path)
    return paths


# ---- running ---------------------------------------------------------------------------------

def _merge(into, tot):
    for k in ("t", "blank_m", "blank_sub", "crowd", "crowd_rooms", "rhythm", "dark_causes", "blank_plan",
              "crowd_group", "g_len", "g_span", "g_room", "g_win", "gl_len", "gl_span", "gl_room", "gl_win",
              "tg_len", "tg_span", "tg_room", "tg_win"):
        into.setdefault(k, Counter()).update(tot[k])


def load_plans(dirs, only):
    out = []
    for dr in dirs:
        for path in sorted(glob.glob(os.path.join(dr, "*_plan.json"))):
            fid = os.path.basename(path)[:-len("_plan.json")]
            if only and not any(fid.startswith(p) for p in only):
                continue
            with open(path, "r", encoding="utf-8") as fh:
                plan = json.load(fh)
            plan.setdefault("fort_id", fid)
            idx, ent, served = 0, None, True
            lp = os.path.join(dr, fid + "_layout.json")
            if os.path.exists(lp):
                with open(lp, "r", encoding="utf-8") as fh:
                    lay = json.load(fh)
                for i, b in enumerate(lay.get("buildings") or []):
                    if b.get("name") == "Keep":
                        idx = i
                        ent = b.get("entrance")
                        served = bool(b.get("massing")) and kd.same_footprints(b["massing"], plan.get("massing"))
                        break
            out.append((fid, plan, idx, ent, served))
    return out


def synthetic_plans(n, seed0=0):
    from db.castle_grammar import assemble
    from db.keep_dims_sweep import solve_forced
    from db.test_castle_plan import fake_manifest
    out = []
    for tier in sorted(assemble.REGISTRY):
        for name, _w, fn in assemble.archetypes_for(tier):
            for k in range(n):
                seed = seed0 + k
                with contextlib.redirect_stdout(io.StringIO()):
                    p = solve_forced(tier, fn, f"sweep_{tier}_{name}_{seed}", fake_manifest(tier, seed))
                if p is not None:
                    out.append((f"T{tier}_{name}_{seed}", f"T{tier} {name}", p))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plans", action="append", default=[], help="a directory of *_plan.json (repeatable)")
    ap.add_argument("--only", default=None, help="comma list of fort id prefixes")
    ap.add_argument("--synthetic", type=int, default=0, help="N solved plans per archetype")
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(os.getcwd(), "facade_audit_out"))
    ap.add_argument("--png", action="store_true", help="draw elevation sheets")
    ap.add_argument("--name", action="append", default=[], help="fort prefix=display name (repeatable)")
    ap.add_argument("--arch", default="round", choices=("round", "pointed"),
                    help="the window_arch fitWindowSpacing narrows with (castle_style needs a conn)")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    names = dict(kv.split("=", 1) for kv in a.name if "=" in kv)
    only = [p for p in (a.only or "").split(",") if p]
    report = []

    def say(line=""):
        print(line)
        report.append(line)

    world_tot, synth_tot, by_arch = {}, {}, {}
    json_out = {}
    d_edges = []
    for fid, plan, idx, ent, served in load_plans(a.plans, only):
        nm = next((v for k, v in names.items() if fid.startswith(k)), None)
        label = f"{fid[:12]} {plan.get('archetype')}" + (f" ({nm})" if nm else "")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                castle = Castle(label, plan, idx=idx, entrance=ent, arch=a.arch, served_gate=served)
                audit = Audit(castle)
        except Exception as exc:
            say(f"== {label}: FAILED {type(exc).__name__}: {exc}")
            continue
        d_edges += castle.d_edge
        tot = audit.totals()
        _merge(world_tot, tot)
        extra = (f"keep lot {idx}, served={'yes' if served else 'NO (cached layout differs: the client draws the old rolled grid)'}; "
                 f"pass rebuild {castle.ps.check[0]}/{castle.ps.check[1]} windows; faces {len(audit.faces)}; "
                 f"keep door on B{castle.door_block.i if castle.door_block else None}")
        for line in summary_lines(label, tot, extra):
            say(line)
        stem = fid[:12] + "_" + str(plan.get("archetype"))
        with open(os.path.join(a.out, stem + "_faces.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(summary_lines(label, tot, extra)) + "\n\n")
            dump_faces(audit, lambda s: fh.write(s + "\n"))
        json_out[fid] = {"label": label, **{k: (dict(v) if isinstance(v, Counter) else v) for k, v in tot.items()}}
        if a.png:
            for p in draw_sheets(audit, a.out, stem):
                say(f"   PNG {p}")
    if a.synthetic:
        for stem, arch_key, plan in synthetic_plans(a.synthetic, a.seed0):
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    castle = Castle(stem, plan, idx=0, arch=a.arch)
                    audit = Audit(castle)
            except Exception as exc:
                say(f"== {stem}: FAILED {type(exc).__name__}: {exc}")
                continue
            d_edges += castle.d_edge
            tot = audit.totals()
            _merge(synth_tot, tot)
            _merge(by_arch.setdefault(arch_key, {}), tot)
            if castle.ps.check[0] != castle.ps.check[1]:
                say(f"   {stem}: pass rebuild {castle.ps.check[0]} != {castle.ps.check[1]}")
            with open(os.path.join(a.out, stem + "_faces.txt"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(summary_lines(stem, tot)) + "\n\n")
                dump_faces(audit, lambda s: fh.write(s + "\n"))
            if a.png:
                draw_sheets(audit, a.out, stem)
        say("")
        for k in sorted(by_arch):
            for line in summary_lines(f"SYNTHETIC {k} x{a.synthetic}", by_arch[k]):
                say(line)
    say("")
    if world_tot:
        for line in summary_lines("TOTAL (cached plans)", world_tot):
            say(line)
        json_out["TOTAL_plans"] = {k: dict(v) for k, v in world_tot.items()}
    if synth_tot:
        for line in summary_lines(f"TOTAL (synthetic, {a.synthetic} per archetype)", synth_tot):
            say(line)
        json_out["TOTAL_synthetic"] = {k: dict(v) for k, v in synth_tot.items()}
    if d_edges:
        ds = sorted(d_edges)
        say(f"D check: room edge to drawn face over {len(ds)} served windows: min {ds[0]:.2f}, median "
            f"{ds[len(ds) // 2]:.2f}, 95% {ds[int(len(ds) * 0.95)]:.2f}, max {ds[-1]:.2f} m (D used: {D_BOX} m, "
            f"{D_CYL} m on a drum)")
    with open(os.path.join(a.out, "summary.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report) + "\n")
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(json_out, fh, indent=1, default=float)
    return 0


if __name__ == "__main__":
    sys.exit(main())
