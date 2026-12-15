"""kam_hat -- a steppe shaman's (kam / udagan) tall conical hat of felt with a
thick carved fur band round the bottom (the fur band is TRIM, painted
extras.trim_hex)."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm, tailor
from . import headkit as hk
from .headkit import HEAD, Z_SCALP

ID = "kam_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~12 mm off the skull over hair
WHO = "clergy"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.69), (60, 0.66), (120, 0.64), (180, 0.63)]
N_LOBES = 9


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

    alphas = hairkit.column_alphas(36)
    r_in, y_band, r_sk, y_sk = _skull_frame(head, alphas, BAND_H, clear)

    # Fur band height (~6.1 cm) and carved furry lobes around the bottom
    h_fur = 0.27 * s
    y_fur_top = y_band + h_fur
    phase = (alphas / (2.0 * np.pi)) * N_LOBES
    lobe = np.sin(np.pi * (phase - np.floor(phase))) ** 0.60

    # Base of the tall felt cone tucked inside the top rim of the fur band
    r_cbase = np.maximum(0.95 * r_in, _dome_min_r(r_sk, y_sk, y_band, y_fur_top, dome_clear))
    y_apex = head.y(1.69)
    z_rake = -0.015 * s
    apex = np.array([head.axis[0], y_apex, head.axis[1] + z_rake])

    rows = []
    trims = []

    # Tall felt cone (TRIM = 0.0)
    for u in (0.10, 0.52):
        yr = y_apex + (y_fur_top - y_apex) * u
        rr = np.maximum(0.0085, r_cbase * (u ** 0.90))
        shift = z_rake * (1.0 - u)
        r_need = _dome_min_r(r_sk, y_sk, y_band, yr, dome_clear) - shift * np.cos(alphas)
        rr = np.maximum(rr, r_need)
        rows.append(_pts(head, alphas, rr, yr, z_shift=shift))
        trims.append(0.0)

    # Tight 2 mm crease transition so vertex-colour B=0.5 fur boundary is crisp
    rows.append(_pts(head, alphas, r_cbase, y_fur_top))
    trims.append(0.0)

    # Thick carved fur band round the bottom (all rings TRIM = 1.0)
    scallop = 0.0025 * (lobe - 0.4)
    fur_rows = [
        (r_cbase + 0.0018, y_fur_top - 0.0015),                                   # inner top crease
        (r_in + max(0.014, 0.062 * s) + 0.0035 * lobe, y_fur_top + scallop),      # rounded fur top ledge
        (r_in + max(0.017, 0.075 * s) + 0.0050 * lobe, y_band + 0.50 * h_fur),    # plush lobed fur belly
        (r_in + max(0.013, 0.058 * s) + 0.0025 * lobe, y_band + 0.005),           # bottom outer fur roll
        (r_in, y_band),                                                           # headband underside
        (r_in + 0.002, y_band + 0.008),                                           # inner headband lip
    ]
    for rr, yr in fur_rows:
        rows.append(_pts(head, alphas, rr, yr))
        trims.append(1.0)

    m = tailor.Mesh()
    pole = int(m.add(apex[None], Z_SCALP, trim=0.0)[0])
    ring_ids = []
    for k, (Rpts, tr) in enumerate(zip(rows, trims)):
        src = ring_ids[-1] if k == len(rows) - 1 else None
        ring_ids.append(m.add(Rpts, Z_SCALP, src=src, trim=tr))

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
