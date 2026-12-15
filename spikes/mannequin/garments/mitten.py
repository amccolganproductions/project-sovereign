"""mitten -- the carved hand: one block, the thumb cut free, three cut lines.

The people are carved, painted wooden figurines, and a carver does not cut
fingers: the hand is ONE block (a mitten) with the thumb a separate lobe and a
few shallow knife cuts that suggest the four fingers (user, 2026-11-15: "It
solves the finger problem when there are no fingers ... mittens should be an
easy one size fits all, proportional to the body size of course").

ONE DESIGN FOR EVERYONE. The mitten is authored once, here, in the hand
joint's own frame (y along the fingers, z across the hand with the thumb at
+z, x through the hand with the palm at +x on the left hand and -x on the
right), at the size of the neutral body's hand. For a soul it is scaled along
those three axes by how this body's own hand measures against the neutral's
(length wrist -> fingertip, breadth across the fingers, depth through the
palm: measure()), so a child's, a woman's and a big man's are each in
proportion to their own forearm and body. Nothing else varies.

WHERE IT GOES. dress_wardrobe.assemble calls apply() on the body part AFTER
the fit, the hide mask and the hair's carving: the body's fingered hand faces
(every face whose three vertices the hand joint owns) are dropped and the
mitten is sewn to the wrist loop they leave (the loop's own vertices are
reused, so there is no seam and the forearm, the wrist and a sleeve's cuff
are untouched). It is a part of the BODY primitive: the skin's colour, the
skin's shader. The hand joint has no finger bones (common.py folds every
finger and metacarpal into `hand`), so the mitten is rigid on it, exactly as
the fingered hand was: no clip, pose or placed hand changes.

THE SHAPE. A hand at rest, a little cupped: the block curls CURL degrees
toward the palm from the knuckles to the tip and the thumb stands opposed to
it, so a thing held lies in the channel between them (grip(): where, in the
hand joint's frame, written to the file's extras as `hands`). It is shorter
than the fingered hand and its thumb stands closer in; only the fingertips
come nearer the palm than they did (about 1 cm), so a placed hand -- on a
heart, in a prayer, in another's hand -- still lands where it did, the tips
of a flat-pressed palm a little into what it presses.

THE CARVING is the hair's (garments/carve.py), by the same two means: the cut
(three V cuts between the fingers, from the knuckles over the tip and back
along the palm side, a vertex row along the bottom of each) and the WASH (the
cut's own depth as a share of a full cut, multiplied into COLOR_0.G, which
the wood shader draws as paint pooled in the cuts). The fingers between two
cuts are flat planes. Depth and wash follow carve.strength().

SOVEREIGN_HANDS=fingers leaves the fingered hand (look-dev: the before).
"""
from __future__ import annotations

import os

import numpy as np
from scipy.spatial import cKDTree

from . import base
from . import carve

# ---- the template (metres, the neutral hand, LEFT hand frame) ----------------------------
CURL = 62.0                 # degrees the finger block turns toward the palm, knuckles -> tip
CURL_POW = 1.4              # ... little at the knuckles, most toward the tip (1 = an even arc)
PALM_Y = 0.050              # the first ring: the heel of the hand (the wrist loop is sewn to it)
KNUCKLE_Y = (0.092, 0.006)  # the knuckle line: y at the middle of the hand, + this x u (higher at the index)
FINGER_LEN = 0.074          # the middle of the block, knuckle -> tip along the curl
RINGS_S = (0.28, 0.55, 0.8, 1.0)     # the finger block's rings (share of the way to the tip)
CUT_U = (0.47, -0.03, -0.52)         # the three cuts across the hand (u: +1 the index edge, -1 the little finger's)
LIP = 0.085                 # a cut's lips stand this far to either side of it (u)
EDGE_U = 0.94               # the block's side walls
CUT_DEPTH = 0.0045          # a full cut at strength 1 (m)
WASH_GAIN = 1.7             # skin is pale and a hand small: the wash in its cuts is this much stronger than the hair's
KNUCKLE_RIDGE = 0.0018      # the back of the hand stands this proud along the knuckles (a plane change)
PALM_SHARE = 0.8            # the cuts on the palm side are this share as deep
# the thumb: a lobe along a curve from inside the heel of the hand to its tip
THUMB = ((0.002, 0.034, 0.012), (0.015, 0.066, 0.054), (0.040, 0.092, 0.041))   # root deep in the heel
THUMB_T = (0.0, 0.36, 0.70, 0.93)
# the root flares into the heel of the hand (the ball of the thumb), so the thumb grows OUT of
# the block rather than standing on it like a peg (user 11-15: "the thumb is a little
# disconnected at the joint")
THUMB_R = (0.0205, 0.0165, 0.0130, 0.0095)
THUMB_TIP = 0.007           # the tip stands this far past the last ring
GRIP = (0.029, 0.114, -0.010)        # the middle of the channel between the block and the thumb
GRIP_R = 0.014              # ... and the radius of what lies snug in it
SCALE_CLIP = (0.45, 1.7)


