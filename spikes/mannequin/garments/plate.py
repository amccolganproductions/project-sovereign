"""plate -- plate armour worn over the mail (Lane B, the wardrobe; LAYER 2.7):
PAULDRONS (shoulder plates), a GORGET (neck plate) and VAMBRACES (forearm
plates), separate rigid-looking shells in one primitive (fabric `plate`).

Each is cut from the body's own surface by clean clipped lines (cut.extract)
-- a disc over each shoulder, a collar round the base of the neck, a tube
round each forearm -- lifted clear of the hauberk and the jupon, smoothed
hard into a dome or a cylinder (the body's detail is not wanted on steel),
its edge low-passed to a clean curve and rolled thick. The LAMES are carved
(wkit carve, after the fit, so the fit never fills them): two rings round the
gorget, a ridge at each vambrace end. Each PAULDRON (Lane T, _pauldron) is a
regular grid cast onto its smoothed disc: a cop and three lames, each rising
to a proud lower edge and stepping down to the next.
The pauldrons lie over the gorget's edge (more ease). Skin: the body's own
weights where each piece sits (they move with the shoulder and the forearm).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, ARMS, NECK, Z_BODICE, Z_SLEEVE, Z_NECK, Z_CUFF

ID = "plate"
SLOT = "over"
LAYER = 2.7
OPAQUE = True
WHO = "martial"

BIND = {
    Z_SLEEVE: ("surface", (ARMS, TORSO)),       # pauldrons
    Z_NECK: ("surface", (TORSO, NECK)),         # gorget
    Z_CUFF: ("surface", (ARMS,)),               # vambraces
}

PAULDRON_EASE = 0.050
# the pauldron's plates (Lane T, _pauldron): each rises LAME_RISE to its
# proud lower edge, each lower one sits LAME_SINK further in
LAME_RISE = 0.009
LAME_SINK = 0.003
GORGET_EASE = (0.022, 0.050)                    # at the top edge, at the bottom edge
VAMBRACE_EASE = 0.034


def params_for(layer):
    return {}


def _piece(m, body, vmask, fields, ease, zone, smooth, keep, carve_fn, roll=0.006, depth=0.014):
    """m None (Lane T): return the smoothed shell alone, (P, F, V the skin it
    was lifted from) -- the pauldron's grid is cast onto it (_pauldron)."""
    V, N, F, A = cut.extract(body, vmask, fields, attrs={"wneck": body.weight("neck", "head")}, tsnap=0.3)
    loops = base.boundary_loops(F)
    P = V + np.asarray(ease(V, A), float)[:, None] * N
    on = cut.loop_mask(len(P), loops)
    P = base.laplacian_smooth(P, F, ~on, iters=body.iters(smooth))
    for l in loops:
        if len(l) > 2 * keep + 2:
            P[l] = P[l] + 0.9 * (base.lowpass_loop(P[l], keep=keep) - P[l])
    P = base.laplacian_smooth(P, F, ~on, iters=body.iters(2))
    P = tailor.push_out(P, body, 0.004)
    if m is None:
        return P, F, V
    ids = m.add(P, zone, carve=carve_fn(V, A))
    m.faces(F + ids[0])
    for l in loops:
        wkit.lip(m, ids[l], zone, roll=roll, depth=depth, carve_out=(1.0, 0.5))
    return ids


PAULDRON_COLS = 16
PAULDRON_LEAN = 0.6          # the pauldron's axis: this much out (x) per 1 up
# rows per plate as fractions of the dome's reach from its apex; a plate's
# first row repeats the one above's last a STEP further out (the step's wall)
PLATE_ROWS = ((0.16, 0.32, 0.46), (0.56, 0.66), (0.75, 0.84), (0.92, 1.0))
STEP = 0.012


