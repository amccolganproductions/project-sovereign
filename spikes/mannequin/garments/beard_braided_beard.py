"""beard:braided_beard -- the northern braided beard: a full carved mass over
the jaw and chin (the cheekbones bare, a moustache over the upper lip), its
point gathered into one plait hanging from the chin onto the chest, tied at
the end. Params: tex; over="chaperon"|"cowl"; trim="coif"|"hood"."""
import numpy as np

from . import tailor, beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:braided_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
BOTTOM = [(0, -0.30), (10, -0.26), (22, -0.18), (40, -0.08)]
R0, R1 = 0.012, 0.008


def author(body, params):
    b, G = beardkit.beard(body, params, BOTTOM, 0.015, n_rows=12, groove=0.005,
                          tex=params.get("tex", "straight"), jut=0.006)
    head = hk.Head(body)
    # the plait leaves the beard's point (the middle column's last front row)
    j = G.shape[1] // 2
    p0 = G[-3, j] + np.array([0.0, 0.004, -0.004])
    obs = hm.surface_samples_under(body, head.y_chest - 0.3, lift=0.012)
    S = head.S[head.S[:, 1] < head.y_chin]
    obs = np.vstack([obs, S + head.SN[head.S[:, 1] < head.y_chin] * 0.012])
    sl = obs[np.abs(obs[:, 0]) < 0.012]
    pts = [p0]
    y_end = head.y_chest - 0.06
    for y in np.linspace(p0[1] - 0.03, y_end, 8):
        q = sl[np.abs(sl[:, 1] - y) < 0.008]
        z = (q[:, 2].max() if len(q) else pts[-1][2]) + 0.8 * R0
        pts.append(np.array([0.0, y, max(z, pts[-1][2] - 0.03)]))
    path = hm.smooth_path(np.array(pts), 40)
    m = tailor.Mesh()
    n = max(5, int(round(hk.arc(path)[-1] / (1.55 * R0))))
    hm.plait(m, path, np.array([0.0, 0.0, 1.0]), R0, R1, n, zone=Z_CHEST)
    return hm.merge(b, beardkit.moustache(body), m.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
