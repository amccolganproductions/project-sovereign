"""carve -- the carver's finish on hair: gouge cuts and a dark wash in them.

The hair modules (hairmass, longkit, plaitkit, curlkit...) author a smooth
carved MASS; fitted and smooth-shaded it read as "a plastic hat" (user,
2026-11-15). The carved, painted wooden figurines the look is after get their
hair from three simple things:

  LOCKS       where the hair ENDS the edge breaks into a few big tapered
              lobes of uneven width and length. That is AUTHORED, in the hair
              modules (hairmass.lock_drop, seeded per soul by the `locks`
              param head_plan gives it): the hem's own grid makes the lobes,
              and the fit, the hide mask and the settle all see them.
  GOUGE CUTS  the surface is cut into STRANDS, a V cut down each side of a
              strand. The strands run THE WAY THE HAIR GOES (user 11-15, of
              round 1's round "hammered" cuts on bound hair and curls:
              "cracked mud rather than purposeful hair forms"; nothing is
              hammered now):
                loose hair, a bowl, a bob, a beard   down the fall, from the
                                crown out and down to the hem (fall_field);
                bound hair (the cap of a plaited /   to where it is gathered:
                coiled / crown-braided head)         lines that converge on the
                                plait's root, each plait's own, each coil, the
                                coronet (gathered, gathered_cuts), a parting
                                cut down the middle of a two-sided head;
                short hair (shorn, a tonsure, the    small tight chips, their
                balding fringe; cropped, longer)     ends cut too, laid the way
                                hair grows: out from a whorl at the crown,
                                forward to the brow, down the sides and the
                                back (growth_field);
                wavy and curly hair                  no new strands: the cut and
                                the wash go into the grooves it is authored
                                with -- down the S-curves, round the ringlets,
                                between the knobs (creases);
                a lobe of a plait or a coil          along the lobe.
              A cut is one cell of a Voronoi partition of the surface under a
              stretched metric (long along the hair's way, narrow across),
              centres chosen farthest-first; a gathered cap is cut by bearing
              round its sink instead, so its lines run clean and converge.
              The mesh is refined only where it must be: every
              edge that crosses from one cut into the next is split AT the
              crossing, so a row of vertices runs along the bottom of every V
              -- crisp cuts for few triangles, inside a triangle BUDGET.
  THE WASH    paint pooled in the bottom of every cut and worn off what
              stands between: a per-vertex factor that IS the cut (how deep
              the vertex was cut, as a share of a full cut), multiplied into
              the baked AO (COLOR_0.G), which the wood shader already draws as
              "a dark wash settles in the cuts". No texture, no UVs, no client
              change.

This module does the last two to a FITTED hair (or beard) part, whatever style
made it; dress_wardrobe.assemble calls it AFTER the fit, the hide mask and the
settle, so none of them sees it. Cuts only go IN, never deeper than half the
hair's clearance over the skin, and never on the inside of a rolled edge or
under a head covering. Seeded per soul and part.

STRENGTH (env SOVEREIGN_HAIR_CARVE, default DEFAULT_STRENGTH): cut depth and
wash contrast together. 0 = off (the part is returned untouched).
DENSITY (env SOVEREIGN_HAIR_CARVE_DENSITY, default 1): > 1 = smaller, more
cuts, and a triangle budget that much bigger.
"""
from __future__ import annotations

import os
import time
import zlib

import numpy as np
from scipy import sparse
from scipy.sparse import csgraph
from scipy.spatial import cKDTree

from . import base
from . import headkit as hk

DEFAULT_STRENGTH = 0.75       # user 11-15, of 1.0 and 0.5 side by side: "somewhere between"
SLOTS = ("hair", "beard")       # which head items are carved


def strength():
    try:
        return float(os.environ.get("SOVEREIGN_HAIR_CARVE", DEFAULT_STRENGTH))
    except ValueError:
        return DEFAULT_STRENGTH


def density():
    try:
        return max(0.4, float(os.environ.get("SOVEREIGN_HAIR_CARVE_DENSITY", 1.0)))
    except ValueError:
        return 1.0


