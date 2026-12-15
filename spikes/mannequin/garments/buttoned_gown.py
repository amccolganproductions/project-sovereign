"""buttoned_gown -- a woman's (and a well-born girl's) fitted gown closed from
throat to hem with a long row of buttons (wardrobe variety lane P4,
2026-12-10; catalogue slot body, LAYER 1, worn alone over the chemise).

Fitted through the bodice to the hips and nipped at the natural waist; from
the hip line a skirt to the floor, fuller behind, in carved pleats; a raised
PLACKET down the centre front carrying the BUTTONS -- a long close row of
carved knobs (rounded superellipsoids, TRIM vertices: painted
extras.trim_hex, gilt when trimmed "gilt buttons") from under the neckline
to the hem band. `neckline`: high (close round the base of the neck) /
round / low (a wide scoop). `sleeve`: tight (to the wrist, a carved cuff) or
tippet: the same close sleeve is the under-sleeve, a carved band round the
elbow is the short over-sleeve's edge, and from the back of it a long narrow
TIPPET hangs to the knee (gown.py's hanging sleeve, narrow; placed per soul
by gown._place_sleeves, skinned wholly to the upper arm).

THE LANE'S KIT (pigeon_pourpoint and trained_gown use it too):
  neckline(body, kind)         the three necklines, as fields for cut.bodice2
  button_row(g, origins, dirs) carved buttons on a garment dict, one per ray
                               (its first hit on the cloth)
  seat_buttons / button_weights   BUTTONS SIT ON THE CLOTH: each knob is
                               re-seated per soul on the fitted surface point
                               it was authored on (face + barycentrics), along
                               the fitted normal, scaled by height, and skinned
                               with that point's weights -- not hooked to one
                               vertex, which on a skirt row 9 cm away left it
                               floating when the lap bent
  tippet(m, body, side, ...)   a long narrow strip from the back of the elbow
"""
import numpy as np

from . import base, cut, tailor, wkit, gown
from .base import (TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM,
                   Z_NECK, Z_CUFF, Z_EDGE)

ID = "buttoned_gown"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = ("hose", "shoes")    # a floor-length skirt: only the toes show (gown.py)
WHO = "women"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_EDGE: ("surface", (ARMS,)),          # the tippets (placed by fit_over)
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
HOOK_WEIGHTS = False
cinch = cut.natural_waist            # fit.hang: fitted, nipped in at the waist

NECKS = ("high", "round", "low")
HEM_BAND = 0.028


def params_for(layer):
    return {"neckline": layer.get("neckline") if layer.get("neckline") in NECKS else "round",
            "sleeve": "tippet" if layer.get("sleeve") == "tippet" else "tight"}


# ---------------------------------------------------------------------------
# the kit
# ---------------------------------------------------------------------------
def neckline(body, kind):
    """(field, wneck) for cut.bodice2's `neck`: high = close round the base of
    the neck (cote.py's cut), round = a little open in front, low = the lady's
    wide scoop (cotehardie.py's)."""
    if kind == "high":
        return cut.neck_field(body, cut=0.40)
    if kind == "low":
        return cut.neck_field(body, cut=0.12, drop_front=0.06, drop_back=0.03, width=0.8)
    return cut.neck_field(body, cut=0.28, drop_front=0.03, drop_back=0.008, width=0.9)


def _cast(V, F, o, d):
    """First hit of the ray o + t d on (V, F): (face row, barycentrics, point) or None."""
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    e1, e2 = B - A, C - A
    h = np.cross(d, e2)
    a = (e1 * h).sum(1)
    ok = np.abs(a) > 1e-12
    f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
    s = o - A
    u = f * (s * h).sum(1)
    q = np.cross(s, e1)
    v = f * (q @ d)
    t = f * (e2 * q).sum(1)
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
    if not hit.any():
        return None
    k = np.flatnonzero(hit)[np.argmin(t[hit])]
    return k, np.array([1 - u[k] - v[k], u[k], v[k]]), o + t[k] * d


def _frames(n):
    """Per normal: s across (horizontal), t up the surface."""
    s = np.cross(np.array([0.0, 1.0, 0.0]), n)
    bad = np.linalg.norm(s, axis=-1) < 1e-6
    s = np.where(bad[..., None], np.array([1.0, 0.0, 0.0]), s)
    s /= np.linalg.norm(s, axis=-1, keepdims=True)
    return s, np.cross(n, s)


