"""Cutting helpers for the CLOTHES lane -- additive to tailor.py, which is left
untouched. tailor.bodice() cuts the body's surface by keeping whole faces,
which is right for the torso (5 cm edges) but not for the legs, whose LOD
edges run 7 cm: a boot top or a hose ankle cut that way zig-zags by a hand's
breadth. Here the body surface is CLIPPED along scalar fields instead (a
plane, a height, a distance along the arm), so every opening is a clean line
through the triangles, and the clipped piece is then lifted off the skin and
smoothed like a bodice.

  extract()   a piece of the body surface: faces of a region, clipped where
              every field >= 0; carries normals and per-vertex attributes
  shell()     lift a piece off the skin by an ease, smooth it (openings
              pinned), keep it clear of the body
  add_lips()  roll every open edge of a Mesh (tailor.lip on each loop)
  skirt2()    tailor.skirt with the flare, flutes and hem height free to vary
              round the body (a lady's gown fuller behind, a habit's heavy folds)
  cut_wedges()   open slits in a skirt (the hauberk is split for riding)
  band()      a belt: a short vertical band round the torso
  subdivide() 1 -> 4 midpoint subdivision (fine enough for quilting channels)
"""
from __future__ import annotations

import os

import numpy as np

from . import base, tailor


# ---------------------------------------------------------------------------
# clipping
# ---------------------------------------------------------------------------
def _clip_once(V, F, A, s, tsnap):
    inside = s >= 0
    fin = inside[F]
    faces = [tuple(int(x) for x in f) for f in F[fin.all(1)]]
    mixed = F[fin.any(1) & ~fin.all(1)]
    n0 = len(V)
    newV, newA, cache = [], {k: [] for k in A}, {}

    def cross(a, b):                      # a inside, b outside
        key = (a, b)
        if key in cache:
            return cache[key]
        t = s[a] / (s[a] - s[b])
        if t < tsnap:
            idx = a                       # the crossing is at `a`: no sliver
        else:
            idx = n0 + len(newV)
            newV.append(V[a] + t * (V[b] - V[a]))
            for k in A:
                newA[k].append(A[k][a] + t * (A[k][b] - A[k][a]))
        cache[key] = idx
        return idx

    for f in mixed:
        poly = []
        for i in range(3):
            a, b = int(f[i]), int(f[(i + 1) % 3])
            if inside[a]:
                poly.append(a)
            if inside[a] != inside[b]:
                poly.append(cross(a, b) if inside[a] else cross(b, a))
        q = [p for k, p in enumerate(poly) if p != poly[k - 1]] if len(poly) > 1 else poly
        if len(set(q)) < 3:
            continue
        for k in range(1, len(q) - 1):
            if len({q[0], q[k], q[k + 1]}) == 3:
                faces.append((q[0], q[k], q[k + 1]))
    if newV:
        V = np.vstack([V, np.array(newV)])
        A = {k: np.concatenate([A[k], np.array(newA[k])]) for k in A}
    F2 = np.array(faces, np.int64).reshape(-1, 3)
    used = np.unique(F2)
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(len(used))
    return V[used], remap[F2], {k: A[k][used] for k in A}


def fix_bowties(V, F, A):
    """Give every 'bow-tie' vertex -- one where two separate stretches of
    open edge meet, as when two cuts pass through the same vertex -- one copy
    per fan of faces round it. base.boundary_loops follows one successor per
    vertex and never returns from a bow-tie (it hung the first sideless
    surcoat, whose opening touched the hip line at a single vertex)."""
    F = F.copy()
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    es = np.sort(e, axis=1)
    _, inv, cnt = np.unique(es, axis=0, return_inverse=True, return_counts=True)
    b = e[cnt[inv] == 1]
    out_deg = np.bincount(b[:, 0], minlength=len(V))
    bad = np.nonzero(out_deg > 1)[0]
    if not len(bad):
        return V, F, A
    V = list(V)
    A = {k: list(v) for k, v in A.items()}
    for v in bad:
        fi = np.nonzero((F == v).any(axis=1))[0]
        # fans: faces round v joined through an edge that contains v
        comp = -np.ones(len(fi), int)
        c = 0
        for s0 in range(len(fi)):
            if comp[s0] >= 0:
                continue
            stack = [s0]
            comp[s0] = c
            while stack:
                k = stack.pop()
                ek = set(F[fi[k]]) - {v}
                for j in range(len(fi)):
                    if comp[j] < 0 and (set(F[fi[j]]) - {v}) & ek:
                        comp[j] = c
                        stack.append(j)
            c += 1
        for cc in range(1, c):
            nv = len(V)
            V.append(V[v])
            for k in A:
                A[k].append(A[k][v])
            for k in np.nonzero(comp == cc)[0]:
                F[fi[k]][F[fi[k]] == v] = nv
    return np.array(V), F, {k: np.array(v) for k, v in A.items()}


