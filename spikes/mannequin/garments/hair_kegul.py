"""hair:kegul -- the Mongol man's way, as Carpini and Rubruck saw it (1240s-50s):
the CROWN shaven bare (like a cleric's, but wider), a small forelock left
growing at the brow and falling toward the eyebrows, and the hair of the sides
and the back grown long, parted down the back and plaited into two braids,
each looped up and tied behind its ear. Carved as a ring of hair round the
shaven crown (a tonsure's top, cut low), the forelock as a short lock of its
own, and each braid as a hanging loop of plait lobes.
Params: `len` shoulder (default: the loops to the jaw) | long | waist (the
loops hang a little longer -- tied up, never onto the shoulders);
`under: "hat"` -> cut at a brimmed hat's band (the kam's hat: the loops and
the hair below the band show)."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit, lockkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, HEAD, NECK

ID = "hair:kegul"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
FAITHS = ("rel_tengri",)
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK))}
SPAN = (64.0, 296.0)               # the ring runs round the back from temple to temple
TOP = [(64, 0.66), (80, 0.74), (100, 0.79), (140, 0.84), (180, 0.86)]     # the shaven crown's edge
LINE = [(64, 0.56), (76, 0.47), (88, 0.50), (100, 0.56), (112, 0.50), (124, 0.37), (140, 0.25),
        (160, 0.17), (180, 0.15)]
# the forelock: one short tapering lock lying down the brow's midline to the eyebrows, (h) from
# the shaven crown's front edge (a patch of hug mass there read as a dark blot on the forehead)
FORE = (0.84, 0.77, 0.69, 0.61)
FORE_W, FORE_D = 0.034, 0.011
R = 0.0105                         # a braid lobe's radius
# a loop: (azimuth deg, height): down behind the ear from its root, round, and back up to be tied
ROOT = (118.0, 0.47)
BACK_LEG, FRONT_LEG, TIE_H = 129.0, 108.0, 0.40
# (the loops are TIED UP: even waist-long hair keeps them above the shoulders -- a loop hung to
# the shoulder top lay out over it, standing off the neck like a handle)
BOTTOM_H = {"shoulder": 0.10, "long": 0.04, "waist": -0.03}
NECK_R = 0.115                     # what a loop lies on: the head and neck within this of the axis


def loop(head, side, h_bot, obs):
    """One braid's loop: control (azimuth, h) points -> a path lying on what is under it."""
    ctrl = [ROOT, (BACK_LEG - 4.0, ROOT[1] - 0.10)]
    hs = np.linspace(ROOT[1] - 0.18, h_bot + 0.06, 4)
    ctrl += [(BACK_LEG, h) for h in hs]
    mid = 0.5 * (BACK_LEG + FRONT_LEG)
    ctrl += [(BACK_LEG - 3.0, h_bot + 0.015), (mid, h_bot), (FRONT_LEG + 3.0, h_bot + 0.015)]
    ctrl += [(FRONT_LEG, h) for h in hs[::-1]]
    ctrl += [(FRONT_LEG, TIE_H)]
    pts = []
    for a_deg, h in ctrl:
        a = side * np.radians(a_deg)
        y = float(head.y(h))
        ob = head.wedge(obs, a, 6.0)
        q = ob[np.abs(ob[:, 1] - y) < 0.008, 0]
        r = (q.max() if len(q) else 0.07) + 0.75 * R
        pts.append(head.from_ry([[r, y]], a)[0])
    path = hm.smooth_path(np.array(pts), 80)
    out = path - np.c_[np.full(len(path), head.axis[0]), path[:, 1], np.full(len(path), head.axis[1])]
    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)
    return path, out


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]), press=0.004)
    head = hk.Head(body)
    ring = hm.hug_mass(body, line=hm.line_fn(LINE), top=hm.line_fn(TOP), span=SPAN,
                       thick=lambda h, a: 0.010 + 0.002 * hk.smoothstep(0.4, 0.7, h),
                       n_locks=16, cpl=4, n_rows=8, groove=plaitkit.CAP_GROOVE, curl=(0.0045, 0.007),
                       start=0.0, ramp=0.015, locks=0.006, lock_widths=(0.02, 0.04))
    fp = np.array([lockkit.cap_point(head, 0.0, h, 0.35 * FORE_D)[0] for h in FORE])
    fm = tailor.Mesh()
    lockkit.lock(fm, hm.smooth_path(fp, 16), np.tile(lockkit.cap_point(head, 0.0, 0.72, 0.0)[1], (16, 1)),
                 FORE_W, FORE_D, Z_SCALP, tip=0.4, n=16)
    fore = fm.arrays()
    h_bot = BOTTOM_H.get(params.get("len", "shoulder"), BOTTOM_H["shoulder"])
    # the head and the neck it lies on (never the shoulders or the A-pose arms), and the collar
    S, SN = head.no_arms()
    y_min = head.y(h_bot) - 0.05
    obs = np.vstack([(S + SN * 0.004)[S[:, 1] > y_min], hm.surface_samples_under(body, y_min, lift=0.010)])
    obs = obs[np.hypot(obs[:, 0] - head.axis[0], obs[:, 2] - head.axis[1]) < NECK_R]
    m = tailor.Mesh()
    for side in (1, -1):
        path, out = loop(head, side, h_bot, obs)
        n = max(10, int(round(hk.arc(path)[-1] / (1.55 * R))))
        hm.plait(m, path, out, R, 0.9 * R, n, zone=Z_FALL, tuft=False, scalp_above=head.y_chin - 0.02)
    return hm.merge(ring, fore, m.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=6)
