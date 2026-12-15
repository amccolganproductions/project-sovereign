"""hair:shorn -- hair cut close to the skull: a carved crop (12 mm over the
crown, 7.5 at the nape and sideburns) with a crisp hairline round the
forehead, a short sideburn, over the ear and down to the nape; no locks (it
is too short to have any; its small tight cuts are carve.py's, laid the way hair grows), and
a square step at the hairline. (The no-hair alternative, for the user to
choose between: wear no hair piece at all.)
`balding: True` -> the horseshoe fringe round the sides and back, bare pate."""
from . import hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:shorn"
SLOT = "hair"
LAYER = 2.5            # head items: over every body garment, under nothing (see headkit)
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BALD_TOP = [(60, 0.50), (80, 0.62), (100, 0.68), (140, 0.72), (180, 0.73)]


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (bug batch 11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    if params.get("balding"):
        return hm.hug_mass(body, line=hm.line_fn(hm.HAIRLINE), top=hm.line_fn(BALD_TOP),
                           span=(62.0, 298.0), thick=lambda h, a: 0.006 + 0 * h, n_locks=20, cpl=2,
                           n_rows=5, groove=0.0, curl=(0.003, 0.004), locks=0.006, lock_widths=(0.02, 0.04))
    # (user, 2026-11-11: the 5 mm cap "too close to his head with no volume":
    # a crop with a few millimetres of body over the crown, thinning to the
    # nape and sideburns, a SQUARE step at the hairline instead of an edge
    # rolled back to the skin. (Its fine chisel strokes radiating from the crown are gone, user
    # 11-15: long grooves from crown to hairline read as "long style hair"; garments/carve.py now
    # cuts it in small tight chips that follow how hair grows.))
    return hm.hug_mass(body, line=hm.line_fn(hm.HAIRLINE),
                       thick=lambda h, a: 0.012 - 0.0045 * hk.smoothstep(0.72, 0.30, h),
                       n_locks=22, cpl=2, n_rows=10, groove=0.0, flat=0.40, start=0.012,
                       ramp=0.03, curl=(0.0012, 0.007), locks=0.007, lock_widths=(0.02, 0.04))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