def button_row(g, origins, dirs, size, zone, face_ok=None, nu=6, nv=3):
    """Carved buttons on the garment dict g (wkit.channels): one rounded knob
    (half sizes `size` = across, along, out) per ray, set on its first hit
    on g's faces (face_ok: a mask of the faces it may hit), sunk a third
    into the cloth. TRIM vertices. Returns the records seat_buttons needs."""
    V, F = g["V"], np.asarray(g["F"])
    N = base.vertex_normals(V, F)
    Fk = F if face_ok is None else F[face_ok]
    recs = []
    for o, d in zip(np.asarray(origins, float), np.asarray(dirs, float)):
        h = _cast(V, Fk, o, d)
        if h is None:
            continue
        k, bc, q = h
        tri = Fk[k]
        n = (bc[:, None] * N[tri]).sum(0)
        n /= np.linalg.norm(n)
        sg = 1.0
        if n @ d > 0:
            n, sg = -n, -1.0
        s, t = _frames(n)
        R = np.stack([s, t, n], axis=1)
        Vb, Fb = wkit.superq(q + n * size[2] * 0.65, R, size, e=0.6, nu=nu, nv=nv)
        ids = wkit.append_piece(g, Vb, Fb, zone, trim=1.0)
        recs.append((ids, tri, bc, (Vb - q) @ R, sg))
    return recs


def button_channels(n, recs):
    """x_bf (face vertices), x_bb (barycentrics), x_bl (local s, t, n), x_bs
    (normal sign) for every vertex; -1 / 0 off the buttons."""
    bf = np.full((n, 3), -1, np.int64)
    bb = np.zeros((n, 3))
    bl = np.zeros((n, 3))
    bs = np.zeros(n)
    for ids, tri, bc, L, sg in recs:
        bf[ids] = tri
        bb[ids] = bc
        bl[ids] = L
        bs[ids] = sg
    return dict(x_bf=bf, x_bb=bb, x_bl=bl, x_bs=bs)


def seat_buttons(P, b, body):
    """Every button set back on the FITTED cloth at the point it was authored
    on, along the fitted normal there (its shape scaled by height)."""
    bf = b.get("x_bf")
    if bf is None or not (bf[:, 0] >= 0).any():
        return P
    k = bf[:, 0] >= 0
    N = base.vertex_normals(P, b["faces"])
    tri, bc = bf[k], b["x_bb"][k]
    q = (bc[:, :, None] * P[tri]).sum(1)
    n = (bc[:, :, None] * N[tri]).sum(1) * b["x_bs"][k][:, None]
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    s, t = _frames(n)
    L = b["x_bl"][k] * wkit.height_ratio(b, body)
    P = P.copy()
    P[k] = q + L[:, :1] * s + L[:, 1:2] * t + L[:, 2:] * n
    return P


def button_weights(W, g):
    """A button moves with the cloth point it sits on."""
    bf = g.get("x_bf")
    if bf is None:
        return W
    k = bf[:, 0] >= 0
    W = W.copy()
    W[k] = (g["x_bb"][k][:, :, None] * W[bf[k]]).sum(1)
    return W


def front_rays(y_top, y_bot, pitch, z0=1.0):
    """Rays straight back onto the centre front, evenly from y_top down to y_bot."""
    n = max(2, int((y_top - y_bot) / pitch) + 1)
    ys = np.linspace(y_top, y_bot, n)
    return np.c_[np.zeros(n), ys, np.full(n, z0)], np.tile([0.0, 0.0, -1.0], (n, 1))


def placket(V, body, y_top, y_bot, height=0.0035, half=0.013):
    """The carve of a raised placket down the centre front."""
    zc = body.joint("spine_mid")[2]
    front = base.smoothstep(zc + 0.02, zc + 0.08, V[:, 2])
    inside = base.smoothstep(y_bot - 0.01, y_bot + 0.01, V[:, 1]) * base.smoothstep(y_top + 0.03, y_top, V[:, 1])
    return height * np.exp(-(V[:, 0] / half) ** 2) * front * inside


ROWS_T, COLS_T = 11, 7


