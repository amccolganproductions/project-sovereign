"""jack -- the archer's and watchman's padded jack (wardrobe variety lane P3;
catalogue slot armour, any sex; `fitting` close / loose).

A SLEEVED jacket quilted from many layers of linen: full, padded sleeves to
the wrist, a rounded padded chest, closed down the centre front, a short skirt
to the hip (`close`) or the upper thigh (`loose`, fuller all through). The
quilting is CARVED: broad vertical channels round the body, carried on down
the skirt (whose columns are regular, so its channels run clean), and padded
rings down each sleeve; a deeper groove at the centre front is the closure.
The relief goes on after the fit along the fitted normals (wkit carve), so the
fit's tension never fills the grooves. On the torso's ~2 cm vertices the relief
alone did not read, so the body's grooves are also PAINTED: the stitch lines
are trim, which the adapter colours a darker shade of the cloth. (Polish,
2026-12-10: painted by thresholding the ~2.7 cm vertices the lines came out
as broken, uneven streaks -- war paint. Now the mesh is SPLIT along each
groove (cut.split): its centre line, painted, inside a pair of lines at
+-STRIP where the paint's edge stops -- straight lines of one width, neck to
hem; restitch puts them back on their edges after the fit's smoothing.)

LAYER 2, sleeved (garment_map PIECES): the adapter keeps one torso piece per
layer, so the jack goes OVER the shirt, tunic, kirtle or long gown of layer 1
(their skirt shows below the jack's, their collar above its neckline), and an
over-slot tabard or jupon (also layer 2, a later game slot) wins over it. Its
own sleeves clothe the arms, so it never leaves them bare. Drops the faces it
covers (COVERS_UNDER). A sleeved layer-1 garment's WIDE sleeve under it is
worn tight (adapter: a bell sleeve under the jack's padded one ballooned it).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "jack"
SLOT = "over"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True
WHO = "all"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
cinch = cut.natural_waist       # fit.hang: held at the waist (a close jack is belted there)

CHANNELS = 10          # vertical quilting channels round the body (a groove at the centre front):
                       # broad, as the torso's vertices are ~2 cm apart (16 narrow ones read as lumps)
SKIRT_COLS = 4 * CHANNELS
RINGS = 5              # padded rings down a sleeve, shoulder to wrist
DEPTH = 0.010          # carved height of a channel's crest over its groove (m, neutral height)
FRONT_GROOVE = 0.0035  # the closure: the centre-front groove cut this much deeper
HEM_BAND = 0.022
STITCH = 0.002         # the painted stitching: vertices within this arc (m) of a groove's centre line
STRIP = 0.0075         # the split lines either side of it: the paint stops halfway out to them (~8 mm line)
ARM_OFF = 0.42         # the lines stop short of the sleeve seam (arm weight 0.5)


def params_for(layer):
    return {"fitting": "loose" if layer.get("fitting") == "loose" else "close"}


def _channel(th):
    """0 in a groove .. 1 on a channel's crest, by azimuth (0 = centre front)."""
    u = th * CHANNELS / (2 * np.pi)
    # broad padded crests, the stitched grooves narrow
    return (0.5 - 0.5 * np.cos(2 * np.pi * u)) ** 0.4


def quilt(body, V, arm):
    """The carved relief of the quilting at each (neutral) vertex."""
    axis = np.array([0.0, body.joint("spine_mid")[2]])
    d = V[:, [0, 2]] - axis
    th = np.arctan2(d[:, 0], d[:, 1])
    c = FRONT_GROOVE + DEPTH * _channel(th)
    # the closure: the centre front groove, deeper (front half only)
    front = base.smoothstep(0.02, 0.06, d[:, 1])
    # (never below half the base offset: a closure cut to the fitted surface let the
    # kirtle under it show through at the belly)
    c = c - 0.5 * FRONT_GROOVE * np.exp(-(th / 0.07) ** 2) * front
    # the sleeves: padded rings down the arm instead
    t = np.clip(wkit.along_arm(body, V), 0.0, 1.0)
    ring = (0.5 - 0.5 * np.cos(2 * np.pi * (t * RINGS + 0.5))) ** 0.4
    c = np.where(arm, FRONT_GROOVE + DEPTH * 0.85 * ring, c)
    return np.clip(c, 0.0, None)


