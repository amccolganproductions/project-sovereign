"""hair:half_up -- the maiden's way: the hair over the brow and the crown drawn
back off the face (no fringe; the mass thin and smooth over the top, its edge
at the hairline and down over the ears) into a small wound knot at the back of
the crown, and the rest falling loose down the back -- long_loose's own mass
(longkit.long_grid) with no hanks over the shoulders: the back panel takes
every column from behind the ears.

Params: `len` shoulder | long (default) | waist (shoulder: to the shoulder
blades, as long); `tex` straight | wavy (S-curved grooves; curly hair is cut
as wavy, a known limit); `on` -- wardrobe pieces the fall lies ON (head_plan.
HAIR_ON); `under: "hat"` -> cut at a brimmed hat's band."""
import numpy as np

from . import tailor, hairmass as hm, longkit, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, HEAD, NECK, TORSO

ID = "hair:half_up"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        Z_BACK: ("surface", (TORSO, NECK, HEAD))}

# the drawn-back edge, h by |azimuth|: the hairline over the brow and the temples, then down in
# front of the ear and over it (the ear is at ~100 degrees, h .30-.57), where the fall begins
FACE = [(0, 0.80), (24, 0.79), (40, 0.75), (56, 0.64), (68, 0.53), (80, 0.44), (92, 0.36), (100, 0.30)]
SIDES = 100.0          # from here round the back, every column falls into the back panel
KNOT = (180.0, 0.74)   # the knot: azimuth, h (the back of the crown)


def thick(h, a):
    """Drawn back: thin and smooth over the top and the brow, the full mass low at the back."""
    back = hk.smoothstep(0.2, -0.6, np.cos(a))
    return 0.010 + 0.004 * hk.smoothstep(0.75, 0.35, h) + 0.005 * back * hk.smoothstep(0.6, 0.3, h)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (2026-11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    kind = "waist" if params.get("len") == "waist" else "long"
    tex = "wavy" if params.get("tex") in ("wavy", "curly") else "straight"
    cpl, groove = 4, 0.011
    D = longkit.long_grid(body, kind, n_locks=10, cpl=cpl, groove=groove, on=params.get("on"),
                          thick_fn=thick, face_line=FACE, front=(SIDES, SIDES), back0=SIDES)
    longkit.carve_long(D, cpl, groove, tex, wave=(0.12, 0.17))
    head = D["head"]

    def zone_fn(P):
        y = P[:, 1]
        return np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    m = tailor.Mesh()
    longkit.mesh_long(m, D, zone_fn)
    longkit.curl_edges(m, head)
    fall = m.arrays()
    # the small knot at the back of the crown, resting on the mass (the skin lifted by its
    # thickness there)
    a, h = np.radians(KNOT[0]), KNOT[1]
    t = float(thick(np.array([h]), a)[0])
    p, nn = plaitkit.skull_point(head, a, h, t)
    near = head.S + head.SN * (thick(head.h(head.S[:, 1]), a) + 0.002)[:, None]
    near = near[np.linalg.norm(near - p, axis=1) < 0.09]
    k = tailor.Mesh()
    plaitkit.knot(k, head, p, nn, 0.021, 0.0115, lean=(0.0, 0.25, 0.0), near=near, dome_h=0.014,
                  second=0.5, n_lobes=8)
    return hm.merge(fall, k.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=10)
