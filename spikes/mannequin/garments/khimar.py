"""khimar -- a Sunni woman's long head-veil: ONE cloth drawn over the hair,
round the face and close about the throat, falling loose over the shoulders,
the upper chest and the upper back. All the hair hidden (head_plan.
HAIR_HIDDEN_BY), the face open from the brow to the chin.

Not the nun's veil-and-wimple (veil_wimple.py: a stiff wimple under the jaw
and a separate veil hung over it): here the cloth itself is wrapped -- the
face edge turned back in a soft roll, one end brought across the throat to
the far shoulder as a carved fold, and the fall below the neck loose in soft
folds. Built on the hood's columns (coverkit.hood_paths: the skull hugged to
where the cloth leaves the head, then the fall), with the arms left out of
the fall (the rest pose holds them out) and the fuller lift of cloth over
bound-up hair.
"""
from __future__ import annotations

import copy

import numpy as np

from . import base, coverkit, hairkit, softkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_FACE, Z_SHOULDER, HEAD, NECK, TORSO

ID = "khimar"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK)),
        Z_SHOULDER: ("surface", (TORSO, NECK))}

N_COLS = 48
K_TOP = 10
N_LOW = 12
FACE = dict(half_deg=47.0, h_c=0.40, h_half=0.36)     # brow (0.76) to the chin (0.04)
# where the cloth leaves the head: under the chin, along the jaw, the nape
LEAVE = [(0, 0.0), (40, 0.05), (80, 0.16), (130, 0.18), (180, 0.16)]
N_FOLDS = 11           # soft folds round the fall below the neck
FOLD_AMP = 0.0042


def _lift(h, a):
    d = abs(np.degrees(np.angle(np.exp(1j * a))))
    back = 0.5 * (1 - np.cos(a))
    # cloth over the bound-up hair: fuller over the crown and behind
    t = 0.0095 + 0.006 * hk.smoothstep(0.35, 0.85, h) * (0.3 + 0.7 * back)
    if hk.ship_head() is not None:
        t = t + 0.009 * np.exp(-((d - 100.0) / 24.0) ** 2) * np.exp(-((h - 0.42) / 0.16) ** 2)
        # the jaw and the cheeks: the cloth is wrapped round them, not painted on
        t = t + 0.003 * hk.smoothstep(0.40, 0.10, h) * hk.smoothstep(15.0, 55.0, d)
    return t


def _hem(head, alphas):
    # long over the chest and the back, short over the shoulder points: a hanging arm's deltoid came
    # through a fall that reached it
    return hk.knots(alphas, [(0, head.y_shoulder - 0.125), (45, head.y_shoulder - 0.085),
                             (90, head.y_shoulder + 0.012), (118, head.y_shoulder - 0.03),
                             (140, head.y_shoulder - 0.09), (180, head.y_shoulder - 0.15)])


def _wrap_fold(m, head, G, alphas):
    """The end brought across the throat: a soft carved roll lying on the
    cloth from under the left jaw, down across the throat, to the right
    shoulder."""
    rows = np.arange(K_TOP + 1, len(G))
    deg = np.degrees(np.angle(np.exp(1j * alphas)))
    # (azimuth deg, row fraction below the face) along the fold
    ctrl = [(42.0, 0.04), (22.0, 0.16), (0.0, 0.30), (-26.0, 0.45), (-52.0, 0.62), (-78.0, 0.80)]
    pts, nrm = [], []
    order = np.argsort(deg)
    for a_deg, u in ctrl:
        rf = rows[0] + u * (rows[-1] - rows[0])
        r0 = int(np.floor(rf))
        t = rf - r0
        col = (1 - t) * G[r0] + t * G[min(r0 + 1, len(G) - 1)]
        P = np.stack([np.interp(a_deg, deg[order], col[order, k]) for k in range(3)])
        pts.append(P)
    pts = np.array(pts)
    from .hairmass import smooth_path
    path = smooth_path(pts, 24)
    out = hairkit.radial(head, path)
    out[:, 1] = 0.25
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    r = 0.0085 * np.sin(np.linspace(0.12, np.pi - 0.12, len(path))) ** 0.6
    path = path + out * (r * 0.45)[:, None]
    ids = softkit.bead_row(m, path, -out, r, Z_SHOULDER, sides=6, open_deg=55.0)
    y = m.V[ids, 1]
    m.zone[ids] = np.where(y > head.y_chin - 0.01, Z_SCALP, np.where(y > head.y_neck - 0.02, Z_FACE, Z_SHOULDER))


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = hairkit.column_alphas(N_COLS, dense=((FACE["half_deg"], 12, 1.4),))
    inside, h_top, h_bot = coverkit.face_oval(alphas, FACE)
    hn = copy.copy(head)
    hn.S, hn.SN = head.no_arms()
    U = coverkit.under_points(body, 0.011, y_min=head.y_shoulder - 0.25)
    U = U[np.abs(U[:, 0]) < abs(float(body.joint("upperarm.L")[0])) + 0.01]
    paths = coverkit.hood_paths(hn, alphas, _lift, _hem(head, alphas), clear=0.016, extra=U, leave=LEAVE)
    G = np.zeros((K_TOP + N_LOW + 2, len(alphas), 3))
    for j, P in enumerate(paths):
        L = hk.arc(P)[-1]
        if inside[j]:
            st, sb = hk.arc_at_y(P, head.y(h_top[j])), hk.arc_at_y(P, head.y(h_bot[j]))
        else:
            st = sb = hk.arc_at_y(P, head.y(FACE["h_c"]))
        G[:K_TOP + 1, j] = hk.at_arc(P, np.linspace(0, st, K_TOP + 1))
        G[K_TOP + 1:, j] = hk.at_arc(P, np.linspace(sb, L, N_LOW + 1))
    # soft folds in the fall below the neck, growing toward the hem
    deg = np.degrees(np.angle(np.exp(1j * alphas)))
    fold = np.cos(np.radians(deg) * N_FOLDS + 0.6) * (0.55 + 0.45 * np.abs(np.sin(np.radians(deg))))
    below = hk.smoothstep(head.y_neck, head.y_shoulder - 0.04, G[..., 1])
    G = G + hairkit.radial(head, G.reshape(-1, 3)).reshape(G.shape) * (FOLD_AMP * below * np.clip(fold, -0.4, 1.0)[None, :])[..., None]
    smooth = coverkit.smooth_rows(head, G, [-1], iters=2)
    G = smooth
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.01, Z_SCALP, np.where(y > head.y_neck - 0.02, Z_FACE, Z_SHOULDER))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C), hole=(K_TOP, K_TOP + 1, inside))
    coverkit.compact(m)
    # the face edge turned back in a soft roll; a plain hem
    coverkit.roll_edges(m, head, face_roll=0.0062, hem_roll=0.0042)
    _wrap_fold(m, head, G, alphas)
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)


def fit_over(P, b, body, lower):
    return softkit.keep_carving(P, b, body, lower)
