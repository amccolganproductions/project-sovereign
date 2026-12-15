"""hair:plaits -- the hair parted in the middle and drawn back into two
plaits, one from behind each ear, brought forward over the shoulders to lie
on the chest (the northern fashion), carved as chains of slanted lobes with a
tied tuft at each end. Params: `ribbon` -- a ribbon plaited in (TRIM)."""
from . import tailor, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_CHEST, HEAD, NECK, TORSO

ID = "hair:plaits"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_CHEST: ("surface", (TORSO, NECK, HEAD))}
R0, R1 = 0.014, 0.010


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (bug batch 11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    capm = plaitkit.cap(body)
    head = hk.Head(body)
    y_end = head.y_chest - 0.12
    pieces = [capm]
    for side in (1, -1):
        # from the cap behind the ear (plaitkit.front_path; user 11-15, the plait not connected)
        path, out, y_scalp = plaitkit.front_path(head, side, R0, y_end)
        m = tailor.Mesh()
        n = max(8, int(round(hk.arc(path)[-1] / (1.55 * R0))))
        hm.plait(m, path, out, R0, R1, n, zone=Z_CHEST, ribbon=bool(params.get("ribbon")),
                 scalp_above=y_scalp)
        pieces.append(m.arrays())
    return hm.merge(*pieces)


fit_over = hm.refit


def weights(W, g, neutral):
    return plaitkit.root_weights(W, g, neutral, Z_CHEST, iters=6)
