"""kippah -- a small shallow round skullcap worn on the crown of the head only,
tilted slightly toward the back of the crown so the forehead, temples and hair
round the sides remain uncovered."""
from __future__ import annotations

import numpy as np

from . import coverkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "kippah"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_SCALP: ("surface", (HEAD,))}


def author(neutral, params):
    head = hk.Head(neutral)
    sc = head.s / 0.225
    # params["hair_mm"] (head_plan.KIPPAH_LIFT_MM): the cap rides on the hair's thickness over the crown
    # instead of being buried in it (authored on the bare skull it sat 8 mm inside cropped hair)
    hair = float((params or {}).get("hair_mm", 0.0)) / 1000.0 * sc
    m = tailor.Mesh()

    # crown axis tilted 15 deg backward from vertical so the cap cradles the vertex/back-crown
    tilt = np.radians(15.0)
    ax_up = np.array([0.0, np.cos(tilt), -np.sin(tilt)])
    ax_x = np.array([1.0, 0.0, 0.0])
    ax_z = np.cross(ax_x, ax_up)   # points forward-and-up perpendicular to ax_up

    n_cols = 28
    n_rows = 5
    cone_max = np.radians(28.0)    # ~5.5 cm radius small shallow disc on the crown only
    phis = 2.0 * np.pi * np.arange(n_cols) / n_cols
    thetas = np.linspace(0.0, cone_max, n_rows + 1)

    G = np.zeros((n_rows + 1, n_cols, 3))
    for r, th in enumerate(thetas):
        t = r / n_rows
        # ~15 mm at centre dome, ~11.5 mm at rim with a subtle 1.8 mm woven rim welt
        welt = (0.0018 * sc) * np.exp(-((t - 0.90) / 0.09) ** 2)
        lift = (0.0150 - 0.0035 * (t ** 2)) * sc + welt + hair
        dirs = (np.cos(th) * ax_up[None, :]
                + np.sin(th) * (np.sin(phis)[:, None] * ax_x[None, :]
                                + np.cos(phis)[:, None] * ax_z[None, :]))
        P, n = head.raycast(dirs)
        G[r] = P + n * lift
    G[0] = G[0].mean(0)

    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    # chunky 8.5 mm rolled rim closing back toward the skull so it sits planted on bare or shorn heads
    hk.roll_all(m, roll=0.0040 * sc, depth=0.0082 * sc)
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
