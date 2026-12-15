"""hair:plait -- the hair parted in the middle, drawn back smooth into one
thick plait hanging down the middle of the back, carved as a chain of
alternating slanted lobes with a tied tuft at its end.
Params: `ribbon` -- a ribbon plaited in (TRIM, extras.trim_hex)."""
from . import tailor, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "hair:plait"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}
R0, R1 = 0.017, 0.011


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (bug batch 11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    capm = plaitkit.cap(body)
    head = hk.Head(body)
    y_end = head.y_shoulder - 0.55 * (head.y_shoulder - head.y_hip)
    # from the occiput, over the cap and the nape (plaitkit.back_path; user 11-15: "the point of
    # connection ... still isn't connected to the head")
    path, out, y_scalp = plaitkit.back_path(head, R0, y_end)
    m = tailor.Mesh()
    n = max(8, int(round(hk.arc(path)[-1] / (1.55 * R0))))
    hm.plait(m, path, out, R0, R1, n, zone=Z_BACK, ribbon=bool(params.get("ribbon")), scalp_above=y_scalp)
    return hm.merge(capm, m.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return plaitkit.root_weights(W, g, neutral, Z_BACK, iters=6)