def groove_arc(body, V):
    """Signed arc distance (m) of each vertex from the nearest groove's centre line."""
    d = V[:, [0, 2]] - np.array([0.0, body.joint("spine_mid")[2]])
    th = np.arctan2(d[:, 0], d[:, 1])
    step = 2 * np.pi / CHANNELS
    return (th - step * np.round(th / step)) * np.hypot(d[:, 0], d[:, 1])


def split_stitches(m, body, arm, loops):
    """Cut m (the bodice and skirt, before their bands) along every groove, neck
    to hem: its centre line (the signed arc, near-linear over a face, so the cut
    lies true; where it flips sign mid-crest the crest is cut too, unseen), then
    the lines at +-STRIP (a strip narrower than a face is only seen once the
    centre has vertices); closed off short of the sleeves. A cut through an open
    edge puts its vertex INTO that edge's loop (`loops`, the bands are built on
    them). -> the new vertices' arm weight, the window, the loops, and each new
    vertex's parents (a, b, t: it lies at a + t (b - a), for restitch)."""
    from scipy.spatial import cKDTree
    n0 = len(m.V)
    V, F, A = m.V, np.array(m.F, np.int64), {"arm": arm}
    pa, pb, pt = [], [], []
    loops = [list(map(int, l)) for l in loops]
    for centre in (True, False):
        a = groove_arc(body, V)
        s = np.where(A["arm"] <= ARM_OFF, a - 1e-4 if centre else STRIP - np.abs(a), -0.15 * STRIP)
        E = base.mesh_edges(F)
        E = E[(s[E[:, 0]] >= 0) != (s[E[:, 1]] >= 0)]
        t = s[E[:, 0]] / (s[E[:, 0]] - s[E[:, 1]])
        X = V[E[:, 0]] + t[:, None] * (V[E[:, 1]] - V[E[:, 0]])
        n1 = len(V)
        V, F, A = cut.split(V, F, A, s, tsnap=0.0)
        j = cKDTree(X).query(V[n1:])[1]
        pa.append(E[j, 0]), pb.append(E[j, 1]), pt.append(t[j])
        on = {(int(u), int(w)): n1 + i for i, (u, w) in enumerate(E[j])}
        for l in loops:
            for i in range(len(l) - 1, -1, -1):        # (backwards: inserting keeps the earlier places)
                u, w = l[i], l[(i + 1) % len(l)]
                c = on.get((min(u, w), max(u, w)))
                if c is not None:
                    l.insert(i + 1, c)
    near = cKDTree(m.V).query(V[n0:])[1]        # a new vertex binds like the vertex nearest it
    m.V, m.F = V, [tuple(map(int, f)) for f in F]
    m.zone = np.r_[m.zone, m.zone[near]]
    m.rim_src = np.r_[m.rim_src, np.full(len(V) - n0, -1, np.int64)]
    m.trim = np.r_[m.trim, np.zeros(len(V) - n0)]
    par = (np.concatenate(pa), np.concatenate(pb), np.concatenate(pt))
    return A["arm"], A["arm"] <= ARM_OFF, [np.array(l, np.int64) for l in loops], par


def restitch(P, b):
    """Every split vertex set back on the FITTED edge it was cut on, at the same
    fraction: the fit's uniform smoothing (relayer) slid the close-set stitch
    lines about on the coarse cloth and the paint came out ragged again."""
    pa = b.get("x_pa")
    if pa is None:
        return P
    k = np.nonzero(pa >= 0)[0]
    P = P.copy()
    for _ in range(2):          # the +-STRIP cuts lie on edges the centre cuts made
        t = b["x_pt"][k][:, None]
        P[k] = (1.0 - t) * P[pa[k]] + t * P[b["x_pb"][k]]
    return P