def tippet(m, body, side, drop=0.0, end_y=None, width=0.026, ease=0.012):
    """A long narrow tippet hanging from the back of the elbow: round the back
    of the elbow at its top (an over-sleeve's edge), narrowing to a strip
    2 x `width` wide that ends in a rounded tip at end_y (default: the knee).
    Authored hanging in the arms-down pose and carried back to the rest pose
    rigidly with the upper arm, exactly as gown._hanging_sleeve -- and it
    returns that function's records, so gown._place_sleeves and gown.weights
    handle it. `drop`: how far below the elbow joint it starts."""
    sgn = 1.0 if side == "L" else -1.0
    ua, fa = body.J[f"upperarm.{side}"], body.J[f"forearm.{side}"]
    Wp = wkit.posed_worlds(body, wkit.pose_table("arms_down"))
    M = body.worlds[ua] @ np.linalg.inv(Wp[ua])
    S, E = Wp[ua][:3, 3], Wp[fa][:3, 3]
    a = (E - S) / np.linalg.norm(E - S)
    down = np.array([0.0, -1.0, 0.0])
    X = np.array([sgn, 0.0, 0.0])
    lat = X - (X @ down) * down
    back = np.array([0.0, 0.0, -1.0])
    r0 = gown.elbow_radius(body, side) + ease
    top = E + a * drop
    end_y = body.y_knee + 0.02 if end_y is None else end_y
    L = top[1] - end_y
    grid = np.zeros((ROWS_T, COLS_T, 3))
    axis = np.zeros((ROWS_T, COLS_T, 3))
    tt = np.zeros((ROWS_T, COLS_T))
    for i in range(ROWS_T):
        t = i / (ROWS_T - 1)
        k = base.smoothstep(0.0, 0.3, t)
        r = r0 + (0.05 - r0) * k
        w = (1.75 * r0) * (1 - k) + width * k
        w *= np.sqrt(np.clip(1 - (np.clip(t - 0.82, 0, None) / 0.18) ** 2, 0.04, 1))
        phim = w / r
        c = top + a * (L * t * 0.2) + down * (L * t * 0.8) + back * (0.012 * t)
        for j in range(COLS_T):
            ph = -phim + 2 * phim * j / (COLS_T - 1)
            grid[i, j] = c + back * (np.cos(ph) * r) + lat * (np.sin(ph) * r * 0.9)
            axis[i, j] = c
            tt[i, j] = t
    P = wkit.xform(M, grid.reshape(-1, 3))
    Ax = wkit.xform(M, axis.reshape(-1, 3))
    ids = m.add(P, Z_EDGE)
    fs = len(m.F)
    m.faces(base.grid_faces(ids.reshape(ROWS_T, COLS_T)))
    fl = np.array(m.F[fs:])
    fn = np.cross(m.V[fl[:, 1]] - m.V[fl[:, 0]], m.V[fl[:, 2]] - m.V[fl[:, 0]])
    cen = m.V[fl].mean(axis=1)
    loc = np.searchsorted(ids, fl[:, 0])
    if ((cen - Ax[loc]) * fn).sum(1).mean() < 0:
        m.F[fs:] = [(x, z, y) for x, y, z in m.F[fs:]]
    loop = [l for l in base.boundary_loops(np.array(m.F)) if np.isin(l, ids).all()][0]
    n0 = len(m.V)
    e, n = tailor.edge_directions(m.V, np.array(m.F), loop)
    tailor.lip(m, loop, e, n, Z_EDGE, roll=0.005, depth=0.011)
    rim = np.arange(n0, len(m.V))
    src_loc = np.searchsorted(ids, m.rim_src[rim])
    return np.r_[ids, rim], np.vstack([Ax, Ax[src_loc]]), sgn, np.r_[tt.ravel(), tt.ravel()[src_loc]]


def sleeve_channels(n, sleeves):
    """gown.py's per-vertex sleeve records (x_axis, x_side, x_t) for n vertices."""
    x_axis = np.full((n, 3), np.nan)
    x_side = np.zeros(n)
    x_t = np.zeros(n)
    for ids, Ax, sgn, tt in sleeves:
        x_axis[ids] = Ax
        x_side[ids] = sgn
        x_t[ids] = tt
    return dict(x_axis=x_axis, x_side=x_side, x_t=x_t)


def loop_y(m, loop):
    return float(m.V[loop][:, 1].min())


