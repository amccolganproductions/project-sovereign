"""pouch -- a leather belt pouch (Lane B, the wardrobe; slot belt, LAYER 2.6).

A rigid carved form that reads at distance: a rounded bag with a deep flap
over its mouth (a chisel groove where the flap ends), a brass stud on the
flap (trim), and two strap loops up over the belt. It hangs from the belt on
the wearer's right, toward the front.

Per soul (fit_over): found ON the fitted belt (wkit.belt_anchor: the
outermost belt point at its azimuth; without a belt, the cloth at waist
height), carried there rigidly (offsets scaled by height), then moved
straight out until it clears the cloth under it. Skin: the pelvis at the top,
blending into the skirt's weights down its length (seated it rides on the lap
instead of sinking into the thigh). Merged into the belt's primitive when the
colours match.
"""
import numpy as np

from . import base, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "pouch"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)

THETA = -0.62          # azimuth: the wearer's right, toward the front


def params_for(layer):
    return {}


def anchor_y(body):
    return body.joint("hips")[1] + 0.075


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = anchor_y(body)
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.012 + 0.018
    u = np.array([np.sin(THETA), 0.0, np.cos(THETA)])
    t = np.array([np.cos(THETA), 0.0, -np.sin(THETA)])
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    R = wkit.rot_cols(t, yv, u)
    m = wkit.WMesh()
    # the anchor (a spine point, no faces)
    a = m.add(A[None], Z_BODICE)[0]
    # the bag: 13 wide, 15 tall, 5.5 deep, its top 2 cm under the belt's middle
    c = A + u * 0.022 - yv * 0.095
    V, F = wkit.superq(c, R, (0.065, 0.075, 0.028), e=0.45, nu=10, nv=6)
    m.add_piece(V, F, Z_SKIRT, hook=a)
    # the flap: a thick slab over the top half, standing proud of the bag
    cf = A + u * 0.047 - yv * 0.062
    V, F = wkit.superq(cf, R, (0.068, 0.042, 0.009), e=0.3, nu=8, nv=4)
    m.add_piece(V, F, Z_SKIRT, hook=a)
    # the stud on the flap (brass)
    cs = A + u * 0.057 - yv * 0.088
    V, F = wkit.superq(cs, R, (0.011, 0.011, 0.006), e=0.7, nu=8, nv=4)
    m.add_piece(V, F, Z_SKIRT, trim=1.0, hook=a)
    # two strap loops up over the belt
    for s in (-1, 1):
        cl = A + t * (0.042 * s) + u * 0.010 - yv * 0.008
        V, F = wkit.superq(cl, R, (0.009, 0.034, 0.010), e=0.3, nu=6, nv=4)
        m.add_piece(V, F, Z_BODICE, hook=a)
    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    J = neutral.J
    W = np.zeros_like(W_bound)
    W[:, J["hips"]] = 0.75
    W[:, J["spine_lower"]] = 0.25
    top = anchor_y(neutral) - 0.02
    W2 = base.blend_skirt(W, g["V"], neutral, top=top, depth=0.16)
    return W2


HOOK_WEIGHTS = False


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, on_belt = wkit.belt_anchor(lower, body, THETA, body.joint("hips")[1] + 0.075 * s)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    skip = ("belt",) + tuple(n.split(":", 1)[1] for n in wkit.BELT_PARTS)
    S = wkit.cloth_samples(lower, body, skip=skip)
    axis = np.array([0.0, body.joint("hips")[2]])
    # 2026-11-15 (bug 20261115-000732, "the satchels hover"): the bag used to
    # be TRANSLATED straight out until its lowest corner cleared the swell of
    # the hip (or a flared skirt), which lifted the strap loops off the belt
    # and left the whole pouch standing 2-6 cm proud of the body. It hangs
    # from its straps: swing it out about the belt line (the strap anchor A,
    # the horizontal tangent) just far enough for the bag to clear the cloth,
    # so the straps stay on the belt and the bag lies against the hip.
    Q = _hang_clear(Q, A, S, axis, gap=0.006)
    Q[:, 1] = np.maximum(Q[:, 1], 0.0)
    return Q


def _need(Q, S, axis, gap):
    """How far (m) the worst vertex of Q is inside `gap` of the samples."""
    d = Q[:, [0, 2]] - axis
    th = np.arctan2(d[:, 0], d[:, 1])
    r = np.linalg.norm(d, axis=1)
    rc = wkit.wedge_radius(S, axis, th, Q[:, 1], half_w=np.radians(5), half_h=0.015)
    return float(np.nan_to_num(rc + gap - r, nan=-1.0).max())


def _hang_clear(Q, A, S, axis, gap):
    """Swing Q out about the horizontal line through A tangent to the body
    (0..40 degrees, 1-degree steps) to the first angle that clears S; a
    residual (the straps' own depth over the cloth at the belt) is taken by
    clear_rigid's translation, now millimetres instead of centimetres."""
    d = A[[0, 2]] - axis
    u = np.array([d[0], 0.0, d[1]]) / max(float(np.linalg.norm(d)), 1e-6)
    yv = np.array([0.0, 1.0, 0.0])
    # the straps at the pivot cannot be cleared by a swing: if they sit in the
    # cloth at the belt line, step the whole piece out by that much first
    top = np.abs(Q[:, 1] - A[1]) < 0.03
    if top.any():
        lift = _need(Q[top], S, axis, gap)
        if lift > 0:
            Q = Q + u * (lift + 0.001)
            A = A + u * (lift + 0.001)
    O = Q - A
    b = O @ yv
    c = O @ u
    rest = O - np.outer(b, yv) - np.outer(c, u)
    best = Q
    for deg in range(0, 41):
        f = np.radians(deg)
        # below the anchor (b < 0) swings outward (+u) as f grows
        b2 = b * np.cos(f) + c * np.sin(f)
        c2 = c * np.cos(f) - b * np.sin(f)
        best = A + rest + np.outer(b2, yv) + np.outer(c2, u)
        if _need(best, S, axis, gap) <= 0:
            return best
    return wkit.clear_rigid(best, S, axis, gap=gap)