def split(V, F, A, s, tsnap=0.15):
    """Cut every face that the zero line of the field `s` crosses, keeping
    BOTH sides (a clip that discards nothing): afterwards no face straddles
    the line. Crossings within tsnap of an end reuse that vertex."""
    pos = s >= 0
    fin = pos[F]
    whole = fin.all(1) | (~fin).all(1)
    faces = [tuple(int(x) for x in f) for f in F[whole]]
    n0 = len(V)
    newV, newA, cache = [], {k: [] for k in A}, {}

    def cross(a, b):
        key = (min(a, b), max(a, b))
        if key in cache:
            return cache[key]
        t = s[a] / (s[a] - s[b])
        if t < tsnap:
            idx = a
        elif t > 1 - tsnap:
            idx = b
        else:
            idx = n0 + len(newV)
            newV.append(V[a] + t * (V[b] - V[a]))
            for k in A:
                newA[k].append(A[k][a] + t * (A[k][b] - A[k][a]))
        cache[key] = idx
        return idx

    for f in F[~whole]:
        sides = ([], [])
        for i in range(3):
            a, b = int(f[i]), int(f[(i + 1) % 3])
            sides[0 if pos[a] else 1].append(a)
            if pos[a] != pos[b]:
                c = cross(a, b)
                sides[0].append(c)
                sides[1].append(c)
        for poly in sides:
            q = [p_ for k, p_ in enumerate(poly) if p_ != poly[k - 1]] if len(poly) > 1 else poly
            for k in range(1, len(q) - 1):
                if len({q[0], q[k], q[k + 1]}) == 3:
                    faces.append((q[0], q[k], q[k + 1]))
    if newV:
        V = np.vstack([V, np.array(newV)])
        A = {k: np.concatenate([A[k], np.array(newA[k])]) for k in A}
    return V, np.array(faces, np.int64).reshape(-1, 3), A


def extract(body, vmask, fields=(), attrs=None, tsnap=0.15):
    """The body surface over the faces whose three vertices are all in
    `vmask`, clipped to where every field f(V, A) >= 0 (fields are evaluated
    on the running piece, so a later field sees the earlier cuts' vertices).
    Returns V (on the skin), N (unit normals), F, A (attributes: always
    'N', 'arm' (arm+hand weight) and 'foot'; plus any given)."""
    fk = vmask[body.F].all(axis=1)
    used = np.unique(body.F[fk])
    remap = -np.ones(len(body.V), np.int64)
    remap[used] = np.arange(len(used))
    V = body.V[used].copy()
    F = remap[body.F[fk]]
    A = {"N": body.N[used].copy(),
         "arm": body.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R",
                            "hand.L", "hand.R")[used],
         "foot": body.weight("foot.L", "foot.R")[used]}
    for k, v in (attrs or {}).items():
        A[k] = np.asarray(v, float)[used]
    for f in fields:
        V, F, A = _clip_once(V, F, A, f(V, A), tsnap)
    V, F, A = fix_bowties(V, F, A)
    N = A["N"] / np.maximum(np.linalg.norm(A["N"], axis=1, keepdims=True), 1e-12)
    return V, N, F, A


def arms_hang(body, max_deg=30.0):
    """True when the body's rest pose has the upper arms hanging (within
    max_deg of straight down): the ship bake's relaxed-standing rest
    (ship/relaxed.py), not the A-pose."""
    S, E = body.joint("upperarm.L"), body.joint("forearm.L")
    a = (E - S) / np.linalg.norm(E - S)
    return bool(np.degrees(np.arccos(np.clip(-a[1], -1, 1))) <= max_deg)


# ---------------------------------------------------------------------------
# the armpit crease of a hanging arm (Lane T)
# ---------------------------------------------------------------------------
# With the arms hanging in the rest pose the inner arm lies 0-2 cm off the
# flank under the armpit. A bodice is cut from that skin as one sheet and
# lifted along the skin normal by its ease, then smoothed: there the flank's
# cloth was lifted INTO the arm and the arm's into the flank, push_out threw
# each onto the other's surface, and the smoothing slid them across the gap
# -- on the neutral a cote had 68 torso-zone vertices lying on the arm (bound
# to the flank) and 106 standing in the air across the armpit. Every fit then
# fought it (fit.arm_wall dragged them 7-9 cm) and the cloth folded at the
# front of each armpit: the dark notch. The fix is at the cut: in the crease
# the cloth lies close on its own skin (CREASE_EASE) and is held there through
# the smoothing; fit.tension does not fill it.
CREASE_REACH = (0.040, 0.015)    # crease weight 0 .. 1 by the distance across the gap (m)
CREASE_EASE = 0.005
_CREASE = {}


def crease_weight(body):
    """0..1 per BODY vertex: how deep it lies in the armpit crease of a
    hanging arm -- close (CREASE_REACH) to the OTHER part (arm skin for a
    torso vertex, torso skin for an arm vertex) across a gap, i.e. with that
    skin FACING it (normals opposed), below the shoulder joints. Zero in an
    A-pose rest (arms_hang) and on the LOD."""
    key = (id(body), len(body.V))
    if key in _CREASE:
        return _CREASE[key]
    c = np.zeros(len(body.V))
    if getattr(body, "mesh", "lod") != "lod" and arms_hang(body):
        from scipy.spatial import cKDTree
        armw = body.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")
        y_top = min(body.joint("upperarm.L")[1], body.joint("upperarm.R")[1]) - 0.01
        below = body.V[:, 1] < y_top
        arm = armw > 0.5
        for mine, other in ((arm, ~arm), (~arm, arm)):
            src = np.nonzero(mine & below)[0]
            dst = np.nonzero(other & below)[0]
            if not len(src) or not len(dst):
                continue
            d, j = cKDTree(body.V[dst]).query(body.V[src], k=8)
            j = dst[j]
            facing = (body.N[src][:, None, :] * body.N[j]).sum(2)
            # the nearest of those whose skin faces this one across the gap
            dd = np.where(facing < -0.25, d, np.inf).min(1)
            c[src] = base.smoothstep(CREASE_REACH[0], CREASE_REACH[1], dd)
        # fade in over the top 3 cm under the armpit (no step at the shoulder)
        c *= base.smoothstep(y_top, y_top - 0.03, body.V[:, 1])
    _CREASE[key] = c
    return c