# what the cuts are, per kind of surface: a cut's full size ACROSS and ALONG the fall (m),
# and the depth of the V between two cuts (m, at strength 1)
KINDS = {
    #          width   length  depth
    "loose": (0.0130, 0.100, 0.0026),   # long hair, a bob, a bowl: long narrow strands down the fall
    # the cap of a braided / plaited head: strands like loose hair's, but run toward the plait's
    # root / each coil (gathered, gathered_cuts; width and length here are unused, the lines are
    # GATHER_W apart): the hair visibly gathers into the braid. (Round 1 hammered
    # it: "cracked mud rather than purposeful hair forms", user 11-15.)
    "bound": (0.0125, 0.065, 0.0024),
    # wavy hair is authored in S-curves (hairmass.carve) and curly hair in ringlets and knobs
    # (curlkit): those forms ARE its strands, so no new ones are cut across them; the cut and
    # the wash go into the grooves it already has (FORMED, creases). Only the depth is used.
    # (Round 1 left wavy uncut -- strands down the fall across the waves read as crumpled paper
    # -- and hammered the curls: "busy and chaotic". Round 2 first cut short strands along the
    # forms: blotchy on the waves, as busy on the curls.)
    "wavy":  (0.0150, 0.034, 0.0022),
    "curly": (0.0120, 0.026, 0.0022),
    # shorn, a tonsure, the balding fringe: small tight chips, fine and dense, laid the way hair
    # grows (growth_field). (Round 1's 9.5 x 32 mm strands down the fall: "looks like long style
    # hair", user 11-15.)
    "crop":  (0.0110, 0.0180, 0.0013),
    "cropped": (0.0120, 0.0300, 0.0017),   # cropped hair: the shorn texture, a little longer
    "braid": (0.0120, 0.032, 0.0016),   # a lobe of a plait / a coil: strands along the lobe
    "beard": (0.0105, 0.045, 0.0018),
}
# Every kind is cut as STRANDS: a V down each side of a cut, none across its ends. (Round 1 also
# HAMMERED bound hair and curls -- round cuts, a V all round: "cracked mud", user 11-15. Nothing
# is hammered now; the code path stays for a kind left out of this list.)
STRANDS = ("loose", "wavy", "curly", "crop", "cropped", "braid", "beard", "bound")
# ... and of those, CHIPS: short cuts whose ENDS are cut too (this share of a side's depth), so
# each reads as one small chisel stroke instead of running on into the next
CHIPS = {"crop": 0.75, "cropped": 0.5}
# the mass under these is refined finer than BASE_EDGE (m) and may spend more triangles (a
# gathered cap: its lines must each cross an edge of their own, or they break into dashes)
FINE_EDGE = {"crop": 0.012, "cropped": 0.014, "bound": 0.011}
# (x the authored count, + a floor, and never more than the third number)
FINE_BUDGET = {"crop": (4.5, 1200, 7000), "cropped": (3.5, 1200, 7500), "bound": (3.5, 1200, 15000)}
# these are cut where the forms they were authored in already are (creases): no new triangles.
# CREASE: the concave curvature (1/m) at which a groove begins to take the cut, and takes all of it
FORMED = ("wavy", "curly")
CREASE = (2.0, 14.0)
# how short hair grows: out from a whorl at the crown (this far behind the top of the head, m),
# turned round it by SWIRL (radians at the whorl, dying away over SWIRL_R m)
CROWN_BACK = 0.045
SWIRL, SWIRL_R = 1.1, 0.05
# two plaits / two coils: the hair is parted down the middle, front to nape; the parting is cut
# this many times a strand's V deep
PARTED = ("hair:plaits", "hair:braids_coiled")
PART_DEEP = 1.6
# a gathered cap (gathered_cuts): its strands are this to twice this wide (m)
GATHER_W = 0.011
GATHER_V = 0.006          # ... and the V of a line is this wide to either side of it (m)
# ... and no line is cut within HEM_KEEP[0] m of the rolled edge of the hairline (full depth from HEM_KEEP[1])
HEM_KEEP = (0.005, 0.016)
UNCUT = ()               # kinds not cut at all (round 1: wavy; it follows its waves now)
BRAID_WASH = 0.6         # a plait's lobes are small and nearly all cut: they take less of the wash
BASE_EDGE = 0.020         # the mass is first refined until no edge is longer (m) ...
# ... inside THE TRIANGLE BUDGET: a carved part may have this many triangles (x its authored
# count, + a floor); if the cuts would need more, they are made bigger until they fit.
BUDGET = (3.0, 1200)
WASH = 0.55               # how far the wash darkens the bottom of a full cut at strength 1 (x COLOR_0.G)
BRAIDED = ("hair:plait", "hair:plaits", "hair:braids_coiled", "hair:crown_braid")
# 2026-12-10 lane H1: the bound styles -- a cap drawn back to a knot at the nape (parted), a plait
# looped in front of each ear (parted), a cap drawn to the Norse knot (gathered at the knot, as
# one plait is at its root: KNOTTED). half_up and collar_loose are loose hair (kind loose / tex).
BRAIDED = BRAIDED + ("hair:chignon", "hair:face_plaits", "hair:norse_knot")  # 2026-12-10 lane H1
PARTED = PARTED + ("hair:chignon", "hair:face_plaits")  # 2026-12-10 lane H1
KNOTTED = ("hair:norse_knot",)  # 2026-12-10 lane H1
# 2026-12-10 lane H2: the kegul's two looped braids (a ring of hair parted down the back, gathered
# into each), the queue's cap gathered to its tie at the nape (NAPE_TIED: its sink is the tail's top)
BRAIDED = BRAIDED + ("hair:kegul", "hair:queue")  # 2026-12-10 lane H2
PARTED = PARTED + ("hair:kegul",)  # 2026-12-10 lane H2
NAPE_TIED = ("hair:queue",)  # 2026-12-10 lane H2
# ... and the fringe crop is cut as cropped hair; so is the sidelocks' head at its cropped length
CROPPED_TOO = ("hair:fringe_crop",)  # 2026-12-10 lane H2


def kind_of(gid, params):
    params = params or {}
    if gid.startswith("beard:"):
        return "beard"
    # short hair first, whatever its texture: it is too short to wave or curl
    if gid in ("hair:shorn", "hair:tonsure") or params.get("balding"):
        return "crop"
    if gid in BRAIDED:
        return "bound"
    if params.get("tex") in ("curly", "wavy"):
        return params["tex"]
    if gid in CROPPED_TOO or (gid == "hair:sidelocks" and params.get("len") != "shoulder"):
        return "cropped"  # 2026-12-10 lane H2
    return "cropped" if gid == "hair:cropped" else "loose"


