"""feather_hat -- a nobleman's round soft cap of fine wool or velvet with a
chunky turned-up brim all round and one bold upright plume feather planted in
the side cuff (the feather is TRIM, painted extras.trim_hex)."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm, tailor
from . import headkit as hk
from .headkit import HEAD, Z_SCALP

ID = "feather_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~12 mm off the skull over hair; brim must not sight-cull brow
WHO = "nobles"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.70), (60, 0.67), (120, 0.64), (180, 0.63)]
CUFF_LEN = [(0, 0.145), (24, 0.175), (55, 0.235), (110, 0.245), (180, 0.240)]
CUFF_ANG = [(0, 58.0), (45, 64.0), (180, 66.0)]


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


def _pts(head, alphas, r, y):
    return np.c_[head.axis[0] + r * np.sin(alphas), y, head.axis[1] + r * np.cos(alphas)]


def _add_feather(m, head, alpha_f, r_gut_f, y_gut_f):
    """Chunky carved upright feather (all vertices TRIM=1.0) planted inside the
    side cuff gutter and sweeping gently upward and back."""
    s = head.s
    u_rad = np.array([np.sin(alpha_f), 0.0, np.cos(alpha_f)])
    sgn = 1.0 if np.sin(alpha_f) >= 0.0 else -1.0
    # Horizontal tangent pointing toward the back (-Z) on either side of the head
    u_back = np.array([sgn * np.cos(alpha_f), 0.0, -abs(np.sin(alpha_f))])
    u_back /= np.linalg.norm(u_back)

    y0 = y_gut_f + 0.008
    y1 = head.y(1.58)
    us = np.linspace(0.0, 1.0, 9)

    spine = []
    for u in us:
        # Planted in the crown-cuff gutter pocket, rising clear through the open
        # cuff channel and arcing gracefully outward and back above the brim
        flare_out = 0.145 * (u ** 1.35) + 0.115 * (u ** 2.2) - 0.030 * (u ** 3.5)
        r_u = r_gut_f + s * flare_out
        y_u = y0 + (y1 - y0) * (u ** 0.92)
        b_u = s * (0.012 * u + 0.145 * u ** 2.1)
        p = np.array([head.axis[0], y_u, head.axis[1]]) + r_u * u_rad + b_u * u_back
        spine.append(p)
    spine = np.array(spine)

    tang = np.gradient(spine, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-12)

    # 8-point cross-section around each station: chunky >= 9 mm thick rachis & vane
    angles = 2.0 * np.pi * np.arange(8) / 8.0
    ca, sa = np.cos(angles), np.sin(angles)

    rings = []
    centres = []
    for i, u in enumerate(us[:-1]):
        t = tang[i]
        e_out = u_rad - (u_rad @ t) * t
        e_out /= np.maximum(np.linalg.norm(e_out), 1e-12)
        e_bk = sgn * np.cross(t, e_out)
        if (e_bk @ u_back) < 0:
            e_bk = -e_bk

        # Half-thickness (>= 4.6 mm -> >= 9.2 mm full thickness everywhere)
        ht = max(0.0046, s * (0.024 - 0.003 * u))
        if u <= 0.18:
            w_lead = max(0.0052, 0.024 * s)
            w_trail = max(0.0052, 0.024 * s)
        else:
            v = (u - 0.18) / (1.0 - 0.18)
            swell = np.sin(np.pi * np.clip(v, 0.04, 0.96)) ** 0.62
            # Subtle carved plume notch on the trailing vane around v ~ 0.55
            notch = 1.0 - 0.22 * np.exp(-((v - 0.55) / 0.10) ** 2)
            w_lead = max(0.0050, s * (0.022 + 0.052 * swell))
            w_trail = max(0.0055, s * (0.024 + 0.098 * swell * notch))

        # Asymmetric width along e_bk (ca > 0 = trailing vane, ca < 0 = leading vane)
        x_bk = np.where(ca >= 0.0, w_trail * ca, w_lead * ca)
        # Raised central rachis ridge where |ca| is small
        ridge = 1.0 + 0.18 * (1.0 - np.abs(ca))
        y_out = ht * ridge * sa

        P = spine[i][None, :] + x_bk[:, None] * e_bk[None, :] + y_out[:, None] * e_out[None, :]
        rings.append(m.add(P, Z_SCALP, trim=1.0))
        centres.append(spine[i] + 0.25 * (w_trail - w_lead) * e_bk)

    bot_pole = int(m.add((spine[0] - tang[0] * 0.004)[None], Z_SCALP, trim=1.0)[0])
    top_pole = int(m.add(spine[-1][None], Z_SCALP, trim=1.0)[0])

    F = []
    C_ref = []
    n_s = len(angles)
    for k in range(n_s):
        k2 = (k + 1) % n_s
        F.append((bot_pole, int(rings[0][k2]), int(rings[0][k])))
        C_ref.append(centres[0])
    for idx_r in range(len(rings) - 1):
        r0, r1 = rings[idx_r], rings[idx_r + 1]
        cm = 0.5 * (centres[idx_r] + centres[idx_r + 1])
        for k in range(n_s):
            k2 = (k + 1) % n_s
            F += [(int(r0[k]), int(r1[k]), int(r0[k2])),
                  (int(r0[k2]), int(r1[k]), int(r1[k2]))]
            C_ref += [cm, cm]
    for k in range(n_s):
        k2 = (k + 1) % n_s
        F.append((top_pole, int(rings[-1][k]), int(rings[-1][k2])))
        C_ref.append(centres[-1])

    F = np.array(F, np.int64)
    C_ref = np.array(C_ref)
    fn = np.cross(m.V[F[:, 1]] - m.V[F[:, 0]], m.V[F[:, 2]] - m.V[F[:, 0]])
    bad = ((m.V[F].mean(axis=1) - C_ref) * fn).sum(axis=1) < 0
    F[bad] = F[bad][:, [0, 2, 1]]
    m.faces(F)


def author(body, params=None):
    params = params or {}
    head = hk.Head(body)
    s = head.s
    clear = max(0.014, 0.062 * s)
    dome_clear = clear + 0.0045
    t_brim = max(0.0115, 0.052 * s)

    alphas = hairkit.column_alphas(26)
    r_in, y_band, r_sk, y_sk = _skull_frame(head, alphas, BAND_H, clear)

    r_gut = r_in + 0.005
    y_gut = y_band + 0.013

    # Plump round soft cap crown
    y_top = head.y(1.19)
    apex = np.array([head.axis[0], y_top, head.axis[1]])

    rows = []
    for u in (0.28, 0.58, 0.84):
        # Soft beret-like fullness before curving into the cuff gutter
        yr = y_top + (y_gut - y_top) * (u ** 1.15)
        puff = 0.005 * np.sin(np.pi * u) ** 1.2
        rr = r_gut * (np.sin(0.5 * np.pi * u) ** 0.72) + puff
        rr = np.maximum(rr, _dome_min_r(r_sk, y_sk, y_band, yr, dome_clear))
        rows.append(_pts(head, alphas, rr, yr))
    rows.append(_pts(head, alphas, r_gut, y_gut))

    # Turned-up solid cuff brim all round, gently dipped at the front
    L = s * hk.knots(alphas, CUFF_LEN)
    phi = np.radians(hk.knots(alphas, CUFF_ANG))
    cp, sp = np.cos(phi), np.sin(phi)

    r_mtop = r_gut + 0.52 * L * cp
    y_mtop = y_gut + 0.52 * L * sp
    r_ttop = r_gut + L * cp
    y_ttop = y_gut + L * sp
    r_tbot = r_ttop + t_brim * sp
    y_tbot = y_ttop - t_brim * cp
    r_mbot = 0.5 * (r_tbot + r_in) + 0.20 * t_brim * sp
    y_mbot = 0.5 * (y_tbot + y_band) - 0.20 * t_brim * cp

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

    # Upright side feather on the figure's left (+X, visible in front & 3/4 views)
    alpha_f = np.radians(-74.0 if params.get("side") == "right" else 74.0)
    ang_diff = np.abs(np.angle(np.exp(1j * (alphas - alpha_f))))
    jf = int(np.argmin(ang_diff))
    _add_feather(m, head, alpha_f, float(r_gut[jf]), float(y_gut[jf]))

    return m.arrays()


def fit_over(P, b, body, lower):
    P = hm.refit(P, b, body, lower)
    feath = np.asarray(b.get("trim", np.zeros(len(P))), float) > 0.5
    if feath.any():
        V0 = b["neutral_V"]
        scale = body.height / float(b["meta"]["neutral_height"])
        cap_idx = np.nonzero(~feath)[0]
        f_base = V0[feath][int(np.argmin(V0[feath][:, 1]))]
        anc = int(cap_idx[int(np.argmin(np.linalg.norm(V0[cap_idx] - f_base, axis=1)))])
        P = P.copy()
        P[feath] = P[anc] + scale * (V0[feath] - V0[anc])
    return P


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