def author(body, params):
    loose = params.get("fitting", "close") == "loose"
    hip_y = body.joint("hips")[1] + 0.01
    y_chest = body.joint("chest")[1] - 0.03
    y_waist = cut.natural_waist(body)
    zc = body.joint("spine_mid")[2]

    def ease(V, A):
        y = V[:, 1]
        front = base.smoothstep(zc - 0.02, zc + 0.07, V[:, 2])
        # many layers of linen: thick all over, a rounded padded chest; a close
        # jack drawn in a little at the waist, a loose one straight
        # (a deeper pad over a woman's bust left a shelf under it)
        pad = 0.006 * np.exp(-((y - y_chest) / 0.14) ** 2) * front
        nip = 0.0 if loose else 0.006 * np.exp(-((y - y_waist) / 0.05) ** 2)
        torso = 0.030 + (0.008 if loose else 0.0) + pad - nip
        sl = 0.019 + (0.005 if loose else 0.0)
        return np.where(A["arm"] > 0.5, sl, torso)

    # the neckline a little lower than a tunic's (cote 0.42), so the tunic's
    # collar shows above the jack's padded edge
    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=cut.neck_field(body, cut=0.30),
                              smooth_iters=12, wrist_margin=0.03)
    F = lambda: np.array(m.F)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    if loose:
        hem_y, flare, n_rows = body.crotch_y - 0.075, 17.0, 3
    else:
        hem_y, flare, n_rows = body.crotch_y - 0.03, 15.0, 2
    # (flared out over the tunic's own fluted skirt: at 11-13 degrees its flutes
    # came through the jack's hem)
    # the skirt on regular columns (four to a channel), with only shallow
    # soft flutes: its quilting is carved below, continuing the body's
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_y + HEM_BAND, flare_deg=flare, n_rows=n_rows,
                           ease=0.065, flutes=CHANNELS, flute_amp=0.003, flute_phase=np.pi, obstacles=body.V[lower],
                           cols=SKIRT_COLS)
    # the stitching cut into the mesh BEFORE the bands (which are built on the open edges)
    arm_w = np.r_[A["arm"], np.zeros(len(m.V) - len(A["arm"]))]
    n_cut = len(m.V)
    arm_w, win, (neck, hem), (pa, pb, pt) = split_stitches(m, body, arm_w, [loops["neck"], hem])
    loops = dict(loops, neck=neck)
    # padded edges: thick bound bands at the neck, the cuffs and the hem
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.016, proud=0.006, roll=0.006, depth=0.012)
    for side in ("L", "R"):
        loop = loops[f"arm_{side}"]
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.018, proud=0.006, roll=0.005, depth=0.012)
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.006, roll=0.006, depth=0.016)
    g = wkit.channels(m.arrays())
    V = g["V"]
    # (the cloth's own vertices come first in the mesh; their arm weight says
    # which are sleeve; the bands go with the edge they grow from)
    nc = len(arm_w)
    arm = np.zeros(len(V), bool)
    arm[:nc] = arm_w > 0.5
    rim = g["rim_src"] >= 0
    arm[rim] = arm[g["rim_src"][rim]]
    c = quilt(body, V, arm)
    # the stitching, PAINTED along each groove's split centre (trim: a darker shade of
    # the cloth, adapter); the body's channels only (the sleeves' rings, painted, were spots)
    line = np.zeros(len(V), bool)
    line[:nc] = win & ~arm[:nc] & (np.abs(groove_arc(body, V[:nc])) <= STITCH + 0.0006)
    # the bands ride with the cloth they bind (a band left uncarved sank
    # under the carved cloth at its edge)
    c[rim] = c[g["rim_src"][rim]]
    # a line vertex with fewer than two line neighbours is a spot, not a line
    E = base.mesh_edges(np.asarray(g["F"]))
    nb = np.bincount(E[:, 0], weights=line[E[:, 1]], minlength=len(V)) + \
        np.bincount(E[:, 1], weights=line[E[:, 0]], minlength=len(V))
    line &= nb >= 2
    g["trim"] = np.where(rim, g["trim"], np.maximum(g["trim"], line.astype(float)))
    g["carve"] = c
    # each split vertex's parents (restitch, after the fit)
    g["x_pa"], g["x_pb"], g["x_pt"] = np.full(len(V), -1, np.int64), np.full(len(V), -1, np.int64), np.zeros(len(V))
    k = np.arange(n_cut, n_cut + len(pa))
    g["x_pa"][k], g["x_pb"][k], g["x_pt"][k] = pa, pb, pt
    return g


def fit_over(P, b, body, lower):
    """cut.relayer (layered clear of the rim trap; it hangs the torso), the
    stitch lines set back on their edges (restitch), then the carved quilting
    along the fitted normals."""
    P = restitch(cut.relayer(P, b, body, lower), b)
    return wkit.finish(P, b, body, lower, relayer=False)