def armscye_split(body, V, F, A):
    """The set-in sleeve's SEAM as a clean edge line (Lane T; ship mesh): the
    piece is split along the arm's 0.5 weight line, which runs over the
    shoulder point and down the armpit folds, so the sleeve zone (arm > 0.5)
    and the bodice meet on one ring of vertices that fit.seam_groove sinks
    into a carved groove (on the clipped-by-faces line it zig-zagged). Only
    on a piece with real sleeves (arm weight > 0.9 somewhere); the LOD and a
    sleeveless piece are returned as they are. ~+5% triangles."""
    if getattr(body, "mesh", "lod") == "lod" or A["arm"].max() < 0.9:
        return V, F, A
    # (two more lines either side, for the groove's walls, cost 8% more
    # triangles for a groove no easier to see: one line)
    V, F, A = split(V, F, A, A["arm"] - 0.5, tsnap=0.2)
    on = np.abs(A["arm"] - 0.5) < 0.02
    A["arm"] = np.where(on, 0.5, A["arm"])
    V, F, A = fix_bowties(V, F, A)
    return V, F, A


def push_own(P, body, gap, arm):
    """tailor.push_out, each piece of cloth off its OWN skin in a relaxed rest:
    `arm` = the arm weight of the skin each vertex was cut from (A['arm']);
    torso cloth clears the skin that is not arm, sleeve cloth the arm's
    (under the armpit the inner arm lies inside the flank and the nearest
    skin was the other one's). Plain push_out on an A-pose rest / the LOD."""
    if getattr(body, "mesh", "lod") == "lod" or not arms_hang(body) or os.environ.get("TAILOR_OWN", "1") != "1":
        return tailor.push_out(P, body, gap)
    armw_b = body.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")
    on_arm = (armw_b[body.F] > 0.5).all(axis=1)
    P = P.copy()
    arm = np.asarray(arm, float)
    for sel, ok in ((arm < 0.3, ~on_arm), (arm > 0.7, on_arm), ((arm >= 0.3) & (arm <= 0.7), None)):
        if sel.any():
            P[sel] = tailor.push_out(P[sel], body, gap, face_ok=ok)
    return P


def crease_ease(ease, crease):
    """A bodice's ease, closed down to CREASE_EASE in the armpit crease."""
    ease = np.asarray(ease, float)
    return ease + crease * (np.minimum(ease, CREASE_EASE) - ease)


def above_with_arms(body, y):
    """The vertex mask a torso garment is cut from: everything at or above
    height y -- and, when the arms hang (arms_hang), the whole of both arms
    and hands, which hang below a hip or waist line; the garment's own arm
    fields then cut the sleeve at the wrist (or take it off)."""
    keep = body.V[:, 1] >= y
    if arms_hang(body):
        keep |= body.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R",
                            "hand.L", "hand.R") > 0.5
    return keep


def off_arms(field):
    """Wrap a height field (a waist seam, a hem line) so it never cuts a
    hanging arm (A['arm'] > 0.5): with the arms down the forearm lies below
    the waist and the field took the sleeve off at the waist."""
    def f(V, A):
        v = np.asarray(field(V, A), float)
        return np.where(A["arm"] > 0.5, np.maximum(v, 1.0), v)
    return f


def loop_mask(n, loops):
    m = np.zeros(n, bool)
    for l in loops:
        m[l] = True
    return m


def shell(body, V, N, F, ease, smooth_iters=6, min_gap=0.004, loop_keep=None, pin=None):
    """Lift the piece off the skin by `ease` (per vertex, metres along the
    skin normal), smooth everything but the openings, then keep it >= min_gap
    clear of the body. loop_keep: low-pass every opening to this many
    harmonics (None = leave the clean clipped line as it is)."""
    P = V + np.asarray(ease, float)[:, None] * N
    loops = base.boundary_loops(F)
    on_loop = loop_mask(len(P), loops)
    fixed = on_loop | (pin if pin is not None else False)
    P = base.laplacian_smooth(P, F, ~fixed, iters=body.iters(smooth_iters) if hasattr(body, "iters") else smooth_iters)
    if loop_keep:
        for l in loops:
            if len(l) > 2 * loop_keep + 2:
                P[l] = P[l] + 0.85 * (base.lowpass_loop(P[l], keep=loop_keep) - P[l])
        P = base.laplacian_smooth(P, F, ~fixed, iters=2)
    P = tailor.push_out(P, body, min_gap)
    return P, loops


def add_lips(m, loops, zone=None, roll=0.004, depth=0.010):
    """Roll each open edge; returns the new inner rim ids per loop."""
    out = []
    for l in loops:
        e, n = tailor.edge_directions(m.V, np.array(m.F), l)
        out.append(tailor.lip(m, l, e, n, zone, roll=roll, depth=depth))
    return out


def subdivide(V, F, attrs=None):
    """1 -> 4 midpoint subdivision. attrs: per-vertex arrays, averaged onto
    the new midpoints (bools become 'both ends')."""
    E = base.mesh_edges(F)
    key = {(int(a), int(b)): len(V) + i for i, (a, b) in enumerate(E)}
    mid = 0.5 * (V[E[:, 0]] + V[E[:, 1]])
    V2 = np.vstack([V, mid])
    A2 = {}
    for k, a in (attrs or {}).items():
        a = np.asarray(a)
        if a.dtype == bool:
            A2[k] = np.r_[a, a[E[:, 0]] & a[E[:, 1]]]
        else:
            A2[k] = np.concatenate([a, 0.5 * (a[E[:, 0]] + a[E[:, 1]])])

    def k_(a, b):
        return key[(a, b) if a < b else (b, a)]

    F2 = []
    for a, b, c in F:
        a, b, c = int(a), int(b), int(c)
        ab, bc, ca = k_(a, b), k_(b, c), k_(c, a)
        F2 += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
    return V2, np.array(F2, np.int64), A2


