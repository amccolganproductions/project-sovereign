"""goffered_veil -- the frilled ("nebula") veil of English gentlewomen,
1350-1400: the plain veil (coverkit.veil_sheet, exactly the veil's own cut:
over the crown, across the forehead, past the sides of the face to the
shoulders and down the back) with its FRONT edge, round the face from jaw to
jaw over the brow, set in stacked rows of small tight frills (goffers), each
row standing a little further back and crimped half a frill out of step with
the one before. The frills are carved: rows of crimped rolls lying on the
veil, open against it. Hides the hair (head_plan.HAIR_HIDDEN_BY).
veil.py's own output is untouched (this module calls the same sheet)."""
from __future__ import annotations

import numpy as np

from . import base, coverkit, softkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "goffered_veil"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}

FRILL_SPAN = 72.0                              # the frilled edge runs to this azimuth each side
ROWS = [(0.000, 0.0056), (0.0085, 0.0052), (0.0170, 0.0048), (0.0255, 0.0043)]   # (back from the edge, radius)
PERIOD = 0.0095                                # one goffer
CRIMP = 0.34                                   # how deep the crimp between goffers
N_PTS = 72


def _front_edge(m, head):
    """The veil's free edge round the face, ordered, with its off-edge (e) and
    normal (n) directions: the arc of the boundary within FRILL_SPAN."""
    F = np.array(m.F)
    loop = max(base.boundary_loops(F), key=len)
    e, n = tailor.edge_directions(m.V, F, loop)
    P = m.V[loop]
    a = np.abs(np.degrees(np.arctan2(P[:, 0] - head.axis[0], P[:, 2] - head.axis[1])))
    on = a < FRILL_SPAN
    k0 = int(np.nonzero(~on)[0][0])
    idx = np.roll(np.arange(len(loop)), -k0)
    idx = idx[on[idx]]
    return P[idx], e[idx], n[idx]


def _frills(m, head, P, e, n):
    s = hk.arc(P)
    L = s[-1]
    t = np.linspace(0.0, L, N_PTS)
    Pi = np.stack([np.interp(t, s, P[:, k]) for k in range(3)], -1)
    ei = np.stack([np.interp(t, s, e[:, k]) for k in range(3)], -1)
    ni = np.stack([np.interp(t, s, n[:, k]) for k in range(3)], -1)
    ei /= np.linalg.norm(ei, axis=1, keepdims=True)
    ni /= np.linalg.norm(ni, axis=1, keepdims=True)
    # the rows thin out where the frilled edge ends beside the jaw
    u = t / L
    taper = hk.smoothstep(0.0, 0.10, u) * hk.smoothstep(1.0, 0.90, u)
    taper = 0.35 + 0.65 * taper
    for k, (back, r0) in enumerate(ROWS):
        phase = 2 * np.pi * t / PERIOD + np.pi * k
        crimp = 1.0 - CRIMP * 0.5 * (1.0 - np.cos(phase))
        r = r0 * crimp * taper
        C = Pi - ei * back + ni * (r * 0.55 + 0.0008 * k)[:, None]
        ids = softkit.bead_row(m, C, -ni, r, Z_SCALP, sides=4, open_deg=62.0)
        y = m.V[ids, 1]
        m.zone[ids] = np.where(y > head.y_chin, Z_SCALP, Z_BACK)


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    coverkit.veil_sheet(m, head)
    P, e, n = _front_edge(m, head)
    hk.roll_all(m, roll=0.004, depth=0.009)
    _frills(m, head, P, e, n)
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)


def fit_over(P, b, body, lower):
    return softkit.keep_carving(P, b, body, lower)
