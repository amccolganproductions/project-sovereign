"""soroka -- a Slavic married woman's cap: covers all the hair with a close
linen/silk crown and a short cloth fall (pozatylnik) down the back of the neck,
crowned above the brow by a stiff raised front panel (chelo) whose framed
perimeter edge is marked TRIM."""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "soroka"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}

_NEUTRAL_CACHE = {}


def _neutral():
    if "n" not in _NEUTRAL_CACHE:
        _NEUTRAL_CACHE["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL_CACHE["n"]


def _panel_point(head: hk.Head, alpha: float, h: float, sc: float):
    """Point and outward normal on the stiff raised front crest panel above the
    brow: rises nearly straight up from the brow (h ~ 0.71) to h ~ 1.10 with a
    subtle 6-deg forward cant so the crest stands crisply above the forehead."""
    p0, _ = coverkit.surface_point(head, alpha, head.y(0.71), 0.010 * sc)
    horiz = np.array([np.sin(alpha), 0.0, np.cos(alpha)])
    dy = head.y(h) - head.y(0.71)
    u_up = np.clip(dy / (0.38 * head.s), 0.0, 1.0)
    flare = 0.10 * max(dy, 0.0) + (0.005 * sc) * u_up * (np.abs(np.sin(alpha)) ** 0.8)
    p = np.array([
        p0[0] + horiz[0] * flare,
        head.y(h),
        p0[2] + horiz[2] * flare,
    ])
    n = horiz - 0.10 * np.array([0.0, 1.0, 0.0])
    n /= max(np.linalg.norm(n), 1e-9)
    return p, n


def _add_front_panel(m: tailor.Mesh, head: hk.Head, sc: float):
    """Closed chunky 3D stiff front panel above the brow (~11 mm thick), with a
    stepped 14 mm wide TRIM border running round its entire edge."""
    n_p = 20
    th = 2.0 * np.pi * np.arange(n_p) / n_p
    ct, st = np.cos(th), np.sin(th)
    u_perim = np.sign(ct) * (np.abs(ct) ** 0.72)    # left-right across brow [-1, 1]
    v_perim = np.sign(st) * (np.abs(st) ** 0.72)    # bottom-top [-1, 1]

    span = np.radians(62.0)

    def eval_ring(scale_uv: float, z_off: float):
        uu = u_perim * scale_uv
        vv = v_perim * scale_uv
        pts = np.zeros((n_p, 3))
        for i in range(n_p):
            a = uu[i] * span
            a_frac = abs(uu[i])
            h_bot = 0.71 - 0.05 * (a_frac ** 2)
            h_top = 1.10 - 0.12 * (a_frac ** 2)
            h = 0.5 * (h_bot + h_top) + 0.5 * (h_top - h_bot) * vv[i]
            p, n = _panel_point(head, float(a), float(h), sc)
            pts[i] = p + n * z_off
        return pts

    p_cen, n_cen = _panel_point(head, 0.0, 0.905, sc)
    pole = m.add((p_cen + n_cen * (0.0055 * sc))[None], Z_SCALP, trim=0.0)[0]

    # ring 0: inner cloth panel edge (trim=0)
    # ring 1: step-up onto the 14 mm wide perimeter TRIM frame (trim=1)
    # ring 2: proud outer perimeter of the stiff panel (trim=1)
    # ring 3: chunky 11 mm thick rim return (trim=1)
    # ring 4: back bevel tucked cleanly into the cap behind it (trim=0)
    r_inner = m.add(eval_ring(0.68, 0.0050 * sc), Z_SCALP, trim=0.0)
    r_step = m.add(eval_ring(0.72, 0.0088 * sc), Z_SCALP, trim=1.0)
    r_outer = m.add(eval_ring(1.00, 0.0085 * sc), Z_SCALP, trim=1.0)
    r_back_rim = m.add(eval_ring(0.98, -0.0025 * sc), Z_SCALP, trim=1.0)
    r_tuck = m.add(eval_ring(0.78, -0.0055 * sc), Z_SCALP, trim=0.0)

    F = []
    for i in range(n_p):
        i2 = (i + 1) % n_p
        F.append((pole, r_inner[i], r_inner[i2]))
    for a, b in ((r_inner, r_step), (r_step, r_outer), (r_outer, r_back_rim), (r_back_rim, r_tuck)):
        for i in range(n_p):
            i2 = (i + 1) % n_p
            F += [(a[i], b[i], b[i2]), (a[i], b[i2], a[i2])]
    pole_back = m.add((p_cen - n_cen * (0.004 * sc))[None], Z_SCALP, trim=0.0)[0]
    for i in range(n_p):
        i2 = (i + 1) % n_p
        F.append((r_tuck[i], pole_back, r_tuck[i2]))

    F = np.asarray(F, np.int64)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    panel_mid = p_cen + n_cen * (0.001 * sc)
    if (((cen - panel_mid) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)


def author(neutral, params):
    head = hk.Head(neutral)
    sc = head.s / 0.225
    m = tailor.Mesh()

    # 1. Close cap covering all the hair round the brow and over the ears,
    #    blending behind the ears into a short cloth fall down the back of the neck
    n_cols = 24
    alphas = hairkit.column_alphas(n_cols, dense=((72, 18, 1.0),))
    # front & sides stay on the head (above the shoulders, never tenting over them);
    # behind 125 deg the pozatylnik flap falls down the back of the neck
    ends_hug = [
        (0, head.y(0.72)),
        (36, head.y(0.71)),
        (56, head.y(0.61)),
        (78, head.y(0.24)),
        (105, head.y(0.16)),
        (135, head.y(0.10)),
        (180, head.y(0.07)),
    ]
    ends_fall = [
        (0, head.y(0.72)),
        (36, head.y(0.71)),
        (56, head.y(0.61)),
        (78, head.y(0.24)),
        (105, head.y(0.15)),
        (135, head.y_neck - 0.005 * sc),
        (180, head.y_neck - 0.032 * sc),
    ]
    y_hug = hk.knots(alphas, ends_hug)
    y_fall = hk.knots(alphas, ends_fall)

    def lift(h, a):
        d = abs(np.degrees(np.angle(np.exp(1j * a))))
        t = (0.0095 + 0.0035 * hk.smoothstep(0.40, 0.88, h)) * sc
        if hk.ship_head() is not None:
            t = t + (0.011 * sc) * np.exp(-((d - 98.0) / 22.0) ** 2) * np.exp(-((h - 0.42) / 0.17) ** 2)
        return t

    G_hug, _ = hairkit.hug_shell(head, alphas, y_hug, lift, n_rows=7)
    extra = coverkit.under_points(neutral, lift=0.009, y_min=head.y_neck - 0.06)
    paths_f, _ = hairkit.fall_paths(
        head, alphas, y_fall, lambda h, a: lift(h, a) + 0.002 * sc,
        clear=0.014 * sc, extra=extra, flare=0.004 * sc
    )
    G_fall = hk.sample_grid(
        paths_f, np.zeros(n_cols),
        np.array([hk.arc_at_y(P, y) for P, y in zip(paths_f, y_fall)]), 7
    )
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    w_back = hk.smoothstep(105.0, 138.0, deg)[None, :, None]
    G = G_hug * (1.0 - w_back) + G_fall * w_back
    G[0] = G[0].mean(0)
    coverkit.smooth_rows(head, G, [-1, -2], iters=2)

    zones = np.where(G[..., 1] > head.y_chin, Z_SCALP, Z_BACK)
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.004 * sc, depth=0.008 * sc)

    # 2. Stiff raised front panel (chelo) above the brow with TRIM border
    _add_front_panel(m, head, sc)
    return m.arrays()


def fit_over(P, b, body, lower):
    """Preserve the stiff raised front panel step and border against fit.tension."""
    from . import fit as gfit, hairmass as hm, tune
    if getattr(body, "mesh", "lod") != "lod" and hasattr(gfit, "tension"):
        try:
            neutral = _neutral()
            P0 = base.apply_binding(b, body, neutral)
            P0 = gfit.post_smooth(P0, b, getattr(body, "smooth_scale", 1.0))
            T = gfit.tension(P0, b, body=body, max_out=tune.v("hang.bridge", b, body))
            P = P - (T - P0)
        except Exception:
            pass
    return hm.clear_again(P, b, body, lower)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
