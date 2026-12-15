"""knobkit -- CURLY hair as the tight curls of a carved Romanesque head: a
lattice of clearly separated rounded KNOBS, each its own low dome, set on a
plain base mass a little smaller than the style's; the crevices between them
go dark (the AO bake), so the curls read as separate knobs at any distance.

The old way displaced one grid by a knob field: with three or four grid
vertices per knob, a pole at the crown and the fit's smoothing over it, the
knobs melted into a lumpy mass. Here the knobs are geometry: a dome of 6
sides and 2 rings (18 triangles), open underneath (sunk a little into the
base), laid in staggered rings by ARC LENGTH from the crown -- so the crown
gets as few knobs as it has room for, not a fan of slivers. Below the head
(long curly hair) the knobs stretch into ringlet lobes along the fall.

RETIRED 2026-11-11: no style calls it any more. The user: the knob lattice
"looks like a barrister's wig". Curly hair is now curlkit's spiral ringlets.
Kept for reference only.
"""
from __future__ import annotations

import numpy as np

from . import tailor, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST

NU = 6          # sides of a knob
COVER = 0.64    # a knob's semi-axis as a fraction of its spacing (the crevices between)


def knob(m, c, t, s, n, a_t, a_s, a_n, zone, sink=0.25, nu=NU):
    """One rounded knob at c on a surface: t along the fall, s across, n out.
    Semi-axes a_t, a_s (in the surface) and a_n (out). Open underneath; its
    rim sunk `sink` x a_n below the surface. 3 x nu triangles."""
    ph = 2 * np.pi * (np.arange(nu) + 0.5) / nu
    ring = lambda rad, h: (c + h * n + rad * (np.cos(ph)[:, None] * t * a_t + np.sin(ph)[:, None] * s * a_s))
    pole = m.add((c + n * a_n)[None], zone)[0]
    r1 = m.add(ring(0.62, 0.80 * a_n), zone)
    r2 = m.add(ring(1.0, -sink * a_n), zone)
    F = []
    for i in range(nu):
        i2 = (i + 1) % nu
        F.append((pole, r1[i], r1[i2]))
        F += [(r1[i], r2[i], r2[i2]), (r1[i], r2[i2], r1[i2])]
    F = np.array(F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    if ((V[F].mean(1) - c) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    m.faces(F)


def _col_at(Gc, Nc, s):
    """Point, normal and fall tangent at arc s on one column polyline."""
    L = hk.arc(Gc)
    s = float(np.clip(s, 0.0, L[-1]))
    P = np.array([np.interp(s, L, Gc[:, k]) for k in range(3)])
    N = np.array([np.interp(s, L, Nc[:, k]) for k in range(3)])
    ds = 0.004
    a = np.array([np.interp(max(s - ds, 0), L, Gc[:, k]) for k in range(3)])
    b = np.array([np.interp(min(s + ds, L[-1]), L, Gc[:, k]) for k in range(3)])
    T = b - a
    return P, N, T, L[-1]


def lay(m, cols, G, N, links, size, zone_fn, stagger=0.5, start=0.0, first=True,
        margin=0.5, size_fn=None, seed=0):
    """Knobs over a surface given as column polylines G[:, j] (rows, 3) with
    normals N; links(j, j2, s) -> True when columns j and j2 are neighbours
    at arc s (the face opening and the partings break the rings). size =
    (du across, dv along, out) in m, or size_fn(s, P) -> that.
    Rings at arc s = start + k * dv; each run of linked columns gets as many
    knobs as fit along it, every other ring offset half a step."""
    rng = np.random.default_rng(seed)
    data = {j: (G[:, j], N[:, j], hk.arc(G[:, j])[-1]) for j in cols}
    sz = (lambda s, P: size) if size_fn is None else size_fn
    if first:
        P, Nn, T, _ = _col_at(data[cols[0]][0], data[cols[0]][1], 0.0)
        du, dv, dn, nu = sz(0.0, P)
        up = Nn / np.linalg.norm(Nn)
        t = np.cross(up, [1.0, 0.0, 0.0])
        t /= np.linalg.norm(t)
        knob(m, P, t, np.cross(up, t), up, COVER * dv, COVER * du, dn, int(zone_fn(P[None])[0]), nu=nu)
    s = start
    k = 0
    n_cols = len(cols)
    while True:
        # (the size of this ring, from the back of the head: the deepest column)
        jb = cols[int(np.argmax([data[j][2] for j in cols]))]
        P0, _, _, _ = _col_at(data[jb][0], data[jb][1], s)
        du, dv, dn, nu = sz(s, P0)
        if k == 0:
            s += dv
            k += 1
            continue
        alive = [j for j in cols if data[j][2] >= s + margin * dv * 0.5]
        if not alive:
            break
        # runs of linked columns at this arc
        runs, cur = [], []
        for i, j in enumerate(cols):
            ok = data[j][2] >= s + margin * dv * 0.5
            if ok and cur and links(cur[-1], j, s):
                cur.append(j)
            else:
                if cur:
                    runs.append(cur)
                cur = [j] if ok else []
        if cur:
            runs.append(cur)
        # a ring all the way round: join the last run to the first
        if len(runs) > 1 and runs[0][0] == cols[0] and runs[-1][-1] == cols[-1] and \
                links(cols[-1], cols[0], s):
            runs[0] = runs.pop() + runs[0]
        closed = len(runs) == 1 and len(runs[0]) == n_cols and links(cols[-1], cols[0], s)
        for run in runs:
            pts = [_col_at(data[j][0], data[j][1], s) for j in run]
            Pr = np.array([p[0] for p in pts])
            Nr = np.array([p[1] for p in pts])
            Tr = np.array([p[2] for p in pts])
            if closed:
                Pr = np.vstack([Pr, Pr[:1]])
                Nr = np.vstack([Nr, Nr[:1]])
                Tr = np.vstack([Tr, Tr[:1]])
            Lr = hk.arc(Pr)
            if Lr[-1] < 0.35 * du:
                continue
            if closed:
                n = max(int(round(Lr[-1] / du)), 3)
                q = (np.arange(n) + (stagger * (k % 2))) * Lr[-1] / n
            else:
                n = max(int(round(Lr[-1] / du)), 1)
                off = 0.5 + (0.25 if k % 2 else -0.25) * (n > 1)
                q = np.clip((np.arange(n) + off) * Lr[-1] / n, 0, Lr[-1])
            for qq in q:
                P = np.array([np.interp(qq, Lr, Pr[:, i]) for i in range(3)])
                Nn = np.array([np.interp(qq, Lr, Nr[:, i]) for i in range(3)])
                T = np.array([np.interp(qq, Lr, Tr[:, i]) for i in range(3)])
                Nn /= np.linalg.norm(Nn)
                T -= (T @ Nn) * Nn
                T /= max(np.linalg.norm(T), 1e-9)
                S = np.cross(Nn, T)
                j = 1.0 + 0.08 * rng.standard_normal()
                knob(m, P, T, S, Nn, COVER * dv * j, COVER * du * j, dn * j, int(zone_fn(P[None])[0]),
                     nu=nu)
        s += dv
        k += 1
    return m


# ---------------------------------------------------------------------------
# the curly bob (collar or shoulder)
# ---------------------------------------------------------------------------
def bob_curly(body, length, thick, kind="collar", n_rows=8):
    """A plain base (the bob's own grid, 1 cm thinner, no grooves, edges
    curled under) and the knob lattice on it."""
    head, G, alphas, deg = hm.fall_grid(body, length=length,
                                        thick=lambda h, a: thick(h, a) - 0.009,
                                        n_locks=11, cpl=2, n_rows=n_rows, groove=0.008, clear=0.010,
                                        tips=0.0, tuck=0.7 if kind == "shoulder" else 0.45)
    m = tailor.Mesh()
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    hm.finish(m, head, 0.006, 0.010, segs=1)      # (under the knobs: one turn is enough)
    N = hm.grid_normals(G, head, cyclic=True)

    def zone_fn(P):
        yy = P[:, 1]
        return np.where(yy > head.y_chin - 0.02, Z_SCALP, np.where(yy > head.y_neck - 0.03, Z_FALL, Z_BACK))
    cols = list(range(G.shape[1]))
    lay(m, cols, G, N, lambda j, j2, s: True, (0.034, 0.031, 0.0105, NU), zone_fn, margin=0.0)
    return m.arrays()


# ---------------------------------------------------------------------------
# long curly hair: the long mass (longkit) as the base, ringlets below
# ---------------------------------------------------------------------------
def long_curly(body, kind="long", on=None):
    from . import longkit as lk
    cpl = 2
    D = lk.long_grid(body, kind, n_locks=11, cpl=cpl, n_up=6, n_low=6 if kind == "long" else 8,
                     tips=0.0, clear=0.012, groove=0.004, on=on)
    head = D["head"]
    # the base a little inside the knobs: pull the head part in
    N = lk.normals(D)
    G = D["G"]
    R1 = D["R1"]
    G[1:R1 + 1] -= N[1:R1 + 1] * 0.008
    N = lk.normals(D)

    def zone_fn(P):
        yy = P[:, 1]
        return np.where(yy > head.y_chin - 0.02, Z_SCALP,
                        np.where(yy > head.y_neck - 0.03, Z_FALL, Z_BACK))
    m = tailor.Mesh()
    ids = lk.mesh_long(m, D, zone_fn)
    for cols in [c for c, sd in zip(D["strips"], D["sides"]) if sd > 0]:
        sub = ids[R1 + 1:, cols].ravel()
        low = m.V[sub, 1] < head.y_neck - 0.03
        m.zone[sub[low]] = Z_CHEST
    hm.finish(m, head, 0.006, 0.010, segs=1)      # (under the knobs: one turn is enough)

    # each column's polyline over the rows it has
    C = G.shape[1]
    hang = D["hang"]
    strip_of = {}
    for k, cols in enumerate(D["strips"]):
        for j in cols:
            strip_of[j] = k
    s_leave = np.array([hk.arc(G[:R1 + 1, j])[-1] for j in range(C)])
    Gc = np.where(hang[None, :, None], G, np.repeat(G[R1:R1 + 1], G.shape[0], 0))
    # (columns that end at the leave row: the rest of the rows repeat it)
    for j in range(C):
        if not hang[j]:
            Gc[:, j] = np.vstack([G[:R1 + 1, j], np.repeat(G[R1:R1 + 1, j], G.shape[0] - R1 - 1, 0)])

    def trim_col(j):
        P = Gc[:, j]
        d = np.linalg.norm(np.diff(P, axis=0), axis=1)
        keep = np.r_[True, d > 1e-7]
        return P[keep], N[:, j][keep]
    Gl = [trim_col(j) for j in range(C)]
    n_max = max(len(p) for p, _ in Gl)
    Gpad = np.zeros((n_max, C, 3))
    Npad = np.zeros((n_max, C, 3))
    for j, (p, n) in enumerate(Gl):
        Gpad[:len(p), j] = p
        Gpad[len(p):, j] = p[-1]
        Npad[:len(p), j] = n
        Npad[len(p):, j] = n[-1]

    def links(j, j2, s):
        up = s <= min(s_leave[j], s_leave[j2]) + 0.005
        if up:
            return True
        return strip_of.get(j, -1) == strip_of.get(j2, -2) and strip_of.get(j, -1) >= 0

    y_sh = head.y_shoulder

    def size_fn(s, P):
        # tight knobs on the head, bigger ringlet lobes (longer) down the fall
        if P[1] > head.y_chin - 0.03:
            return (0.042, 0.038, 0.0115, NU)
        return (0.052, 0.062, 0.013, NU)
    lay(m, list(range(C)), Gpad, Npad, links, None, zone_fn, size_fn=size_fn, margin=0.0)
    return m.arrays()