def _pauldron(m, Ps, Fs, Vs, c):
    """Lane T: the pauldron as RIGID PLATES -- a cop and three lames, each a
    band of a regular grid cast onto the smoothed shell (rays from inside
    the shoulder), each rising to a proud lower edge and then stepping down
    to the next plate (the lames' carve; the step is a row repeated a hair
    further out, so the drop is a wall, not a slope), the last edge rolled.
    Cut from the body as one disc and carved, the lames could not show: the
    5 cm lift spread the shell's vertices 5 cm apart. About as many
    triangles as the disc it replaces."""
    from .fit import _ray_hits
    # the axis leans out only a little from upright, so the lames run round
    # the arm in bands one under another (about the shell's own normal they
    # came out as rings round a boss)
    w = np.array([np.sign(c[0]) * PAULDRON_LEAN, 1.0, 0.0])
    w /= np.linalg.norm(w)
    O = c - w * 0.06
    t0 = _ray_hits(O[None], w[None], Ps, Fs, 0.4)[0]
    A = O + w * (t0 if np.isfinite(t0) else 0.08)
    x = np.array([np.sign(c[0]) or 1.0, 0.0, 0.0])
    u = x - (x @ w) * w
    u /= np.linalg.norm(u)
    v = np.cross(w, u)
    betas = 2 * np.pi * np.arange(PAULDRON_COLS) / PAULDRON_COLS
    alphas = np.radians(np.arange(0.0, 88.0, 1.0))
    # how far down each column the shell reaches
    amax = np.zeros(len(betas))
    for j, bt in enumerate(betas):
        d = np.cos(alphas)[:, None] * w + np.sin(alphas)[:, None] * (np.cos(bt) * u + np.sin(bt) * v)
        t = _ray_hits(np.repeat(O[None], len(d), 0), d, Ps, Fs, 0.4)
        ok = np.isfinite(t)
        k = len(ok) if ok.all() else int(np.argmin(ok))
        amax[j] = alphas[max(k - 1, 1)]
    amax = np.convolve(np.r_[amax[-1], amax, amax[0]], np.ones(3) / 3, mode="valid")

    def ring(s):
        al = s * amax
        d = np.cos(al)[:, None] * w + np.sin(al)[:, None] * (np.cos(betas)[:, None] * u + np.sin(betas)[:, None] * v)
        t = _ray_hits(np.repeat(O[None], len(d), 0), d, Ps, Fs, 0.4)
        t = np.where(np.isfinite(t), t, np.nanmedian(np.where(np.isfinite(t), t, np.nan)))
        return O + d * t[:, None]

    apex = m.add(A[None], Z_SLEEVE, carve=LAME_SINK * len(PLATE_ROWS))
    rows, carves = [], []
    bounds = [0.0] + [r[-1] for r in PLATE_ROWS]
    for k, rs in enumerate(PLATE_ROWS):
        a0, a1 = bounds[k], bounds[k + 1]
        ss = list(rs) if k == 0 else [a0 + STEP] + list(rs)
        for s in ss:
            t = (s - a0) / (a1 - a0)
            cv = LAME_RISE * max(t, 0) ** 1.3 - LAME_SINK * k + LAME_SINK * len(PLATE_ROWS)
            rows.append(m.add(ring(s), Z_SLEEVE, carve=cv))
    n = PAULDRON_COLS
    fs = len(m.F)
    m.faces([(int(apex[0]), int(rows[0][j]), int(rows[0][(j + 1) % n])) for j in range(n)])
    for r0, r1 in zip(rows[:-1], rows[1:]):
        for j in range(n):
            j2 = (j + 1) % n
            m.faces([(int(r0[j]), int(r1[j]), int(r0[j2])), (int(r0[j2]), int(r1[j]), int(r1[j2]))])
    # outward (away from O)
    Fl = np.array(m.F[fs:])
    fn = np.cross(m.V[Fl[:, 1]] - m.V[Fl[:, 0]], m.V[Fl[:, 2]] - m.V[Fl[:, 0]])
    if ((m.V[Fl].mean(1) - O) * fn).sum(1).mean() < 0:
        m.F[fs:] = [(p, r, q) for p, q, r in m.F[fs:]]
    loop = [l for l in base.boundary_loops(np.array(m.F)) if np.isin(l, rows[-1]).all()][0]
    wkit.lip(m, loop, Z_SLEEVE, roll=0.007, depth=0.016, carve_out=(1.0, 0.5))


def author(body, params):
    m = wkit.WMesh()
    allv = np.ones(len(body.V), bool)
    neck = body.joint("neck")
    nb = neck - np.array([0.0, 0.035, 0.0])
    # --- gorget: a collar round the base of the neck, flaring over the collarbones
    RG = 0.105

    def g_ease(V, A):
        d = np.linalg.norm(V - nb, axis=1) / RG
        return GORGET_EASE[0] + (GORGET_EASE[1] - GORGET_EASE[0]) * np.clip(d, 0, 1) ** 1.5

    def g_carve(V, A):
        d = np.linalg.norm(V - nb, axis=1) / RG
        return 0.005 * (base.smoothstep(0.42, 0.5, d) - base.smoothstep(0.5, 0.58, d) * 0.0) \
            + 0.005 * base.smoothstep(0.70, 0.78, d)

    _piece(m, body, allv, [lambda V, A: 0.78 - A["wneck"], lambda V, A: RG - np.linalg.norm(V - nb, axis=1),
                           lambda V, A: 0.35 - A["arm"]],
           g_ease, Z_NECK, 14, 4, g_carve)
    # --- pauldrons: a disc over each shoulder
    for side, sgn in (("L", 1), ("R", -1)):
        sh = body.joint(f"upperarm.{side}")
        c = sh + np.array([sgn * 0.03, 0.03, 0.0])
        RP = 0.10

        def p_ease(V, A, c=c):
            d = np.linalg.norm(V - c, axis=1) / RP
            return PAULDRON_EASE + 0.012 * (1 - np.clip(d, 0, 1) ** 2)

        side_f = (lambda V, A, sgn=sgn: sgn * V[:, 0] - 0.05)
        # the smoothed disc is only the surface the plates are cast onto
        Ps, Fs, Vs = _piece(None, body, allv, [lambda V, A, c=c: RP - np.linalg.norm(V - c, axis=1), side_f,
                                               lambda V, A: 0.35 - A["wneck"]],
                            p_ease, Z_SLEEVE, 16, 3, None)
        _pauldron(m, Ps, Fs, Vs, c)
    # --- vambraces: a tube round each forearm, wrist to below the elbow
    for side, sgn in (("L", 1), ("R", -1)):
        el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
        dd = wr - el
        L2 = dd @ dd
        t_of = lambda V, el=el, dd=dd, L2=L2: ((V - el) @ dd) / L2
        reg = body.region([(f"forearm.{side}", f"hand.{side}")])

        def v_carve(V, A, t_of=t_of):
            t = t_of(V)
            return 0.004 * (base.smoothstep(0.30, 0.24, t) + base.smoothstep(0.80, 0.86, t))

        _piece(m, body, reg, [lambda V, A, t_of=t_of: t_of(V) - 0.2, lambda V, A, t_of=t_of: 0.9 - t_of(V)],
               lambda V, A: np.full(len(V), VAMBRACE_EASE), Z_CUFF, 12, 2, v_carve, roll=0.005, depth=0.012)
    return m.arrays()


def fit_over(P, b, body, lower):
    return wkit.finish(P, b, body, lower)
