"""great_helm -- flat-topped steel barrel helm covering the entire head down to
the collar, with a narrow horizontal recessed eye slit (ocularia), two carved
breath-hole grooves on each lower cheek (not open holes), and a chunky raised
cruciform facial reinforcement (`trim = 1.0`, >= 9 mm proud) forming a cross on
the face.

Authored as a single closed-wall manifold barrel (one open boundary loop at the
bottom collar rim, rolled inward with a chunky lip; zero internal back-facing
surfaces):
  - Rigid steel (`Z_SCALP`, 100% `head` joint weight).
  - `post_fit` maps the neutral shell cleanly onto each soul's measured
    head/nose/ear frame (plus a 3-D neck clearance check for very stout bodies)
    so `fit.tension` never blurs the recessed eye slit, carved breath grooves,
    or raised cross bars.

Hide-mask note:
  - Body skin (`fit.hide_mask`): `OPAQUE = True` and the barrel has only one
    open boundary loop (its bottom collar rim), so `fit.hide_mask` drops the
    covered head/face/ears down to the 1-ring boundary margin at the collar.
  - Hair, beards & face paint (`head_plan.py`): `fit.hide_mask` only masks the
    `body` primitive, so `head_plan.py` must suppress hair (`show = False`),
    beards (`bid = None`), and `face_paint` when `hg == "great_helm"`.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "great_helm"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03
OPAQUE = True
WHO = "martial"
BIND = {Z_SCALP: ("surface", (HEAD,))}

# 11 symmetric half-ring azimuths -> 20 columns:
#   0..5.8 deg   : proud vertical bar of the facial cross (~25 mm wide)
#   8.2..39.5 deg: recessed left/right eye slits and lower-cheek breath grooves
#   39.5..46 deg : flared outer terminals of the horizontal cross-arm
#   49..180 deg  : bevel return onto smooth ovoid temple/ear/occiput barrel
HALF_DEG = (0.0, 5.8, 8.2, 24.0, 39.5, 46.0, 49.0, 78.0, 112.0, 146.0, 180.0)
SKULL_EASE = 0.012     # 12 mm clear of skull/ears/nose (over a padded cap; was 20 mm)

_NEUTRAL_BOX = {}


def params_for(layer):
    return {}


def _alphas():
    pos = list(HALF_DEG)
    neg = [-d for d in HALF_DEG[-2:0:-1]]
    return np.radians(np.array(pos + neg, float))


def _sym(vals):
    rev = np.r_[vals[0], vals[1:][::-1]]
    return 0.5 * (vals + rev)


def _head_box(body):
    ship = hk.ship_head()
    if ship is not None:
        idx, lm = ship
        V = body.V
        cap = V[idx]
        y_crown = float(cap[:, 1].max())
        z_front = float(V[lm["brow"], 2])
        z_nose = float(cap[:, 2].max())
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
        z_nose = z_front
        half_w = ear_w = h.half_w
    return dict(
        C=np.array([0.0, y_chin + 0.5 * s, zc]),
        s=max(s, 1e-4),
        half_w=max(half_w, 1e-4),
        ear_w=max(ear_w, 1e-4),
        depth=max(z_front - z_back, 1e-4),
        front_reach=max(z_nose - zc, 0.5 * (z_front - z_back), 1e-4),
    )


def _neutral_box(body):
    key = (str(base.OUT), getattr(body, "mesh", "ship"))
    if key not in _NEUTRAL_BOX:
        _NEUTRAL_BOX[key] = _head_box(base.load_bodies()["neutral"])
    return _NEUTRAL_BOX[key]


def author(body, params):
    head = hk.Head(body)
    box = _head_box(body)
    m = tailor.Mesh()
    alphas = _alphas()
    n_cols = len(alphas)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))

    # Ovoid barrel envelope clearing skull, ears, nose & jaw by >= 20 mm, plus
    # extra front room so even the -11.5 mm recessed eye-slit channel clears
    # the brow and nose bridge comfortably.
    # The lower edge rides at the jaw line in front and the base of the skull behind (a real great
    # helm rests on the head, not on the collar): never the neck base, where the trapezius flares.
    y_bot = hk.knots(alphas, [
        (0, head.y_chin - 0.012),
        (90, head.y_chin - 0.004),
        (180, head.y_chin + 0.004),
    ])
    y_top = head.y_crown + 0.022 - 0.005 * np.cos(alphas)

    rx = max(box["ear_w"], box["half_w"]) + SKULL_EASE
    rz_front = box["front_reach"] + 0.010
    rz_back = (head.zc - head.z_back) + SKULL_EASE
    rz = np.where(np.cos(alphas) >= 0.0, rz_front, rz_back)
    r_ovoid = 1.0 / np.sqrt((np.sin(alphas) / rx) ** 2 + (np.cos(alphas) / rz) ** 2)
    prow = 0.008 * np.clip(np.cos(alphas), 0.0, 1.0) ** 3 * hk.smoothstep(62.0, 8.0, deg)

    S = head.S
    # Skull samples only (jaw line up): measuring down to the neck base picked up the trapezius and
    # made the whole barrel 27 cm wide (the user's "HUGE helm"; hair and beard were never the cause).
    S_head = S[S[:, 1] >= head.y_chin - 0.010]
    r_meas = np.zeros(n_cols)
    for j, a in enumerate(alphas):
        w = head.wedge(S_head, a, 8.0)
        if len(w):
            r_meas[j] = float(w[:, 0].max()) + SKULL_EASE
    r_base = _sym(np.maximum(r_ovoid + prow, r_meas))

    # Column masks for the sculpted relief & TRIM cross:
    on_vbar = deg <= 6.0                         # vertical cross bar (0, +-5.8 deg)
    on_hbar = deg <= 46.5                        # horizontal ocular cross-arm (0..+-46 deg)
    on_term = (deg >= 39.0) & (deg <= 46.5)      # flared outer ends of horizontal cross-arm
    in_slit = (deg >= 8.0) & (deg <= 40.0)       # left/right recessed eye-slit openings
    in_groove = np.zeros(n_cols)                 # lower-cheek breath-hole grooves
    for j, d in enumerate(deg):
        if 8.0 <= d <= 40.0:
            in_groove[j] = 1.0 if abs(d - 24.0) < 4.0 else 0.80

    on_outer = np.abs(deg - 46.0) < 0.5
    v_proud = np.where(on_vbar, 0.0095, 0.0)
    h_proud = np.where(on_vbar, 0.0095, np.where(on_hbar, 0.0090, 0.0))
    slit_carve = np.where(
        on_vbar, 0.0095,
        np.where(on_outer, 0.0090, np.where(in_slit, -0.0115, 0.0)),
    )
    slit_trim = np.where(on_vbar | on_outer, 1.0, 0.0)
    groove_carve = v_proud - 0.0085 * in_groove

    # Flared height offsets at the outer ends of the horizontal cross-arm.
    flare_hi = np.where(on_term, 0.014, 0.0)
    flare_lo = np.where(on_term, -0.014, 0.0)

    # 15 rings from crown arris to collar rim (single manifold barrel + cross):
    rows = [
        # (y_array, radial_offset, trim_array)
        (y_top, -0.005 + np.zeros(n_cols), np.zeros(n_cols)),
        (y_top - 0.012, -0.003 + v_proud, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.594)) + flare_hi, 0.000 + v_proud, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.570)) + flare_hi, 0.0005 + h_proud, np.where(on_hbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.520)), 0.001 + h_proud, np.where(on_hbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.498)), 0.001 + slit_carve, slit_trim),
        (np.full(n_cols, head.y(0.458)), 0.001 + slit_carve, slit_trim),
        (np.full(n_cols, head.y(0.436)), 0.0015 + h_proud, np.where(on_hbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.386)) + flare_lo, 0.002 + h_proud, np.where(on_hbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.362)) + flare_lo, 0.002 + v_proud, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.255)), 0.003 + groove_carve, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.190)), 0.0035 + v_proud, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.125)), 0.004 + groove_carve, np.where(on_vbar, 1.0, 0.0)),
        (np.full(n_cols, head.y(0.055)), 0.005 + v_proud, np.where(on_vbar, 1.0, 0.0)),
        (y_bot, 0.006 + np.zeros(n_cols), np.zeros(n_cols)),
    ]

    pole_pt = np.array([[0.0, float(y_top.mean()) + 0.002, head.zc]])
    pole = m.add(pole_pt, Z_SCALP, trim=0.0)[0]

    rings = []
    for yy, dr, tr in rows:
        rr = r_base + dr
        P_row = np.c_[rr * np.sin(alphas), yy, head.zc + rr * np.cos(alphas)]
        ids = m.add(P_row, Z_SCALP, trim=0.0)
        m.trim[ids] = tr
        rings.append(ids)

    F_bar = [(int(pole), int(rings[0][j]), int(rings[0][(j + 1) % n_cols]))
             for j in range(n_cols)]
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for j in range(n_cols):
            j2 = (j + 1) % n_cols
            F_bar.append((int(r0[j]), int(r1[j]), int(r1[j2])))
            F_bar.append((int(r0[j]), int(r1[j2]), int(r0[j2])))
    m.faces(F_bar)

    # Chunky inward-rolled collar lip (~9.1 mm wall return, >= 8 mm rule).
    F_arr = np.array(m.F, np.int64)
    bot_loop = base.boundary_loops(F_arr)[0]
    e_bot, n_bot = tailor.edge_directions(m.V, F_arr, bot_loop)
    tailor.lip(m, bot_loop, e_bot, n_bot, Z_SCALP, roll=0.0065, depth=0.015)

    return m.arrays()


def weights(W_bound, g, neutral):
    W = np.zeros_like(W_bound)
    W[:, neutral.J["head"]] = 1.0
    return W


def post_fit(P, b, body):
    """Rigid barrel helm scaled to the soul's head/nose/ear frame, plus a 3-D
    clearance check against thick necks/jaws on very stout bodies."""
    B0 = _neutral_box(body)
    B1 = _head_box(body)
    sx = max(B1["half_w"] / B0["half_w"], B1["ear_w"] / B0["ear_w"])
    sy = B1["s"] / B0["s"]
    sz = max(B1["depth"] / B0["depth"], B1["front_reach"] / B0["front_reach"])

    V0 = b["neutral_V"]
    Q = B1["C"] + (V0 - B0["C"]) * np.array([sx, sy, sz])

    zc = B1["C"][2]
    F = b["faces"]
    rim_src = b.get("rim_src", np.full(len(Q), -1))
    wall_ok = rim_src[F].max(axis=1) < 0
    y_min = float(Q[:, 1].min())
    y_max = float(Q[:, 1].max())
    in_span = (body.V[:, 1] >= y_min + 0.004) & (body.V[:, 1] <= y_max)
    if in_span.any() and wall_ok.any():
        N_q = base.vertex_normals(Q, F)
        fv, bcv, qv, _dv = base.closest_points(body.V[in_span], Q, F, face_ok=wall_ok)
        nv = (bcv[:, :, None] * N_q[F[fv]]).sum(1)
        nv /= np.maximum(np.linalg.norm(nv, axis=1, keepdims=True), 1e-12)
        sd = ((body.V[in_span] - qv) * nv).sum(1)
        worst = int(np.argmax(sd))
        if float(sd[worst]) > -0.009:
            deficit = float(sd[worst]) + 0.011
            # Push the wall out where the face is close (the eye-slit channel over the brow), fading
            # with the angle round the head. (It used to scale the whole helm by (r+deficit)/r:
            # a 5 mm shortfall at the brow became +1 cm of width everywhere.)
            wdir = np.array([qv[worst, 0], qv[worst, 2] - zc])
            wdir /= max(float(np.linalg.norm(wdir)), 1e-9)
            h = np.c_[Q[:, 0], Q[:, 2] - zc]
            hn = h / np.maximum(np.linalg.norm(h, axis=1, keepdims=True), 1e-9)
            w = np.clip(hn @ wdir, 0.0, 1.0) ** 2
            Q[:, 0] += deficit * w * hn[:, 0]
            Q[:, 2] += deficit * w * hn[:, 1]
    return Q
