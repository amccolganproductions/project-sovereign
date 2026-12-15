"""mail_coif -- a hood of riveted mail: close over the skull and the ears, an
opening for the face from the brow to the chin, the mail drawn under the chin
and over the throat, and a short cape over the neck and the tops of the
shoulders. Painted mail grey by its MAP entry (fabric "mail", hex #8d9399, as
arming_cap's); the viewer's mail fabric draws the rings, and the mesh carves
the COURSES -- every other row of the grid stands a little proud, the rows
running round the crown and down the cape as a coif is knitted.

Worn alone, and UNDER a kettle hat, a bascinet or a great helm (gamemap/
adapter.py HEAD_UNDER_KEPT; head_plan draws both): so it hugs the skull
thinner than every helm's clearance over it (the great helm's 12 mm is the
least; the ears get a little room, not the hood's full 10 mm), and its cape
lies closer to the shoulders than the bascinet's aventail. Hides the hair and
the beard (head_plan.HAIR_HIDDEN_BY / BEARD_HIDDEN_BY)."""
from __future__ import annotations

import copy

import numpy as np

from . import coverkit, hairkit, softkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_FACE, Z_SHOULDER, HEAD, NECK, TORSO

ID = "mail_coif"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "martial"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK)),
        Z_SHOULDER: ("surface", (TORSO, NECK))}

N_COLS = 44
K_TOP = 12             # rows from the crown to the face opening's top
N_LOW = 12             # rows from the face opening's bottom to the cape's hem
# the face opening: brow to chin, cheek to cheek
FACE = dict(half_deg=50.0, h_c=0.385, h_half=0.355)
EASE = 0.0068          # over the skull (the great helm stands 12 mm off)
COURSE = 0.0011        # the carved courses: every other row this much proud
# where the mail leaves the head for the cape (coverkit.LEAVE, but hugging the nape down to the
# great helm's rim behind: off the head from the hood's line it stood out through the helm's back)
LEAVE = [(0, 0.0), (40, 0.04), (80, 0.12), (125, 0.05), (180, -0.01)]


def _lift(h, a):
    d = abs(np.degrees(np.angle(np.exp(1j * a))))
    near_face = (hk.smoothstep(FACE["half_deg"] + 28, FACE["half_deg"] - 4, d)
                 * hk.smoothstep(-0.25, 0.05, h) * hk.smoothstep(0.98, 0.72, h))
    t = EASE - 0.0012 * near_face
    if hk.ship_head() is not None:
        # the ship head's ears: a little room over them (their rims came through a hood's sides)
        t = t + 0.0045 * np.exp(-((d - 100.0) / 24.0) ** 2) * np.exp(-((h - 0.42) / 0.16) ** 2)
        # the jaw: the mail is drawn under it, lying a little off the bone
        t = t + 0.0025 * hk.smoothstep(0.25, 0.05, h) * hk.smoothstep(20.0, 60.0, d)
    return t


def _hem(head, alphas):
    # over the throat, the upper chest and back, and the inner shoulder tops: never down onto the
    # deltoid, which comes through a cape there when the arms hang (and above the bascinet's
    # aventail hem all round, so the aventail covers it)
    return hk.knots(alphas, [(0, head.y_shoulder - 0.058), (50, head.y_shoulder - 0.034),
                             (90, head.y_shoulder + 0.008), (130, head.y_shoulder - 0.030),
                             (180, head.y_shoulder - 0.060)])


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = hairkit.column_alphas(N_COLS, dense=((FACE["half_deg"], 12, 1.4),))
    inside, h_top, h_bot = coverkit.face_oval(alphas, FACE)
    # the cape falls over the neck and the shoulder tops, never down the arms the rest pose holds out
    hn = copy.copy(head)
    hn.S, hn.SN = head.no_arms()
    U = coverkit.under_points(body, 0.009, y_min=head.y_shoulder - 0.2)
    U = U[np.abs(U[:, 0]) < abs(float(body.joint("upperarm.L")[0])) + 0.01]
    paths = coverkit.hood_paths(hn, alphas, _lift, _hem(head, alphas), clear=0.013, extra=U,
                                leave=LEAVE)
    G = np.zeros((K_TOP + N_LOW + 2, len(alphas), 3))
    for j, P in enumerate(paths):
        L = hk.arc(P)[-1]
        if inside[j]:
            st, sb = hk.arc_at_y(P, head.y(h_top[j])), hk.arc_at_y(P, head.y(h_bot[j]))
        else:
            st = sb = hk.arc_at_y(P, head.y(FACE["h_c"]))
        G[:K_TOP + 1, j] = hk.at_arc(P, np.linspace(0, st, K_TOP + 1))
        G[K_TOP + 1:, j] = hk.at_arc(P, np.linspace(sb, L, N_LOW + 1))
    # the courses: every other row stands proud (not the crown, not the edges' own rows)
    odd = (np.arange(len(G)) % 2 == 1).astype(float)
    odd[[0, K_TOP, K_TOP + 1, len(G) - 1]] = 0.0
    G = G + softkit.outward(head, G) * (COURSE * odd)[:, None, None]
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.01, Z_SCALP, np.where(y > head.y_neck - 0.02, Z_FACE, Z_SHOULDER))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C), hole=(K_TOP, K_TOP + 1, inside))
    coverkit.compact(m)
    # a rolled leather-bound edge round the face, a plain roll at the hem
    coverkit.roll_edges(m, head, face_roll=0.0045, hem_roll=0.004)
    return m.arrays()


def weights(W, g, neutral):
    # the cape rests on the shoulder tops and follows the torso, not the arms (bound to the arms,
    # the relaxed rest pose drew its sides down the upper arms)
    return coverkit.cover_weights(W, g, neutral)


def fit_over(P, b, body, lower):
    return softkit.keep_carving(P, b, body, lower)