# ---------------------------------------------------------------------------
# mesh refinement
# ---------------------------------------------------------------------------
def _edges(F):
    """(E, fe): unique sorted edges and each face's three edge ids (v0v1, v1v2, v2v0)."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    E, inv = np.unique(np.sort(e, axis=1), axis=0, return_inverse=True)
    return E, inv.reshape(3, -1).T


def split(F, E, fe, cut, t, attrs):
    """Split the edges `cut` (bool per edge) at parameter t (from E[:,0] to E[:,1]) and
    re-triangulate every face conformingly (1 -> 2, 3 or 4). attrs: {name: (n, ...) array},
    interpolated linearly. -> (F', attrs', is_new (bool per vertex)); the new vertices are
    appended in the order of E[cut]."""
    n = len(next(iter(attrs.values())))
    mid = np.full(len(E), -1, np.int64)
    k = int(cut.sum())
    mid[cut] = n + np.arange(k)
    a, b = E[cut, 0], E[cut, 1]
    tt = np.asarray(t, float)[cut]
    out = {}
    for name, A in attrs.items():
        w = tt.reshape((-1,) + (1,) * (A.ndim - 1))
        out[name] = np.concatenate([A, A[a] * (1 - w) + A[b] * w])
    m = mid[fe]                                   # (faces, 3): the new vertex on each edge or -1
    cnt = (m >= 0).sum(1)
    faces = [F[cnt == 0]]
    # one edge split: rotate it to edge 0
    s1 = cnt == 1
    if s1.any():
        r = np.argmax(m[s1] >= 0, axis=1)
        idx = (np.arange(3)[None, :] + r[:, None]) % 3
        f = np.take_along_axis(F[s1], idx, 1)
        mm = np.take_along_axis(m[s1], idx, 1)[:, 0]
        faces += [np.c_[f[:, 0], mm, f[:, 2]], np.c_[mm, f[:, 1], f[:, 2]]]
    # two edges split: rotate the unsplit one to edge 2
    s2 = cnt == 2
    if s2.any():
        r = (np.argmax(m[s2] < 0, axis=1) + 1) % 3
        idx = (np.arange(3)[None, :] + r[:, None]) % 3
        f = np.take_along_axis(F[s2], idx, 1)
        mm = np.take_along_axis(m[s2], idx, 1)
        faces += [np.c_[mm[:, 0], f[:, 1], mm[:, 1]], np.c_[f[:, 0], mm[:, 0], mm[:, 1]],
                  np.c_[f[:, 0], mm[:, 1], f[:, 2]]]
    s3 = cnt == 3
    if s3.any():
        f, mm = F[s3], m[s3]
        faces += [np.c_[f[:, 0], mm[:, 0], mm[:, 2]], np.c_[mm[:, 0], f[:, 1], mm[:, 1]],
                  np.c_[mm[:, 2], mm[:, 1], f[:, 2]], np.c_[mm[:, 0], mm[:, 1], mm[:, 2]]]
    new = np.zeros(n + k, bool)
    new[n:] = True
    return np.concatenate(faces).astype(np.int64), out, new


# ---------------------------------------------------------------------------
# fields on the surface
# ---------------------------------------------------------------------------
def _smooth(X, E, iters, unit=False):
    deg = np.maximum(np.bincount(E.ravel(), minlength=len(X)).astype(float), 1.0)
    deg = deg.reshape((-1,) + (1,) * (X.ndim - 1))
    for _ in range(iters):
        acc = np.zeros_like(X)
        np.add.at(acc, E[:, 0], X[E[:, 1]])
        np.add.at(acc, E[:, 1], X[E[:, 0]])
        X = 0.5 * X + 0.5 * acc / deg
        if unit:
            X = X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-12)
    return X


def fall_field(P, N, E, axis_xz):
    """The way the hair falls at every vertex (unit, ~tangent): gravity laid on the
    surface; on the crown (where that vanishes) out from the head's axis; on the underside
    of a rolled edge, straight down."""
    g = np.array([0.0, -1.0, 0.0])
    f = g[None, :] - N * (N @ g)[:, None]
    rad = np.c_[P[:, 0] - axis_xz[0], np.zeros(len(P)), P[:, 2] - axis_xz[1]]
    rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-9)
    rad = rad - N * (N * rad).sum(1)[:, None]
    f = f + 0.25 * np.maximum(N[:, 1], 0.0)[:, None] ** 2 * rad
    f = f + (np.maximum(-N[:, 1], 0.0) ** 2)[:, None] * g[None, :]
    f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-9)
    return _smooth(f, E, 3, unit=True)


def _tangent(d, N, fallback):
    f = d - N * (N * d).sum(1)[:, None]
    ln = np.linalg.norm(f, axis=1, keepdims=True)
    return np.where(ln > 1e-4, f / np.maximum(ln, 1e-9), fallback)


def growth_field(P, N, skin, axis_xz, fallback):
    """The way SHORT hair lies: it grows out from a whorl at the crown -- forward over the top
    toward the brow, down over the sides, down the back to the nape -- and turns round the whorl
    itself."""
    top = float(skin[:, 1].max())
    S = skin[skin[:, 1] > top - 0.06]
    crown = S[int(np.argmin(np.linalg.norm(S - np.array([axis_xz[0], top, axis_xz[1] - CROWN_BACK]), axis=1)))]
    d = P - crown
    f = _tangent(d, N, fallback)
    th = SWIRL * np.exp(-(np.linalg.norm(d, axis=1) / SWIRL_R) ** 2)[:, None]
    return f * np.cos(th) + np.cross(N, f) * np.sin(th)


def creases(P, F, E):
    """Where WAVY and CURLY hair is already cut: the bottoms of the forms it was authored in --
    the S-curved grooves of a wave, the turns of a ringlet, between the knobs of a curly crop.
    -> per vertex, 0 (a crest or a plane) .. 1 (the bottom of a sharp groove): how concave the
    surface is across its sharpest bend, from how the normal turns along each edge (Taubin's
    curvature tensor; its most negative principal curvature)."""
    Nf = base.vertex_normals(P, F)
    d = P[E[:, 1]] - P[E[:, 0]]
    L2 = np.maximum((d * d).sum(1), 1e-12)
    k = ((Nf[E[:, 1]] - Nf[E[:, 0]]) * d).sum(1) / L2          # the normal curvature along the edge
    dh = d / np.sqrt(L2)[:, None]
    outer = k[:, None, None] * dh[:, :, None] * dh[:, None, :]
    M = np.zeros((len(P), 3, 3))
    np.add.at(M, E[:, 0], outer)
    np.add.at(M, E[:, 1], outer)
    M /= np.maximum(np.bincount(E.ravel(), minlength=len(P)), 1)[:, None, None]
    T = np.eye(3)[None] - Nf[:, :, None] * Nf[:, None, :]      # in the tangent plane
    w = np.linalg.eigvalsh(T @ M @ T)                          # one eigenvalue ~0 (the normal)
    order = np.argsort(np.abs(w), axis=1)
    m1 = np.take_along_axis(w, order[:, 1:2], 1)[:, 0]
    m2 = np.take_along_axis(w, order[:, 2:3], 1)[:, 0]
    kmin = np.minimum(3 * m1 - m2, 3 * m2 - m1)                 # the principal curvatures' lesser
    c = np.clip((-kmin - CREASE[0]) / (CREASE[1] - CREASE[0]), 0.0, 1.0)
    return np.clip(_smooth(c, E, 1) * 1.25, 0.0, 1.0)


def _sphere(Q):
    """Least-squares sphere through points Q -> (centre, radius)."""
    A = np.c_[2 * Q, np.ones(len(Q))]
    x = np.linalg.lstsq(A, (Q * Q).sum(1), rcond=None)[0]
    c = x[:3]
    return c, float(np.sqrt(max(x[3] + c @ c, 1e-8)))


def gathered(P, cap, sinks, sink_side, side, centre, radius, ph):
    """BOUND hair is drawn from wherever it grows straight to where it is gathered (its sink:
    the nearest of `sinks`, on the vertex's own side of the parting when sink_side is given).
    On a head those lines are the meridians through the sink, so a cap vertex is placed by its
    BEARING round the sink (u, 0..1, as seen from the head's centre; gently warped, so the
    strands between the lines are of uneven width) and its distance from the sink's axis (r, m).
    ph: the warp's phases, (sinks, 3). -> (u, r, which sink) per vertex; NaN / -1 off the cap."""
    n = len(P)
    u, r, k = np.full(n, np.nan), np.full(n, np.nan), np.full(n, -1)
    Q = P[cap]
    D = np.linalg.norm(Q[:, None, :] - sinks[None, :, :], axis=2)
    if sink_side is not None:
        D = D + 1e3 * (side[cap][:, None] != sink_side[None, :])
    kk = np.argmin(D, axis=1)
    ax = sinks - centre
    ax /= np.maximum(np.linalg.norm(ax, axis=1, keepdims=True), 1e-9)
    ref = np.where(np.abs(ax[:, 1:2]) < 0.9, [[0.0, 1.0, 0.0]], [[0.0, 0.0, 1.0]])
    e1 = ref - ax * (ax * ref).sum(1)[:, None]
    e1 /= np.linalg.norm(e1, axis=1, keepdims=True)
    e2 = np.cross(ax, e1)
    v = Q - centre
    v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
    uu = np.arctan2((v * e2[kk]).sum(1), (v * e1[kk]).sum(1)) / (2 * np.pi) % 1.0
    # (the warp must stay monotone -- sum of 2 pi f amp < 1 -- or two bearings fold onto one line)
    for j, (f, amp) in enumerate(((3, 0.012), (7, 0.005), (13, 0.0025))):
        uu = uu + amp * np.sin(2 * np.pi * f * uu + ph[kk, j])
    u[cap] = uu % 1.0
    # (how far apart two meridians are goes with the SINE of the angle from the sink, not the
    # angle: over the brow, 110 degrees from a plait's root, they are already closing again)
    r[cap] = radius * np.sqrt(np.clip(1.0 - (v * ax[kk]).sum(1) ** 2, 0.0, 1.0))
    k[cap] = kk
    return u, r, k


def gathered_cuts(u, r, k, a, b, width, levels=(2, 9)):
    """The lines cut in a gathered cap, per mesh edge (a, b): the bearings 0, 1/2, 1/4, 3/4 ...
    round each sink -- as many of them at a distance r as leave strands `width` to 2 x `width`
    wide there, so the lines CONVERGE on the sink and new ones begin between them further out
    (each fading in as its neighbours draw apart).
    -> (crossed (bool), where on the edge (0..1 from a), how much of a cut (0..1))."""
    ua, ub = u[a], u[b]
    okk = (k[a] >= 0) & (k[a] == k[b])
    ua, ub = np.where(okk, ua, 0.0), np.where(okk, ub, 0.0)
    wrap = np.abs(ua - ub) > 0.5
    ua = np.where(wrap & (ua < ub), ua + 1.0, ua)
    ub = np.where(wrap & (ub < ua - 0.5), ub + 1.0, ub)
    lo, hi = np.minimum(ua, ub), np.maximum(ua, ub)
    L = np.full(len(a), -1)
    bval = np.zeros(len(a))
    for lev in range(levels[0], levels[1] + 1):
        m = 2.0 ** lev
        hit = (L < 0) & (np.floor(lo * m) != np.floor(hi * m)) & okk
        L = np.where(hit, lev, L)
        bval = np.where(hit, np.ceil(lo * m) / m, bval)
    rm = 0.5 * (np.where(okk, r[a], 0.0) + np.where(okk, r[b], 0.0))
    want = np.log2(np.maximum(2 * np.pi * rm / width, 1e-6))      # the level whose strands are `width` wide here
    s = np.where(L >= 0, np.clip(want - L + 1.0, 0.0, 1.0), 0.0)
    s = np.where(L == levels[0], 1.0, s) * (L >= 0)
    den = ub - ua
    t = np.clip((bval - ua) / np.where(np.abs(den) > 1e-9, den, 1.0), 0.05, 0.95)
    return s > 0.02, t, s


def gathered_profile(u, r, width, half, levels=(2, 9)):
    """How much of a cut a cap vertex at (u, r) takes: 1 on a line, falling to 0 at "half" m to
    either side of it (the V's half width), by the same lines and fades as gathered_cuts. EVERY
    vertex of the cap is cut by this, not only those on the lines: a line seldom runs along the
    mesh, and with only its own vertices cut each vertex between two lines stood up as a little
    pyramid (the cap read as pebbles)."""
    want = np.log2(np.maximum(2 * np.pi * r / width, 1e-6))
    out = np.zeros(len(u))
    for lev in range(levels[0], levels[1] + 1):
        m = 2.0 ** lev
        d = np.abs(u * m - np.round(u * m)) / m * 2 * np.pi * r            # m, to the nearest line of this level
        s = np.ones(len(u)) if lev == levels[0] else np.clip(want - lev + 1.0, 0.0, 1.0)
        out = np.maximum(out, s * np.clip(1.0 - d / half, 0.0, 1.0))
    return out


def components(n, E):
    A = sparse.coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(n, n))
    return csgraph.connected_components(A, directed=False)[1]


