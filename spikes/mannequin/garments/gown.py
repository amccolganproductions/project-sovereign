"""gown -- the noblewoman's fitted gown (Lane B, the wardrobe; worn alone, LAYER 1).

The portraits' gown, carved: a FITTED BODICE with a SQUARE NECKLINE, the
chemise's pale edge showing all round it (a trim band, COLOR_0.B = 0.5, painted
extras.trim_hex), a WAIST SEAM -- `waist: pointed` dips to a point at the
centre front, `straight` runs level -- with the bodice's edge rolled under it,
and a FULL SKIRT gathered from the seam to the floor in deep organ-pipe pleats
(fuller behind).

Sleeves (`sleeve`):
  tight    close to the wrist, a turned-back CUFF (a raised band, carved) and
           the chemise frill past it.
  hanging  the same close sleeve to the wrist, and from the back of the elbow
           a long HANGING SLEEVE falling to the knee: a deep open trough, open
           down the front, so its inside -- painted extras.lining_hex on the
           back faces -- shows. It is authored hanging straight in the
           ARMS-DOWN pose and carried back to the rest pose rigidly with the
           upper arm (its skin is 100% upper arm), so with the arms down it
           hangs from the elbow to the knee; per soul it is scaled by the
           arm's girth at the elbow and, in the arms-down pose, lifted off the
           skirt it lies over (it drapes on the skirt's flare), _place_sleeves.

The bodice HANGS as the framework's garments do (wkit.hang_torso: the body's
relief calmed out, then fit.hang down to the waist seam): per soul
it spans from the bust (or a belly) to the waist seam instead of following
each curve -- a fitted gown is stiffened, not a second skin -- and the
skirt's top follows the hung edge down (skirt_from_bodice). The skirt carries
the framework's carved pleats (cut.skirt2 pleats=), deep from the seam down
(gathered), and a carved hem band (tailor.edge_band, in the cloth's own
colour: the gown's trim colour is the chemise's).

Seated, a hanging sleeve follows the upper arm forward over the lap (no cloth
sim); the bake's views are standing.
"""
import numpy as np

from . import base, cut, tailor, tune, wkit
from . import fit as gfit
from .base import (TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT,
                   Z_HEM, Z_NECK, Z_CUFF, Z_EDGE)

ID = "gown"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = ("hose", "shoes")    # a floor-length skirt: only the toes show
WHO = "noble women"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_EDGE: ("surface", (ARMS,)),          # the hanging sleeve (placed by fit_over)
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
HOOK_WEIGHTS = False            # the hanging sleeves' weights are set in weights() (upper arm)
HANG = False                    # fit.shape_on_body: hung in fit_over instead (wkit.hang_torso)

TORSO_EASE = 0.012
SLEEVE_EASE = 0.009
CUFF_LEN = 0.05


def params_for(layer):
    return {"sleeve": "hanging" if layer.get("sleeve") == "hanging" else "tight",
            "waist": "straight" if layer.get("waist") == "straight" else "pointed"}


# No `cinch` for fit.hang: the bodice ENDS at the waist seam, and a cinch at
# the seam anchored the taut chain there -- on a heavy body the natural waist
# is the crease under the bust, and the crease stayed. Uncinched, each column
# is the taut chain over bust and belly from the armpit line to the seam.
HEM_BAND = 0.026


def seam_y(body, V, waist):
    """The waist seam's height at each point: the natural waist, dipping to a
    point at the centre front."""
    y_w = body.joint("spine_mid")[1] - 0.015
    if waist == "straight":
        return np.full(len(V), y_w)
    zc = body.joint("spine_mid")[2]
    front = base.smoothstep(zc - 0.01, zc + 0.07, V[:, 2])
    return y_w - 0.075 * front * np.clip(1 - np.abs(V[:, 0]) / 0.115, 0, 1) ** 1.15


