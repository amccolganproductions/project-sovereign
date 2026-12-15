"""seax -- a single-edged broken-back seax in a horizontal sheath hung along the
belt at the front (Lane B, the wardrobe; slot belt, LAYER 2.6).

Bold carved silhouette (~30 cm overall, horizontal across the front of the
belt): a folded leather sheath (dyed leather) slung from two belt loops, whose
lower profile steps down below the handle like a single-edged knife, widens to
a sharp angular broken-back peak two-thirds along, and clips steeply up to the
point on the wearer's left; and a carved bolster, barrelled grip and boat-
shaped pommel cap projecting toward the wearer's right hand (painted
extras.trim_hex).

Per soul (fit_over): hung on the fitted belt at the front (or at the natural
waist when no belt is worn, ignoring any hanging belt tongue), scaled by
height, and cleared forward of the belly and belt tongue. Skin: the pelvis
only -- rigid with the waist/hips.
"""
import numpy as np

from . import tune, wkit
from .base import TORSO, Z_BODICE

ID = "seax"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,))}
HOOK_WEIGHTS = False

THETA = 0.35          # front of belt (slightly left so hilt reaches across front for right-hand draw, clear of pouch)


def params_for(layer):
    return {}


def _belt_anchor(lower, body, b, theta):
    s = wkit.height_ratio(b, body)
    y_waist = tune.cinch_y(body.joint("hips")[1] + 0.075 * s, b, body)
    axis = np.array([0.0, body.joint("hips")[2]])
    belts = [p for p in lower
             if ((p["name"].endswith("belt") or p.get("extras", {}).get("slot") == "belt") and p.get("extras", {}).get("garment") != "baldric")
             and len(p["indices"])]
    for p in belts:
        V = p["positions"][np.unique(p["indices"])]
        d = V[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        dt = np.abs(np.angle(np.exp(1j * (th - theta))))
        k = dt < np.radians(10)
        if k.sum() >= 4:
            vk = V[k]
            band = vk[:, 1] >= vk[:, 1].max() - 0.055 * s
            vb = vk[band] if band.sum() >= 2 else vk
            db = vb[:, [0, 2]] - axis
            dtb = np.abs(np.angle(np.exp(1j * (np.arctan2(db[:, 0], db[:, 1]) - theta))))
            r = (np.linalg.norm(db, axis=1) * np.cos(dtb)).max()
            y = 0.5 * (vb[:, 1].min() + vb[:, 1].max())
            return np.array([axis[0] + r * np.sin(theta), y, axis[1] + r * np.cos(theta)]), True
    return wkit.belt_anchor(lower, body, theta, y_waist)


def _broken_back_sheath(origin, ex, ey, ez):
    """Closed 8-sided lofted leather sheath (19.5 cm long along +ex) with a
    level upper welt and a sharp single-edged broken-back lower profile."""
    # (sx from origin, y_top, y_bot, z_top_half, z_bot_half)
    stations = (
        (-0.045,  0.003, -0.041, 0.0115, 0.0065),   # sculpted mouth lip
        (-0.025,  0.001, -0.039, 0.0105, 0.0060),   # throat neck
        ( 0.030,  0.000, -0.044, 0.0100, 0.0058),   # mid blade
        ( 0.082,  0.000, -0.052, 0.0098, 0.0055),   # sharp broken-back peak (65%)
        ( 0.122, -0.001, -0.030, 0.0085, 0.0052),   # steep clipped back
        ( 0.150, -0.002, -0.014, 0.0060, 0.0048),   # chunky carved point (>= 9.6 mm thick)
    )
    k = len(stations)
    sides = 8
    pts = []
    centres = []
    for sx, yt, yb, zt, zb in stations:
        ym = 0.5 * (yt + yb)
        hh = 0.5 * (yt - yb)
        centres.append(origin + sx * ex + ym * ey)
        ring_yz = (
            (yt,              0.42 * zt),
            (ym + 0.35 * hh,  zt),
            (ym - 0.45 * hh,  0.82 * zb),
            (yb,              0.38 * zb),
            (yb,             -0.38 * zb),
            (ym - 0.45 * hh, -0.82 * zb),
            (ym + 0.35 * hh, -zt),
            (yt,             -0.42 * zt),
        )
        for py, pz in ring_yz:
            pts.append(origin + sx * ex + py * ey + pz * ez)
    pts.append(centres[0])
    pts.append(centres[-1])
    V = np.array(pts, float)
    rings = np.arange(k * sides).reshape(k, sides)
    c0, c1 = k * sides, k * sides + 1
    F = []
    f_cent = []
    for i in range(k - 1):
        ra, rb = rings[i], rings[i + 1]
        cm = 0.5 * (centres[i] + centres[i + 1])
        for j in range(sides):
            jj = (j + 1) % sides
            F += [(ra[j], rb[j], ra[jj]), (ra[jj], rb[j], rb[jj])]
            f_cent += [cm, cm]
    for j in range(sides):
        jj = (j + 1) % sides
        F.append((c0, rings[0][jj], rings[0][j]))
        f_cent.append(centres[0] + 0.01 * ex)
        F.append((c1, rings[-1][j], rings[-1][jj]))
        f_cent.append(centres[-1] - 0.01 * ex)
    F = np.array(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(axis=1)
    bad = ((cen - np.array(f_cent)) * fn).sum(1) < 0
    F[bad] = F[bad][:, [0, 2, 1]]
    return V, F


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = body.joint("hips")[1] + 0.075
    Sb = body.V[~body.region([wkit.ARM_JOINTS])]
    # Front waist radius across the span the horizontal seax crosses
    th_span = np.linspace(-0.25, 0.75, 7)
    r_span = wkit.wedge_radius(Sb, axis, th_span, np.full_like(th_span, y))
    r = float(np.nanmax(r_span)) + 0.024
    u = np.array([np.sin(THETA), 0.0, np.cos(THETA)])          # forward-out from front belt
    t_left = np.array([np.cos(THETA), 0.0, -np.sin(THETA)])    # across front toward wearer's left (+X)
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r

    # Horizontal blade axis: hilt on wearer's right (-ex), point on wearer's left (+ex), slight natural hang slant
    ex = t_left * 0.996 - yv * 0.087
    ex /= np.linalg.norm(ex)
    ez = u
    ey = np.cross(ez, ex)
    ey /= np.linalg.norm(ey)

    m = wkit.WMesh()
    a = m.add(A[None], Z_BODICE)[0]

    # Top of sheath hangs right below the belt band, proud enough to clear a buckle/tongue
    origin = A + ez * 0.024 - yv * 0.024

    # Sheath (dyed leather): 19.5 cm from s = -0.045 (mouth) to s = +0.150 (point)
    V, F = _broken_back_sheath(origin, ex, ey, ez)
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    # Two leather belt suspension straps looping from the sheath's top seam up over the belt
    R_strap = wkit.rot_cols(ex, ey, ez)
    for sx in (0.005, 0.090):
        sc = origin + sx * ex + 0.016 * ey - 0.008 * ez
        V, F = wkit.superq(sc, R_strap, (0.011, 0.024, 0.014), e=0.35, nu=6, nv=4)
        m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    # Hilt (trim, 10.5 cm from s = -0.045 to s = -0.150): aligned with upper sheath (single-edged step below)
    hilt_axis = origin - 0.014 * ey
    R_hilt = wkit.rot_cols(ey, -ex, ez)

    # Bolster collar at sheath mouth
    V, F = wkit.superq(hilt_axis - 0.050 * ex, R_hilt, (0.016, 0.006, 0.012), e=0.42, nu=8, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    # Barrelled wooden/horn grip
    s_g = np.array([0.054, 0.076, 0.098, 0.120, 0.136])
    grip_path = hilt_axis[None] - np.outer(s_g, ex)
    w_g = np.array([0.0125, 0.0140, 0.0142, 0.0132, 0.0148])
    h_g = np.array([0.0100, 0.0112, 0.0115, 0.0108, 0.0118])
    V, F, _ = wkit.tube(grip_path, ez, w_g, h_g, sides=8)
    F = wkit.orient_out(V, F, 0.5 * (grip_path[0] + grip_path[-1]))
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    # Norse boat-shaped pommel cap at butt end (s = -0.150; total length -0.150..+0.150 = 30.0 cm)
    V, F = wkit.superq(hilt_axis - 0.143 * ex, R_hilt, (0.018, 0.0075, 0.0135), e=0.42, nu=8, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    W = np.zeros_like(W_bound)
    W[:, neutral.J["hips"]] = 1.0
    return W


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = _belt_anchor(lower, body, b, THETA)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    axis = np.array([0.0, body.joint("hips")[2]])
    # Clear underlying cloth AND any hanging belt tongue/pendant below the belt band
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    low_belt = []
    for p in lower:
        if ((p["name"].endswith("belt") or p.get("extras", {}).get("slot") == "belt") and p.get("extras", {}).get("garment") != "baldric") and len(p["indices"]):
            vp = p["positions"][np.unique(p["indices"])]
            low_belt.append(vp[vp[:, 1] < A[1] - 0.024 * s])
    if low_belt:
        S = np.vstack([S] + low_belt)
    used = np.zeros(len(Q), bool)
    used[b["faces"].ravel()] = True
    low = used & (Q[:, 1] < A[1] - 0.018 * s)
    u = np.array([np.sin(THETA), 0.0, np.cos(THETA)])
    for _ in range(4):
        if not low.any():
            break
        dl = Q[low][:, [0, 2]] - axis
        th = np.arctan2(dl[:, 0], dl[:, 1])
        r = np.linalg.norm(dl, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Q[low, 1], half_w=np.radians(5), half_h=0.018)
        need = float(np.nan_to_num(rc + 0.008 - r, nan=-1.0).max())
        if need <= 0.0:
            break
        Q = Q + u * (need + 0.001)
    Q[:, 1] = np.maximum(Q[:, 1], 0.0)
    return Q
