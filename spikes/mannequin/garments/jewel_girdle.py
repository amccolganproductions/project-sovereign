"""jewel_girdle -- a noblewoman's jewelled girdle (Lane B, the wardrobe; slot
belt, LAYER 2.5).

A chain of square gilt studs riding LOW on the hips (higher behind, dipping
at the front), linked by a narrow gilt band, every other stud set with a
stone (painted extras.trim_hex); from the front a pendant end of links and
three small studs hangs down the skirt to a large jewelled pendant.

Built on SPINE POINTS (vertices no face uses): per soul (fit_over) each
spine point is set on the fitted cloth under it -- the outermost cloth in its
azimuth wedge at its height, plus a gap -- so the girdle rides on a full
gown's gathered skirt or a slim kirtle alike; then every stud and every ring
of the band follows its spine point rigidly (wkit hooks).
Skin: the band as the hips; the pendant end blends into the skirt's weights.
"""
import numpy as np

from . import base, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "jewel_girdle"
SLOT = "belt"
LAYER = 2.5
OPAQUE = False
MERGE = True
WHO = "noble women"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

N_BAND = 40
N_END = 9
GAP = 0.006


def params_for(layer):
    return {}


def band_y(body, th):
    """Height of the girdle: on the hip bones behind, dipping to the front."""
    y0 = body.joint("hips")[1]
    return y0 + 0.035 - 0.085 * np.clip(np.cos(th), 0, 1) ** 1.6


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    th = 2 * np.pi * np.arange(N_BAND) / N_BAND
    yb = band_y(body, th)
    Sb = body.V[~body.region([wkit.ARM_JOINTS])]
    r = wkit.wedge_radius(Sb, axis, th, yb) + 0.03
    r = base.lowpass_loop(r[:, None], keep=5)[:, 0]
    sp = np.c_[axis[0] + r * np.sin(th), yb, axis[1] + r * np.cos(th)]
    m = wkit.WMesh()
    spine = m.add(sp, Z_BODICE)
    # the pendant end: straight down the front from the lowest band point
    yend = yb[0] - np.linspace(0.02, 0.30, N_END)
    re = wkit.wedge_radius(body.V, axis, np.zeros(N_END), yend) + 0.05
    re = np.maximum.accumulate(np.nan_to_num(re, nan=r[0]))
    ep = np.c_[np.zeros(N_END), yend, axis[1] + re]
    espine = m.add(ep, Z_SKIRT)
    # the band: a closed flat tube, one ring per spine point, each hooked to it
    up = np.array([0.0, 1.0, 0.0])
    V, F, rings = wkit.tube(sp, up, 0.004, 0.0075, sides=4, closed=True, phase=np.pi / 4)
    # tube(): w is across (t x up = radial), h along up: a band 15 mm tall, 8 mm proud
    ids = m.add_piece(V, F, Z_BODICE)
    for i in range(N_BAND):
        m.hook[ids[rings[i]]] = spine[i]
    # studs every other spine point; alternate ones set with a stone
    for k, i in enumerate(range(0, N_BAND, 2)):
        u = np.array([np.sin(th[i]), 0.0, np.cos(th[i])])
        t = np.array([np.cos(th[i]), 0.0, -np.sin(th[i])])
        R = wkit.rot_cols(t, up, u)
        V, F = wkit.superq(sp[i] + u * 0.004, R, (0.014, 0.014, 0.008), e=0.4, nu=8, nv=3)
        m.add_piece(V, F, Z_BODICE, hook=spine[i])
        if k % 2 == 0:
            V, F = wkit.superq(sp[i] + u * 0.011, R, (0.007, 0.007, 0.005), e=0.9, nu=6, nv=3)
            m.add_piece(V, F, Z_BODICE, trim=1.0, hook=spine[i])
    # the pendant end: links and three studs, then the pendant
    path = np.vstack([sp[0], ep])
    V, F, rings = wkit.tube(path, np.array([0.0, 0.0, 1.0]), 0.0045, 0.0035, sides=4, phase=np.pi / 4)
    ids = m.add_piece(V, F, Z_SKIRT)
    hooks = np.r_[spine[0], espine]
    for i in range(len(path)):
        m.hook[ids[rings[i]]] = hooks[i]
    caps = ids[-2:]
    m.hook[caps[0]], m.hook[caps[1]] = hooks[0], hooks[-1]
    Rf = wkit.rot_cols([1, 0, 0], up, [0, 0, 1])
    for i in (2, 4, 6):
        V, F = wkit.superq(ep[i] + np.array([0, 0, 0.004]), Rf, (0.011, 0.011, 0.007), e=0.4, nu=8, nv=4)
        m.add_piece(V, F, Z_SKIRT, hook=espine[i])
    pc = ep[-1] + np.array([0.0, -0.035, 0.006])
    Rd = wkit.rot_cols([1, 1, 0], [-1, 1, 0], [0, 0, 1])          # a lozenge (diamond)
    V, F = wkit.superq(pc, Rd, (0.026, 0.026, 0.009), e=0.35, nu=8, nv=4)
    m.add_piece(V, F, Z_SKIRT, hook=espine[-1])
    V, F = wkit.superq(pc + np.array([0, 0, 0.009]), Rf, (0.011, 0.013, 0.007), e=0.9, nu=8, nv=4)
    m.add_piece(V, F, Z_SKIRT, trim=1.0, hook=espine[-1])
    out = m.arrays()
    n = len(out["V"])
    x = np.full((n, 3), np.nan)
    x[spine] = np.c_[np.ones(N_BAND), th, yb - body.joint("hips")[1]]
    x[espine] = np.c_[np.full(N_END, 2.0), np.zeros(N_END), yend - body.joint("hips")[1]]
    out["x_spine"] = x
    return out


def weights(W_bound, g, neutral):
    J = neutral.J
    W = np.zeros_like(W_bound)
    W[:, J["hips"]] = 0.8
    W[:, J["spine_lower"]] = 0.2
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W, g["V"], neutral, top=neutral.joint("hips")[1] - 0.04, depth=0.18)
    return np.where(sk[:, None], W2, W)


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    x = b["x_spine"]
    axis = np.array([0.0, body.joint("hips")[2]])
    S = wkit.cloth_samples(lower, body)
    P = P.copy()
    y0 = body.joint("hips")[1]
    band = x[:, 0] == 1
    if band.any():
        th, y = x[band, 1], y0 + s * x[band, 2]
        r = wkit.wedge_radius(S, axis, th, y, half_w=np.radians(6), half_h=0.018)
        r = np.nan_to_num(r, nan=np.nanmedian(r)) + GAP + 0.004
        # smooth round the body, never back inside
        o = np.argsort(th)
        rs = base.lowpass_loop(r[o][:, None], keep=6)[:, 0]
        r[o] = np.maximum(rs, r[o])
        P[band] = np.c_[axis[0] + r * np.sin(th), y, axis[1] + r * np.cos(th)]
    end = x[:, 0] == 2
    if end.any():
        y = y0 + s * x[end, 2]
        r = wkit.wedge_radius(S, axis, np.zeros(end.sum()), y, half_w=np.radians(4), half_h=0.015)
        top = P[band][np.argmin(np.abs(x[band, 1]))]
        r = np.nan_to_num(r, nan=top[2] - axis[1]) + GAP + 0.004
        r = np.maximum.accumulate(np.maximum(r, 0))
        P[end] = np.c_[np.zeros(end.sum()), y, axis[1] + r]
    P = wkit.apply_hooks(P, b, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