# ---------------------------------------------------------------------------
# the bodice, cut cleanly
# ---------------------------------------------------------------------------
def arm_field(body, side, sleeve, margin=0.01):
    """Scalar field (>= 0 keeps) cutting one arm's sleeve:
    'wrist' just short of the wrist joint, square to the forearm;
    'elbow' just below the elbow, square to the forearm;
    'none'  an armhole along the arm's 0.5 weight line (a sleeveless jupon)."""
    sgn = 1 if side == "L" else -1
    sh = body.joint(f"upperarm.{side}")
    el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
    d = wr - el
    L = np.linalg.norm(d)

    def f(V, A):
        on = (np.sign(V[:, 0]) == sgn) & (A["arm"] > 0.2)
        if sleeve == "none":
            return np.where(np.sign(V[:, 0]) == sgn, 0.5 - A["arm"], 1.0)
        if sleeve == "elbow":
            s = ((V - el) @ d) / L
            return np.where(on, (0.06 + margin) - s, 1.0)
        t = ((V - el) @ d) / (d @ d)
        return np.where(on, (1.0 - margin / L) - t, 1.0)
    return f


def neck_field(body, cut=0.3, drop_front=0.0, drop_back=0.0, width=1.0):
    """Keep where the neck/head weight is under `cut`, and (for a scooped
    neckline) under a height that dips by drop_front / drop_back at the
    centre front / back, tapering off round the sides (width: cos power)."""
    axis = body.joint("neck")
    wneck = body.weight("neck", "head")

    def f(V, A):
        s1 = cut - A["wneck"]
        if drop_front <= 0 and drop_back <= 0:
            return s1
        th = np.arctan2(V[:, 0] - axis[0], V[:, 2] - axis[2])
        c = np.cos(th)
        y_top = axis[1] + 0.05
        y_nl = y_top - (0.05 + drop_front) * np.clip(c, 0, 1) ** (2 * width) \
            - (0.05 + drop_back) * np.clip(-c, 0, 1) ** (2 * width)
        near = V[:, 1] > axis[1] - 0.25
        s2 = np.where(near, y_nl - V[:, 1], 1.0)
        return np.minimum(s1, s2)
    return f, wneck


def bodice2(body, hip_y, ease, sleeve="wrist", neck=None, smooth_iters=8, subdiv=0,
            min_gap=0.004, loop_keep=None, wrist_margin=0.01, tsnap=0.25):
    """tailor.bodice, cut by clipping: the body's surface from the hip line up
    to the neckline, sleeves ending at the wrist / the elbow / nothing
    (armholes). ease(V, A) -> per-vertex lift (A has 'arm', 'N', ...).
    Returns (Mesh, loops dict: neck, arm_L, arm_R, hip, A)."""
    nf, wneck = neck if neck is not None else neck_field(body)
    fields = [nf, arm_field(body, "L", sleeve, wrist_margin), arm_field(body, "R", sleeve, wrist_margin)]
    # the hip line is cut by whole faces, as tailor.bodice does: it is always
    # under a skirt's top or a belt, and a clipped line there has twice the
    # vertices -- which every skirt ring below it would pay for
    keep = above_with_arms(body, hip_y)
    V, N, F, A = extract(body, keep, fields, attrs={"wneck": wneck, "crease": crease_weight(body)}, tsnap=tsnap)
    V, F, A = armscye_split(body, V, F, A)
    for _ in range(subdiv):
        V, F, A = subdivide(V, F, A)
        A["N"] = A["N"] / np.linalg.norm(A["N"], axis=1, keepdims=True)
    N = A["N"] / np.maximum(np.linalg.norm(A["N"], axis=1, keepdims=True), 1e-12)
    loops = base.boundary_loops(F)
    if len(loops) != 4:
        loops = sorted(loops, key=len, reverse=True)[:4]
    cen = [V[l].mean(0) for l in loops]
    # the arm openings are the two loops furthest out to the sides (with the
    # arms hanging in the rest pose the wrists lie BELOW the hip line); of the
    # others the neck is the higher
    side = np.argsort([-abs(c[0]) for c in cen])
    ai, rest = list(side[:2]), sorted(side[2:], key=lambda k: cen[k][1])
    hip, neckl = loops[rest[0]], loops[rest[-1]]
    a_L = loops[ai[0]] if cen[ai[0]][0] > 0 else loops[ai[1]]
    a_R = loops[ai[1]] if cen[ai[0]][0] > 0 else loops[ai[0]]
    loopd = {"neck": neckl, "arm_L": a_L, "arm_R": a_R, "hip": hip}
    # (the armpit crease: close on its own skin, held through the smoothing)
    P = V + crease_ease(ease(V, A), A["crease"])[:, None] * N
    on_loop = loop_mask(len(P), loopd.values())
    held = (~on_loop) * (1.0 - A["crease"])          # smoothing weight: 0 = held
    P = base.laplacian_smooth(P, F, held, iters=body.iters(smooth_iters) if hasattr(body, "iters") else smooth_iters)
    for k, l in loopd.items():
        keepk = (loop_keep or {}).get(k, 4 if k in ("neck", "hip") else 3)
        if keepk and len(l) > 2 * keepk + 2:
            P[l] = P[l] + 0.85 * (base.lowpass_loop(P[l], keep=keepk) - P[l])
    P = base.laplacian_smooth(P, F, held, iters=2)
    P = push_own(P, body, min_gap, A["arm"])
    m = tailor.Mesh()
    zone = np.where(A["arm"] > 0.5, base.Z_SLEEVE, base.Z_BODICE)
    s = m.add(P, base.Z_BODICE)
    m.zone[s] = zone
    m.faces(F)
    return m, loopd, A


