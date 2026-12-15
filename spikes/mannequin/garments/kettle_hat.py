"""kettle_hat -- the infantry steel war hat (chapel de fer): a round steel bowl
sitting 16-20 mm clear of the skull (over a padded cap), a crisp forged ridge
at its base, and a wide down-sloping brim all round leaving the face open.

Rigid steel: every vertex follows the `head` joint alone, and `post_fit` scales
the neutral shell cleanly to each soul's measured head frame so `fit.tension`
never balloons the bowl-to-brim angle and facial bumps never wobble the brim.
The brim's underside returns as solid front-facing geometry (~9.5 mm thick) to
an inner headband edge inside the bowl, so no back-faces show from below and
`fit.hide_mask` keeps the visible forehead intact while dropping the covered
crown inside the bowl.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "kettle_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03
OPAQUE = True
WHO = "martial"
BIND = {Z_SCALP: ("surface", (HEAD,))}

N_COLS = 24
SKULL_EASE = 0.018     # 18 mm clear of the skull (worn over a padded cap)
BRIM_THICK = 0.0095    # 9.5 mm solid brim thickness (>= 8 mm hardware floor)

_NEUTRAL_BOX = {}


def params_for(layer):
    return {}


def _head_box(body):
    ship = hk.ship_head()
    if ship is not None:
        idx, lm = ship
        V = body.V
        cap = V[idx]
        y_crown = float(cap[:, 1].max())
        z_front = float(V[lm["brow"], 2])
        z_back = float(cap[:, 2].min())
        zc = 0.5 * (z_front + z_back)
        y_chin = float(V[lm["chin"], 1]) + hk.SHIP_CHIN_LIFT * (y_crown - float(V[lm["chin"], 1]))
        s = y_crown - y_chin
        brow_y = float(V[lm["brow"], 1])
        band = np.abs(cap[:, 1] - brow_y) < 0.01
        half_w = float(np.abs(cap[band, 0]).max())
        ear_w = float(np.abs(cap[:, 0]).max())
    else:
        h = hk.Head(body)
        y_crown, y_chin, s = h.y_crown, h.y_chin, h.s
        z_front, z_back, zc = h.z_front, h.z_back, h.zc
        half_w = ear_w = h.half_w
    return dict(
        C=np.array([0.0, y_chin + 0.5 * s, zc]),
        s=max(s, 1e-4),
        half_w=max(half_w, 1e-4),
        ear_w=max(ear_w, 1e-4),
        depth=max(z_front - z_back, 1e-4),
    )


def _neutral_box(body):
    key = (str(base.OUT), getattr(body, "mesh", "ship"))
    if key not in _NEUTRAL_BOX:
        _NEUTRAL_BOX[key] = _head_box(base.load_bodies()["neutral"])
    return _NEUTRAL_BOX[key]


def _sym_smooth(vals, keep=3):
    """Left-right symmetric low-pass around a 0..2*pi ring (index 0 = front)."""
    rev = np.r_[vals[0], vals[1:][::-1]]
    sym = 0.5 * (vals + rev)
    sm = base.lowpass_loop(sym[:, None], keep=keep)[:, 0]
    return 0.5 * (sm + np.r_[sm[0], sm[1:][::-1]])


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = 2.0 * np.pi * np.arange(N_COLS) / N_COLS

    # Where the round bowl turns out into the wide brim (head units: 0 chin, 1 crown):
    # sits near the forehead hairline (0.72 > brow 0.610) so even the down-sloping
    # brim's front edge stays ~2 cm above eye level (0.478), keeping the face open.
    h_base = hk.knots(alphas, [(0, 0.72), (45, 0.67), (90, 0.59), (135, 0.54), (180, 0.52)])
    y_base = head.y(h_base)

    # Measure skull radii at and above y_base on each column.
    psi = np.radians(np.linspace(2.0, 118.0, 72))
    skull_ry = []
    r_need = np.zeros(N_COLS)
    for j, a in enumerate(alphas):
        P_sk, _ = head.raycast(head.ray(np.full(len(psi), a), psi))
        ry = head.to_ry(P_sk, a)
        skull_ry.append(ry)
        order = np.argsort(ry[:, 1])
        r_at = float(np.interp(y_base[j], ry[order, 1], ry[order, 0]))
        above = ry[ry[:, 1] >= y_base[j] - 0.006, 0]
        r_max = float(above.max()) if len(above) else r_at
        r_need[j] = max(r_at, 0.985 * r_max) + SKULL_EASE

    r_bowl = np.maximum(_sym_smooth(r_need, keep=3), r_need - 0.0015)

    # Round steel dome from crown apex (19 mm above crown) down to y_base,
    # with a subtle forged medial comb front-to-back.
    y_apex = head.y_crown + 0.019
    z_apex = head.zc - 0.004
    pole = m.add(np.array([[0.0, y_apex, z_apex]]), Z_SCALP)[0]
    comb = 0.003 * (np.cos(alphas) ** 4)

    rings = []
    src_for_rim = None
    for u in (0.28, 0.55, 0.80, 1.00):
        th = 0.5 * np.pi * u
        y_u = y_base + (y_apex - y_base) * (np.cos(th) ** 0.90) + comb * np.sin(th) * 0.4
        r_u = (r_bowl + comb * np.sin(th)) * (np.sin(th) ** 0.86)
        # Guarantee >= 16.5 mm radial clearance over the skull on every dome row.
        r_floor = np.zeros(N_COLS)
        for j, ry in enumerate(skull_ry):
            order = np.argsort(ry[:, 1])
            r_floor[j] = float(np.interp(y_u[j], ry[order, 1], ry[order, 0])) + 0.0165
        r_u = np.maximum(_sym_smooth(np.maximum(r_u, r_floor), keep=3), r_floor)
        P_u = np.c_[
            r_u * np.sin(alphas),
            y_u,
            head.zc + r_u * np.cos(alphas) + (z_apex - head.zc) * (1.0 - u) ** 2,
        ]
        rings.append(m.add(P_u, Z_SCALP))

    # Crisp forged ridge at the base of the bowl before the brim sweeps out.
    r_step = r_bowl + 0.0045
    y_step = y_base - 0.005
    rings.append(m.add(np.c_[r_step * np.sin(alphas), y_step, head.zc + r_step * np.cos(alphas)],
                       Z_SCALP))

    # Wide down-sloping brim all round (~6.6-7.5 cm wide, ~18-21 deg slope).
    brim_w = hk.knots(alphas, [(0, 0.066), (60, 0.072), (105, 0.075), (180, 0.070)])
    brim_drop = hk.knots(alphas, [(0, 0.020), (90, 0.028), (180, 0.028)])

    r_mid = r_step + 0.52 * brim_w
    y_mid = y_step - 0.52 * brim_drop + 0.002
    rings.append(m.add(np.c_[r_mid * np.sin(alphas), y_mid, head.zc + r_mid * np.cos(alphas)], Z_SCALP))

    r_out = r_step + brim_w
    y_out = y_step - brim_drop
    outer_top = m.add(np.c_[r_out * np.sin(alphas), y_out, head.zc + r_out * np.cos(alphas)], Z_SCALP)
    rings.append(outer_top)
    src_for_rim = outer_top

    # Solid >= 9.5 mm rim bevel and full front-facing underside returning to an
    # inner headband loop tucked inside the bowl (sole open boundary loop).
    r_nose = r_out + 0.0025
    y_nose = y_out - 0.5 * BRIM_THICK
    rings.append(m.add(np.c_[r_nose * np.sin(alphas), y_nose, head.zc + r_nose * np.cos(alphas)],
                       Z_SCALP, src=src_for_rim))

    r_bot = r_out - 0.0015
    y_bot = y_out - BRIM_THICK
    rings.append(m.add(np.c_[r_bot * np.sin(alphas), y_bot, head.zc + r_bot * np.cos(alphas)],
                       Z_SCALP, src=src_for_rim))

    r_umid = r_bowl + 0.48 * brim_w
    y_umid = y_step - 0.48 * brim_drop + 0.002 - BRIM_THICK
    rings.append(m.add(np.c_[r_umid * np.sin(alphas), y_umid, head.zc + r_umid * np.cos(alphas)], Z_SCALP))

    r_in = r_bowl - 0.0025
    y_in = y_base - 0.003
    rings.append(m.add(np.c_[r_in * np.sin(alphas), y_in, head.zc + r_in * np.cos(alphas)], Z_SCALP))

    # Consistent outward CCW winding from crown pole -> bowl -> brim top ->
    # rim bevel -> brim underside -> inner headband ring.
    F = [(int(pole), int(rings[0][j]), int(rings[0][(j + 1) % N_COLS])) for j in range(N_COLS)]
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for j in range(N_COLS):
            j2 = (j + 1) % N_COLS
            F.append((int(r0[j]), int(r1[j]), int(r1[j2])))
            F.append((int(r0[j]), int(r1[j2]), int(r0[j2])))
    m.faces(F)
    return m.arrays()


def weights(W_bound, g, neutral):
    W = np.zeros_like(W_bound)
    W[:, neutral.J["head"]] = 1.0
    return W


def post_fit(P, b, body):
    """Rigid steel hat scaled to the soul's head frame (crown, chin, brow-back
    depth and temple/ear width), untouched by `fit.tension`."""
    B0 = _neutral_box(body)
    B1 = _head_box(body)
    sx = max(B1["half_w"] / B0["half_w"], B1["ear_w"] / B0["ear_w"])
    sy = B1["s"] / B0["s"]
    sz = B1["depth"] / B0["depth"]
    V0 = b["neutral_V"]
    return B1["C"] + (V0 - B0["C"]) * np.array([sx, sy, sz])
