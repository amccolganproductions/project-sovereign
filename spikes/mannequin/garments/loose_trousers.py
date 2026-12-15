"""loose_trousers -- full cloth trousers from the waist to the ankle (wardrobe
variety 2026-12-10, lane P5; slot legs, men and women). ONE piece, three cuts
by `gather` (the game's sirwal, porty and Norse trousers):

  ankle    the Sunni sirwal: full in the leg, the fullness falling in carved
           folds onto a narrow band gathered round the ankle (the cloth bags
           over it), the foot of the leg going into the shoe
  wrapped  the Slavic porty: loose linen to the knee; below it the shin is
           WOUND in onuchi foot-cloths, close, criss-crossed by two dark cords
           (lapti strings, TRIM) from the ankle to under the knee
  knee     the Norse trousers: wide, carved in pleats down the thigh, bound
           tight by a dark band (TRIM) just below the knee; the calf close as
           hose down to the ankle

Cut like hose.py from the body's own leg and seat surface, clipped cleanly at
the top and at both ankles, lifted by an ease that depends on the height (and
held in on the inner thigh, where two loose legs would meet), and split along
every carved line first (bands, pleat grooves) so each
groove and ridge is cut clean through the triangles instead of zig-zagging
across 3 cm faces. The carving is wkit's `carve` channel, added along the
FITTED normals at the very end (fit_over -> wkit.finish); the porty's cords
are separate tubes laid on the lifted cloth (cords()).

LAYER 0.5 (hose 0, footwear 0): above the shoes and boots, so fit_over sees
them and TUCKS the leg into them -- below a boot's top (or inside a shoe) the
cloth is drawn in to 4.5 mm off the skin, and a loose leg blouses down into
the boot. COVERED_AS = "hose": every piece that covers "hose" by name (the
boots, the shoes, the short shirt and henley tunic, the floor gown --
COVERS_UNDER tuples; garments/cover.py) drops this piece's covered faces too,
so nothing comes out through a boot shaft or a skirt when the figure sits.
A body garment of LAYER >= 1 is layered over it like over the hose.
"""
import numpy as np

from . import base, boots, cut, wkit
from .base import LEGS, PELVIS, Z_BODICE, Z_CUFF

ID = "loose_trousers"
SLOT = "legs"
LAYER = 0.5
OPAQUE = True
WHO = "all"
COVERED_AS = "hose"            # cover.drop_covered: covered wherever the hose would be

BIND = {
    Z_BODICE: ("surface", (LEGS, PELVIS, ("foot.L", "foot.R"))),
    Z_CUFF: ("surface", (LEGS, PELVIS, ("foot.L", "foot.R"))),
}
SKIRT_ZONES = ()

GATHERS = ("ankle", "wrapped", "knee")
TUCK_GAP = 0.0045              # cloth inside a boot or shoe: off the skin (the boot's own ease is >= 6.5 mm)


def params_for(layer):
    g = layer.get("gather")
    return {"gather": g if g in GATHERS else "ankle"}


# ---------------------------------------------------------------------------
# the leg's own frame (shared with leg_wraps.py)
# ---------------------------------------------------------------------------
def leg_azimuth(body, V):
    """Per vertex: the side (+1 the figure's left, x > 0) and the azimuth about
    that leg's own axis (the hip -> knee -> ankle joint line at the vertex's
    height): 0 at the front, +pi/2 outward, mirrored between the legs."""
    sgn = np.where(V[:, 0] >= 0, 1.0, -1.0)
    th = np.zeros(len(V))
    for side, s in (("L", 1.0), ("R", -1.0)):
        js = np.array([body.joint(f"{n}.{side}") for n in ("foot", "shin", "thigh")])
        sel = sgn == s
        y = V[sel, 1]
        cx = np.interp(y, js[:, 1], js[:, 0])
        cz = np.interp(y, js[:, 1], js[:, 2])
        th[sel] = np.arctan2(s * (V[sel, 0] - cx), V[sel, 2] - cz)
    return sgn, th


def helix(body, V, y0, pitch, hand=1.0):
    """The helix phase psi round each leg: one turn per `pitch` metres of
    height, `hand` = +1 / -1 the two windings (mirrored between the legs).
    Integer psi = the helix line itself."""
    _, th = leg_azimuth(body, V)
    return (V[:, 1] - y0) / pitch + hand * th / (2 * np.pi)


def split_lines(V, F, A, fields):
    """cut.split along each field's zero line in turn (each field a function
    of the RUNNING vertices, so later lines cut the earlier ones' pieces)."""
    for f in fields:
        V, F, A = cut.split(V, F, A, f(V), tsnap=0.12)
    return V, F, A