def enabled():
    return os.environ.get("SOVEREIGN_HANDS", "mitten").strip().lower() not in ("fingers", "0", "off")


def _columns():
    """The block's cross-section: (u, side, cut) per column, round the hand. side -1 = the back
    of the hand, +1 = the palm; cut = which cut's bottom this column is (-1: none)."""
    us, cuts = [EDGE_U], [-1]
    for k, c in enumerate(CUT_U):
        us += [c + LIP, c, c - LIP]
        cuts += [-1, k, -1]
    us.append(-EDGE_U)
    cuts.append(-1)
    u = np.array(us + us[::-1])
    side = np.array([-1.0] * len(us) + [1.0] * len(us))
    cut = np.array(cuts + cuts[::-1])
    return u, side, cut


def _lerp(a, b, t):
    return a + (b - a) * t


def template(s):
    """The LEFT mitten at the neutral's size, hand joint frame. s: carve strength.
    -> dict(P (n, 3), F (m, 3) faces with unknown winding, ring (the first ring's vertex ids,
    in order round the hand), wash (n,), thumb (n,) bool)."""
    u, side, cut = _columns()
    nc = len(u)
    prof = (1.0 - np.abs(u) ** 3) ** (1.0 / 3.0)          # rounded sides, a flat-ish back and palm
    th_max = np.radians(CURL)
    rings, depth = [], []

    def ring(xc, y, zc, hw, th, n_xy, d):
        """One ring: centre line (xc, y per column), across zc +- hw u, half depth th/2 x prof
        along n_xy (the palm's normal there, in x/y), cut d deep at the cut columns."""
        cdepth = np.where(cut >= 0, d * np.where(side > 0, PALM_SHARE, 1.0), 0.0)
        off = side * (0.5 * th * prof) - side * cdepth       # the cut goes IN, toward the centre line
        P = np.c_[xc + off * n_xy[0], y + off * n_xy[1], zc + hw * u]
        rings.append(P)
        depth.append(cdepth)

    yk = KNUCKLE_Y[0] + KNUCKLE_Y[1] * u
    ln = FINGER_LEN - 0.016 * (u - 0.15) ** 2 - 0.012 * np.clip(-u, 0, None) ** 2
    ring(0.001, np.full(nc, PALM_Y), -0.004, 0.040, 0.032, (1.0, 0.0), 0.0)
    ring(0.0, yk, -0.016, 0.043, 0.031, (1.0, 0.0), 0.0)
    rings[-1][side < 0, 0] -= KNUCKLE_RIDGE
    q = np.linspace(0.0, 1.0, 201)                       # the curl, walked from the knuckles
    aq = th_max * q ** CURL_POW
    cy = np.r_[0.0, np.cumsum(0.5 * (np.cos(aq[1:]) + np.cos(aq[:-1])) * np.diff(q))]
    cx = np.r_[0.0, np.cumsum(0.5 * (np.sin(aq[1:]) + np.sin(aq[:-1])) * np.diff(q))]
    for sv in RINGS_S:
        a = th_max * sv ** CURL_POW
        y = yk + ln * np.interp(sv, q, cy)
        xc = ln * np.interp(sv, q, cx)
        tip = np.sqrt(1.0 - 0.7 * np.clip((sv - 0.7) / 0.3, 0.0, 1.0) ** 2)
        ring(xc, y, -0.016 - 0.004 * sv, _lerp(0.043, 0.033, sv), _lerp(0.029, 0.019, sv) * tip,
             (np.cos(a), -np.sin(a)), CUT_DEPTH * s)
    P = np.concatenate(rings)
    dep = np.concatenate(depth)
    F = []
    nr = len(rings)
    for r in range(nr - 1):
        for c in range(nc):
            a, b = r * nc + c, r * nc + (c + 1) % nc
            a2, b2 = a + nc, b + nc
            F += [(a, b, b2), (a, b2, a2)]
    # the tip: the back row sewn to the palm row across the end (column c faces column nc-1-c)
    last = (nr - 1) * nc
    half = nc // 2
    for c in range(half - 1):
        a, b = last + c, last + c + 1
        a2, b2 = last + nc - 1 - c, last + nc - 2 - c
        F += [(a, b, b2), (a, b2, a2)]
    n_block = len(P)
    # the thumb
    p0, p1, p2 = (np.array(p) for p in THUMB)
    tp, tf = [], []
    k = 8
    for t, r in zip(THUMB_T, THUMB_R):
        c = (1 - t) ** 2 * p0 + 2 * t * (1 - t) * p1 + t ** 2 * p2
        d = 2 * (1 - t) * (p1 - p0) + 2 * t * (p2 - p1)
        d /= np.linalg.norm(d)
        e1 = np.cross(d, [0.0, 0.0, 1.0])
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(d, e1)
        ang = np.arange(k) * (2 * np.pi / k) + np.pi / k
        tp.append(c + r * (np.cos(ang)[:, None] * e1 * 0.86 + np.sin(ang)[:, None] * e2))
    d = p2 - p1
    tp.append((p2 + THUMB_TIP * d / np.linalg.norm(d))[None])
    tp = np.concatenate(tp)
    for r in range(len(THUMB_T) - 1):
        for c in range(k):
            a, b = r * k + c, r * k + (c + 1) % k
            tf += [(a, b, b + k), (a, b + k, a + k)]
    top = (len(THUMB_T) - 1) * k
    for c in range(k):
        tf.append((top + c, top + (c + 1) % k, len(tp) - 1))
    # the root ring is closed too (it lies inside the block; an open tube end showed at
    # some angles as a thumb not joined to the hand)
    root = len(tp)
    tp = np.concatenate([tp, p0[None]])
    for c in range(k):
        tf.append(((c + 1) % k, c, root))
    tf = np.array(tf) + n_block
    P = np.concatenate([P, tp])
    wash = np.ones(len(P))
    full = max(CUT_DEPTH * s, 1e-9)
    wash[:n_block] = 1.0 - np.clip(carve.WASH * s * WASH_GAIN, 0.0, 0.85) * np.clip(dep / full, 0.0, 1.0)
    thumb = np.arange(len(P)) >= n_block
    return dict(P=P, F=np.array(F), TF=tf, ring=np.arange(nc), wash=wash, thumb=thumb)


