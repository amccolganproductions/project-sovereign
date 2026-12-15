"""bycocket -- the pointed fourteenth-century hunting hat (chapeau a bec, the
Robin Hood hat): a tall pointed crown of felt, leather or fulled wool sitting
over the hair with ~12 mm clearance off the skull, its solid thick brim turned
steeply up round the back and sides and drawn out in front to a long beak."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm, tailor
from . import headkit as hk
from .headkit import HEAD, Z_SCALP

ID = "bycocket"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~12 mm off the skull over hair; beak must not sight-cull brow
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.70), (60, 0.67), (120, 0.64), (180, 0.63)]
BEAK_LEN = [(0, 0.56), (14, 0.48), (30, 0.33), (50, 0.23),
            (76, 0.30), (115, 0.36), (150, 0.39), (180, 0.40)]
BRIM_ANG = [(0, 4.0), (18, 9.0), (36, 26.0), (58, 52.0),
            (86, 65.0), (130, 68.0), (180, 69.0)]


def _skull_frame(head, alphas, band_knots, clear):
    psi = np.radians(np.linspace(2.0, 130.0, 128))
    dirs = head.ray(alphas[:, None], psi[None, :]).reshape(-1, 3)
    P, _ = head.raycast(dirs)
    P = P.reshape(len(alphas), len(psi), 3)
    r_sk = (P[..., 0] - head.axis[0]) * np.sin(alphas)[:, None] + \
           (P[..., 2] - head.axis[1]) * np.cos(alphas)[:, None]
    y_sk = P[..., 1]
    y_band = head.y(hk.knots(alphas, band_knots))
    r_raw = np.zeros(len(alphas))
    win = 0.012 * (head.s / 0.225)
    for j in range(len(alphas)):
        near = np.abs(y_sk[j] - y_band[j]) < win
        r_raw[j] = float(r_sk[j, near].max()) if near.any() else float(
            r_sk[j, int(np.argmin(np.abs(y_sk[j] - y_band[j])))])
    r_sm = r_raw.copy()
    for _ in range(6):
        r_sm = 0.5 * r_sm + 0.25 * (np.roll(r_sm, 1) + np.roll(r_sm, -1))
    r_in = np.maximum(r_sm, r_raw)
    for _ in range(2):
        r_in = 0.5 * r_in + 0.25 * (np.roll(r_in, 1) + np.roll(r_in, -1))
    return r_in + clear, y_band, r_sk, y_sk


def _dome_min_r(r_sk, y_sk, y_band, y_row, margin):
    out = np.zeros(len(y_row))
    for j in range(len(y_row)):
        dy = y_row[j] - y_sk[j]
        hit = (y_sk[j] >= y_band[j] - 0.005) & (np.abs(dy) < margin)
        if hit.any():
            out[j] = float((r_sk[j, hit] + np.sqrt(np.maximum(margin * margin - dy[hit] ** 2, 0.0))).max())
    return out


def _pts(head, alphas, r, y, z_shift=0.0):
    return np.c_[head.axis[0] + r * np.sin(alphas), y, head.axis[1] + r * np.cos(alphas) + z_shift]


def author(body, params=None):
    head = hk.Head(body)
    s = head.s
    clear = max(0.014, 0.062 * s)
    dome_clear = clear + 0.0045
    t_brim = max(0.012, 0.054 * s)

    alphas = hairkit.column_alphas(34, dense=((14, 14, 1.3),))
    r_in, y_band, r_sk, y_sk = _skull_frame(head, alphas, BAND_H, clear)

    # Gutter where the pointed crown meets the upturned brim
    r_gut = r_in + 0.005
    y_gut = y_band + 0.014

    # Pointed hunting crown with a jaunty slight forward lean toward the beak
    y_apex = head.y(1.41)
    z_lean = 0.045 * s
    apex = np.array([head.axis[0], y_apex, head.axis[1] + z_lean])

    rows = []
    for u in (0.16, 0.46, 0.76):
        yr = y_apex + (y_gut - y_apex) * u
        rr = r_gut * (u ** 0.82)
        shift = z_lean * (1.0 - u) ** 1.3
        # account for z_lean when clamping against skull dome
        r_need = _dome_min_r(r_sk, y_sk, y_band, yr, dome_clear) - shift * np.cos(alphas)
        rr = np.maximum(rr, r_need)
        rows.append(_pts(head, alphas, rr, yr, z_shift=shift))
    rows.append(_pts(head, alphas, r_gut, y_gut))

    # Brim: solid >= 12 mm slab, long pointed beak in front, turned steeply up at sides/back
    L = s * hk.knots(alphas, BEAK_LEN)
    phi = np.radians(hk.knots(alphas, BRIM_ANG))
    cp, sp = np.cos(phi), np.sin(phi)

    # Top / inner surface of brim
    r_mtop = r_gut + 0.52 * L * cp
    y_mtop = y_gut + 0.52 * L * sp
    r_ttop = r_gut + L * cp
    y_ttop = y_gut + L * sp

    # Outer / lower arris across the solid slab thickness (u_dn = (sin phi, -cos phi))
    r_tbot = r_ttop + t_brim * sp
    y_tbot = y_ttop - t_brim * cp

    # Underside / outer cuff wall returning smoothly to headband base (r_in, y_band)
    r_mbot = 0.5 * (r_tbot + r_in) + 0.22 * t_brim * sp
    y_mbot = 0.5 * (y_tbot + y_band) - 0.22 * t_brim * cp

    rows.extend([
        _pts(head, alphas, r_mtop, y_mtop),
        _pts(head, alphas, r_ttop, y_ttop),
        _pts(head, alphas, r_tbot, y_tbot),
        _pts(head, alphas, r_mbot, y_mbot),
        _pts(head, alphas, r_in, y_band),
        _pts(head, alphas, r_in + 0.002, y_band + 0.008),
    ])

    m = tailor.Mesh()
    pole = int(m.add(apex[None], Z_SCALP, trim=0.0)[0])
    ring_ids = []
    for k, Rpts in enumerate(rows):
        src = ring_ids[-1] if k == len(rows) - 1 else None
        ring_ids.append(m.add(Rpts, Z_SCALP, src=src, trim=0.0))

    n_cols = len(alphas)
    F = [(pole, int(ring_ids[0][c]), int(ring_ids[0][(c + 1) % n_cols])) for c in range(n_cols)]
    for r0, r1 in zip(ring_ids[:-1], ring_ids[1:]):
        for c in range(n_cols):
            c2 = (c + 1) % n_cols
            a_, b_, c_, d_ = int(r0[c]), int(r0[c2]), int(r1[c]), int(r1[c2])
            F += [(a_, c_, b_), (b_, c_, d_)]
    F = np.array(F, np.int64)
    fn = np.cross(m.V[F[:n_cols, 1]] - m.V[F[:n_cols, 0]], m.V[F[:n_cols, 2]] - m.V[F[:n_cols, 0]])
    if fn[:, 1].mean() < 0:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return m.arrays()


fit_over = hm.refit


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