def periodic(phase_fn, lo, hi, offsets=(0.0,)):
    """Split fields for the lines psi = k + offset (k integer) between heights
    lo and hi: sin(2 pi (psi - offset)) is continuous across the azimuth's
    seam (psi jumps by a whole turn there); it also cuts the half-turn lines,
    which only add vertices. Outside [lo, hi] the field is +1 (one level cut
    at each end of the range)."""
    def make(o):
        def f(V):
            s = np.sin(2 * np.pi * (phase_fn(V) - o))
            return np.where((V[:, 1] > lo) & (V[:, 1] < hi), s, 1.0)
        return f
    return [make(o) for o in offsets]


def level(y):
    return lambda V: V[:, 1] - y


def leg_surface(body):
    """The leg and seat skin from just under the waist to the ankle, cleanly
    clipped (hose.py's cut), split just under each boot's top as hose.py is."""
    top_y = body.joint("hips")[1] + 0.045
    ank_y = body.y_ankle - 0.004
    region = body.region([LEGS, PELVIS, ("foot.L", "foot.R")])
    V, N, F, A = cut.extract(body, region, fields=(
        lambda V, A: top_y - V[:, 1],
        lambda V, A: V[:, 1] - ank_y,
    ))
    for length in ("calf", "knee"):
        V, F, A = cut.split(V, F, A, V[:, 1] - (boots.top_y(body, length) - 0.045))
    return V, F, A


def inner_hold(body, V, N, amount=0.8):
    """1 - how much the ease is held back on the inner thigh (where the legs
    meet): full hold on a surface facing the other leg, high on the thigh."""
    sgn = np.where(V[:, 0] >= 0, 1.0, -1.0)
    inner = np.clip(-sgn * N[:, 0], 0.0, 1.0)
    hi = base.smoothstep(body.y_knee, body.y_knee + 0.6 * (body.crotch_y - body.y_knee), V[:, 1])
    return 1.0 - amount * inner * hi


def build(body, V, F, A, ease, carve, trim, pin=None, smooth_iters=4, add=None):
    """Lift, smooth, push clear, roll the openings: a WMesh's arrays. add(m, P,
    F, V) may append closed pieces lying on the lifted cloth and returns their
    skin points (one per vertex added) for weights()."""
    N = A["N"] / np.maximum(np.linalg.norm(A["N"], axis=1, keepdims=True), 1e-12)
    P, loops = cut.shell(body, V, N, F, ease, smooth_iters=smooth_iters, min_gap=0.0035, pin=pin)
    m = wkit.WMesh()
    m.add(P, Z_BODICE, trim=trim, carve=carve)
    m.faces(F)
    extra_src = add(m, P, F, V) if add else np.zeros((0, 3))
    for l in loops:
        wkit.lip(m, l, Z_CUFF, roll=0.0025, depth=0.006, carve_out=(0.0, 0.0))
    # the skin point each vertex was cut from (weights() below), lips from their edge's
    src = np.zeros((len(m.V), 3))
    src[:len(V)] = V
    src[len(V):len(V) + len(extra_src)] = extra_src
    rim = np.nonzero(m.rim_src >= 0)[0]
    src[rim] = src[m.rim_src[rim]]
    m.x["src"] = src
    if "cord" in m.x:
        m.x["cord"] = np.r_[m.x["cord"], np.zeros(len(m.V) - len(m.x["cord"]))]
    return m.arrays()


def weights(W_bound, g, neutral):
    """The skin weights of the very skin point each vertex was cut from (not
    the binding's nearest body triangle, which for a leg standing 2-4 cm off
    the skin over the front of the hip can be the belly's). Seated, the body
    still comes 0.5-2 cm through the loose cloth in the folds -- the front of
    the groin and the back of the knee, where real cloth bunches; both lie
    under the tunic or between thigh and calf (CONTRACT.md)."""
    f, bc, _, _ = base.closest_points(np.asarray(g["x_src"], float), neutral.V, neutral.F)
    # (smoothing these over the cloth was tried: it doubled the vertices the
    # seated body came through, 2026-12-10)
    return (bc[:, :, None] * neutral.dense[neutral.F[f]]).sum(1)


