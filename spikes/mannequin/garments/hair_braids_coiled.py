"""hair:braids_coiled -- a woman's hair parted in the middle and drawn back
smooth into a carved cap, plaited, and each plait coiled round over the ear:
two flat coils, one each side (usually under a veil, which hides them; the
barbette leaves the coils showing at the temples). Each coil is a ring of
plait lobes round a domed centre.

Params: `coils_only: True` -> just the two coils (what shows under a
barbette and fillet)."""
import numpy as np

from . import tailor, hairkit, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:braids_coiled"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,))}

COIL_AT = (100.0, 0.44)      # azimuth (deg), h: over the ear
COIL_REST = 0.003            # the coil's back off the head and the ear it covers


def coil(m, head, side):
    a = np.radians(COIL_AT[0]) * side
    psi = np.radians(np.linspace(60, 150, 60))
    P, n = head.raycast(head.ray(np.full(len(psi), a), psi))
    k = int(np.argmin(np.abs(head.h(P[:, 1]) - COIL_AT[1])))
    p, nn = P[k], n[k]
    # lean the coil's face a little forward and down, as it sits on a head;
    # stand it clear of the ear it covers
    ax = nn + np.array([0.0, -0.1, 0.12])
    ax /= np.linalg.norm(ax)
    R1, r1 = 0.024, 0.0105
    c = p + ax * (0.016 + 0.6 * r1)
    # the outer ring: plait lobes round a circle
    t1 = np.cross(ax, [0.0, 1.0, 0.0])
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(ax, t1)
    u = np.linspace(0, 2 * np.pi, 41)
    # ... resting ON the side of the head (bug batch 11-15, "some hair is not connected to the
    # head": the stand-off above left every coil 2.4 cm clear of the head and the ear, a gap
    # seen from the front): drawn in along its axis until the coil's back is COIL_REST off them
    near = head.S[np.linalg.norm(head.S - p, axis=1) < 0.09]
    rad = np.cos(u)[:, None] * t1 + np.sin(u)[:, None] * t2
    # ... and bent to the head (user 11-15, "the buns on the ears are still floating"): a flat
    # coil on a round head touched it at one point and its rim stood ~1.3 cm off. Each point of the
    # ring is drawn in along the axis on its own until the lobe there lies COIL_REST off the head
    # (or the ear it covers). A lobe (hairmass.plait: a half-ovoid, open behind) reaches only
    # ~0.2 r behind its path and ~0.9 r across it -- its footprint below; measuring a full tube
    # round the path, as before, left every lobe ~0.8 r further off than COIL_REST.
    across = np.array([-0.9, -0.45, 0.0, 0.45, 0.9]) * r1
    behind = -0.2 * r1

    def rest_gap(P, R):
        """Per ring point P (n,3), radial dir R: the lobe footprint's least distance to the head."""
        F = P[:, None] + across[None, :, None] * R[:, None] + behind * ax
        return np.linalg.norm(F.reshape(-1, 3)[:, None] - near[None], axis=2).min(1).reshape(len(P), -1).min(1)

    ring = c + R1 * rad
    for _ in range(4):
        t = rest_gap(ring, rad) - COIL_REST
        # smoothed round the ring (one coil, not a lobe each), never drawn into the head
        for _ in range(3):
            t = np.minimum(t, 0.5 * t + 0.25 * (np.roll(t, 1) + np.roll(t, -1)))
        ring = ring - ax * t[:, None]
    ring[-1] = ring[0]
    # the domed centre: its rim drawn in to rest on the head likewise
    Rd = R1 - 0.6 * r1
    disc = c + Rd * rad[:-1]
    cd = c - ax * (np.linalg.norm(disc[:, None] - near[None], axis=2).min() - COIL_REST)
    hm.plait(m, ring, np.repeat(ax[None], len(ring), 0), r1, r1, 9, zone=Z_SCALP, tuft=False)
    # ... its top where it stood before, just proud of the ring's own (mean) plane, wherever the
    # ear held its base
    lift = float(np.mean((ring - cd) @ ax))
    hairkit.dome(m, cd + ax * 0.002, ax, Rd, max(0.004, 0.011 + lift), nu=10, nv=3)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (bug batch 11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    head = hk.Head(body)
    m = tailor.Mesh()
    for side in (1, -1):
        coil(m, head, side)
    coils = m.arrays()
    if params.get("coils_only"):
        return coils
    return hm.merge(plaitkit.cap(body), coils)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