def square_neck(body):
    neck = body.joint("neck")
    y_front = body.joint("chest")[1] + 0.04
    y_back = body.joint("upperarm.L")[1] - 0.005
    w = 0.083

    def f(V, A):
        s1 = 0.33 - A["wneck"]
        front = V[:, 2] > neck[2]
        y_line = np.where(front, y_front, y_back)
        s2 = np.maximum(np.abs(V[:, 0]) - w, y_line - V[:, 1])
        return np.minimum(s1, s2)
    return f


def author(body, params):
    sleeve = params.get("sleeve", "tight")
    waist = params.get("waist", "pointed")
    y_floor = seam_y(body, body.V, waist).min() - 0.04

    def waist_field(V, A):
        return V[:, 1] - seam_y(body, V, waist)

    def ease(V, A):
        return np.where(A["arm"] > 0.5, SLEEVE_EASE, TORSO_EASE)

    fields = [square_neck(body), cut.arm_field(body, "L", "wrist", 0.012),
              cut.arm_field(body, "R", "wrist", 0.012), cut.off_arms(waist_field)]
    m, loops, A = wkit.bodice(body, fields, ease, y_floor, smooth_iters=10,
                              loop_keep={"hem": 5, "arm_L": 2, "arm_R": 2})
    waist_l, neck_l = loops["hem"], loops["neck"]
    arm_L, arm_R = loops["arm_L"], loops["arm_R"]
    nb = len(m.V)

    # --- carved relief on the bodice: the cuff band, and (hanging) the elbow band
    wd = wkit.wrist_distance(body, m.V[:nb])
    arm = A["arm"][:nb] > 0.5
    cuff = base.smoothstep(CUFF_LEN + 0.008, CUFF_LEN - 0.002, wd) * arm
    m.carve[:nb] = 0.0065 * cuff
    if sleeve == "hanging":
        p = m.V[:nb].copy()
        p[:, 0] = np.abs(p[:, 0])
        el = body.joint("forearm.L")
        de = np.linalg.norm(p - el, axis=1)
        m.carve[:nb] += 0.007 * base.smoothstep(0.05, 0.035, de) * arm
    # the seam: a low ridge just above it
    dy = m.V[:nb, 1] - seam_y(body, m.V[:nb], waist)
    m.carve[:nb] += 0.004 * base.smoothstep(0.03, 0.012, dy) * (~arm)
    # every opening rolled; the waist rolls under (the skirt starts beneath it)
    wkit.lip(m, neck_l, Z_NECK, roll=0.0045, depth=0.010)
    wkit.lip(m, arm_L, Z_CUFF, roll=0.006, depth=0.012)
    wkit.lip(m, arm_R, Z_CUFF, roll=0.006, depth=0.012)
    wkit.lip(m, waist_l, None, roll=0.006, depth=0.010)
    # the chemise: at the neckline, and frilled past each cuff
    wkit.trim_band(m, neck_l, width=0.014, tuck=0.008, sink=0.008, frill=0.0025, frill_period=0.035)
    for l in (arm_L, arm_R):
        wkit.trim_band(m, l, width=0.013, tuck=0.010, sink=0.002, frill=0.003, frill_period=0.03)

    # --- the skirt: from a ring tucked up under the bodice's rolled edge
    # (e points off the edge, i.e. down: the ring goes up and in)
    P0 = m.V[waist_l]
    e, n = tailor.edge_directions(m.V, np.array(m.F), waist_l)
    start = m.add(P0 - e * 0.010 - n * 0.006, Z_SKIRT)
    obst = cut.skirt_obstacles(body, P0[:, 1].min())
    flare = lambda th: 18.0 + 6.0 * (1 - np.cos(th)) / 2
    # the framework's carved organ-pipe pleats, GATHERED: deep from the seam
    # down (grow < 1), not growing from nothing as on a hip-yoked skirt
    hem, rows = cut.skirt2(m, body, start, hem_y=0.016 + HEM_BAND, flare_deg=flare, n_rows=6, ease=0.045,
                           flute_amp=0.06, obstacles=obst, cols=True,
                           pleats=dict(n=14, seed=cut.seed_of(ID, "skirt"), sharp=0.5, grow=0.55))
    e, n = tailor.edge_directions(m.V, np.array(m.F), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.0045, roll=0.005, depth=0.016, trim=False)
    # the skirt's top edge is hidden under the bodice; roll it too (thickness)
    wkit.lip(m, start, None, roll=0.003, depth=0.006)

    sleeves = []
    if sleeve == "hanging":
        for side in ("L", "R"):
            sleeves.append(_hanging_sleeve(m, body, side, nb))
    out = m.arrays()
    n = len(out["V"])
    # per-vertex structure for fit_over: the skirt's start ring -> the bodice
    # vertex it tucks under; skirt rows (row, column); the sleeves' trough axis
    x_src = np.full(n, -1, np.int64)
    x_src[start] = waist_l
    x_rc = np.full((n, 2), -1, np.int64)
    for r, ids in enumerate(rows[1:], 1):
        x_rc[np.asarray(ids), 0] = r
        x_rc[np.asarray(ids), 1] = np.arange(len(ids))
    x_axis = np.full((n, 3), np.nan)
    x_side = np.zeros(n)
    x_t = np.zeros(n)
    for ids, Ax, sgn, tt in sleeves:
        x_axis[ids] = Ax
        x_side[ids] = sgn
        x_t[ids] = tt
    out.update(x_src=x_src, x_rc=x_rc, x_axis=x_axis, x_side=x_side, x_t=x_t)
    return out