def cords(body, lo, hi, pitch, lift=0.0035, w=0.0042, h=0.0032, step=0.012):
    """add() for build: the lapti strings -- on each leg two windings each way
    (two-start helices, so the two hands cross every half pitch), square
    carved cords (TRIM) lying on the lifted cloth from lo to hi. A separate
    closed tube per cord: a cord painted on split lines of the cloth came out
    ragged wherever the cloth's own vertices fell (one vertex wide, 1-3 cm)."""
    def add(m, P, F, V):
        srcs, cord_ids = [], []
        for side, s in (("L", 1.0), ("R", -1.0)):
            js = np.array([body.joint(f"{n}.{side}") for n in ("foot", "shin", "thigh")])
            Fs = F[((P[F][:, :, 0] * s > 0) & (P[F][:, :, 1] < hi + 0.03)).all(1)]
            Np = base.vertex_normals(P, F)
            y = np.linspace(lo, hi, max(4, int(round((hi - lo) / step)) + 1))
            cx = np.interp(y, js[:, 1], js[:, 0])
            cz = np.interp(y, js[:, 1], js[:, 2])
            for hand in (1.0, -1.0):
                for k in (0.0, 0.5):
                    th = (k - (y - lo) / pitch) * 2 * np.pi / hand
                    guess = np.c_[cx + s * 0.15 * np.sin(th), y, cz + 0.15 * np.cos(th)]
                    f, bc, q, _ = base.closest_points(guess, P, Fs)
                    n = (bc[:, :, None] * Np[Fs[f]]).sum(1)
                    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
                    Vt, Ft, rings = wkit.tube(q + n * (lift + h), n, w, h, sides=4, phase=np.pi / 4)
                    ids = m.add_piece(Vt, Ft, Z_BODICE, trim=1.0)
                    cord_ids.append(ids)
                    sp = V[Fs[f, 0]]
                    srcs.append(np.vstack([np.repeat(sp, 4, axis=0), sp[:1], sp[-1:]]))
        mark = np.zeros(len(m.V))
        mark[np.concatenate(cord_ids)] = 1.0
        m.x["cord"] = mark          # (the lips added after this are padded in build)
        return np.vstack(srcs)
    return add


# ---------------------------------------------------------------------------
# the piece
# ---------------------------------------------------------------------------
def author(body, params):
    g = params.get("gather", "ankle")
    an, kn, cr = body.y_ankle, body.y_knee, body.crotch_y
    top = body.joint("hips")[1] + 0.045
    V, F, A = leg_surface(body)
    if g == "ankle":
        b0, b1 = an + 0.030, an + 0.056                      # the gathered ankle band
        V, F, A = split_lines(V, F, A, [level(b0), level(b1), level(b1 + 0.013)])
        nf = 7                                               # folds falling onto the band

        def fold_field(V):
            _, th = leg_azimuth(body, V)
            s = np.sin(nf * th / 2)
            return np.where((V[:, 1] > b1) & (V[:, 1] < kn), s, 1.0)
        V, F, A = split_lines(V, F, A, [fold_field])
        y = V[:, 1]
        ease = np.interp(y, [an - 0.01, b0, b0 + 0.004, b1 - 0.004, b1, b1 + 0.013, an + 0.35 * (kn - an),
                             kn, cr, cr + 0.06, top],
                         [0.007, 0.008, 0.010, 0.010, 0.011, 0.030, 0.040, 0.036, 0.026, 0.016, 0.010])
        _, th = leg_azimuth(body, V)
        prof = np.abs(np.sin(nf * th / 2)) ** 0.55 - 0.45      # V grooves, rounded ridges
        fade = base.smoothstep(b1, b1 + 0.03, y) * base.smoothstep(kn, an + 0.25 * (kn - an), y)
        carve = 0.0065 * prof * fade
        band = (y >= b0 + 0.002) & (y <= b1 - 0.002)
        carve = np.where(band, 0.0025, carve)
        trim = np.zeros(len(V))
        pin = (y > b0 - 0.002) & (y < b1 + 0.002)
    elif g == "knee":
        k0, k1 = kn - 0.078, kn - 0.040                      # the binding band below the knee
        nf = 10                                              # pleats down the thigh

        def pleat_field(V):
            _, th = leg_azimuth(body, V)
            return np.where((V[:, 1] > k1) & (V[:, 1] < cr), np.sin(nf * th / 2), 1.0)
        V, F, A = split_lines(V, F, A, [level(k0), level(k1), level(k0 - 0.005), level(k1 + 0.005),
                                        level(k1 + 0.012), pleat_field])
        y = V[:, 1]
        ease = np.interp(y, [an - 0.01, an + 0.05, k0 - 0.01, k0, k1, k1 + 0.012, kn + 0.06, cr, cr + 0.06, top],
                         [0.0045, 0.005, 0.006, 0.011, 0.011, 0.030, 0.038, 0.030, 0.018, 0.012])
        _, th = leg_azimuth(body, V)
        prof = np.abs(np.sin(nf * th / 2)) ** 0.55 - 0.45
        fade = base.smoothstep(k1, k1 + 0.05, y) * base.smoothstep(cr + 0.02, cr - 0.08, y)
        carve = 0.0055 * prof * fade
        band = (y >= k0 - 0.001) & (y <= k1 + 0.001)
        carve = np.where(band, 0.003, carve)
        trim = band.astype(float)
        pin = (y > k0 - 0.002) & (y < k1 + 0.002)
    else:                                                    # "wrapped": the porty and onuchi
        wt = kn - 0.035                                      # the wrapping's top
        V, F, A = split_lines(V, F, A, [level(wt), level(wt - 0.018), level(wt + 0.022)])
        y = V[:, 1]
        ease = np.interp(y, [an - 0.01, wt - 0.02, wt, wt + 0.022, kn + 0.06, cr, cr + 0.06, top],
                         [0.0065, 0.008, 0.0095, 0.024, 0.026, 0.022, 0.014, 0.010])
        top_band = (y > wt - 0.018) & (y <= wt + 0.001)
        carve = np.where(top_band, 0.0025, 0.0)            # the onuchi's turned-down top
        trim = np.zeros(len(V))
        ease = ease * np.where(V[:, 1] > kn, inner_hold(body, V, A["N"]), 1.0)
        # (each hand crosses the other every 11 cm)
        return build(body, V, F, A, ease, carve, trim, add=cords(body, an + 0.010, wt - 0.022, 0.22))
    ease = ease * np.where(V[:, 1] > kn, inner_hold(body, V, A["N"]), 1.0)
    return build(body, V, F, A, ease, carve, trim, pin=pin)