def _outward(P, F, sub):
    """Faces F (of the closed-ish piece whose vertices are `sub`) wound to face out."""
    c = P[sub].mean(0)
    fn = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    out = (fn * (P[F].mean(1) - c)).sum()
    return F if out > 0 else F[:, ::-1]


def _local(body, side):
    """This body's vertices in its hand joint's frame, and the frame."""
    W = body.worlds[body.J[f"hand.{side}"]]
    Wi = np.linalg.inv(W)
    return body.V @ Wi[:3, :3].T + Wi[:3, 3], W


def measure(body, neutral, side):
    """(sx, sy, sz): this hand against the neutral's, along the hand joint's axes (through the
    palm, along the fingers, across the hand), from fixed vertex sets of the shared topology;
    and palm: +1 / -1, which way the palm faces along x."""
    j = body.J[f"hand.{side}"]
    H = neutral.dominant == j
    Pn, _ = _local(neutral, side)
    Pb, _ = _local(body, side)
    palm = 1.0 if Pn[H, 0].max() > -Pn[H, 0].min() else -1.0
    ln = Pn[H, 1].max()
    fingers = H & (Pn[:, 1] > 0.62 * ln)
    pm = H & (Pn[:, 1] > 0.2 * ln) & (Pn[:, 1] < 0.45 * ln) & (Pn[:, 0] * palm < 0.022)
    sy = Pb[H, 1].max() / ln
    sz = np.ptp(Pb[fingers, 2]) / np.ptp(Pn[fingers, 2])
    sx = np.ptp(Pb[pm, 0]) / np.ptp(Pn[pm, 0])
    sc = np.clip([sx, sy, sz], *SCALE_CLIP)
    return sc, palm