def cells(rng, P, N, fall, ok, size, jit=0.3):
    """The cuts: a Voronoi partition of the vertices `ok` under a stretched metric,
    centres chosen farthest-first (so they cover the surface evenly) with a size of
    their own each. size = (width, length, thickness) per vertex.
    -> (cell per vertex (-1 = none), the centre vertices, their size factors, the
    cross-fall direction per vertex)."""
    n = len(P)
    cross = np.cross(N, fall)
    cross /= np.maximum(np.linalg.norm(cross, axis=1, keepdims=True), 1e-9)
    idx = np.nonzero(ok)[0]
    cell = np.full(n, -1)
    if len(idx) < 8:
        return cell, np.zeros(0, np.int64), np.ones(0), cross
    Q = P[idx]
    centres, scales = [], []
    D1 = np.full(len(idx), np.inf)
    own = np.full(len(idx), -1)
    noise = 1.0 + 0.25 * rng.random(len(idx))
    nxt = int(rng.integers(len(idx)))
    for _ in range(6000):
        c = idx[nxt]
        sc = float(np.exp(rng.uniform(-jit, jit)))
        d = Q - P[c]
        d = np.sqrt(((d @ fall[c]) / (size[c, 1] * sc)) ** 2 + ((d @ cross[c]) / (size[c, 0] * sc)) ** 2
                    + ((d @ N[c]) / (size[c, 2] * sc)) ** 2)
        closer = d < D1
        own = np.where(closer, len(centres), own)
        D1 = np.minimum(D1, d)
        centres.append(c)
        scales.append(sc)
        nxt = int(np.argmax(D1 * noise))
        if D1[nxt] < 0.62:
            break
    cell[idx] = own
    return cell, np.array(centres), np.array(scales), cross