# ---------------------------------------------------------------------------
# the fit
# ---------------------------------------------------------------------------
def tuck(P, b, body, lower, gap=TUCK_GAP):
    """Draw the leg into the boots or shoes fitted under it (lower parts of
    slot feet): from 5 cm above a boot's top (a loose leg blouses down into
    it) or just inside a shoe's opening, down, to `gap` off the skin; only
    ever inward. Returns (P, w) with w the tuck weight per vertex."""
    w = np.zeros(len(P))
    feet = [p for p in lower if p["extras"].get("slot") == "feet" and len(p["indices"])]
    if not feet:
        return P, w
    s = wkit.height_ratio(b, body)
    side = np.where(P[:, 0] >= 0, 1.0, -1.0)
    for p in feet:
        Vf = p["positions"][np.unique(p["indices"])]
        for sg in (1.0, -1.0):
            Vs = Vf[np.sign(Vf[:, 0]) == sg]
            if not len(Vs):
                continue
            top = float(Vs[:, 1].max())
            if top > body.y_ankle + 0.07 * s:                # a boot
                lo, hi = top - 0.015 * s, top + 0.05 * s
            else:                                            # a shoe
                lo, hi = top - 0.014 * s, top - 0.004 * s
            sel = side == sg
            w[sel] = np.maximum(w[sel], base.smoothstep(hi, lo, P[sel, 1]))
    if not w.any():
        return P, w
    f, bc, q, d = base.closest_points(P, body.V, body.F)
    n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    sd = ((P - q) * n).sum(1)
    move = np.minimum((np.minimum(sd, gap) - sd) * w, 0.0)
    cord = np.asarray(b.get("x_cord", np.zeros(len(P))), float) > 0.5
    if cord.any():
        # a cord rides the cloth it lies on (it moves as that cloth moves), and
        # inside the boot, where the cloth is drawn in, it is drawn in flat too
        from scipy.spatial import cKDTree
        cloth = np.nonzero(~cord)[0]
        _, j = cKDTree(P[cloth]).query(P[cord])
        j = cloth[j]
        flat = base.smoothstep(0.5, 0.9, w[j])
        move[cord] = move[j] - flat * np.maximum(sd[cord] - (sd[j] + move[j]), 0.0)
    P = P + move[:, None] * n
    return P, w


def fit_over(P, b, body, lower):
    """Refit from the binding WITHOUT the layer push (fit() pushed the leg out
    over the boots under it: it belongs inside them), tuck it into the
    footwear, then the carving -- none inside a boot -- by wkit.finish."""
    P = cut.relayer(P, b, body, [])
    P0 = P
    P, w = tuck(P, b, body, lower)
    P = wkit.follow_rims(P0, P, b)
    b2 = dict(b, carve=np.asarray(b["carve"], float) * (1.0 - w))
    rim = b["rim_src"] >= 0
    b2["carve"][rim] = b2["carve"][b["rim_src"][rim]]
    return wkit.finish(P, b2, body, lower, relayer=False)
