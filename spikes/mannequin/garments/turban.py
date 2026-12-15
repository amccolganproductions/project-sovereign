"""turban -- cloth wound round the head in five fat overlapping diagonal coils
forming a crisscross chevron over the brow and a bulbous silhouette round the
temples, with a plump cloth dome covering the crown."""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "turban"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BASE = [(0, 0.73), (55, 0.66), (100, 0.61), (145, 0.54), (180, 0.50)]
_NEUTRAL_CACHE = {}


def _neutral():
    if "n" not in _NEUTRAL_CACHE:
        _NEUTRAL_CACHE["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL_CACHE["n"]


def _core_point(head: hk.Head, alpha: float, h: float, lift: float):
    """Point and outward normal on the skull-and-crown core, smoothly extending
    above h = 1.0 onto an upper cloth dome so upper coils wrap cleanly."""
    h_clamp = min(h, 0.94)
    p_sk, n_sk = coverkit.surface_point(head, alpha, head.y(h_clamp), 0.0)
    if h <= 0.92:
        return p_sk + n_sk * lift, n_sk
    # smooth blend onto upper ellipsoidal crown cap for h in 0.92..1.18
    w = hk.smoothstep(0.92, 1.08, h)
    u = np.clip((h - 0.88) / 0.32, 0.0, 0.94)
    ang = 0.5 * np.pi * u
    rx = head.half_w * 0.96
    rz = 0.48 * (head.z_front - head.z_back)
    y_top = head.y_crown + 0.016 * (head.s / 0.225)
    y_base = head.y(0.88)
    cr = np.cos(ang)
    p_dom = np.array([
        rx * cr * np.sin(alpha),
        y_base + (y_top - y_base) * np.sin(ang),
        head.zc + rz * cr * np.cos(alpha),
    ])
    n_dom = np.array([
        np.sin(alpha) * cr / max(rx, 1e-6),
        np.sin(ang) / max(y_top - y_base, 1e-6),
        np.cos(alpha) * cr / max(rz, 1e-6),
    ])
    n_dom /= max(np.linalg.norm(n_dom), 1e-9)
    p = (1.0 - w) * p_sk + w * p_dom
    n = (1.0 - w) * n_sk + w * n_dom
    n /= max(np.linalg.norm(n), 1e-9)
    return p + n * lift, n


def _add_coil(m: tailor.Mesh, path: np.ndarray, out_nrm: np.ndarray, r_out: np.ndarray, r_lat: float):
    """Closed open-backed fat cloth coil (16 segments x 3 quads = 96 triangles).
    Edges tuck inward so coils stack solidly with deep AO grooves and no gaps."""
    n = len(path)
    tang = np.roll(path, -1, axis=0) - np.roll(path, 1, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
    u = out_nrm - (out_nrm * tang).sum(1, keepdims=True) * tang
    u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-9)
    v = np.cross(tang, u)
    v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    # 4 points across the outer 230-deg arc: edges tuck inward (-0.42 * r_out)
    angs = np.radians([-115.0, -38.0, 38.0, 115.0])
    ca, sa = np.cos(angs), np.sin(angs)
    rings = []
    for i in range(n):
        pts = path[i] + r_out[i] * ca[:, None] * u[i] + r_lat * sa[:, None] * v[i]
        rings.append(m.add(pts, Z_SCALP))

    F = []
    for i in range(n):
        a, b = rings[i], rings[(i + 1) % n]
        for k in range(3):
            F += [(a[k], b[k], b[k + 1]), (a[k], b[k + 1], a[k + 1])]
    F = np.asarray(F, np.int64)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    own = np.array([np.argmin(np.linalg.norm(path - c, axis=1)) for c in cen])
    if (((cen - (path[own] - u[own] * 0.01)) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)


def author(neutral, params):
    head = hk.Head(neutral)
    sc = head.s / 0.225
    m = tailor.Mesh()

    # 1. Inner foundation wrap and plump covered crown dome (176 triangles)
    n_cap = 16
    alphas_cap = hairkit.column_alphas(n_cap)
    y_end = head.y(hk.knots(alphas_cap, BASE))

    def cap_thick(h, a):
        # 11 mm at brow/nape rim, swelling to a 34 mm covered cloth crown at top
        return (0.011 + 0.023 * hk.smoothstep(0.65, 1.0, h)) * sc

    G, _ = hairkit.hug_shell(head, alphas_cap, y_end, cap_thick, n_rows=4)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.0042 * sc, depth=0.0080 * sc)

    # 2. Five fat overlapping diagonal cloth coils (5 x 96 = 480 triangles)
    n_seg = 16
    az = 2.0 * np.pi * np.arange(n_seg) / n_seg
    # (h_fn(az), base_lift_m, r_out_m, r_lat_m)
    coil_specs = [
        # Coil 1: foundation wrap above brow and ears, dipping comfortably at nape
        (lambda a: 0.65 + 0.10 * np.cos(a) + 0.03 * np.sin(a), 0.0125, 0.0160, 0.0175),
        # Coil 2: diagonal wrap sweeping up from right temple across brow to left
        (lambda a: 0.75 + 0.07 * np.cos(a) + 0.11 * np.sin(a), 0.0145, 0.0175, 0.0190),
        # Coil 3: opposing diagonal wrap crossing Coil 2 over the forehead (front V-chevron)
        (lambda a: 0.84 + 0.06 * np.cos(a) - 0.12 * np.sin(a), 0.0155, 0.0185, 0.0200),
        # Coil 4: fat bulbous mid-crown wrap giving the turban its wide rounded volume
        (lambda a: 0.95 - 0.02 * np.cos(a) + 0.05 * np.sin(a + 0.6), 0.0170, 0.0205, 0.0215),
        # Coil 5: upper crown roll framing the covered cloth dome on top
        (lambda a: 1.06 + 0.03 * np.cos(a - 0.8), 0.0140, 0.0165, 0.0180),
    ]

    prev_hs = []
    for h_fn, base_lift, ro, rl in coil_specs:
        hs = h_fn(az)
        # physical overlap: lift outward wherever this coil crosses an earlier coil
        stack = np.zeros(n_seg)
        for hj in prev_hs:
            stack += (0.0085 * sc) * np.exp(-((hs - hj) / 0.095) ** 2)
        prev_hs.append(hs)

        pts, nrms = [], []
        for i in range(n_seg):
            front_swell = (0.005 * sc) * max(np.cos(az[i]), 0.0) ** 2
            p, n = _core_point(head, float(az[i]), float(hs[i]), base_lift * sc + stack[i] + front_swell)
            pts.append(p)
            nrms.append(n)
        pts = np.asarray(pts)
        nrms = np.asarray(nrms)
        # subtle organic fullness at the sides/front-quarters
        ro_arr = (ro * sc) * (1.0 + 0.10 * np.sin(az) ** 2)
        _add_coil(m, pts, nrms, ro_arr, rl * sc)

    return m.arrays()


def fit_over(P, b, body, lower):
    """Preserve the deep carved crevices between overlapping coils against fit.tension."""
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
