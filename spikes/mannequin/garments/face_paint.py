"""face_paint -- the stylised PAINTED FACE option (off by default): brows and
eyes painted on the bare, eyeless head in the manner of a painted wooden
figure -- simple, graphic, slightly abstract marks, never modelled eyeballs.
One small primitive (`part: "face_paint"`, a dark `hex`), thin decal
geometry 0.7 mm proud of the skin.

How it stays put on every head: the marks are drawn once on the neutral's
face (projected straight back onto it) and bound in `surface` mode to the
head's own triangles -- every head shares the ship topology, so a mark sits
on the same spot of the same triangle on a child, an old man, a heavy or a
gaunt face, and moves with the brow. Its post_fit re-applies the binding
exactly: the framework's skin push (4 mm, right for cloth) would lift paint
off the face, and the layer push would slide it.

Designs (params `design`):
  "almond"  a dark almond eye under a thin arched brow
  "lid"     a heavy downward lid stroke (a lowered gaze) under a straight,
            slightly slanted brow bar
  "icon"    a round dark pupil under a thin lid arc and a high arched brow
            (the look of a painted icon)
"""
from __future__ import annotations

import numpy as np

from . import base, tailor
from . import headkit as hk
from .headkit import Z_FACE, HEAD

ID = "face_paint"
SLOT = "face"
LAYER = 2.6            # after the hair; the post_fit discards every push anyway
LAYER_REACH = 0.0
OPAQUE = False         # never hides skin (the eyeless face stays under it)
WHO = "all"
BIND = {Z_FACE: ("surface", (HEAD,))}
HEX = "#2b211b"
DESIGNS = ("almond", "lid", "icon")
LIFT = 0.0007

# on the neutral ship head (head units: menton 0, crown 1; x in metres from
# the midline): the filled eye's deepest point and the brow ridge
EYE = (0.0300, 0.478)
BROW_H = 0.574


def _project(head, U):
    """(x, h) on the neutral face -> surface points lifted along the normal."""
    from .fit import _ray_hits
    body = head.body
    O = np.c_[U[:, 0], head.y(U[:, 1]), np.full(len(U), head.z_front + 0.15)]
    D = np.tile([0.0, 0.0, -1.0], (len(U), 1))
    t = _ray_hits(O, D, body.V, body.F, 1.0)
    P = O + D * t[:, None]
    f, bc, q, d = base.closest_points(P, body.V, body.F)
    n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    return q + n * LIFT