# ---------------------------------------------------------------------------
# the part
# ---------------------------------------------------------------------------
def _dense(joints, weights, n):
    D = np.zeros((len(joints), n))
    np.add.at(D, (np.arange(len(joints))[:, None], np.asarray(joints, np.int64)), np.asarray(weights, float))
    return D


def carve_part(g, body, gid, params, seed, s=None, dens=None, covers=()):
    """The carver's finish on one fitted hair (or beard) part `g` (positions, indices,
    joints, weights, trim ...). -> a new part dict (more vertices; `wash` per vertex, 1 =
    untouched) or g itself when there is nothing to do. covers: the vertices of the head
    coverings worn over it (hair under a coif is left uncut: nobody sees it)."""
    s = strength() if s is None else s
    dens = density() if dens is None else dens
    if s <= 0 or len(g["indices"]) < 8 or kind_of(gid, params) in UNCUT:
        return g
    head = hk.Head(body)
    frame = {"axis": np.asarray(head.axis if hasattr(head, "axis") else [head.C[0], head.C[2]], float),
             "joints": len(body.names), "skin": np.asarray(body.V, float)}
    dump = os.environ.get("SOVEREIGN_HAIR_CARVE_DUMP")
    if dump:                                    # look-dev: the inputs, for garments/carve_look.py
        import pickle
        os.makedirs(dump, exist_ok=True)
        with open(os.path.join(dump, str(seed).replace(":", "_") + ".pkl"), "wb") as f:
            pickle.dump(dict(g={k: g[k] for k in ("positions", "indices", "joints", "weights", "trim") if k in g},
                             frame=frame, gid=gid, params=params, seed=seed,
                             covers=[np.asarray(c) for c in covers]), f)
    out = dict(g)
    out.update(carve_mesh(g, frame, gid, params, seed, s, dens, covers))
    return out


