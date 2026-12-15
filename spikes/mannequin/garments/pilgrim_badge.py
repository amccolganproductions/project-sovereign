"""pilgrim_badge -- a cast pewter scallop shell pinned on the chest, no cord
(Lane B, the wardrobe; slot jewel, LAYER 2.85).

A Compostela-style escallop shell (~7.5 cm wide, ~1.5x real size) pinned over
the left upper breast (clear of central plackets, beards and long-hair chest
hanks): narrow umbo beak and two square auricle ears at the top hinge, fanning
downward in seven bold radial ribs to a scalloped lower margin. The pewter
scallop shell is TRIM (painted extras.trim_hex: pewter/lead); a small stitched
linen backing pad behind the hinge takes the base colour.
"""
from __future__ import annotations

import numpy as np

from . import base, wkit
from .base import TORSO, NECK, Z_BODICE

ID = "pilgrim_badge"
SLOT = "jewel"
LAYER = 2.85
OPAQUE = False
MERGE = True
WHO = "pilgrims"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}


def params_for(layer):
    return {}


def _scallop_valve(origin, R):
    """Closed thick 7-ribbed scallop shell valve fanning downward from `origin`
    (the top umbo). 15 columns land directly on the 7 rib crests and 6 grooves
    plus two outer bevel columns; minimum thickness >= 9.2 mm everywhere."""
    nr, nc = 5, 15
    u = np.linspace(-1.0, 1.0, nc)
    # u = -1..+1 spans 6.5 rib cycles' half-periods: columns 1,3,5,7,9,11,13 are
    # the 7 rib crests; columns 2,4,6,8,10,12 are the 6 grooves; 0,14 outer rims
    idx_c = np.arange(nc)
    rib = np.where((idx_c == 0) | (idx_c == nc - 1), -0.6,
                   np.where(idx_c % 2 == 1, 1.0, -1.0))
    phi = u * np.radians(43.0)
    s_vals = np.linspace(0.0, 1.0, nr)
    r_min = 0.0080
    r_max = 0.055 * (1.0 - 0.05 * u ** 2) + 0.0038 * np.maximum(rib, 0.0)

    Lf = np.zeros((nr, nc, 3))
    Lb = np.zeros((nr, nc, 3))
    for ir, s in enumerate(s_vals):
        rr = r_min + s * (r_max - r_min)
        x = rr * np.sin(phi)
        y = -rr * np.cos(phi) + r_min
        arch = 0.0065 * np.sin(np.pi * s) * (1.0 - 0.30 * u ** 2)
        flute = 0.0024 * (s ** 0.75) * (rib + 1.0)     # 0..4.8 mm proud on crests
        zf = arch + 0.0048 + flute
        zb = arch - 0.0046                              # >= 9.4 mm thick in grooves, 14.2 mm on crests
        Lf[ir] = np.c_[x, y, zf]
        Lb[ir] = np.c_[x, y, zb]

    n_grid = nr * nc
    L = np.vstack([Lf.reshape(-1, 3), Lb.reshape(-1, 3)])
    V = np.asarray(origin, float) + L @ np.asarray(R, float).T

    idx_f = np.arange(n_grid).reshape(nr, nc)
    idx_b = (np.arange(n_grid) + n_grid).reshape(nr, nc)
    F = list(base.grid_faces(idx_f))
    F += [(a, b_, c2) for a, c2, b_ in base.grid_faces(idx_b)]

    # counter-clockwise perimeter walk around (nr, nc) in (x_right, y_up)
    perim_rc = (
        [(0, c) for c in range(nc - 1, 0, -1)]
        + [(r, 0) for r in range(0, nr - 1)]
        + [(nr - 1, c) for c in range(0, nc - 1)]
        + [(r, nc - 1) for r in range(nr - 1, 0, -1)]
    )
    m_p = len(perim_rc)
    for k in range(m_p):
        r0, c0 = perim_rc[k]
        r1, c1 = perim_rc[(k + 1) % m_p]
        f0, f1 = int(idx_f[r0, c0]), int(idx_f[r1, c1])
        b0, b1 = int(idx_b[r0, c0]), int(idx_b[r1, c1])
        F += [(f0, b0, b1), (f0, b1, f1)]
    return V, np.array(F, np.int64)


def author(body, params):
    neck = body.joint("neck")
    hips = body.joint("hips")
    x_sh = abs(float(body.joint("upperarm.L")[0]))
    target = np.array([
        0.31 * x_sh,
        neck[1] - 0.29 * (neck[1] - hips[1]),
        neck[2] + 0.14,
    ])
    torso_mask = body.region([TORSO]) & ~body.region([wkit.ARM_JOINTS])
    f, bc, q, _ = base.closest_points(target[None], body.V, body.F, torso_mask[body.F].all(axis=1))
    n0 = (bc[0, :, None] * body.N[body.F[f[0]]]).sum(0)
    n0 /= np.linalg.norm(n0)

    up = np.array([0.0, 1.0, 0.0])
    x_ax = np.cross(up, n0)
    x_ax /= np.linalg.norm(x_ax)
    y_ax = np.cross(n0, x_ax)
    R = wkit.rot_cols(x_ax, y_ax, n0)

    A = q[0] + n0 * 0.010
    m = wkit.WMesh()
    sp0 = m.add(A[None], Z_BODICE)[0]

    # small stitched linen backing pad behind the top hinge (base colour)
    c_pad = A + y_ax * 0.004 + n0 * 0.002
    Vp, Fp = wkit.superq(c_pad, R, (0.022, 0.019, 0.0044), e=0.55, nu=10, nv=3)
    m.add_piece(Vp, Fp, Z_BODICE, trim=0.0, hook=sp0)

    # pewter scallop shell: umbo apex near top of backing pad, fanning downward
    umbo = A + y_ax * 0.022 + n0 * 0.008
    Vs, Fs = _scallop_valve(umbo, R)
    m.add_piece(Vs, Fs, Z_BODICE, trim=1.0, hook=sp0)

    # two square scallop auricle "ears" flanking the umbo hinge + central umbo boss
    for sgn in (-1.0, 1.0):
        ce = umbo + x_ax * (0.0175 * sgn) - y_ax * 0.004
        Ve, Fe = wkit.superq(ce, R, (0.0105, 0.0070, 0.0050), e=0.32, nu=6, nv=3)
        m.add_piece(Ve, Fe, Z_BODICE, trim=1.0, hook=sp0)
    Vu, Fu = wkit.superq(umbo - y_ax * 0.003 + n0 * 0.002, R, (0.0095, 0.0080, 0.0062), e=0.65, nu=8, nv=3)
    m.add_piece(Vu, Fu, Z_BODICE, trim=1.0, hook=sp0)
    return m.arrays()


def weights(W_bound, g, neutral):
    J = neutral.J
    W = W_bound.copy()
    for nm in wkit.ARM_JOINTS:
        W[:, J[nm]] = 0.0
    W[:, J["chest"]] += 1e-6
    return W / W.sum(1, keepdims=True)


def fit_over(P, b, body, lower):
    P = wkit.finish(P, b, body, lower)
    P = wkit.lift_spine(P, b, body, lower, gap=0.008)
    S = wkit.cloth_samples(lower, body)
    axis = np.array([0.0, body.joint("neck")[2]])
    shell = b["hook"] == 0
    if shell.any():
        P = P.copy()
        P[shell] = wkit.clear_rigid(P[shell], S, axis, gap=0.005)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
