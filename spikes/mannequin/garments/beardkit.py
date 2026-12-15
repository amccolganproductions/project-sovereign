"""beardkit -- beards and moustaches as CARVED MASSES on the ship head's real
jaw (not the September egg). Not a garment; the beard_* modules call it.

Two pieces, one primitive:
  * the MOUSTACHE: a crescent from under the nose over the upper lip down to
    the lip line, its ends drooping past the corners of the mouth into the
    beard; parted in the middle, a few grooves fanning out to the ends;
  * the BEARD: from a top line that runs from the sideburn in front of the
    ear diagonally down across the cheek (the cheekbone and the area under
    the eye stay clean -- no balaclava) to the corner of the mouth and under
    the lower lip, down over the jaw and chin; below the chin a style's own
    mass (short: under the jaw to the throat; full: a rounded mass; long: down
    the chest; pointed, forked; braided: a plait below a short mass); its
    underside turned back in to the throat.
The lips stay bare between the two: the sealed line shows.

Every column is the face itself (ray-cast from the head's centre) lifted by
the beard's thickness, so the beard follows each soul's own jaw through the
ordinary surface binding. Grooves are hairmass.carve's, run down the columns.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor, hairkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST

# h by |azimuth| on the ship head (menton 0, crown 1; lip line ~0.19, lower
# lip ~0.12 - 0.19, mouth corners ~15 degrees, nose base ~0.28, ear ~100 deg)
BEARD_TOP = [(0, 0.112), (7, 0.118), (12, 0.145), (16, 0.185), (20, 0.215), (28, 0.255),
             (40, 0.29), (55, 0.325), (70, 0.365), (82, 0.40), (90, 0.43)]
BEARD_TOP_TRIM = [(0, 0.112), (7, 0.118), (12, 0.145), (16, 0.185), (20, 0.215), (28, 0.255),
                  (40, 0.28), (55, 0.29), (90, 0.30)]
SPAN = 90.0
SIDE = [(58, -0.03), (72, 0.04), (84, 0.12), (90, 0.17)]    # under the jaw at the sides

MOUSTACHE_TOP = [(0, 0.272), (8, 0.268), (14, 0.25), (20, 0.215), (26, 0.17), (32, 0.12)]
MOUSTACHE_BOT = [(0, 0.196), (6, 0.194), (11, 0.18), (16, 0.15), (22, 0.10), (28, 0.06), (32, 0.04)]
MOUSTACHE_SPAN = 32.0



def _edges_to_skin(m, head, roll, depth, near_m=0.015):
    """Finish a beard's free edges: an edge lying against the face (the
    cheek line, the moustache's ends) turns in to the skin so no gap shows
    under it (user 11-15: "some of the hair floats above the head"); an edge
    that hangs free (below the chin, over the chest) keeps its roll."""
    from scipy.spatial import cKDTree
    tree = cKDTree(head.S)
    near = lambda P: float(np.median(tree.query(P)[0])) < near_m
    hm.finish(m, head, roll, depth, which=near, to_skin=True)
    hk.roll_all(m, roll=roll, depth=depth, which=lambda P: not near(P))

def _profile(head, a, psi):
    P, n = head.raycast(head.ray(np.full(len(psi), a), psi))
    return P, n


def moustache(body, thick=0.0075, n_cols=13, n_rows=5, groove=0.0028, droop=1.0):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = np.radians(np.linspace(-MOUSTACHE_SPAN, MOUSTACHE_SPAN, n_cols))
    y_top = head.y(hk.knots(alphas, MOUSTACHE_TOP))
    bot = [(a, 0.196 - (0.196 - h) * droop) for a, h in MOUSTACHE_BOT]
    y_bot = head.y(hk.knots(alphas, bot))
    psi = np.radians(np.linspace(60, 172, 200))
    paths = []
    for a in alphas:
        P, n = _profile(head, a, psi)
        h = head.h(P[:, 1])
        # a ridge over the lip, thinning to the ends
        t = thick * (0.55 + 0.45 * np.cos(a * 2.6) ** 2) + 0.002 * np.exp(-((h - 0.23) / 0.03) ** 2)
        paths.append(P + n * t[:, None])
    a0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_top)])
    b0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_bot)])
    G = hk.sample_grid(paths, a0, b0, n_rows)
    # parted in the middle, grooves fanning out to the ends (cpl 2: the
    # middle column is the parting)
    hm.carve(G, head, 2, groove, "straight", part=True, cyclic=False, start=0.0, ramp=0.004,
             flat=0.25)
    # lock coordinate must be symmetric: columns -> u measured from the middle
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_FACE), pole=False, cyclic=False,
                 outward=hk.out_from(head.C))
    _edges_to_skin(m, head, 0.0025, 0.004)
    return m.arrays()


def beard(body, params, bottom, thick_full, n_cols=37, n_rows=12, jut=0.0, chest=False,
          bulge=0.006, cpl=3, groove=0.0045, tips=0.0, tex="straight", knob=0.022,
          recede=0.18, short=False, narrow=0.25):
    """bottom: knots (deg, h) of the lower outline toward the midline (the
    jaw sides, SIDE, are common to all). short: the beard follows under the
    jaw to the throat and stops (no hanging mass). params['over']: a hood
    worn DOWN whose cape the beard lies on; params['trim']: 'coif' | 'hood'
    -> the sideburns stop at its edge."""
    head = hk.Head(body)
    m = tailor.Mesh()
    # columns symmetric about the chin, an odd count so one runs down the middle
    alphas = np.radians(np.linspace(-SPAN, SPAN, n_cols))
    trim = params.get("trim") in ("coif", "hood")
    y_top = head.y(hk.knots(alphas, BEARD_TOP_TRIM if trim else BEARD_TOP))
    last = max(a for a, _ in bottom)
    bot = list(bottom) + [k for k in SIDE if k[0] > last + 4]
    y_bot = head.y(hk.knots(alphas, bot))
    deg = np.abs(np.degrees(alphas))
    if tips:
        # (was hm.tip_ends: a point per lock) a few big lobes
        y_bot = y_bot - hk.smoothstep(55, 35, deg) * hm.lock_drop(alphas * 0.07, max(tips, 0.014),
                                                                   (0.02, 0.04), salt=21)
    y_bot = np.minimum(y_bot, y_top - 0.012)

    def thick(h, ht, a):
        d = np.degrees(abs(a))
        fade = hk.smoothstep(ht + 0.005, ht - 0.10, h)         # thin where it starts on the cheek
        chin = hk.smoothstep(0.30, 0.0, h)
        side = hk.smoothstep(SPAN, SPAN - 35, d)
        t = (0.45 * thick_full + 0.55 * thick_full * chin) * (0.35 + 0.65 * side)
        return 0.0025 + t * (0.25 + 0.75 * fade)

    extra = None
    if params.get("over") in ("chaperon", "cowl"):
        Vc, Fc = hk.neutral_item_positions(params["over"], {"wear": "down"}, body)
        Nc = base.vertex_normals(Vc, Fc)
        Pc, Ncs = hk.dense_samples(Vc, Nc, Fc, k=2)
        extra = Pc + Ncs * 0.012
    S, SN = head.S, head.SN
    low = S[:, 1] < head.y_chin - 0.02
    obst = S[low] + SN[low] * (0.016 if chest else 0.006)
    if chest:
        if params.get("on"):
            # a chest beard cut to lie ON what is worn there (plate's gorget, a
            # fur collar, a mantle's fur: head_plan.BEARD_ON_STYLES). Cut over the
            # tunic alone it lay inside the gorget, and the fit's layer push
            # then threw its lower half out vertex by vertex -- the knight's
            # beard "goes from straight to bushy at the bottom" (2026-11-11)
            from .coverkit import under_points_fitted
            obst = np.vstack([obst, under_points_fitted(body, 0.014, y_min=head.y_chest - 0.3,
                                                        on=params["on"])])
        else:
            obst = np.vstack([obst, hm.surface_samples_under(body, head.y_chest - 0.3, lift=0.012)])
    if extra is not None:
        obst = np.vstack([obst, extra])
    psi = np.radians(np.linspace(40, 176, 260))
    paths = []
    for j, a in enumerate(alphas):
        P, n = _profile(head, a, psi)
        h = head.h(P[:, 1])
        L = P + n * thick(h, head.h(y_top[j]), a)[:, None]
        ry = head.to_ry(L, a)
        s0 = hk.arc_at_y(ry, y_top[j])
        # where the face turns under (the jaw's underside): the free mass
        # leaves the face there
        k0 = int(np.searchsorted(-ry[:, 1], -y_top[j]))
        under = np.nonzero((n[:, 1] < -0.55) & (np.arange(len(n)) > k0))[0]
        y_turn = ry[under[0], 1] if len(under) else head.y_chin
        if short or y_bot[j] >= y_turn - 0.004:
            s1 = hk.arc_at_y(ry, y_bot[j])
            seg = hk.at_arc(ry, np.linspace(s0, s1, 18))
        else:
            s1 = hk.arc_at_y(ry, y_turn)
            seg = hk.at_arc(ry, np.linspace(s0, s1, 14))
            rc, yc = seg[-1]
            yy = np.linspace(yc, y_bot[j], 12)[1:]
            uu = (yc - yy) / (yc - y_bot[j])
            mid = np.cos(a) ** 6
            rr = rc - recede * (yc - yy) + bulge * np.sin(np.pi * uu) * (1 - 0.6 * uu) + jut * mid * uu ** 2
            ob = head.wedge(obst, a, 5.0)
            r_ob = np.full(len(yy), -np.inf)
            for i, y_ in enumerate(yy):
                q = ob[np.abs(ob[:, 1] - y_) < 0.006, 0]
                if len(q):
                    r_ob[i] = q.max()
            if chest and yc - y_bot[j] > 0.06:
                # a long beard falls from the chin as ONE STRAIGHT carved
                # wedge, standing off whatever it must clear (the taut line
                # from the chin over every obstacle), its gentle bulge on top.
                # (Laid point by point on what is under it, it followed the
                # gorget out and the chest back in, kinked at the gorget's
                # edge like card, and the lower half read as a second, bushy
                # beard -- the knight, 2026-11-11.) Only the columns that
                # really hang; the slope is taken a few cm below the turn and
                # capped (the short side columns, under the jaw beside a
                # pauldron, shot out sideways as spikes)
                dy = yc - yy
                ok = np.isfinite(r_ob) & (dy > 0.03)
                k = -recede
                if ok.any():
                    k = max(k, float(((r_ob[ok] - rc) / dy[ok]).max()))
                k = min(k, 0.8)
                rr = rc + k * dy + 0.5 * bulge * np.sin(np.pi * uu) * (1 - 0.6 * uu) + jut * mid * uu ** 2
                rr = np.maximum(rr, r_ob)
            else:
                rr = np.maximum(rr, r_ob)
            seg = np.vstack([seg, np.c_[rr, yy]])
            P3 = head.from_ry(seg, a)
            if narrow:
                # the hanging mass draws in toward the middle as it falls (a
                # column at a fixed azimuth would fan out across the chest)
                k = len(seg) - len(yy)
                P3[k:, 0] *= 1.0 - narrow * uu ** 0.8
            paths.append(P3)
            continue
        paths.append(head.from_ry(seg, a))
    b = np.array([hk.arc(P)[-1] for P in paths])
    G = hk.sample_grid(paths, np.zeros(len(paths)), b, n_rows, bias=1.0)
    hm.carve(G, head, cpl, groove, tex, part=False, cyclic=False, start=0.004, ramp=0.03,
             knob=knob, knob_depth=groove * 1.4, flat=0.3, wave=(0.35, 0.05))
    # the underside: turn the bottom row back in under the beard to the throat
    lastrow = G[-1]
    inner = np.zeros_like(lastrow)
    for j, a in enumerate(alphas):
        rb, yb = head.to_ry(lastrow[j][None], a)[0]
        near = head.wedge(S, a, 5.0)
        near = near[np.abs(near[:, 1] - yb) < 0.008]
        r_in = (near[:, 0].max() if len(near) else rb - 0.02) + 0.002
        r_in = min(r_in, rb - 0.006)
        inner[j] = head.from_ry([[r_in, yb + 0.006]], a)[0]
    midrow = 0.5 * (lastrow + inner) + np.array([0.0, -0.003, 0.0])
    G = np.concatenate([G, midrow[None], inner[None]], 0)
    y = G[..., 1]
    zones = np.full(G.shape[:2], Z_FACE)
    if chest:
        zones[y < head.y_chin - 0.06] = Z_CHEST
    zones[-2:] = np.where(zones[-2:] == Z_CHEST, Z_CHEST, Z_NAPE)
    hk.grid_mesh(m, G, zones, pole=False, cyclic=False,
                 outward=hk.out_from(head.C + np.array([0.0, 0.02, -0.03])))
    _edges_to_skin(m, head, 0.0022, 0.004)
    return m.arrays(), G


def beard_with_moustache(body, params, **kw):
    b, _ = beard(body, params, **kw)
    return hm.merge(b, moustache(body))