def front_y(V, loop, top=True, half=0.03):
    """The height of an opening at the centre front (its lowest point there
    for a neckline, its highest for a hem)."""
    P = V[loop]
    k = (np.abs(P[:, 0]) < half) & (P[:, 2] > np.median(P[:, 2]))
    if not k.any():
        k = np.abs(P[:, 0]) < 2 * half
    return float(P[k, 1].min() if top else P[k, 1].max())


# ---------------------------------------------------------------------------
# the gown
# ---------------------------------------------------------------------------
def author(body, params):
    kind = params.get("neckline", "round")
    sleeve = params.get("sleeve", "tight")
    hip_y = body.joint("hips")[1] + 0.01
    y_waist = body.joint("spine_mid")[1] - 0.01

    def ease(V, A):
        torso = 0.0105 - 0.0025 * np.exp(-((V[:, 1] - y_waist) / 0.05) ** 2)
        return np.where(A["arm"] > 0.5, 0.0085, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=neckline(body, kind), smooth_iters=10,
                              wrist_margin=0.02)
    F = lambda: np.array(m.F)
    nb = len(m.V)
    y_neck = front_y(m.V, loops["neck"])
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.014, proud=0.0035, roll=0.004, depth=0.010)
    for side in ("L", "R"):
        e, n = tailor.edge_directions(m.V, F(), loops[f"arm_{side}"])
        tailor.edge_band(m, loops[f"arm_{side}"], e, n, Z_CUFF, width=0.02, proud=0.004, roll=0.004, depth=0.010)
    flare = lambda th: 15.0 + 4.5 * (1 - np.cos(th)) / 2
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=0.016 + HEM_BAND, flare_deg=flare, n_rows=9, ease=0.035,
                           flute_amp=0.055, obstacles=cut.skirt_obstacles(body, loop_y(m, loops["hip"])), cols=True,
                           pleats=dict(n=12, seed=cut.seed_of(ID, "skirt"), sharp=0.55))
    y_hem = front_y(m.V, hem, top=False)
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.0045, roll=0.005, depth=0.016)
    sleeves = []
    if sleeve == "tippet":
        for side in ("L", "R"):
            sleeves.append(tippet(m, body, side))
    g = wkit.channels(m.arrays())
    V = g["V"]
    # carved relief: the cuffs, the placket, (tippet) the over-sleeve's band at the elbow
    arm = A["arm"][:nb] > 0.5
    wd = wkit.wrist_distance(body, V[:nb])
    g["carve"][:nb] = 0.006 * base.smoothstep(0.058, 0.048, wd) * arm
    g["carve"][:len(V)] += placket(V, body, y_neck - 0.01, y_hem) * (g["zone"] != Z_EDGE)
    if sleeve == "tippet":
        p = V[:nb].copy()
        p[:, 0] = np.abs(p[:, 0])
        de = np.linalg.norm(p - body.joint("forearm.L"), axis=1)
        g["carve"][:nb] += 0.007 * base.smoothstep(0.05, 0.035, de) * arm
    # the buttons: from just under the neckline to just above the hem band
    o, d = front_rays(y_neck - 0.024, y_hem + 0.03, 0.036)
    ok = np.isin(g["zone"], (Z_BODICE, Z_SKIRT, Z_HEM))[np.asarray(g["F"])].all(axis=1)
    recs = button_row(g, o, d, (0.0068, 0.0068, 0.0048), BUTTON_ZONE, face_ok=ok)
    nv = len(g["V"])
    g.update(button_channels(nv, recs))
    g.update(sleeve_channels(nv, sleeves))
    skirt_buttons(g, recs)
    return g


# a button on the bodice is NOT bodice zone: fit.hang builds the bodice's
# envelope as a per-bin maximum of its own vertices, and a knob standing 7 mm
# proud would push the whole front out with it. Z_NECK binds as the bodice.
BUTTON_ZONE = Z_NECK


def skirt_buttons(g, recs):
    """A button on the skirt binds as the skirt does (hang1, skirt weights)."""
    for ids, tri, bc, L, sg in recs:
        if np.isin(g["zone"][tri], (Z_SKIRT, Z_HEM)).any():
            g["zone"][ids] = Z_SKIRT


def weights(W_bound, g, neutral):
    return button_weights(gown.weights(W_bound, g, neutral), g)


def fit_over(P, b, body, lower):
    P = wkit.finish(P, b, body, lower)
    if (b["x_side"] != 0).any():
        P = gown._place_sleeves(P, b, body)
    P = seat_buttons(P, b, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
