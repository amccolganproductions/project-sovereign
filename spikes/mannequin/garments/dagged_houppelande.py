"""dagged_houppelande -- the extravagant houppelande the fashion preachers rail
against (wardrobe variety lane P4, 2026-12-10; catalogue slot outer, any
sex; SHOP-ONLY). `len` knee / floor.

houppelande.py's own gown -- gathered at the belt in organ-pipe folds, the
HIGH STANDING COLLAR -- built by houppelande.author's dagged path (its
`dag` hooks; its own output is untouched), with two things of its own:

  * HUGE HANGING SLEEVES: from the wrist cut the funnel runs on in a long
    mouth (cut.sleeve_mouth, SLEEVE_LEN on the side that falls when the arm
    is lowered, flaring wide), hanging well past the hand;
  * DAGGED EDGES: the hem and both sleeve mouths are cut into LEAF-SHAPED
    DAGS -- a ring of rounded leaves, each wider than its neck, joined by a
    narrow band of the cloth (the cut stops short of the hem line), every
    leaf's free edge rolled and its border a carved ridge. The leaves' inner
    faces are the gown's inside: painted extras.lining_hex by the contract
    (a garment's back faces are its lining), so a lined dagged hem shows the
    second colour on every leaf turned toward the eye.

LAYER 2 as the houppelande (its LAYER, BIND, weights and cinch are reused).
"""
import numpy as np

from . import base, cut, tailor, wkit, houppelande
from .base import Z_HEM, Z_CUFF

ID = "dagged_houppelande"
SLOT = "outer"
LAYER = 2                       # houppelande.LAYER (a literal: gamemap/coverage.py reads it by ast)
OPAQUE = True
COVERS_UNDER = True
WHO = "all"
BIND = houppelande.BIND
SKIRT_ZONES = houppelande.SKIRT_ZONES
cinch = houppelande.waist_y
GATHERS = houppelande.GATHERS
weights = houppelande.weights

HEM_DAG = dict(depth=0.085, n=30, per=8, rows=4)       # the hem's leaves
SLEEVE_DAG = dict(depth=0.06, n=9, per=8, rows=3)      # each sleeve mouth's
SLEEVE_LEN, SLEEVE_FLARE, SLEEVE_ROWS = 0.30, 0.42, 6


def params_for(layer):
    return {"len": "knee" if layer.get("len") == "knee" else "floor"}


def leaf(w):
    """A dag's outline across its width (w 0..1 within one dag): 0 at the
    cut between two leaves, round in the middle, coming to a soft point."""
    return np.sin(np.pi * np.clip(w, 0, 1)) ** 0.7 * (1 - 0.18 * np.cos(2 * np.pi * w) ** 2)


def dags(m, loop, depth, n, per=8, rows=4, zone=Z_HEM, curl=0.15):
    """Cut the open edge `loop` (a ring of m, in order) into n leaf-shaped
    dags hanging `depth` beyond it: per x n columns resampled evenly round
    the ring (zipped to it), `rows` rings down, each leaf a little wider below
    its neck and curling a touch outward; the free edge rolled. Returns the
    ids of the dag vertices and of the rim ring nearest each leaf's edge."""
    F = np.array(m.F)
    e, nn = tailor.edge_directions(m.V, F, loop)
    for _ in range(4):
        e = 0.5 * e + 0.25 * (np.roll(e, 1, 0) + np.roll(e, -1, 0))
        nn = 0.5 * nn + 0.25 * (np.roll(nn, 1, 0) + np.roll(nn, -1, 0))
    nn /= np.linalg.norm(nn, axis=1, keepdims=True)
    e -= (e * nn).sum(1, keepdims=True) * nn
    e /= np.linalg.norm(e, axis=1, keepdims=True)
    P0 = m.V[loop]
    seg = np.linalg.norm(np.roll(P0, -1, 0) - P0, axis=1)
    u0 = np.r_[0.0, np.cumsum(seg)[:-1]] / seg.sum()
    K = n * per
    uK = (np.arange(K) + 0.5) / K
    per_ = lambda A: np.stack([np.interp(uK, np.r_[u0, 1.0], np.r_[A[:, k], A[0, k]]) for k in range(3)], 1)
    P, E, N = per_(P0), per_(e), per_(nn)
    E /= np.linalg.norm(E, axis=1, keepdims=True)
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    T = np.roll(P, -1, 0) - np.roll(P, 1, 0)   # along the ring, the way u runs
    T -= (T * N).sum(1, keepdims=True) * N
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)
    w = np.mod(uK * n, 1.0)
    d = depth * (0.14 + 0.86 * leaf(w))
    width = seg.sum() / n
    fs, start = len(m.F), len(m.V)
    prev, u_prev = loop, u0
    for r in range(1, rows + 1):
        t = r / rows
        # below its neck a leaf swells sideways a little (each column moves
        # away from the leaf's middle; monotonic, no column crosses the next),
        # then closes to its tip
        swell = 0.10 * width * np.sin(np.pi * t) * np.sin(2 * np.pi * (w - 0.5))
        Q = P + E * (d * t)[:, None] + T * swell[:, None] + N * (curl * depth * t ** 2)
        ids = m.add(Q, zone)
        m.faces(cut.zip_rings(prev, ids, u_prev, uK) if r == 1 else base.strip(prev, ids))
        prev, u_prev = ids, uK
    if _facing(m, np.array(m.F[fs:]), N, uK, start) < 0:
        m.F[fs:] = [(a, c, b) for a, b, c in m.F[fs:]]
    e2, n2 = tailor.edge_directions(m.V, np.array(m.F), prev)
    tailor.lip(m, prev, e2, n2, zone, roll=0.0045, depth=0.009)
    return prev


