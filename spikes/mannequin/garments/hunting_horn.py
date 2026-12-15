"""hunting_horn -- an ox-horn bugle hung at the hip from the belt (wardrobe
variety 2026-12-10, lane P5; slot belt, LAYER 2.6; the game's hanging row).

Worn at the belt, on the wearer's RIGHT hip toward the back (THETA): across
the body on its own strap it would cross a baldric on the chest, and every
place on the belt's front and left is taken by a sword (+0.92), a seax
(+0.35), the pouch (-0.62), the daggers (-1.06) and the hanging hands
(~ +-0.8..1.1); behind the right hip nothing is.

The horn: a curved, tapering ox horn (~25 cm along its chord, ~1.2x real so
it reads at 8-12 m) lying along the hip, its wide bell toward the back and a
little lower, the mouthpiece toward the front and higher, the curve sagging
between them; the bell's mouth is a recessed cone (it reads open). Metal
(TRIM, adapter PIECE_TRIM: brass): a rolled band at the bell's lip, a band
near the bell and one near the mouthpiece where the suspension takes hold,
the mouthpiece ferrule, a belt hook and two short chains of alternating links
from the hook down to the bands (an inverted V). The horn itself is the
piece's colour (adapter PIECE_FIXED: pale horn).

Fitted like the other hanging things (penner.hang_fit): on the belt at its
azimuth, scaled by height, swung out about the hook until it clears the
cloth; rigid, pelvis at the belt into skirt weights below.
"""
from __future__ import annotations

import numpy as np

from . import paternoster, penner, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "hunting_horn"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

THETA = -2.10         # wearer's right hip, toward the back
CHORD = 0.25          # bell to mouthpiece (m, neutral)
TILT = np.radians(22)  # the mouthpiece end raised
SAG = 0.042           # the curve's sag at its middle
N_PATH = 14


def params_for(layer):
    return {}


anchor_y = paternoster.anchor_y
_frame = paternoster._frame


def _ring(c, tng, radius, w=0.0042):
    """A closed band round the horn at c, square to its tangent."""
    a = np.cross(tng, [0.0, 1.0, 0.0])
    if np.linalg.norm(a) < 1e-6:
        a = np.array([1.0, 0.0, 0.0])
    a /= np.linalg.norm(a)
    b = np.cross(tng, a)
    ph = 2 * np.pi * np.arange(10) / 10
    path = c + np.outer(radius * np.cos(ph), a) + np.outer(radius * np.sin(ph), b)
    return wkit.tube(path, tng, w, w, sides=4, closed=True, phase=np.pi / 4)[:2]


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = anchor_y(body)
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.024
    u, t = _frame(THETA)                     # u out from the hip, t toward the front here
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    R = wkit.rot_cols(t, yv, u)

    m = wkit.WMesh()
    s_belt = m.add(A[None], Z_BODICE)[0]

    # the horn's centre line: bell (s=0) behind and low, mouthpiece (s=1) in front and high
    d = np.cos(TILT) * t + np.sin(TILT) * yv
    nup = -np.sin(TILT) * t + np.cos(TILT) * yv
    C = A - yv * 0.125 + u * 0.034
    s = np.linspace(0.0, 1.0, N_PATH)
    path = C + np.outer((s - 0.5) * CHORD, d) - np.outer(SAG * 4 * s * (1 - s) - SAG * 0.5, nup)
    rad = 0.0062 + 0.0190 * (1 - s) ** 1.5 + 0.0045 * np.clip(1 - s / 0.07, 0, 1) ** 2
    s_horn = m.add(C[None], Z_SKIRT)[0]
    Vh, Fh, rings = wkit.tube(path, u, rad, rad, sides=8, closed=False, caps=True)
    tng = np.gradient(path, axis=0)
    tng /= np.linalg.norm(tng, axis=1, keepdims=True)
    # the bell's cap becomes a recessed cone: the mouth reads open
    Vh[len(path) * 8] = path[0] + tng[0] * 0.030
    m.add_piece(Vh, Fh, Z_SKIRT, hook=s_horn)

    def at(sv):
        i = np.interp(sv, s, np.arange(N_PATH))
        k = int(np.clip(np.floor(i), 0, N_PATH - 2))
        f = i - k
        return path[k] * (1 - f) + path[k + 1] * f, tng[k], rad[k] * (1 - f) + rad[k + 1] * f

    # metal: the bell's lip, the two suspension bands, the mouthpiece ferrule
    bands = []
    for sv, extra in ((0.012, 0.0028), (0.20, 0.0030), (0.80, 0.0030)):
        c, tg, rr = at(sv)
        Vb, Fb = _ring(c, tg, rr + extra, w=0.0045 if sv < 0.05 else 0.0042)
        m.add_piece(Vb, Fb, Z_SKIRT, trim=1.0, hook=s_horn)
        bands.append((c, rr + extra))
    c, tg, rr = at(1.0)
    Vf, Ff = wkit.superq(c + tg * 0.006, wkit.rot_cols(np.cross(tg, u), tg, u), (0.0085, 0.014, 0.0085),
                         e=0.6, nu=8, nv=3)
    m.add_piece(Vf, Ff, Z_SKIRT, trim=1.0, hook=s_horn)

    # the belt hook (brass) and two chains of alternating links down to the bands
    Vk, Fk = wkit.superq(A + u * 0.010 - yv * 0.006, R, (0.0110, 0.024, 0.0100), e=0.40, nu=6, nv=4)
    m.add_piece(Vk, Fk, Z_BODICE, trim=1.0, hook=s_belt)
    top = A + u * 0.020 - yv * 0.030
    for c, rr in bands[1:]:
        end = c + nup * (rr + 0.004)
        L = np.linalg.norm(end - top)
        n = max(3, int(round(L / 0.019)))
        dirv = (end - top) / L
        side = np.cross(dirv, u)
        side /= np.linalg.norm(side)
        for i in range(n):
            p = top + (end - top) * (i + 0.5) / n
            hl = (0.0050, 0.5 * L / n + 0.003, 0.0030) if i % 2 == 0 else (0.0030, 0.5 * L / n + 0.003, 0.0050)
            Vl, Fl = wkit.superq(p, wkit.rot_cols(side, dirv, u), hl, e=0.65, nu=6, nv=3)
            m.add_piece(Vl, Fl, Z_SKIRT if i > 0 else Z_BODICE, trim=1.0, hook=s_belt if i == 0 else s_horn)

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


weights = paternoster.weights


def fit_over(P, b, body, lower):
    return penner.hang_fit(P, b, body, lower, THETA)
