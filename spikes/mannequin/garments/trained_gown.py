"""trained_gown -- a great lady's gown worn over the kirtle, its skirt sweeping
the floor and running out behind into a TRAIN (wardrobe variety lane P4,
2026-12-10; catalogue slot over, women; SHOP-ONLY). LAYER 2: its ease starts
where the kirtle's ends.

Fitted through the bodice to the hips and nipped at the waist (`neckline`
high / round / low, buttoned_gown.neckline); SHORT SLEEVES ending below the
elbow in a carved band, and from the back of each a long hanging TIPPET
falling to mid-calf over the kirtle's tight sleeve (buttoned_gown.tippet;
placed per soul by gown._place_sleeves). The skirt flares from the hips in
many deep carved pleats, its hem a finger above the floor in front, coming
down to the floor round the sides; behind, the hem runs on ALONG THE FLOOR
in a train of TRAIN_LEN (0.22 m at the neutral's height), fanning out in
plan, its pleats running on as low carved ridges and dying away, a carved
band round its edge.

THE TRAIN IS PART OF THE SKIRT (2026-12-10 lane TRAIN): skinned exactly as
the skirt's own back hem is -- gown.weights carried on past the hem, so the
lower-skirt helper joints (garments/motion.py, driven by
game/src/render/people/cloth.ts) carry it: an even left / right share at the
centre back, all one leg's at the sides. It was skinned to the ROOT joint, on
the belief that the root stays on the floor behind the wearer; it does in the
clips, but the game moves the root (person.ts): seated it stands 0.42 leg
before the seat and a few cm under the floor, abed it is on the mattress
under a lying body, ahorse it is up at the saddle -- so the train sank under
the floor and slid forward under a bench or a throne, and jutted out flat in
the air from a bed or a horse. Hung from the knees as the hem is, it goes
wherever the skirt goes in every pose (and swings with the hem in a walk).
The cost is in the kneel and ahorse: the helper lays a kneeling lower skirt
over along the shin and presses it (cloth behind the heels turns up over
them as a short lip), and hangs a rider's from the knees at stirrup height
(the train is a flat lip behind each foot); both grow with the train, so it
is kept short (TRAIN_LEN: its end ~40 cm behind the heels). In the rest pose
every train vertex keeps its authored height above the floor whatever the
soul's size (a train is cloth lying on the floor, not part of the body's
shape).
"""
import numpy as np

from . import base, cut, tailor, wkit, gown
from . import buttoned_gown as bg
from .base import (TORSO, ARMS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK,
                   Z_CUFF, Z_EDGE)

ID = "trained_gown"
SLOT = "over"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True             # drops the kirtle faces it covers (garments/cover.py)
WHO = "women"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_EDGE: ("surface", (ARMS,)),          # the tippets (placed by fit_over)
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
HOOK_WEIGHTS = False
cinch = cut.natural_waist

HEM_BAND = 0.03
TRAIN_LEN = 0.22        # the train's run along the floor at the centre back (lane TRAIN: was 0.50)
TRAIN_ROWS = 7
FLOOR_Y = 0.009         # the train's cloth over the floor
EPS = 0.012             # the hem's run-on round the front (a train row needs some length everywhere)


def params_for(layer):
    return {"neckline": layer.get("neckline") if layer.get("neckline") in bg.NECKS else "round"}


def train_share(th):
    """0 round the front and sides .. 1 at the centre back."""
    return base.smoothstep(-0.2, -1.0, np.cos(th)) ** 1.3


