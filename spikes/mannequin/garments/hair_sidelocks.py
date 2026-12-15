"""hair:sidelocks -- the Jewish man's way (Leviticus 19:27, "ye shall not round
the corners of your heads"): the hair worn at its own length -- cropped, a
crop grown over the ears to the collar, or a bob to the shoulder -- and the
corners before the ears left uncut, hanging as two long locks beside the
cheeks to the jaw or below.
Carved as the crop's (or the bob's) own mass and two heavy tapering locks
(ringlets on curly hair) from the temples, lying on the cheek -- or on the
beard, when he wears one (`beard`, head_plan: the lock is laid over it).
Params: `len` cropped (default) | collar | shoulder; `tex`; `beard` -- the
beard style worn with it; `under: "hat"` -> cut at a brimmed hat's band.
Under a hood thrown back head_plan builds the shoulder length to the collar."""
import numpy as np

from . import tailor, hairmass as hm, lockkit, hair_cropped, hair_rolled_bob
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, HEAD, NECK, TORSO

ID = "hair:sidelocks"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
FAITHS = ("rel_jewish",)
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        hk.Z_BACK: ("surface", (HEAD, NECK, TORSO))}
ROOT = (62.0, 0.59)          # the corner before the ear: azimuth (deg), h
DROP = (66.0, 72.0)          # the azimuths it hangs at, from the root down to the end
LOCK_W, LOCK_D = 0.020, 0.014
# to the collar: cropped's line on the brow and temples (the corners must show), over the ear and
# down to the nape's foot -- a bob there hid the locks in its own fall beside the face
COLLAR = list(hair_cropped.FRINGE[:7]) + [(90, 0.42), (100, 0.37), (116, 0.30), (132, 0.16),
                                           (150, 0.04), (166, -0.02), (180, -0.03)]


def head_mass(body, params):
    kind = params.get("len", "cropped")
    own = {k: params[k] for k in ("tex", "locks") if k in params}
    if kind == "shoulder":
        return hair_rolled_bob.author(body, dict(own, len=kind))
    if kind == "collar":
        tex = params.get("tex", "straight")
        kw = dict(knob=0.036, knob_depth=0.010) if tex == "curly" else {}
        return hm.hug_mass(body, line=hm.line_fn(COLLAR), thick=lambda h, a: hair_cropped.thick(h, a) + 0.002,
                           n_locks=14, cpl=4, n_rows=22 if tex == "curly" else 13, tex=tex, groove=0.0065,
                           curl=(0.006, 0.008), wave=(0.22, 0.08), **kw)
    return hair_cropped.author(body, own)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]), press=0.004)
    head = hk.Head(body)
    hair = head_mass(body, params)
    # the lock lies over whatever is there: the cheek, the hair's own mass, the beard
    S, SN = head.no_arms()
    obs = [S + SN * 0.004, np.asarray(hair["V"])]
    if params.get("beard"):
        from . import REGISTRY
        bid = "beard:" + params["beard"]
        if bid in REGISTRY:
            obs.append(np.asarray(REGISTRY[bid].author(body, {})["V"]))
    obs = np.vstack(obs)
    y_end = head.y(0.06) if params.get("len", "cropped") == "cropped" else head.y(-0.04)
    m = tailor.Mesh()
    tex = params.get("tex", "straight")
    for side in (1, -1):
        p0, _ = lockkit.cap_point(head, side * np.radians(ROOT[0]), ROOT[1], 0.003)
        ys = np.linspace(p0[1], y_end, 20)
        al = side * np.radians(DROP[0] + (DROP[1] - DROP[0]) * hk.smoothstep(p0[1], y_end, ys))
        floor = np.zeros(len(ys))
        for i, (a, y) in enumerate(zip(al, ys)):
            ob = head.wedge(obs, a, 5.0)
            q = ob[np.abs(ob[:, 1] - y) < 0.006, 0]
            floor[i] = (q.max() if len(q) else head.to_ry(p0[None], a)[0, 0]) + 0.45 * LOCK_D
        r = floor.copy()
        for _ in range(4):           # one smooth line, resting on the highest of what is under it
            r[1:-1] = np.maximum(0.5 * r[1:-1] + 0.25 * (r[:-2] + r[2:]), floor[1:-1])
        pts = np.array([head.from_ry([[rr, y]], a)[0] for rr, y, a in zip(r, ys, al)])
        path = hm.smooth_path(pts, 30)
        out = path - np.c_[np.full(len(path), head.axis[0]), path[:, 1], np.full(len(path), head.axis[1])]
        out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)
        lockkit.lock(m, path, out, LOCK_W, LOCK_D, Z_FALL, tex, phase=1.0 + side, tip=0.3,
                     wave=(0.004, 0.05))
    a = m.arrays()
    a["zone"] = np.where(a["V"][:, 1] > head.y_chin - 0.02, Z_SCALP, Z_FALL)
    return hm.merge(hair, a)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
