"""fur_collar -- a chunky fur collar over the shoulders (Lane B, the wardrobe;
LAYER 2.8, fabric `fur`), worn over a gown or a cotehardie.

A deep shawl of fur round the base of the neck: over the shoulders to where
the arm begins, down the back, and down the front either side of an opening
at the centre (so a square neckline shows between its ends). The pelt is
carved as three shingled ROWS OF TUFTS -- fat lobes with deep V grooves
between them both ways, each row lapping over the next, the lowest row
scalloping the lower edge -- a thick mass (1-3.6 cm) whose crests are
painted the trim colour (a lighter pelt), so it reads as fur, not a dark
cape, across a hall. Every edge is rolled into a thick wall.

A regular grid (columns round the neck, rows from the neck down), each point
put on the body's surface and lifted clear of it -- the clean edge a clipped
body cut could not give (its edge zig-zagged through the body's triangles,
and a rolled zig-zag reads as torn leather, not fur). Bound to the torso, the
neck AND the arms (it lies over the top of the arm in the rest pose; bound
to the torso alone, a heavy body's or a child's deltoid came out through
it), but weighted to the torso and neck only, so it stays on the shoulders
when the arms come down. Layered by the framework (cut.relayer), the lift
over the layers under it evened out (fit_over); the fur's mass is the CARVE
(wkit), added along the fitted normals after the fit (scaled to the soul's
height), so the grooves are never filled.
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, NECK, ARMS, Z_BODICE

ID = "fur_collar"
SLOT = "over"
LAYER = 2.8
OPAQUE = False
WHO = "nobles"
HANG = False                      # a collar, not a torso garment (fit.shape_on_body)
BIND = {Z_BODICE: ("surface", (TORSO, NECK, ARMS))}
ARM_JOINTS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")

COLS = 76
ROWS = 13
OPEN = 0.50          # half-angle of the front opening (rad)
EASE = 0.022
NECK_EASE = 0.012
# the pelt is carved as ROWS OF TUFTS, shingled: each row of fat lobes laps
# over the top of the row below, and the lowest row scallops the lower edge.
# Lobes per row (top to bottom: more as the collar widens); odd rows are
# staggered half a lobe. Read at 80 px as fur, not cloth: deep regular
# grooves both ways, the crests painted the trim colour (a lighter pelt).
TUFT_ROWS = 3
TUFTS = (10, 12, 15)
BASE = 0.010         # carved thickness in the grooves (m)
LOFT = 0.026         # ... added at a tuft's crest
SCALLOP = 0.026      # how far each bottom tuft hangs below the grooves between them


def params_for(layer):
    return {}


def _span(th):
    """0..1 across the collar's angular span (front-left edge to front-right)."""
    return (th - OPEN) / (2 * np.pi - 2 * OPEN)


def tuft(th, t):
    """(lobe value 0..1, crest 0..1) of the tuft pattern at azimuth th and
    row parameter t (0 at the neck, 1 at the lower edge)."""
    k = np.minimum((t * TUFT_ROWS).astype(int), TUFT_ROWS - 1)
    v = t * TUFT_ROWS - k                          # 0..1 down this row of tufts
    n = np.asarray(TUFTS)[k]
    s = _span(th) * n + 0.5 * (k % 2)              # lobes across, staggered
    s = s - np.floor(s)
    across = np.sin(np.pi * s) ** 0.55             # V grooves between lobes
    # down a row: swelling slowly from under the row above, fullest low, then
    # undercut sharply where it laps over the next row
    down = np.sin(np.pi * np.clip(v, 0, 1) ** 1.5) ** 0.6
    return across * down, across


def depth(th, scallop=True):
    """How far the collar reaches down from the neck at azimuth th (0 front):
    deep in front and behind, shallower over the shoulders; the lower edge
    scalloped by the lowest row of tufts."""
    c = np.cos(th)
    base_d = np.where(c > 0, 0.11 + 0.05 * c ** 2, 0.11 + 0.035 * c ** 2)
    if not scallop:
        return base_d
    k = TUFT_ROWS - 1
    s = _span(th) * TUFTS[k] + 0.5 * (k % 2)
    s = s - np.floor(s)
    return base_d + SCALLOP * (np.sin(np.pi * s) ** 0.8 - 0.5)


def reach(th):
    """How far out from the neck's axis it reaches (over the shoulders more)."""
    return 0.07 + 0.075 * np.abs(np.sin(th)) ** 1.5