# ---------------------------------------------------------------------------
# skirts
# ---------------------------------------------------------------------------
def zip_rings(lo, hi, u_lo, u_hi):
    """Faces joining two closed rings of any lengths, walking both in the
    same direction by the parameter u in [0, 1) (lo runs the way its existing
    faces traverse it, like base.strip)."""
    m, n = len(lo), len(hi)
    ul = np.r_[u_lo, u_lo[0] + 1.0]
    uh = np.r_[u_hi, u_hi[0] + 1.0]
    i = j = 0
    f = []
    while i < m or j < n:
        adv_lo = j >= n or (i < m and ul[i + 1] <= uh[j + 1])
        if adv_lo:
            f.append((lo[(i + 1) % m], lo[i % m], hi[j % n]))
            i += 1
        else:
            f.append((lo[i % m], hi[j % n], hi[(j + 1) % n]))
            j += 1
    return f


def pleat_grooves(n, seed, jitter=0.28, depth_jitter=0.35, phase=0.0):
    """Groove positions (fractions of a turn, sorted) and per-pleat depth
    factors, deterministic from `seed`."""
    rng = np.random.default_rng(seed)
    g = (np.arange(n) + rng.uniform(-jitter, jitter, n) * 0.5) / n + phase / (2 * np.pi)
    dk = 1.0 + rng.uniform(-depth_jitter, depth_jitter, n)
    order = np.argsort(np.mod(g, 1.0))
    return np.mod(g, 1.0)[order], dk[order]


# where the columns of a pleated skirt sit within each pleat (0 = a groove):
# one ON the groove so the V is cut clean, the rest spread over the ridge
PLEAT_COLS = np.array([0.0, 0.1, 0.3, 0.5, 0.7, 0.9])


def pleat_column_azimuths(n, seed, k=None, jitter=0.28, depth_jitter=0.35, phase=0.0):
    """Azimuths (radians, ascending in [0, 2 pi)) for a pleated skirt's
    columns: k per pleat at PLEAT_COLS (or evenly), a column on every groove."""
    g, _ = pleat_grooves(n, seed, jitter, depth_jitter, phase)
    gg = np.r_[g, g[0] + 1.0]
    fr = PLEAT_COLS if k is None or k == len(PLEAT_COLS) else np.arange(k) / k
    u = np.concatenate([gg[i] + fr * (gg[i + 1] - gg[i]) for i in range(n)])
    return np.sort(np.mod(u, 1.0)) * 2 * np.pi


def pleat_profile(th, n, seed, sharp=0.55, jitter=0.28, depth_jitter=0.35, phase=0.0):
    """The carved-drapery profile round a skirt: n pleats of slightly uneven
    width and depth (deterministic from `seed`), each a broad rounded ridge
    between two sharp V grooves -- sin(pi s)^sharp with sharp < 1 has a cusp
    at the groove, like a chisel cut. th: azimuths (0 = front, +pi/2 = the
    figure's left). Returns values in about [-0.45, 0.55] x the local depth
    factor: grooves cut in, ridges stand out, the mean a little outward."""
    g, dk = pleat_grooves(n, seed, jitter, depth_jitter, phase)
    u = np.mod(np.asarray(th) / (2 * np.pi), 1.0)
    gg = np.r_[g, g[0] + 1.0]
    dd = np.r_[dk, dk[0]]
    uu = np.where(u < gg[0], u + 1.0, u)
    k = np.searchsorted(gg, uu, side="right") - 1
    k = np.clip(k, 0, len(g) - 1)
    s = (uu - gg[k]) / (gg[k + 1] - gg[k])
    prof = np.sin(np.pi * np.clip(s, 0, 1)) ** sharp
    depth = dd[k] * (1 - s) + dd[k + 1] * s
    return depth * (prof - 0.45)


def seed_of(*parts):
    import zlib
    return zlib.crc32("|".join(map(str, parts)).encode())