# ---------------------------------------------------------------------------
# the hanging sleeve
# ---------------------------------------------------------------------------
ROWS, COLS = 10, 13


def elbow_radius(body, side):
    """The arm's radius at the elbow (median distance of the arm's surface
    within 6 cm of the elbow joint to it)."""
    el = body.joint(f"forearm.{side}")
    m = body.region([(f"upperarm.{side}", f"forearm.{side}")])
    d = np.linalg.norm(body.V[m] - el, axis=1)
    return float(np.median(d[d < 0.06]))


def _hanging_sleeve(m, body, side, nb):
    """A long sleeve hanging from the back of the elbow to the knee: a deep
    trough open down the front, closing to a rounded end. Authored hanging in
    the arms-down pose (straight down the upper arm's line) and carried back
    to the rest pose rigidly with the upper arm."""
    sgn = 1.0 if side == "L" else -1.0
    ua, fa = body.J[f"upperarm.{side}"], body.J[f"forearm.{side}"]
    Wp = wkit.posed_worlds(body, wkit.pose_table("arms_down"))
    M = body.worlds[ua] @ np.linalg.inv(Wp[ua])       # posed -> rest, rigid with the upper arm
    S, E = Wp[ua][:3, 3], Wp[fa][:3, 3]
    a = (E - S) / np.linalg.norm(E - S)
    down = np.array([0.0, -1.0, 0.0])
    X = np.array([sgn, 0.0, 0.0])
    lat = X - (X @ down) * down
    back = np.array([0.0, 0.0, -1.0])
    r0 = elbow_radius(body, side) + SLEEVE_EASE + 0.014
    top = E - a * 0.03
    L = top[1] - (body.y_knee + 0.04)
    grid = np.zeros((ROWS, COLS, 3))
    axis = np.zeros((ROWS, COLS, 3))
    tt = np.zeros((ROWS, COLS))
    for i in range(ROWS):
        t = i / (ROWS - 1)
        # wide in the middle, rounding to a closed end
        r = r0 + (0.066 - r0) * base.smoothstep(0.0, 0.35, t)
        end = base.smoothstep(0.72, 1.0, t)
        r = r * (1 - 0.55 * end ** 1.5)
        rx, rz = r * 1.05, r * 0.9
        phim = np.radians(128 + 40 * base.smoothstep(0.3, 1.0, t))
        # down the upper arm's line at first, then straight down (it hangs)
        c = top + a * (L * t * 0.25) + down * (L * t * 0.75) + back * 0.01 * t
        for j in range(COLS):
            ph = -phim + 2 * phim * j / (COLS - 1)
            grid[i, j] = c + back * (np.cos(ph) * rz) + lat * (np.sin(ph) * rx)
            axis[i, j] = c
            tt[i, j] = t
    P = wkit.xform(M, grid.reshape(-1, 3))
    Ax = wkit.xform(M, axis.reshape(-1, 3))
    sl = np.nonzero((m.zone[:nb] == Z_SLEEVE) & (np.sign(m.V[:nb, 0]) == sgn))[0]
    tb = P[COLS // 2]
    hook = sl[np.argmin(np.linalg.norm(m.V[sl] - tb, axis=1))]
    ids = m.add(P, Z_EDGE, hook=hook)
    fs = len(m.F)
    m.faces(base.grid_faces(ids.reshape(ROWS, COLS)))
    fl = np.array(m.F[fs:])
    fn = np.cross(m.V[fl[:, 1]] - m.V[fl[:, 0]], m.V[fl[:, 2]] - m.V[fl[:, 0]])
    cen = m.V[fl].mean(axis=1)
    loc = np.searchsorted(ids, fl[:, 0])
    if ((cen - Ax[loc]) * fn).sum(1).mean() < 0:
        m.F[fs:] = [(x, z, y) for x, y, z in m.F[fs:]]
    loop = [l for l in base.boundary_loops(np.array(m.F)) if np.isin(l, ids).all()][0]
    n0 = len(m.V)
    wkit.lip(m, loop, Z_EDGE, roll=0.006, depth=0.014)
    rim = np.arange(n0, len(m.V))
    m.hook[rim] = hook
    src_loc = np.searchsorted(ids, m.rim_src[rim])
    all_ids = np.r_[ids, rim]
    return all_ids, np.vstack([Ax, Ax[src_loc]]), sgn, np.r_[tt.ravel(), tt.ravel()[src_loc]]


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
    W = np.where(sk[:, None], W2, W_bound)
    for sgn, side in ((1.0, "L"), (-1.0, "R")):
        sel = g["x_side"] == sgn
        W[sel] = 0.0
        W[sel, neutral.J[f"upperarm.{side}"]] = 1.0
    return W


# ---------------------------------------------------------------------------
# the fit
# ---------------------------------------------------------------------------
def fit_over(P, b, body, lower):
    P = cut.relayer(P, b, body, lower)
    # the bodice HANGS from the bust or a belly to the waist seam (the body's
    # relief calmed out first), and the skirt's top follows its edge down
    Q = wkit.hang_torso(P, b, body, lower)
    Q = wkit.follow_rims(Q, skirt_from_bodice(Q, b, body), b)
    # the chemise bands (neckline, cuffs) lie sunk under the gown's edge: on a
    # full bust the skin rose through the one at the neckline and it showed as
    # pale fragments on bare skin. Held off the skin like the cloth.
    # ... LAID ON the skin, at half the skin gap, every vertex of them: pushed
    # out only where it was too close, the band kept its authored sink under
    # the gown's edge wherever it was not -- part of it floating at the
    # cloth's own level, part against the skin, the skin's facets through it:
    # a ragged white collar on any body or cut that is not the neutral's
    # (user, 2026-11-11). Half the gap keeps it under the gown's edge, which
    # the fit holds a whole gap off.
    band = (b["trim"] > 0.5) & (b["hook"] < 0)
    if band.any():
        f, bc, q, _ = base.closest_points(Q[band], body.V, body.F)
        n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
        Q[band] = q + n * (0.5 * tune.v("gap.skin", b, body))
    Q = wkit.apply_carve(Q, b, wkit.height_ratio(b, body) * tune.v("carve.depth", b, body), body)
    if (b["x_side"] != 0).any():
        Q = _place_sleeves(Q, b, body)
    Q[:, 1] = np.maximum(Q[:, 1], 0.0)
    return Q



def skirt_from_bodice(P, b, body):
    """The skirt's top ring stays tucked under the bodice's (fitted, staid)
    edge, and every column falls from it outward -- never back in under a
    bust or a belly."""
    s = wkit.height_ratio(b, body)
    V0 = b["neutral_V"]
    src = b["x_src"]
    st = src >= 0
    Q = P.copy()
    Q[st] = P[src[st]] + s * (V0[st] - V0[src[st]])
    rc = b["x_rc"]
    sk = rc[:, 0] >= 0
    if not sk.any():
        return Q
    axis = np.array([0.0, body.joint("hips")[2]])
    rows, cols = rc[sk, 0].max() + 1, rc[sk, 1].max() + 1
    grid = -np.ones((rows, cols), np.int64)
    grid[rc[sk, 0], rc[sk, 1]] = np.nonzero(sk)[0]
    # the start ring's radius at each column's azimuth
    ds = Q[st][:, [0, 2]] - axis
    ths, rs = np.arctan2(ds[:, 0], ds[:, 1]), np.linalg.norm(ds, axis=1)
    o = np.argsort(ths)
    ths, rs = ths[o], rs[o]
    prev = None
    for r in range(1, rows):
        ids = grid[r]
        d = Q[ids][:, [0, 2]] - axis
        rr = np.linalg.norm(d, axis=1)
        th = np.arctan2(d[:, 0], d[:, 1])
        need = np.interp(th, ths, rs, period=2 * np.pi) + 0.004 if r == 1 else prev
        rn = np.maximum(rr, need)
        u = d / np.maximum(rr, 1e-9)[:, None]
        Q[ids, 0] = axis[0] + u[:, 0] * rn
        Q[ids, 2] = axis[1] + u[:, 1] * rn
        prev = rn
    return Q


def _place_sleeves(P, b, body):
    """Per soul: the trough scaled to this arm's girth at the elbow (and the
    figure's height down its length), then -- in the arms-down pose, where it
    must hang -- every vertex lifted off the skirt it lies over, so the
    sleeve drapes on the skirt's flare instead of passing into it."""
    neutral = wkit.neutral_body()
    s = wkit.height_ratio(b, body)
    V0 = b["neutral_V"]
    Wp = wkit.posed_worlds(body, wkit.pose_table("arms_down"))
    skirt = np.isin(b["zone"], SKIRT_ZONES)
    S = gfit.surface_samples(P, b["faces"][skirt[b["faces"]].all(axis=1)])
    axis_xz = np.array([0.0, body.joint("hips")[2]])
    P = P.copy()
    for sgn, side in ((1.0, "L"), (-1.0, "R")):
        sel = b["x_side"] == sgn
        el_n = neutral.joint(f"forearm.{side}")
        el = body.joint(f"forearm.{side}")
        gr = float(np.clip(elbow_radius(body, side) / elbow_radius(neutral, side), 0.8, 1.6))
        Ax = b["x_axis"][sel]
        Q = el + s * (Ax - el_n) + gr * (V0[sel] - Ax)
        ua = body.J[f"upperarm.{side}"]
        Mp = Wp[ua] @ np.linalg.inv(body.worlds[ua])
        Qp = wkit.xform(Mp, Q)
        t = b["x_t"][sel]
        for _ in range(3):
            d = Qp[:, [0, 2]] - axis_xz
            th = np.arctan2(d[:, 0], d[:, 1])
            r = np.linalg.norm(d, axis=1)
            rc = wkit.wedge_radius(S, axis_xz, th, Qp[:, 1], half_w=np.radians(5), half_h=0.025)
            need = np.nan_to_num(rc + 0.012 - r, nan=0.0).clip(0, None)
            # smooth the lift down the sleeve: it lies on the skirt as a whole
            lift = np.zeros_like(need)
            for tv in np.unique(t):
                k = t == tv
                lift[k] = need[k].max()
            lift = np.maximum.accumulate(lift[np.argsort(t)])[np.argsort(np.argsort(t))]
            u = d / np.maximum(r, 1e-9)[:, None]
            Qp[:, 0] += u[:, 0] * lift
            Qp[:, 2] += u[:, 1] * lift
        P[sel] = wkit.xform(np.linalg.inv(Mp), Qp)
    return P