def author(body, params):
    neck = body.joint("neck")
    yn = neck[1] - 0.02
    th = OPEN + (2 * np.pi - 2 * OPEN) * np.arange(COLS) / (COLS - 1)
    t = np.linspace(0, 1, ROWS)
    G = np.zeros((ROWS, COLS, 3))
    for i, ti in enumerate(t):
        # (the neck edge stands a little further off the throat toward the
        # front ends: the neck roll's inner wall came within 2 cm of a
        # child's throat there)
        r = 0.062 + 0.016 * np.clip(np.cos(th), 0, 1) ** 2 + ti * reach(th)
        y = yn - ti * depth(th, scallop=False) * (0.35 + 0.65 * np.abs(np.cos(th)) ** 0.5) - ti ** 2 * 0.02
        G[i] = np.c_[neck[0] + r * np.sin(th), y, neck[2] + r * np.cos(th)]
    P = G.reshape(-1, 3)
    keep = ~body.region([("head",)])
    f, bc, q, d = base.closest_points(P, body.V, body.F, keep[body.F].all(axis=1))
    N = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    # a little more ease at the neck edge: the roll's inner wall (the lip
    # turned under) must stand clear of the throat on every body
    ease = EASE + NECK_EASE * (1 - np.repeat(t, COLS)) ** 2
    P = (q + N * ease[:, None]).reshape(ROWS, COLS, 3)
    # relax the grid along its rows and columns (the body's detail is not wanted)
    for _ in range(4):
        Q = P.copy()
        Q[1:-1] = 0.5 * P[1:-1] + 0.25 * (P[:-2] + P[2:])
        Q[:, 1:-1] = 0.5 * Q[:, 1:-1] + 0.25 * (Q[:, :-2] + Q[:, 2:])
        P = Q
    # the scallop of the lowest tufts, after the relaxing (which would smooth
    # it away): each column carried on down its own line, most at the edge
    sc = depth(th) - depth(th, scallop=False)
    down = P[-1] - P[-2]
    down /= np.linalg.norm(down, axis=1, keepdims=True)
    P = P + (t[:, None, None] ** 3) * sc[None, :, None] * down[None]
    P = tailor.push_out(P.reshape(-1, 3), body, 0.006).reshape(ROWS, COLS, 3)
    m = wkit.WMesh()
    carve = np.zeros((ROWS, COLS))
    crest = np.zeros((ROWS, COLS))
    for i, ti in enumerate(t):
        lob, acr = tuft(th, np.full(COLS, min(ti, 0.999)))
        # the neck edge stands as a full roll, never a knife edge
        roll = base.smoothstep(0.12, 0.0, ti)
        carve[i] = BASE + LOFT * np.maximum(lob, 0.45 * roll)
        crest[i] = (lob > 0.7) | (roll > 0.5)
    ids = m.add(P.reshape(-1, 3), Z_BODICE, carve=carve.ravel(),
                trim=crest.ravel().astype(float)).reshape(ROWS, COLS)
    m.faces(base.grid_faces(ids))
    F = np.array(m.F)
    fn = np.cross(m.V[F[:, 1]] - m.V[F[:, 0]], m.V[F[:, 2]] - m.V[F[:, 0]])
    out = m.V[F].mean(axis=1) - np.array([neck[0], neck[1] - 0.15, neck[2]])
    if (fn * out).sum(1).mean() < 0:
        m.F = [(a, c, b) for a, b, c in m.F]
    loop = base.boundary_loops(np.array(m.F))[0]
    # the edge rolled under into a thick wall (the outer lip ring takes the
    # edge's carve and trim, the inner one tucks back to the base)
    wkit.lip(m, loop, None, roll=0.010, depth=0.012, carve_out=(0.9, 0.85))
    return m.arrays()


def weights(W_bound, g, neutral):
    """The torso's and neck's weights only (renormalised): the collar lies on
    the shoulders whatever the arms do."""
    W = W_bound.copy()
    for n in ARM_JOINTS:
        W[:, neutral.J[n]] = 0.0
    s = W.sum(1, keepdims=True)
    W = np.where(s > 1e-6, W / np.maximum(s, 1e-12), 0.0)
    W[s[:, 0] <= 1e-6, neutral.J["chest"]] = 1.0
    return W


def fit_over(P, b, body, lower):
    """cut.relayer pushes each vertex clear of the layers under it on its own:
    over a wimple's drape or a gown's neckline the neck roll and the front
    ends came out jagged (shards). So the collar is fitted on the skin alone,
    then lifted over the layers by how far relayer moved it -- that lift
    dilated and smoothed across the grid, so the whole pelt rides over what
    is under it as one piece -- then finished (spine, carve) as before."""
    P0 = cut.relayer(P, b, body, [])
    P1 = cut.relayer(P, b, body, lower)
    n = ROWS * COLS
    grid = np.arange(n)
    N0 = base.vertex_normals(P0, b["faces"])
    lift = ((P1 - P0) * N0).sum(1).clip(0, None)[grid].reshape(ROWS, COLS)
    from scipy.ndimage import maximum_filter, uniform_filter
    lift = maximum_filter(lift, size=(3, 7), mode="nearest")
    lift = uniform_filter(lift, size=(3, 7), mode="nearest")
    Q = P0.copy()
    Q[grid] = P0[grid] + N0[grid] * lift.reshape(-1, 1)
    rim = b["rim_src"] >= 0
    src = b["rim_src"][rim]
    Q[rim] = P0[rim] + (Q[src] - P0[src])
    return wkit.finish(Q, b, body, lower, relayer=False)