def author(body, params):
    kind = params.get("neckline", "round")
    hip_y = body.joint("hips")[1] + 0.01
    y_waist = body.joint("spine_mid")[1] - 0.01

    def ease(V, A):
        # outside the kirtle (9.5 mm; 7.5 on the arms) from the start, as the
        # lady's cotehardie
        torso = 0.0185 - 0.003 * np.exp(-((V[:, 1] - y_waist) / 0.06) ** 2)
        return np.where(A["arm"] > 0.5, 0.0175, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="elbow", neck=bg.neckline(body, kind), smooth_iters=10,
                              wrist_margin=0.012)
    F = lambda: np.array(m.F)
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.016, proud=0.004, roll=0.004, depth=0.010)
    for side in ("L", "R"):
        # the short sleeve's mouth, opening a little, and its broad band (fur when trimmed)
        loop = cut.sleeve_mouth(m, body, loops[f"arm_{side}"], side, length=0.03, flare=0.18, rows=2)
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.026, proud=0.006, roll=0.005, depth=0.012)
    # the skirt: a finger off the floor in front (plus the run-on), down to it behind
    y_front = 0.010 + HEM_BAND + EPS
    y_back = FLOOR_Y + 0.004
    hem_f = lambda th: y_front + (y_back - y_front) * base.smoothstep(-0.05, -0.55, np.cos(th))
    flare = lambda th: 15.5 + 5.0 * (1 - np.cos(th)) / 2
    seed = cut.seed_of(ID, "skirt")
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_f, flare_deg=flare, n_rows=6, ease=0.05,
                           flute_amp=0.07, obstacles=cut.skirt_obstacles(body, bg.loop_y(m, loops["hip"])),
                           cols=True, pleats=dict(n=14, seed=seed, sharp=0.5))
    edge, tr = _train(m, body, rows, seed)
    e, n = tailor.edge_directions(m.V, F(), edge)
    n0 = len(m.V)
    tailor.edge_band(m, edge, e, n, Z_HEM, width=HEM_BAND, proud=0.006, roll=0.006, depth=0.016)
    band = np.arange(n0, len(m.V))
    sleeves = [bg.tippet(m, body, side, drop=0.075, end_y=body.y_ankle + 0.17, width=0.024, ease=0.026)
               for side in ("L", "R")]
    g = wkit.channels(m.arrays())
    nv = len(g["V"])
    x_tr = np.full(nv, -1.0)
    x_tr[:len(tr)] = tr
    x_tr[band] = x_tr[g["rim_src"][band]]
    g["x_tr"] = x_tr
    g.update(bg.sleeve_channels(nv, sleeves))
    # carved relief: a ridge round the elbow just above the sleeve's band
    p = g["V"].copy()
    p[:, 0] = np.abs(p[:, 0])
    de = np.linalg.norm(p - body.joint("forearm.L"), axis=1)
    g["carve"] += 0.004 * base.smoothstep(0.075, 0.05, de) * (g["zone"] == Z_SLEEVE)
    return g


def _train(m, body, rows, seed):
    """TRAIN_ROWS rings on from the hem ring: each column carries on down the
    skirt's own slope until it meets the floor, then straight out along the
    floor, away from the skirt's axis, by EPS + TRAIN_LEN x train_share. The
    pleats run on as low ridges (never under the floor) and die away. Returns
    the new edge ring and, per vertex so far, how far along the floor it lies
    (-1 off the train)."""
    hem, prev = np.asarray(rows[-1]), np.asarray(rows[-2])
    H, G = m.V[hem], m.V[prev]
    axis = np.array([0.0, body.joint("hips")[2]])
    d = H - G
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    rad = H[:, [0, 2]] - axis
    th = np.arctan2(rad[:, 0], rad[:, 1])
    u = np.c_[np.sin(th), np.zeros(len(th)), np.cos(th)]
    ext = EPS + TRAIN_LEN * train_share(th)
    # how far down the slope to the floor
    s_floor = np.clip((H[:, 1] - FLOOR_Y) / np.maximum(-d[:, 1], 0.25), 0.0, None)
    s_floor = np.minimum(s_floor, ext)
    ridge = np.clip(cut.pleat_profile(th, 14, seed, sharp=0.5), 0, None)
    tr = np.full(len(m.V), -1.0)
    tr[hem] = 0.0
    out = hem
    for k in range(1, TRAIN_ROWS + 1):
        f = (k / TRAIN_ROWS) ** 1.15
        s = ext * f
        down = np.minimum(s, s_floor)
        flat = s - down
        P = H + d * down[:, None] + u * flat[:, None]
        on = flat > 1e-6
        fade = np.clip(1 - flat / np.maximum(TRAIN_LEN, 1e-6), 0, 1) ** 1.5
        P[on, 1] = FLOOR_Y + 0.022 * ridge[on] * fade[on] * base.smoothstep(0.0, 0.08, flat[on])
        ids = m.add(P, Z_HEM)
        m.faces(base.strip(out, ids))
        out = ids
        tr = np.r_[tr, flat]
    return out, tr


def weights(W_bound, g, neutral):
    # the train is the skirt's: gown.weights (base.skirt_weights below the
    # fork) at every vertex of it, never the root (the docstring)
    return gown.weights(W_bound, g, neutral)


def fit_over(P, b, body, lower):
    P = wkit.finish(P, b, body, lower)
    P = gown._place_sleeves(P, b, body)
    # the train lies on the floor: every vertex of it out on the floor keeps
    # its authored height (the ridges, the band's thickness) whatever the soul
    on = b["x_tr"] > 1e-6
    P[on, 1] = b["neutral_V"][on, 1]
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