def _stroke(c, w, n=11):
    """A tapered stroke along centre-line c (n, 2) in (x, h-as-metres)
    coordinates, width w (m) at its middle -> (outline pairs)."""
    t = np.linspace(0, 1, len(c))
    T = np.gradient(c, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    N = np.c_[-T[:, 1], T[:, 0]]
    ww = w * np.sin(np.pi * np.clip(t, 0.0, 1.0)) ** 0.55
    ww = np.maximum(ww, 0.12 * w)
    return c + N * ww[:, None] / 2, c - N * ww[:, None] / 2


def _shape_mesh(m, head, upper, lower, s_m):
    """Fill between two curves sharing their ends (metres in x, metres in
    height above the eye) -> faces on the face."""
    k = len(upper)

    def to_xh(P):
        return np.c_[P[:, 0], P[:, 1] / s_m]
    A = _project(head, to_xh(upper))
    B = _project(head, to_xh(lower[1:-1]))
    ia = m.add(A, Z_FACE)
    ib = np.r_[ia[0], m.add(B, Z_FACE), ia[-1]]
    F = []
    for i in range(k - 1):
        a0, a1, b0, b1 = ia[i], ia[i + 1], ib[i], ib[i + 1]
        if a0 == b0:
            F.append((a0, b1, a1))
        elif a1 == b1:
            F.append((a0, b0, a1))
        else:
            F += [(a0, b0, b1), (a0, b1, a1)]
    m.faces(np.array(F))


def _strip_mesh(m, head, left, right, s_m):
    k = len(left)
    A = _project(head, np.c_[left[:, 0], left[:, 1] / s_m])
    B = _project(head, np.c_[right[:, 0], right[:, 1] / s_m])
    ia, ib = m.add(A, Z_FACE), m.add(B, Z_FACE)
    F = []
    for i in range(k - 1):
        F += [(ia[i], ib[i], ib[i + 1]), (ia[i], ib[i + 1], ia[i + 1])]
    m.faces(np.array(F))


def _disk(m, head, c, r, s_m, n=12):
    ang = 2 * np.pi * np.arange(n) / n
    ring = c + r * np.c_[np.cos(ang), np.sin(ang) * 1.1]
    P = _project(head, np.c_[np.r_[c[0], ring[:, 0]], np.r_[c[1], ring[:, 1]] / s_m])
    ids = m.add(P, Z_FACE)
    m.faces(np.array([(ids[0], ids[1 + (i + 1) % n], ids[1 + i]) for i in range(n)]))


def _orient(m, head):
    """Every face's normal out of the face (toward +z)."""
    F = np.array(m.F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    flip = fn[:, 2] < 0
    F[flip] = F[flip][:, [0, 2, 1]]
    m.F = [tuple(map(int, f)) for f in F]


def marks(design, s_m):
    """One eye's marks (the figure's LEFT eye, +x) as lists of
    ('shape', upper, lower) | ('strip', a, b) | ('disk', c, r); coordinates
    (x m, height m above the menton)."""
    ex, eh = EYE[0], EYE[1] * s_m
    bh = BROW_H * s_m
    out = []
    t = np.linspace(0, 1, 11)
    if design == "almond":
        x = ex - 0.0140 + 0.028 * t
        tilt = 0.0020 * (t - 0.5)
        up = np.c_[x, eh + tilt + 0.0058 * np.sin(np.pi * t) ** 0.8]
        lo = np.c_[x, eh + tilt - 0.0038 * np.sin(np.pi * t) ** 0.9]
        out.append(("shape", up, lo))
        bx = ex - 0.018 + 0.036 * t
        c = np.c_[bx, bh + 0.0040 * np.sin(np.pi * (0.15 + 0.75 * t)) - 0.0015 * t]
        out.append(("strip",) + _stroke(c, 0.0040))
    elif design == "lid":
        x = ex - 0.013 + 0.026 * t
        c = np.c_[x, eh + 0.0012 - 0.0038 * np.sin(np.pi * t)]
        out.append(("strip",) + _stroke(c, 0.0048))
        bx = ex - 0.017 + 0.034 * t
        c = np.c_[bx, bh + 0.0012 - 0.0034 * t]
        out.append(("strip",) + _stroke(c, 0.0056))
    elif design == "icon":
        out.append(("disk", np.array([ex, eh - 0.0004]), 0.0052))
        x = ex - 0.0135 + 0.027 * t
        c = np.c_[x, eh + 0.0050 + 0.0030 * np.sin(np.pi * t)]
        out.append(("strip",) + _stroke(c, 0.0026))
        bx = ex - 0.017 + 0.034 * t
        c = np.c_[bx, bh + 0.0045 + 0.0050 * np.sin(np.pi * t)]
        out.append(("strip",) + _stroke(c, 0.0032))
    else:
        raise ValueError(design)
    return out


def author(body, params):
    head = hk.Head(body)
    s_m = head.s
    m = tailor.Mesh()
    for side in (1.0, -1.0):
        for mk in marks(params.get("design", "almond"), s_m):
            if mk[0] == "disk":
                c = mk[1].copy()
                c[0] *= side
                _disk(m, head, np.array([c[0], c[1]]), mk[2], s_m)
                continue
            a, b = mk[1].copy(), mk[2].copy()
            a[:, 0] *= side
            b[:, 0] *= side
            if mk[0] == "shape":
                _shape_mesh(m, head, a, b, s_m)
            else:
                _strip_mesh(m, head, a, b, s_m)
    _orient(m, head)
    return m.arrays()


def post_fit(P, b, body):
    """The binding exactly: paint sits on the skin, never pushed off it."""
    from . import hairmass
    return base.apply_binding(b, body, hairmass._neutral())


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=0)