def _facing(m, faces, N, uK, start):
    """+ when the new faces turn the same way as the cloth they continue."""
    V = m.V
    fn = np.cross(V[faces[:, 1]] - V[faces[:, 0]], V[faces[:, 2]] - V[faces[:, 0]])
    k = faces.max(axis=1) >= start
    # each face's own column's cloth normal: the dag vertex it uses
    col = (faces[k].max(axis=1) - start) % len(uK)
    return float((fn[k] * N[col]).sum(1).mean())


def _mouth(m, body, loop, side, length, flare, rows):
    """The hanging sleeve's mouth, authored in the REST pose (relaxed standing,
    the arm already down): it falls nearly straight DOWN from the wrist cut,
    drifting a little outward and forward of the hand so it clears the thigh,
    longest and flaring on the back-outer side (the bag of the sleeve), a
    quarter of that length and no flare on the front-inner side. Not cut.sleeve_mouth: that one runs along the
    forearm and leans the fall inward by arm_gravity (an A-pose rule), which at
    this length crossed the thighs to the midline."""
    sx = 1.0 if side == "L" else -1.0
    el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
    a = (wr - el) / np.linalg.norm(wr - el)
    h = np.array([0.10 * sx, -1.0, 0.0]) + 0.25 * a
    h /= np.linalg.norm(h)
    P0 = m.V[loop]
    c = P0.mean(0)
    rad = P0 - c - np.outer((P0 - c) @ h, h)
    rn = rad / np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-9)
    bag = np.array([0.45 * sx, 0.0, -1.0])
    bag /= np.linalg.norm(bag)
    long_ = base.lowpass_loop(np.clip((rn @ bag + 0.3) / 1.3, 0, 1)[:, None], keep=2)[:, 0]
    L = length * (0.25 + 0.75 * np.clip(long_, 0, 1) ** 1.2)
    prev = loop
    for r in range(1, rows + 1):
        t = r / rows
        # only the bag flares: the inner side (the houppelande's wide cuff
        # already reaches the hip there) drops straight, never into the thigh
        P = P0 + np.outer(L * t, h) + rad * (flare * t * long_)[:, None]
        ids = m.add(P, Z_CUFF)
        m.faces(base.strip(prev, ids))
        prev = ids
    return prev


def _sleeve(m, body, loop, side):
    mouth = _mouth(m, body, loop, side, length=SLEEVE_LEN, flare=SLEEVE_FLARE, rows=SLEEVE_ROWS)
    _REC.append(dags(m, mouth, zone=Z_CUFF, **SLEEVE_DAG))


def _hem(m, body, hem):
    _REC.append(dags(m, hem, zone=Z_HEM, **HEM_DAG))


_REC = []


def author(body, params):
    del _REC[:]
    lift = HEM_DAG["depth"] - (0.02 if params.get("len", "floor") == "floor" else 0.0)
    g = wkit.channels(houppelande.author(body, params, dag={"sleeve": _sleeve, "hem": _hem, "hem_lift": lift}))
    # the carved border of every leaf: its edge ring stands proud, the rolled
    # lip going with it (wkit.lip's shares: the outer roll whole, the inner a quarter)
    for edge in _REC:
        g["carve"][edge] = 0.0032
        rim = np.isin(g["rim_src"], edge)
        g["carve"][rim] = 0.0032 * 0.6
    del _REC[:]
    return g


def fit_over(P, b, body, lower):
    return wkit.finish(P, b, body, lower)