def _loop(F, H):
    """The wrist loop the hand's faces leave: its vertices in order round the wrist."""
    Fh = F[H[F].all(1)]
    e = np.concatenate([Fh[:, [0, 1]], Fh[:, [1, 2]], Fh[:, [2, 0]]])
    key = np.sort(e, axis=1)
    uniq, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    be = e[cnt[inv.ravel()] == 1]                      # directed as the hand's faces wind them
    nxt = {int(a): int(b) for a, b in be}
    if len(nxt) != len(be) or len(be) < 3:
        return None
    start = int(be[0, 0])
    loop, v = [start], nxt[start]
    while v != start and len(loop) <= len(be):
        loop.append(v)
        v = nxt.get(v, start)
    return np.array(loop) if len(loop) == len(be) else None


def _zip(pa, ia, pb, ib):
    """Triangles between two closed loops (points pa / pb round the y axis, ids ia / ib)."""
    c = 0.5 * (pa.mean(0) + pb.mean(0))

    def ang(p):
        return np.arctan2(p[:, 0] - c[0], p[:, 2] - c[2])
    aa = np.unwrap(ang(pa))
    if aa[-1] < aa[0]:                                 # walk both the same way round
        pa, ia, aa = pa[::-1], ia[::-1], np.unwrap(ang(pa[::-1]))
    aa = np.maximum.accumulate(aa)
    ab = ang(pb)
    if np.unwrap(ab)[-1] < ab[0]:
        pb, ib, ab = pb[::-1], ib[::-1], ab[::-1]
    k = int(np.argmin((ab - aa[0]) % (2 * np.pi)))     # the ring's first column at / after the loop's start
    ib = np.roll(ib, -k)
    ab = np.roll(ab, -k)
    ab = aa[0] + (ab - aa[0]) % (2 * np.pi)
    ab = np.maximum.accumulate(ab)
    na, nb = len(ia), len(ib)
    aa = np.r_[aa, aa[0] + 2 * np.pi]
    ab = np.r_[ab, ab[0] + 2 * np.pi]
    i = j = 0
    tris = []
    while i < na or j < nb:
        if j >= nb or (i < na and aa[i + 1] <= ab[j + 1]):
            tris.append((ia[i % na], ib[j % nb], ia[(i + 1) % na]))
            i += 1
        else:
            tris.append((ia[i % na], ib[j % nb], ib[(j + 1) % nb]))
            j += 1
    return np.array(tris)


def grip(sc, palm):
    """Where a held thing lies, in the hand joint's frame: the middle of the channel between
    the block and the thumb, the axis a rod runs along through it (across the hand, out past
    the index finger), and the radius of what lies snug there."""
    g = np.array(GRIP) * [palm, 1.0, 1.0] * sc
    return {"at": [round(float(v), 4) for v in g], "axis": [0.0, 0.0, 1.0],
            "palm": [float(palm), 0.0, 0.0], "r": round(float(GRIP_R * min(sc[0], sc[1])), 4)}


