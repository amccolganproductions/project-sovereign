"""hair:face_plaits -- the English fashion of c. 1350-1390: the hair parted in
the middle and drawn down smooth (the carved cap, plaitkit.cap), plaited each
side, and each plait hanging VERTICALLY in front of the ear, framing the face,
its end looped back up and tucked in at the temple: on each side a loop of
plait, two columns of lobes from the temple to the jaw. (Not `plaits`, which
hang over the shoulders, nor `braids_coiled`, flat coils over the ears.)

Params: `len` shoulder | long (default) | waist -> the plaits' thickness and
how low the loop hangs; `ribbon` -- a ribbon plaited in (TRIM);
`under: "hat"` -> cut at a brimmed hat's band (hairmass.cut_under_hat)."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:face_plaits"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,))}

# (lobe radius, the loop's bottom h) by length: more hair, a thicker plait hanging a little lower
SIZE = {"shoulder": (0.0105, 0.24), "long": (0.0115, 0.20), "waist": (0.0125, 0.16)}
LEGS = (86.0, 100.0)    # |azimuth| of the loop's front and back columns (the ear is at ~100, h .30-.57;
                        # the barbette runs up the cheek to ~72: a front column at 83 lay over its edge)
H_TOP = (0.66, 0.60)    # where each column starts on the cap (the root) and tucks back in (the end)
CUT_BELOW = 0.035       # under a hat: lobes this far (m) and more below its band dropped too


def leg(head, az, h_top, h_bot, lift, n=14):
    """One column of the loop, top to bottom: on the cap / the side of the head, lifted by
    `lift`, then hanging PLUMB (never drawn in under the jaw, as a plait hangs)."""
    pts = []
    for h in np.linspace(h_top, h_bot, n):
        p, _ = plaitkit.skull_point(head, az, h, lift)
        pts.append(p)
    P = np.array(pts)
    ax_x = head.axis[0]
    # plumb: below its widest point a column never comes back in toward the head's axis
    s = np.sign(P[0, 0] - ax_x)
    w = np.maximum.accumulate(s * (P[:, 0] - ax_x))
    P[:, 0] = ax_x + s * w
    return P


def author(body, params):
    capm = plaitkit.cap(body)
    loops = plaits(body, params)
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait) -- the
        # loops' tops CUT_BELOW under it: a plait stands ~3 cm off the skull, further than the
        # barbette's fillet (2.3 cm), and its top lobes came out under the fillet's rim
        # (new_pieces_check table: 1-7 vertices outside it, up to 3.5 mm). The cap keeps the
        # hats' own cut (a deeper one bared the scalp under the fillet, bug 20261115-000456).
        band = hm.hat_band(params["edge"])
        return hm.merge(hm.cut_under_hat(capm, body, band), hm.cut_under_hat(loops, body, band, below=CUT_BELOW))
    return hm.merge(capm, loops)


def plaits(body, params):
    """The two loops of plait, one each side, as one piece."""
    head = hk.Head(body)
    r, h_bot = SIZE.get(params.get("len", "long"), SIZE["long"])
    lift = plaitkit.root_lift(r) + 0.004       # (seated half in the cap above, clear of the ear below)
    pieces = []
    for side in (1, -1):
        back = leg(head, side * np.radians(LEGS[1]), H_TOP[0], h_bot, lift + 0.003)
        front = leg(head, side * np.radians(LEGS[0]), H_TOP[1], h_bot, lift)
        # down the back column (from the root on the cap above the ear), round the bottom and up
        # the front column to tuck in at the temple
        turn = 0.5 * (back[-1] + front[-1]) + np.array([0.0, -0.9 * r, 0.0])
        path = hm.smooth_path(np.vstack([back, turn[None], front[::-1]]), 120)
        d = path - head.C
        _, nn = head.raycast(d / np.linalg.norm(d, axis=1, keepdims=True))
        # out from the head, level (a plumb column faces sideways, not up at the sky)
        out = nn.copy()
        out[:, 1] *= 0.3
        m = tailor.Mesh()
        n = max(10, int(round(hk.arc(path)[-1] / (1.55 * r))))
        hm.plait(m, path, out, r, 0.9 * r, n, zone=Z_SCALP, tuft=False, ribbon=bool(params.get("ribbon")))
        pieces.append(m.arrays())
    return hm.merge(*pieces)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
