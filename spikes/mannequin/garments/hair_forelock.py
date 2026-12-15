"""hair:forelock -- the Slavic warrior's way (the oseledets Leo the Deacon saw on
Sviatoslav in 971): the head shaven bare but for ONE long lock left growing
from the crown, falling to one side -- over the left temple, behind the ear,
and on down the nape and the back as far as the hair is long. Carved as a small
rooted tuft on the crown and one heavy tapering lock lying on the skull, then
hanging beside the spine.
Params: `len` collar (to the nape) | shoulder (to the top of the back) |
long (default: to the shoulder blades) | waist; `tex` straight |
wavy | curly; `on` -- wardrobe pieces it lies ON (head_plan.HAIR_ON);
`under: "hat"` -> cut at a brimmed hat's band (the lock shows below it).
Under a hood thrown back head_plan builds it to the collar (the rest is under the hood)."""
import numpy as np

from . import tailor, hairmass as hm, lockkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, HEAD, NECK, TORSO

ID = "hair:forelock"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
FAITHS = ("rel_slavic",)
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        Z_BACK: ("surface", (TORSO, NECK, HEAD))}
ROOT = [(0, 0.935), (180, 0.935)]   # the tuft on the crown (h), round the top of the head
SIDE = 1.0                          # the figure's left
WIDTH, DEPTH = 0.030, 0.016
# down the skull from the crown: (azimuth deg, h), over the temple and behind the ear
OVER = [(40.0, 0.93), (78.0, 0.80), (100.0, 0.66), (112.0, 0.52), (120.0, 0.39), (136.0, 0.26),
        (152.0, 0.15)]
# ... and from there down the back of the neck and the back, beside the spine (hung from behind
# the ear in the half-plane there, it lay out over the shoulder top like a handle)
X_BACK = 0.04


def ends(head, kind):
    if kind == "collar":
        return head.y_chin - 0.01
    if kind == "shoulder":
        return head.y_shoulder + 0.01
    if kind == "waist":
        return head.y_hip + 0.12
    return head.y_shoulder - 0.30 * (head.y_shoulder - head.y_hip)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the lock's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]), press=0.004)
    head = hk.Head(body)
    kind = params.get("len", "long")
    tuft = hm.hug_mass(body, line=hm.line_fn(ROOT), thick=lambda h, a: 0.009 + 0 * h, n_locks=6, cpl=3,
                       n_rows=4, groove=0.003, curl=(0.003, 0.005), start=0.0, ramp=0.01, locks=0.004,
                       lock_widths=(0.015, 0.03))
    lift = 0.30 * DEPTH
    pts = [lockkit.cap_point(head, 0.0, 0.985, lift)[0]]
    pts += [lockkit.cap_point(head, SIDE * np.radians(a), h, lift)[0] for a, h in OVER]
    y_end = ends(head, kind)
    obs = lockkit.obstacles(head, body, y_end - 0.05)
    if params.get("on"):
        from .coverkit import worn_points
        obs = np.vstack([obs, worn_points(body, params["on"], lift=0.010)])
    hang, _ = lockkit.slab_path(head, obs, pts[-1], SIDE * X_BACK, y_end, DEPTH, -1, slope=0.9, n=24,
                                settle=0.06)
    path = hm.smooth_path(np.vstack([pts, hang[1:]]), 48)
    # out of the skull while on it, then out from the axis
    d = path - head.C
    _, nn = head.raycast(d / np.linalg.norm(d, axis=1, keepdims=True))
    rad = path - np.c_[np.full(len(path), head.axis[0]), path[:, 1], np.full(len(path), head.axis[1])]
    rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-9)
    f = hk.smoothstep(head.y(0.40), head.y(0.25), path[:, 1])[:, None]
    out = (1 - f) * nn + f * rad
    m = tailor.Mesh()
    lockkit.lock(m, path, out, WIDTH, DEPTH, Z_BACK, params.get("tex", "straight"), tip=0.25, n=40)
    a = m.arrays()
    y = a["V"][:, 1]
    a["zone"] = np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    return hm.merge(tuft, a)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=10)