def apply(body, neutral, part, faces, hidden=None, s=None):
    """The body part with mittens for hands.

    part: the body primitive's arrays (positions, normals, joints, weights; the ship
    topology, vertex for vertex body.V). faces: the faces it keeps (after the hide mask).
    hidden: the hide mask per vertex (a mitten vertex takes the nearest hand vertex's).
    -> (dict(positions, normals, joints, weights, indices, wash), info) or (None, None) when
    the hands are left as they are."""
    if not enabled():
        return None, None
    s = carve.strength() if s is None else s
    P = np.asarray(part["positions"], float)
    N = np.asarray(part["normals"], float)
    J = np.asarray(part["joints"])
    Wt = np.asarray(part["weights"], float)
    F = np.asarray(faces, np.int64)
    n0 = len(P)
    hid = np.zeros(n0, bool) if hidden is None else np.asarray(hidden, bool)
    T = template(s)
    addP, addN, addW, addJ, addHid, wash_add, newF = [], [], [], [], [], [], []
    keep = np.ones(len(F), bool)
    info = {"mitten": 1, "grip": {}, "scale": {}}
    base_n = n0
    for side in ("L", "R"):
        j = body.J[f"hand.{side}"]
        H = body.dominant == j
        loop = _loop(body.F, H)
        if loop is None:
            return None, None
        sc, palm = measure(body, neutral, side)
        W = body.worlds[j]
        Q = T["P"] * [palm, 1.0, 1.0] * sc
        Pl, _ = _local(body, side)
        ring = T["ring"]
        # the heel ring never sits behind the wrist loop it is sewn to
        lift = max(0.0, Pl[loop, 1].max() + 0.004 - Q[ring, 1].min())
        Q[ring, 1] += lift
        Qw = Q @ W[:3, :3].T + W[:3, 3]
        ids = base_n + np.arange(len(Q))
        thumb = T["thumb"]
        Fb = _outward(Qw, T["F"], ~thumb)
        Ft = _outward(Qw, T["TF"] - 0, thumb)
        Fz = _zip(Pl[loop], loop, Q[ring], ids[ring])
        # the zip winds as the block does: its faces look away from the hand's axis
        zc = 0.5 * (P[loop].mean(0) + Qw[ring].mean(0))
        allP = np.concatenate([P] + addP + [Qw])
        fn = np.cross(allP[Fz[:, 1]] - allP[Fz[:, 0]], allP[Fz[:, 2]] - allP[Fz[:, 0]])
        if (fn * (allP[Fz].mean(1) - zc)).sum() < 0:
            Fz = Fz[:, ::-1]
        Fm = np.concatenate([Fb + base_n, Ft + base_n, Fz])
        # normals: the mitten's own; the wrist loop keeps the skin's
        nn = base.vertex_normals(allP, Fm)[ids]
        # what a garment hides (a long cuff over the heel of the hand)
        hv = np.nonzero(H)[0]
        near = hv[cKDTree(P[hv]).query(Qw)[1]]
        mh = hid[near]
        addP.append(Qw)
        addN.append(nn)
        w = np.zeros((len(Q), Wt.shape[1]))
        w[:, 0] = 1.0
        jj = np.zeros((len(Q), J.shape[1]), J.dtype)
        jj[:, 0] = j
        addW.append(w)
        addJ.append(jj)
        addHid.append(mh)
        wash_add.append(T["wash"])
        newF.append(Fm)
        keep &= ~H[F].all(1)
        info["grip"][side] = grip(sc, palm)
        info["scale"][side] = [round(float(v), 3) for v in sc]
        base_n += len(Q)
    hid_all = np.concatenate([hid] + addHid)
    newF = np.concatenate(newF)
    newF = newF[~hid_all[newF].all(1)]
    info["triangles"] = int(len(newF))
    info["triangles_replaced"] = int((~keep).sum())
    out = dict(positions=np.concatenate([P] + addP), normals=np.concatenate([N] + addN),
               joints=np.concatenate([J] + addJ), weights=np.concatenate([Wt] + addW),
               indices=np.concatenate([F[keep], newF]).astype(F.dtype),
               wash=np.concatenate([np.ones(n0)] + wash_add))
    return out, info