def carve_mesh(g, frame, gid, params, seed, s, dens=1.0, covers=()):
    """carve_part's work, on plain arrays. frame: the head's axis (x, z), the skin's
    vertices and the joint count. -> the changed keys of the part."""
    F0 = np.asarray(g["indices"], np.int64)
    t_start = time.perf_counter()
    rng = np.random.default_rng(zlib.crc32(str(seed).encode()))
    kind = kind_of(gid, params)
    nj = int(max(np.asarray(g["joints"]).max() + 1, frame["joints"]))
    trim0 = np.asarray(g.get("trim") if g.get("trim") is not None else np.zeros(len(g["positions"])), float)
    P0 = np.asarray(g["positions"], float)
    # what a head covering hides (hair under a coif): never refined, never cut
    hid = np.zeros(len(P0))
    N0 = base.vertex_normals(P0, F0)
    for C in covers:
        if len(C):
            C = np.asarray(C, float)
            dc, ic = cKDTree(C).query(P0)
            hid = np.maximum(hid, ((dc < 0.02) & (((C[ic] - P0) * N0).sum(1) > 0.0)).astype(float))
    if kind in FORMED:
        # wavy / curly: the cut and the wash go into the grooves the mass already has
        S = frame["skin"]
        dskin, near = cKDTree(S).query(P0)
        okv = (((P0 - S[near]) * N0).sum(1) > 0) & (trim0 < 0.5) & (hid < 0.5)
        cav = np.where(okv, creases(P0, F0, base.mesh_edges(F0)), 0.0)
        depth = KINDS[kind][2] * s
        cut = np.minimum(depth * cav, np.clip(0.5 * (dskin - 0.002), 0.0, None))
        P = P0 - N0 * cut[:, None]
        if os.environ.get("SOVEREIGN_HAIR_CARVE_DEBUG"):
            print(f"  carve {gid} [{kind}] {len(F0)} t, creased: {int((cav > 0.5).sum())} of {len(P0)} vertices "
                  f"in a groove, {time.perf_counter() - t_start:.2f} s", flush=True)
        return dict(positions=P, normals=base.vertex_normals(P, F0),
                    wash=1.0 - np.clip(WASH * s, 0.0, 0.8) * cav)
    attrs0 = {"P": P0, "W": _dense(g["joints"], g["weights"], nj), "T": trim0, "C": hid}
    bud = FINE_BUDGET.get(kind, BUDGET)
    budget = bud[0] * len(F0) * dens + bud[1]
    if len(bud) > 2:
        budget = min(budget, bud[2] * dens)

    # the mass refined to BASE_EDGE (coarser if that alone would take 45% of the budget)
    edge = FINE_EDGE.get(kind, BASE_EDGE)
    for _ in range(8):
        F, attrs = F0, attrs0
        for _p in range(3):
            E, fe = _edges(F)
            p = attrs["P"]
            cut = (np.linalg.norm(p[E[:, 0]] - p[E[:, 1]], axis=1) > edge) & (attrs["C"][E[:, 0]] < 0.5) \
                & (attrs["C"][E[:, 1]] < 0.5)
            if not cut.any():
                break
            F, attrs, _ = split(F, E, fe, cut, np.full(len(E), 0.5), attrs)
        if len(F) <= max(0.45 * budget, len(F0)):
            break
        edge *= 1.3
    else:
        F, attrs = F0, attrs0
    P = attrs["P"]
    E = base.mesh_edges(F)
    N = base.smooth_vertex_normals(P, F, iters=2)
    fall = fall_field(P, N, E, frame["axis"])
    is_trim = attrs["T"] > 0.5

    # ---- what each vertex is: the mass, or a lobe of a plait / a coil ---------------
    comp = components(len(P), E)
    kinds = np.full(len(P), kind, dtype=object)
    if gid in BRAIDED:
        top = comp[int(np.argmax(P[:, 1]))]           # the cap holds the crown
        sizes = np.bincount(comp)
        for c in np.unique(comp):
            sel = comp == c
            if c == top and sizes[c] >= 0.25 * sizes.max():
                continue
            kinds[sel] = "braid"
            if np.ptp(P[sel], axis=0).max() < 0.09 and sel.sum() >= 6:
                # a lobe: its strands run along its own length
                ax = np.linalg.svd(P[sel] - P[sel].mean(0), full_matrices=False)[2][0]
                if ax[1] > 0:
                    ax = -ax
                f = ax[None, :] - N[sel] * (N[sel] @ ax)[:, None]
                ln = np.linalg.norm(f, axis=1, keepdims=True)
                fall[sel] = np.where(ln > 0.2, f / np.maximum(ln, 1e-9), fall[sel])
    # ---- which way the cuts run where it is not simply down the fall ----------------
    ax_x = float(frame["axis"][0])
    side_v = P[:, 0] > ax_x
    parted = np.zeros(len(P), bool)
    cap = kinds == "bound"
    br = kinds == "braid"
    pol_u = pol_r = pol_k = None
    if cap.sum() >= 8 and br.any():
        # bound hair runs to where it is gathered: the plait's root, each plait's own, each coil
        # (a crown braid: up to the coronet from below and out to it from the crown, which is
        # the lines through the crown)
        Pb, sb = P[br], side_v[br]
        centre, radius = _sphere(P[cap])
        sinks, sink_side = [], None
        if gid == "hair:plait":
            sinks = [Pb[Pb[:, 1] > Pb[:, 1].max() - 0.02].mean(0)]
        elif gid in PARTED:
            sink_side = []
            for sd in (False, True):
                q = Pb[sb == sd]
                if len(q):
                    sinks.append((q[q[:, 1] > q[:, 1].max() - 0.02] if gid == "hair:plaits" else q).mean(0))
                    sink_side.append(sd)
            sink_side = np.array(sink_side) if len(sinks) == 2 else None
            if sink_side is not None:
                parted = cap
        elif gid in KNOTTED:  # 2026-12-10 lane H1: the lines run to the knot (its top), as to a plait's root
            sinks = [Pb[Pb[:, 1] > Pb[:, 1].max() - 0.02].mean(0)]
        else:
            sinks = [centre + np.array([0.0, radius, 0.0])]
        if gid in NAPE_TIED:  # 2026-12-10 lane H2: drawn back to the tie, as a plait's root
            sinks = [Pb[Pb[:, 1] > Pb[:, 1].max() - 0.02].mean(0)]
        if len(sinks):
            sinks = np.array(sinks)
            pol_ph = rng.uniform(0, 2 * np.pi, (len(sinks), 3))
            pol_u, pol_r, pol_k = gathered(P, cap, sinks, sink_side, side_v, centre, radius, pol_ph)
    crop = np.isin(kinds, tuple(CHIPS))
    if crop.any():
        fall[crop] = growth_field(P[crop], N[crop], frame["skin"], frame["axis"], fall[crop])
    K = np.array([KINDS[k] for k in kinds], float)
    width, length, depth = K[:, 0] / dens, K[:, 1] / dens, K[:, 2] * s

    # ---- the skin under it: no cut deeper than half the clearance -------------------
    S = frame["skin"]
    dskin, near = cKDTree(S).query(P)
    outward = ((P - S[near]) * N).sum(1) > 0            # False: the inside of a rolled edge
    room = np.clip(0.5 * (dskin - 0.002), 0.0, None)

    # ---- THE CUTS -------------------------------------------------------------------
    ok = outward & ~is_trim & (attrs["C"] < 0.5)
    # a vertex ON the bottom of the V wherever an edge crosses from one cut into the next;
    # within the triangle budget (bigger cuts until they fit)
    E2, fe = _edges(F)
    a, b = E2[:, 0], E2[:, 1]
    grow = 1.0
    polar = pol_u is not None
    ok_cells = ok & ~cap if polar else ok        # a gathered cap is cut in lines to its sink, not in cells
    # THE PARTING: an edge over the middle of a parted cap is cut there, whatever cuts it is in
    part_e = parted[a] & parted[b] & (side_v[a] != side_v[b]) & ok[a] & ok[b]
    pol_e = np.zeros(len(E2), bool)
    for _ in range(14):
        size = np.c_[width * grow, length * grow, np.full(len(P), 0.012 * grow)]
        cell, centres, scales, cross = cells(np.random.default_rng(int(rng.integers(1 << 31))), P, N, fall,
                                             ok_cells, size)
        vor_e = (cell[a] != cell[b]) & (cell[a] >= 0) & (cell[b] >= 0)
        if polar:
            pol_e, pol_t, pol_s = gathered_cuts(pol_u, pol_r, pol_k, a, b, GATHER_W * grow / dens)
            pol_e = pol_e & ok[a] & ok[b] & ~part_e
        crossing = vor_e | pol_e | part_e
        if len(F) + 2 * int(crossing.sum()) <= budget:
            break
        grow *= 1.22
    tt = np.full(len(E2), 0.5)
    side_e = np.zeros(len(E2))
    deep_e = np.ones(len(E2))
    if pol_e.any():
        tt[pol_e], side_e[pol_e] = pol_t[pol_e], pol_s[pol_e]
    if part_e.any():
        # the parting: split ON the middle, a full cut and deeper
        dx = P[b[part_e], 0] - P[a[part_e], 0]
        tt[part_e] = np.clip((ax_x - P[a[part_e], 0]) / np.where(np.abs(dx) > 1e-9, dx, 1.0), 0.05, 0.95)
        side_e[part_e], deep_e[part_e] = 1.0, PART_DEEP
    if vor_e.any():
        ia, ib = a[vor_e], b[vor_e]

        def dto(pts, c):
            cc = centres[c]
            d = pts - P[cc]
            return np.sqrt(((d * fall[cc]).sum(1) / (size[cc, 1] * scales[c])) ** 2
                           + ((d * cross[cc]).sum(1) / (size[cc, 0] * scales[c])) ** 2
                           + ((d * N[cc]).sum(1) / (size[cc, 2] * scales[c])) ** 2)
        g0 = dto(P[ia], cell[ia]) - dto(P[ia], cell[ib])       # < 0: a is in its own cut
        g1 = dto(P[ib], cell[ia]) - dto(P[ib], cell[ib])       # > 0
        den = g0 - g1
        tc = np.where(np.abs(den) > 1e-9, g0 / np.where(np.abs(den) > 1e-9, den, 1.0), 0.5)
        tt[vor_e] = np.clip(tc, 0.2, 0.8)
        # is the border crossed here the SIDE of two strands (1) or where one ends on the
        # next (0)? By the two cuts' centres, in cut widths across / cut lengths along the
        # fall: the same answer all along one border, so a V runs unbroken down a strand.
        ca_, cb_ = centres[cell[ia]], centres[cell[ib]]
        dv = P[cb_] - P[ca_]
        cu = np.abs((dv * cross[ca_]).sum(1)) / size[ca_, 0]
        cf = np.abs((dv * fall[ca_]).sum(1)) / size[ca_, 1]
        side_e[vor_e] = np.clip((cu / np.maximum(np.hypot(cu, cf), 1e-9) - 0.45) / 0.3, 0.0, 1.0)
    side, deep = side_e[crossing], deep_e[crossing]
    attrs = {"P": P, "W": attrs["W"], "T": attrs["T"], "room": room, "depth": depth, "ok": ok.astype(float),
             "N": N, "S": np.isin(kinds, STRANDS).astype(float), "B": (kinds == "braid").astype(float),
             "Ch": np.array([CHIPS.get(k, 0.0) for k in kinds], float), "Cap": cap.astype(float)}
    n_pre = len(F)
    F, attrs, new = split(F, E2, fe, crossing, tt, attrs)
    if os.environ.get("SOVEREIGN_HAIR_CARVE_DEBUG"):
        print(f"  carve {gid} [{kind}] {len(F0)} t -> refined {n_pre} -> {len(F)} t; {len(centres)} cuts, "
              f"grow {grow:.2f}, budget {budget:.0f}, {time.perf_counter() - t_start:.2f} s", flush=True)
    P = attrs["P"]
    okf = attrs["ok"] > 0.5
    strand = attrs["S"] > 0.5
    # THE V BETWEEN TWO CUTS: the new vertices lie along its bottom. Strands: only down a
    # cut's SIDES (its ends run on into the next strand); hammered: all round.
    groove = np.zeros(len(P))
    groove[new] = side
    groove[new & ~strand] = 1.0
    chip = new & (attrs["Ch"] > 0.0)
    groove[chip] = np.maximum(groove[chip], attrs["Ch"][chip])       # a chip's ends are cut too
    mult = np.ones(len(P))
    mult[new] = deep
    if polar:
        # a gathered cap: every vertex by how near a line (or the parting) it lies
        capf = attrs["Cap"] > 0.5
        u2, r2, _ = gathered(P, capf, sinks, sink_side, P[:, 0] > ax_x, centre, radius, pol_ph)
        prof = gathered_profile(u2[capf], r2[capf], GATHER_W * grow / dens, GATHER_V)
        if parted.any():
            prof = np.maximum(prof, PART_DEEP * np.clip(1.0 - np.abs(P[capf, 0] - ax_x) / GATHER_V, 0.0, 1.0))
        # ... but not at the hem: a line (above all the parting) cut through the rolled edge of the
        # hairline opened a black notch in the brow, down to where the hide mask has dropped the skin
        rim = ~okf
        if rim.any():
            d_rim = cKDTree(P[rim]).query(P[capf])[0]
            prof = prof * np.clip((d_rim - HEM_KEEP[0]) / (HEM_KEEP[1] - HEM_KEEP[0]), 0.0, 1.0)
        groove[capf], mult[capf] = prof, 1.0
    cut = np.where(okf, np.minimum(attrs["depth"] * groove * mult, attrs["room"]), 0.0)
    Nn = attrs["N"] / np.maximum(np.linalg.norm(attrs["N"], axis=1, keepdims=True), 1e-9)
    P = P - Nn * cut[:, None]
    # THE WASH is the cut itself: how deep this vertex was cut, as a share of a full cut
    cavity = np.clip(cut / np.maximum(attrs["depth"], 1e-6), 0.0, 1.0) * np.where(attrs["B"] > 0.5, BRAID_WASH, 1.0)
    wash = 1.0 - np.clip(WASH * s, 0.0, 0.8) * cavity
    wash[attrs["T"] > 0.5] = 1.0
    joints, weights = base.top4(attrs["W"])
    return dict(positions=P, indices=F.astype(np.asarray(g["indices"]).dtype), joints=joints, weights=weights,
                normals=base.vertex_normals(P, F), trim=(attrs["T"] > 0.5).astype(float), wash=wash)
