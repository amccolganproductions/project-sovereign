"""hair:rolled_bob -- the fourteenth-century man's bob (and a woman's or
girl's hair cut to the collar): one carved mass combed down from the crown, a
short blunt fringe on the brow, hanging past the ears to the jaw and the
collar, every lock ending in a blunt point and the ends rolled under.

Params:
  `len`   "collar" (default) | "shoulder": the sides lie on the shoulders and
          the back falls past them;
  `tex`   "straight" (long flat planes) | "wavy" (S-curved locks) | "curly"
          (a cloud of spiral ringlets round a swept crown, curlkit);
  `under: "coif"` -> only what shows below a coif: on the ship bake the bob's
          own carved mass with what the coif covers left out (the fringe on
          the brow, the hair by the cheeks, the ends at the nape); on the
          September egg the old nape shell."""
import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, HEAD, NECK, TORSO

ID = "hair:rolled_bob"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        hk.Z_BACK: ("surface", (HEAD, NECK, TORSO))}

# where each column ends, h by |azimuth|: the fringe on the brow, down the
# side of the face, the jaw, the nape
LENGTH = [(0, 0.645), (24, 0.645), (38, 0.60), (48, 0.44), (56, 0.24), (64, 0.08), (80, -0.01),
          (110, -0.04), (150, -0.09), (180, -0.11)]


def length(head, alphas, kind="collar"):
    if kind == "shoulder":
        # the bob a hand longer: past the jaw at the sides, ending just above
        # the shoulders (a column that reached them tented out over them like
        # a hood), down past the collar at the back
        return head.y(hk.knots(alphas, [(0, 0.645), (24, 0.645), (38, 0.60), (48, 0.40),
                                        (56, 0.16), (64, -0.02), (80, -0.10), (110, -0.13),
                                        (150, -0.20), (180, -0.24)]))
    return head.y(hk.knots(alphas, LENGTH))


def thick(h, a):
    front = np.cos(a) > 0.55
    t = 0.017 + 0.005 * hk.smoothstep(0.75, 0.3, h)
    return np.where(front, t - 0.005 * hk.smoothstep(0.85, 0.66, h), t)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (2026-11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    if params.get("under") == "coif":
        kind = params.get("len", "collar")
        if hk.ship_head() is not None:
            # the bob's own carved mass, thin under the coif, its fringe, the
            # hair by the cheeks and the ends at the nape showing below it
            return hm.fall_under_coif(body, length=lambda hd, al: length(hd, al, kind), thick=thick,
                                      n_locks=14, n_rows=18 if kind == "shoulder" else 14,
                                      clear=0.013, tips=0.008, front_spare=(34.0, 60.0),
                                      tuck=0.7 if kind == "shoulder" else 0.45)
        return hairkit.nape_author(body, {}, lambda hd, al: length(hd, al, kind),
                                   thick=0.006, curl_r=0.009, fringe=True)
    kind = params.get("len", "collar")
    tex = params.get("tex", "straight")
    land = None          # (landing on the shoulders tented the hair like a hood)
    kw, locks = {}, 14
    if tex == "curly":
        # a cloud of spiral ringlets on a plain base (curlkit). (The knob
        # field displaced on the grid read as a melted mass; knobkit's even
        # lattice of knobs read as a barrister's wig -- user, 2026-11-11.)
        from . import curlkit
        return curlkit.bob_curly(body, lambda hd, al: length(hd, al, kind), thick, kind)
    return hm.fall_mass(body, length=lambda hd, al: length(hd, al, kind), thick=thick,
                        n_locks=locks, cpl=4, n_rows=18 if kind == "shoulder" else 14,
                        groove=0.011, tex=tex, clear=0.013, land=land, tips=0.016,
                        tuck=0.7 if kind == "shoulder" else 0.45,
                        front_spare=(34.0, 60.0), curl=(0.008, 0.014), wave=(0.25, 0.10),
                        start=0.035, ramp=0.06, **kw)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