def skirt2(m, body, loop, hem_y, flare_deg, n_rows, ease=0.02, flutes=10, flute_amp=0.018,
           obstacles=None, double=True, flute_phase=0.0, axis_z=None, cols=None, pleats=None):
    """tailor.skirt, with hem_y, flare_deg, flute_amp and ease allowed to be
    functions of the azimuth theta (0 = front, +pi/2 = the figure's left).
    Rings from `loop` (vertex ids in m, ordered as its faces traverse it) down
    to the hem; each column's profile is the taut hull of the obstacles under
    it plus the flare. Returns (hem ring ids, grid of ring ids per row).

    pleats: None (soft cosine flutes, as before) or a dict for CARVED pleats
    -- pleat_profile(th, n, seed, ...) x `flute_amp` (may be a function of
    theta), growing from nothing under the hip line to full depth at the hem
    (t ** grow): dict(n=..., seed=..., [sharp, jitter, depth_jitter, grow])."""
    fn = lambda v: v if callable(v) else (lambda th, _v=v: np.full_like(th, _v, dtype=float))
    hem_f, flare_f, amp_f, ease_f = fn(hem_y), fn(flare_deg), fn(flute_amp), fn(ease)
    P0 = m.V[loop]
    axis = np.array([0.0, body.joint("hips")[2] if axis_z is None else axis_z])
    th0 = tailor.arc_azimuths(P0, np.array([axis[0], 0, axis[1]]))
    r0 = np.linalg.norm(P0[:, [0, 2]] - axis, axis=1)
    y0 = P0[:, 1]
    n0 = len(loop)
    if double:
        closing = th0[0] + (2 * np.pi if th0[-1] > th0[0] else -2 * np.pi)
        thm = 0.5 * (th0 + np.append(th0[1:], closing))
        th2 = np.empty(2 * n0)
        th2[0::2], th2[1::2] = th0, thm
        r2_ = np.empty(2 * n0)
        r2_[0::2], r2_[1::2] = r0, 0.5 * (r0 + np.roll(r0, -1))
        y2_ = np.empty(2 * n0)
        y2_[0::2], y2_[1::2] = y0, 0.5 * (y0 + np.roll(y0, -1))
    if cols:
        # a fixed number of columns, evenly round, zipped to the loop
        sign = 1.0 if th0[-1] > th0[0] else -1.0
        u0 = np.mod(sign * (th0 - th0[0]) / (2 * np.pi), 1.0)
        u0[0] = 0.0
        uc = np.arange(cols) / cols
        if pleats:
            # a column on every groove (cut.pleat_column_azimuths), so each V
            # is cut clean wherever the jittered grooves fall
            A = pleat_column_azimuths(pleats["n"], pleats["seed"], phase=flute_phase,
                                      **{k: v for k, v in pleats.items() if k in ("jitter", "depth_jitter")})
            uc = np.sort(np.mod(sign * (A - th0[0]) / (2 * np.pi), 1.0))
        thc = th0[0] + sign * 2 * np.pi * uc
        per = lambda v: np.interp(uc, np.r_[u0, 1.0], np.r_[v, v[0]])
        rc, yc = per(r0), per(y0)
    obst = body.V if obstacles is None else obstacles
    prev = loop
    rows = [np.asarray(loop)]
    for r in range(1, n_rows + 1):
        t = r / n_rows
        if cols:
            dbl = False
            th, rr0, yy0 = thc, rc, yc
        else:
            dbl = double and r >= 2
            th = th2 if dbl else th0
            rr0 = r2_ if dbl else r0
            yy0 = y2_ if dbl else y0
        hy = hem_f(th)
        y = yy0 + (hy - yy0) * t
        tan = np.tan(np.radians(flare_f(th)))
        ez = ease_f(th)
        R = np.zeros(len(th))
        for i, (a, rt, yt) in enumerate(zip(th, rr0, yy0)):
            pts = tailor.column_points(obst[obst[:, 1] < yt], axis, a, np.radians(9))
            pts = pts.copy()
            if len(pts):
                pts[:, 0] += ez[i]
            bottom = np.array([rt + (yt - hy[i]) * tan[i], hy[i]])
            H = tailor._outer_chain(np.array([rt, yt]), bottom, pts)
            R[i] = tailor.chain_r(H, y[i])
        if pleats:
            pk = {k: v for k, v in pleats.items() if k in ("sharp", "jitter", "depth_jitter")}
            R = R + amp_f(th) * t ** pleats.get("grow", 1.15) * pleat_profile(
                th, pleats["n"], pleats["seed"], phase=flute_phase, **pk)
        else:
            R = R + amp_f(th) * t ** 1.3 * np.cos(flutes * th + flute_phase)
        P = np.c_[axis[0] + R * np.sin(th), y, axis[1] + R * np.cos(th)]
        ids = m.add(P, base.Z_HEM if r == n_rows else base.Z_SKIRT)
        if cols and r == 1:
            m.faces(zip_rings(prev, ids, u0, uc))
        else:
            m.faces(base.strip(prev, ids))
        prev = ids
        rows.append(ids)
    return prev, rows


def skirt_obstacles(body, hip_y):
    """What a skirt must hang clear of: the body below the hip line, plus the
    SHOES' own shape (their poulaine points reach past the toes, and a
    floor-length hem the layer push had to shove off them came out spiked)."""
    from . import footwear
    lower = body.region([base.TORSO, base.LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    shoe = footwear.author_foot(body, body.y_ankle + 0.022, lambda V, A: np.full(len(V), 0.006))["V"]
    return np.vstack([body.V[lower], shoe])


def cut_wedges(m, rows, centres, from_row, n_cols=1):
    """Open slits in a skirt built with fixed columns: at each azimuth in
    `centres` (0 = front, pi = back) drop the n_cols whole quad columns
    nearest it, in the rows at and below `from_row` (1 = the first ring under
    the hip line). Whole quads, so the slit's edges run straight down the
    column lines (dropping faces by centroid took alternate triangles and
    left a saw-tooth). Unused vertices are removed by compact()."""
    V = m.V
    drop = []
    for r in range(max(from_row, 2), len(rows)):
        a, b = np.asarray(rows[r - 1]), np.asarray(rows[r])
        if len(a) != len(b):
            continue
        n = len(a)
        th = np.arctan2(V[a, 0], V[a, 2])
        mid = np.angle(np.exp(1j * th) + np.exp(1j * np.roll(th, -1)))
        for c0 in centres:
            d = np.abs(np.angle(np.exp(1j * (mid - c0))))
            for k in np.argsort(d)[:n_cols]:
                k2 = (k + 1) % n
                drop.append({int(a[k]), int(a[k2]), int(b[k]), int(b[k2])})
    keep = [f for f in m.F if not any(set(f) <= q for q in drop)]
    m.F = keep
    return m


def side_droop(W, P, body, amount=0.45, top=None):
    """Seated, a skirt's sides should droop over the sides of the thighs, not
    stand out level with them like a tray: blend the cloth that hangs OUTSIDE
    the thighs (and below the fork) toward the hips, so it only partly turns
    with the thigh."""
    xL = abs(body.joint("thigh.L")[0])
    side = base.smoothstep(0.9 * xL, 2.0 * xL, np.abs(P[:, 0]))
    top = body.crotch_y + 0.04 if top is None else top
    below = base.smoothstep(top, top - 0.12, P[:, 1])
    # only round the THIGHS: cloth round the shins must go wholly with them,
    # or a long skirt lags behind the feet and the shoes come through it
    above_knee = base.smoothstep(body.y_knee - 0.06, body.y_knee + 0.10, P[:, 1])
    h = (amount * side * below * above_knee)[:, None]
    H = np.zeros_like(W)
    H[:, body.J["hips"]] = 1.0
    return (1 - h) * W + h * H


def compact(m):
    F = np.array(m.F)
    used = np.unique(F)
    remap = -np.ones(len(m.V), np.int64)
    remap[used] = np.arange(len(used))
    if len(m.trim) == len(m.V):
        m.trim = m.trim[used]
    m.V, m.zone, m.rim_src = m.V[used], m.zone[used], m.rim_src[used]
    rs = m.rim_src >= 0
    m.rim_src[rs] = remap[m.rim_src[rs]]
    m.F = [tuple(map(int, f)) for f in remap[F]]
    return remap


# ---------------------------------------------------------------------------
# belts
# ---------------------------------------------------------------------------
def ring_radius(pts_xz_y, axis, thetas, y_lo, y_hi, half_width=np.radians(8)):
    """Largest radius about `axis` of the points in each azimuth wedge and
    height band (the belt sits on whatever is widest there)."""
    P = pts_xz_y
    sel = (P[:, 1] >= y_lo) & (P[:, 1] <= y_hi)
    d = P[sel][:, [0, 2]] - axis
    th = np.arctan2(d[:, 0], d[:, 1])
    r = np.linalg.norm(d, axis=1)
    out = np.zeros(len(thetas))
    for i, t in enumerate(thetas):
        dt = np.abs(np.angle(np.exp(1j * (th - t))))
        k = dt < half_width
        out[i] = (r[k] * np.cos(dt[k])).max() if k.any() else np.nan
    if np.isnan(out).any():
        good = ~np.isnan(out)
        out[~good] = np.interp(np.flatnonzero(~good), np.flatnonzero(good), out[good])
    return out


def band(m, axis, thetas, radius, y_top, y_bot, zone=base.Z_BODICE, bulge=0.0, n_rows=4):
    """A closed vertical band (a belt): n_rows rings from top to bottom at the
    given radius per azimuth (the inner rings bulge out by `bulge`), faces
    outward. y_top / y_bot may be arrays over theta. At least 4 rings, so the
    band has faces clear of its rolled edges (fit.reverse_push needs some).
    Returns the list of ring ids, top first."""
    th = np.asarray(thetas)
    yt = np.broadcast_to(y_top, th.shape)
    yb = np.broadcast_to(y_bot, th.shape)
    rings = []
    for k in range(n_rows):
        t = k / (n_rows - 1)
        y = yt + (yb - yt) * t
        R = radius + bulge * np.sin(np.pi * t)
        P = np.c_[axis[0] + R * np.sin(th), y, axis[1] + R * np.cos(th)]
        rings.append(m.add(P, zone))
    n = len(th)
    for a, b in zip(rings[:-1], rings[1:]):
        for i in range(n):
            j = (i + 1) % n
            # thetas increase toward +X (the figure's left); rows run down:
            # (a_i, b_i, a_j) faces outward
            m.faces([(a[i], b[i], a[j]), (a[j], b[i], b[j])])
    return rings


def orient_outward(m, centre_fn):
    """Flip every face whose normal points toward centre_fn(face centroid)."""
    F = np.array(m.F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    c = V[F].mean(axis=1)
    bad = ((c - centre_fn(c)) * fn).sum(1) < 0
    if bad.mean() > 0.5:
        m.F = [(a, c_, b) for a, b, c_ in m.F]


# ---------------------------------------------------------------------------
# sleeves that fall
# ---------------------------------------------------------------------------
def arm_gravity(body, pose="arms_down"):
    """Per body vertex, in the REST (bind) pose: the direction that will hang
    DOWN, square to the limb, when the figure stands in `pose` (the viewer's
    usual arms-lowered pose), and how much of gravity is square to the limb
    there (0 = the limb hangs straight down, 1 = it is level). Sleeves are
    authored in the A-pose but seen arms-down; a sleeve's fullness belongs on
    THIS side, not round the arm like a tube. The posed bone rotations come
    from out/poses.json on the neutral's own skin (body_neutral.glb)."""
    import json
    import glb
    js, parts, skin = glb.load_parts(base.OUT / "body_neutral.glb")
    table = {k: np.array(v) for k, v in json.loads((base.OUT / "poses.json").read_text())[pose].items()}
    W0 = glb.pose_worlds(skin)
    W1 = glb.pose_worlds(skin, table)
    down = np.array([0.0, -1.0, 0.0])
    G = np.zeros((len(body.V), 3))
    wsum = np.zeros(len(body.V))
    for side in ("L", "R"):
        for bone, child in (("upperarm", "forearm"), ("forearm", "hand")):
            j = skin["names"].index(f"{bone}.{side}")
            Rb = W0[j][:3, :3] @ W1[j][:3, :3].T            # posed -> rest, for directions
            g = Rb @ down
            a = body.joint(f"{child}.{side}") - body.joint(f"{bone}.{side}")
            a /= np.linalg.norm(a)
            gp = g - (g @ a) * a
            w = body.weight(f"{bone}.{side}") + (body.weight(f"hand.{side}") if bone == "forearm" else 0)
            G += w[:, None] * gp[None]
            wsum += w
    G = G / np.maximum(wsum, 1e-9)[:, None]
    mag = np.linalg.norm(G, axis=1)
    return G / np.maximum(mag, 1e-9)[:, None], mag


def along_arm(body, V):
    """0 at the shoulder joint .. 1 at the wrist, along the straight line
    between them (either arm), and 0 at the elbow .. 1 at the wrist."""
    p = V.copy()
    p[:, 0] = np.abs(p[:, 0])
    sh, el, wr = body.joint("upperarm.L"), body.joint("forearm.L"), body.joint("hand.L")
    d = wr - sh
    s = np.clip(((p - sh) @ d) / (d @ d), 0, 1)
    e = wr - el
    f = np.clip(((p - el) @ e) / (e @ e), 0, 1)
    return s, f


def falling_sleeve(body, full, under=0.3, power=1.5):
    """An ease function for a LOOSE sleeve (bodice2's ease, arm part): `full`
    (s, f) -> metres of fullness by s (shoulder 0 .. wrist 1) and f (elbow
    0 .. wrist 1); a share `under` of it all round the arm, the rest on the
    side that hangs down when the arms are lowered (arm_gravity), weighted
    by how level the limb is there. Returns ease(V, A) for the arm."""
    G, mag = arm_gravity(body)
    from scipy.spatial import cKDTree
    tree = cKDTree(body.V)

    def ease(V, A):
        k = tree.query(V)[1]
        g, m = G[k], mag[k]
        n = A["N"] / np.maximum(np.linalg.norm(A["N"], axis=1, keepdims=True), 1e-9)
        side = np.clip((n * g).sum(1), 0, None) ** power
        bias = np.clip(m / 0.45, 0, 1)
        share = under + (1 - under) * (bias * side + (1 - bias) * 0.6)
        s, f = along_arm(body, V)
        return full(s, f) * share
    return ease


def sleeve_mouth(m, body, loop, side, length, flare=0.25, rows=3, zone=base.Z_CUFF):
    """Carry a loose sleeve on past the wrist cut so its mouth HANGS: longest
    on the side that falls when the arm is lowered (arm_gravity), `length`
    metres there, a fifth of it on the far side, flaring a little. Rings
    along the forearm's axis from the cuff loop; returns the new mouth ring
    (roll or band it after)."""
    G, mag = arm_gravity(body)
    el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
    a = (wr - el) / np.linalg.norm(wr - el)
    P0 = m.V[loop]
    c = P0.mean(0)
    rad = P0 - c - np.outer((P0 - c) @ a, a)
    rn = rad / np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-9)
    from scipy.spatial import cKDTree
    k = cKDTree(body.V).query(wr)[1]
    g = G[k]
    hang = np.clip((rn * g).sum(1), 0, None)
    hang = base.lowpass_loop(hang[:, None], keep=2)[:, 0]
    L = length * (0.2 + 0.8 * np.clip(hang, 0, 1) ** 1.2)
    prev = loop
    for r in range(1, rows + 1):
        t = r / rows
        P = P0 + np.outer(L * t, a) + rad * (flare * t) + np.outer(L * t * 0.35 * hang, g)
        ids = m.add(P, zone)
        m.faces(base.strip(prev, ids))
        prev = ids
    return prev


def natural_waist(body):
    """The natural waist (a fitted garment's cinch for fit.hang)."""
    return body.joint("spine_mid")[1] - 0.01


# ---------------------------------------------------------------------------
# layering without the rim trap
# ---------------------------------------------------------------------------
RIM_CLEAR = 0.025      # lower-layer samples this close to that layer's open edge are ignored


def relayer(P, b, body, lower):
    """fit_over hook for this lane's body and over garments: layer them AGAIN
    from the binding, safely. fit.resolve_layers pushes every vertex along the
    normal of the NEAREST point of the layers under it, however far: at those
    layers' rolled edges (a kirtle's hem, its neckline) that normal points
    down and in, and it threw a lady's hem 6 cm through the floor and a
    houppelande's collar down its neck. So the framework's result is dropped
    and the garment is refitted with fit.fit's own steps -- the binding, the
    fit smoothing, the skin push, then resolve_layers and reverse_push against
    the lower layers -- except that the lower layers are handed over WITHOUT
    the faces of their rolled edges. (reverse_push alone was not enough: it
    ignores cloth more than 3 cm outside, and on the curvier bodies the mail
    stood 4 cm out through the jupon.)"""
    from types import SimpleNamespace
    from . import fit as gfit
    neutral = SimpleNamespace(height=b["meta"]["neutral_height"])
    Q = base.apply_binding(b, body, neutral)
    Q = gfit.post_smooth(Q, b, getattr(body, "smooth_scale", 1.0))
    Q = gfit.shape_on_body(Q, b, body)       # tension + hang (ship mesh)
    Q = gfit.skin_clear(Q, b, body)          # push_out + reverse_push (own skin: relaxed rest)
    # the lower layers WITHOUT their rolled edges: then no lip's inward
    # normal is ever the nearest surface, and fit's own two layering steps
    # are safe to run
    from . import REGISTRY
    # a SLEEVELESS garment is not layered against the sleeves under it: they
    # leave through its armholes, and pushing the jupon's sides off the mail's
    # upper sleeves raised lumps round the armpits
    skip_arms = getattr(REGISTRY[b["meta"]["id"]], "SLEEVELESS", False)
    arm_j = [body.J[n] for n in ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R",
                                 "hand.L", "hand.R")]
    uV, uF, uA, off = [], [], [], 0
    for p in lower:
        V, F = p["positions"], p["indices"]
        bd = gfit._boundary_distance(V, F)
        ok = bd > RIM_CLEAR
        aw = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
        if skip_arms:
            ok &= aw < 0.3
        Fk = F[ok[F].all(axis=1)]
        if len(Fk):
            uV.append(V)
            uF.append(Fk + off)
            uA.append(aw)
            off += len(V)
    if uF:
        uV, uF, uA = np.vstack(uV), np.vstack(uF), np.concatenate(uA)
        # (fit.layer_clear: resolve_layers + reverse_push; own layer at the
        # armpit in a relaxed rest)
        Q = gfit.layer_clear(Q, b, body, uV, uF, uA)
    # nothing below the floor in the rest pose (a hem pushed off a shoe's
    # point went a few mm under it, and the contract stands figures on y = 0)
    Q[:, 1] = np.maximum(Q[:, 1], 0.0)
    return Q
