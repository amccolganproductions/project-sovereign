"""hairkit -- hair shells (and the beards, which are hair too), built from
headkit's columns. Not a garment; the hair_* and beard_* modules call it.

A hair shell is one grid of columns round the head's vertical axis:
  * HUG styles (shorn, cropped, tonsure, the balding fringe, the smooth cap
    under coiled braids) follow the skull at a thickness, ray-cast from the
    head's centre, so they turn in at the nape like real close hair;
  * FALL styles (the rolled bob, long loose hair) follow the skull over the
    crown and then hang straight from where they leave it -- the taut chain
    over the head, neck and back in each column -- with the ends curled under.
Every column runs from the crown (or from a top line: a tonsure's shaven
crown, a balding man's bare pate) down to its own end height: that is how the
hairline, the fringe, the face opening and the length at the back are drawn,
all as smooth functions of the azimuth.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_FACE, Z_CHEST, Z_NAPE

PSI = np.radians(np.linspace(0.0, 168.0, 90))    # hug ray fan, from straight up


def column_alphas(n, start=0.0, stop=None, cyclic=True, dense=()):
    """Column azimuths (radians). dense: ((centre_deg, width_deg, gain), ...)
    packs columns where an edge runs steeply across them (the sides of a face
    opening), mirrored left/right; the density is 1 + gain * a bump there."""
    if cyclic:
        lo, hi = start, start + 360.0
    else:
        lo, hi = start, stop
    if not dense:
        if cyclic:
            return np.radians(start) + 2 * np.pi * np.arange(n) / n
        return np.radians(np.linspace(start, stop, n))
    x = np.linspace(lo, hi, 4001)
    d = np.ones_like(x)
    xa = np.abs((x + 180.0) % 360.0 - 180.0)
    for c, w, g in dense:
        d += g * np.exp(-((xa - c) / w) ** 2)
    cdf = np.r_[0.0, np.cumsum(0.5 * (d[1:] + d[:-1]) * np.diff(x))]
    cdf /= cdf[-1]
    u = np.arange(n) / n if cyclic else np.linspace(0, 1, n)
    return np.radians(np.interp(u, cdf, x))


def hug_shell(head, alphas, y_end, thick, y_top=None, n_rows=10, bias=1.0, cyclic=True,
              flutes=None):
    """Grid (rows, cols, 3) of a skull-hugging shell. y_end[j], y_top[j]:
    heights of the last and (unless a pole) first row in column j. thick(h,
    alpha) -> metres. flutes = (count, amplitude, h_from, h_to): shallow
    ridges radiating from the crown (combed hair, seen from above)."""
    paths = []
    for a in alphas:
        def t(P, n, a=a):
            h = head.h(P[:, 1])
            tt = thick(h, a)
            if flutes is not None:
                # ridges on a band between h0 and h1, none at the crown
                k, amp, h0, h1 = flutes
                w = hk.smoothstep(h0, h0 + 0.15, h) * hk.smoothstep(h1, h1 - 0.15, h)
                tt = tt + amp * np.cos(k * a) * w
            return tt
        paths.append(hk.hug_path(head, a, PSI, t))
    b = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_end)])
    a0 = np.zeros(len(paths)) if y_top is None else np.array(
        [hk.arc_at_y(P, y) for P, y in zip(paths, y_top)])
    return hk.sample_grid(paths, a0, b, n_rows, bias), paths


def fall_paths(head, alphas, y_end, thick, clear=0.012, extra=None, half_deg=6.0,
               flare=0.0, top_lift=None, land=None):
    """One taut fall path (3-D polyline) per column: over the head lifted by
    thick(h, alpha), over the body below lifted by `clear`, and over the
    `extra` points (anything worn under, already lifted) -- down to y_end.

    land[j] True: that column falls STRAIGHT from the widest point of the
    head and stops where it lands on the body (a shoulder), however low
    y_end[j] asks -- hair lies on a shoulder, it does not drape over it like
    a cape. The end height actually used is returned too. (The arms are
    left out: the rest pose holds them out, where hair never lies.)"""
    S, SN = head.no_arms() if hasattr(head, "no_arms") else (head.S, head.SN)
    h = head.h(S[:, 1])
    on_head = S[:, 1] > head.y_chin - 0.02
    paths, ends = [], []
    for j, (a, ye) in enumerate(zip(alphas, y_end)):
        t = np.where(on_head, thick(h, a), clear)
        L = S + SN * t[:, None]
        pts = head.wedge(L, a, half_deg)
        if extra is not None and len(extra):
            pts = np.vstack([pts, head.wedge(extra, a, half_deg)])
        if land is not None and land[j]:
            hp = head.wedge(L[on_head], a, half_deg)
            r_fall = hp[:, 0].max()
            below = pts[(pts[:, 1] < head.y_chin - 0.02) & (pts[:, 0] >= r_fall - 0.004)]
            if len(below):
                ye = max(ye, below[:, 1].max() + 0.002)
        lift = thick(np.array([1.0]), a)[0] if top_lift is None else top_lift
        top = np.array([0.0, head.y_crown + lift])
        H = hk.fall_path(head, a, top, ye, pts, flare=flare)
        paths.append(head.from_ry(H, a))
        ends.append(ye)
    return paths, np.array(ends)


def loop_alpha(head, P):
    return np.arctan2(P[:, 0] - head.axis[0], P[:, 2] - head.axis[1])


def radial(head, P):
    d = P - np.array([head.axis[0], 0.0, head.axis[1]])
    d[:, 1] = 0.0
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)


def add_strands(head, G, count, amp, from_row=0.3, spare_front=None):
    """Soft vertical waves round the hanging hair (strands), growing toward
    the ends: G is modified in place. spare_front=(deg0, deg1): no waves in
    front of |azimuth| deg0, full from deg1 (a fringe stays a clean line)."""
    R, Cn = G.shape[:2]
    for r in range(R):
        w = hk.smoothstep(from_row, 1.0, r / (R - 1))
        P = G[r]
        a = loop_alpha(head, P)
        k = np.ones(len(a))
        if spare_front is not None:
            k = hk.smoothstep(spare_front[0], spare_front[1], np.degrees(np.abs(a)))
        G[r] = P + radial(head, P) * (amp * w * k * np.cos(count * a))[:, None]
    return G


# ---------------------------------------------------------------------------
# coiled braids
# ---------------------------------------------------------------------------
def torus(m, centre, axis, R, r, nu=12, nv=6, zone=Z_SCALP, flatten=0.7, open_back=True):
    """A ring (a coil of braid): major radius R round `axis`, tube radius r,
    the tube flattened along the axis by `flatten`. open_back: the tube is
    left open where it lies against the head (no hidden inner half -- which
    the fit's skin push, finding the skull "outside" it, drove into the head)."""
    axis = axis / np.linalg.norm(axis)
    t1 = np.cross(axis, [0.0, 1.0, 0.0])
    if np.linalg.norm(t1) < 1e-6:
        t1 = np.cross(axis, [1.0, 0.0, 0.0])
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(axis, t1)
    u = 2 * np.pi * np.arange(nu) / nu
    if open_back:
        v = np.linspace(-np.pi / 2 + 0.75, 1.5 * np.pi - 0.75, nv)
    else:
        v = 2 * np.pi * np.arange(nv) / nv
    P = []
    for uu in u:
        c = centre + R * (np.cos(uu) * t1 + np.sin(uu) * t2)
        rd = np.cos(uu) * t1 + np.sin(uu) * t2
        for vv in v:
            P.append(c + r * np.cos(vv) * rd + r * flatten * np.sin(vv) * axis)
    ids = m.add(np.array(P), zone).reshape(nu, nv)
    F = []
    for i in range(nu):
        for j in range(nv - 1 if open_back else nv):
            a, b = ids[i, j], ids[(i + 1) % nu, j]
            c_, d = ids[i, (j + 1) % nv], ids[(i + 1) % nu, (j + 1) % nv]
            F += [(a, b, d), (a, d, c_)]
    F = np.array(F)
    # outward: away from the tube's own centre line
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    k = F[:, 0]
    iu = np.array([np.nonzero(ids == x)[0][0] for x in k])
    core = centre + R * (np.cos(u[iu])[:, None] * t1 + np.sin(u[iu])[:, None] * t2)
    if (((cen - core) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return ids


def dome(m, centre, axis, R, height, nu=10, nv=3, zone=Z_SCALP):
    """A low dome (the centre of a coil) sitting on `axis`."""
    axis = axis / np.linalg.norm(axis)
    t1 = np.cross(axis, [0.0, 1.0, 0.0])
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(axis, t1)
    pole = m.add((centre + axis * height)[None], zone)[0]
    rings = []
    for k in range(1, nv + 1):
        ph = (np.pi / 2) * k / nv
        rr = R * np.sin(ph)
        hh = height * np.cos(ph)
        u = 2 * np.pi * np.arange(nu) / nu
        P = centre + hh * axis + rr * (np.cos(u)[:, None] * t1 + np.sin(u)[:, None] * t2)
        rings.append(m.add(P, zone))
    F = []
    r0 = rings[0]
    for i in range(nu):
        F.append((pole, r0[i], r0[(i + 1) % nu]))
    for a_, b_ in zip(rings[:-1], rings[1:]):
        for i in range(nu):
            F += [(a_[i], b_[i], b_[(i + 1) % nu]), (a_[i], b_[(i + 1) % nu], a_[(i + 1) % nu])]
    F = np.array(F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    if (((cen - centre) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return rings[-1]


# ---------------------------------------------------------------------------
# the close crops: shorn, cropped, tonsure -- and the balding horseshoe of any
# of them
# ---------------------------------------------------------------------------
# hairline, h by |azimuth| (deg): forehead, temple recess, the sideburn in
# front of where an ear would be, round behind it, the nape
HAIRLINE = [(0, 0.80), (30, 0.79), (48, 0.71), (64, 0.53), (80, 0.35), (96, 0.34),
            (116, 0.26), (145, 0.10), (180, 0.05)]
# the balding horseshoe: the bare pate reaches back to the crown; the fringe
# runs from the temples round the back
BALD_RANGE = (64.0, 296.0)
BALD_TOP = [(64, 0.44), (80, 0.55), (100, 0.62), (140, 0.68), (180, 0.70)]
BALD_END = [(64, 0.40), (80, 0.35), (96, 0.34), (116, 0.26), (145, 0.10), (180, 0.05)]


def crop_author(body, params, thick, hairline=HAIRLINE, top=None, flutes=None,
                n_cols=40, n_rows=9, roll=0.0025, depth=0.006, bias=1.0):
    """A skull-hugging crop. `top`: knots for a top line (a tonsure's shaven
    crown); params['balding']: the horseshoe fringe instead of a full head."""
    head = hk.Head(body)
    m = tailor.Mesh()
    if params.get("balding"):
        alphas = np.radians(np.linspace(*BALD_RANGE, 26))
        y_top = head.y(hk.knots(alphas, BALD_TOP))
        y_end = head.y(hk.knots(alphas, BALD_END))
        G, _ = hug_shell(head, alphas, y_end, thick, y_top=y_top, n_rows=5, cyclic=False)
        zones = np.full(G.shape[:2], Z_SCALP)
        hk.grid_mesh(m, G, zones, pole=False, cyclic=False, outward=hk.out_from(head.C))
    else:
        alphas = column_alphas(n_cols, dense=((70, 22, 0.9),))
        y_end = head.y(hk.knots(alphas, hairline))
        y_top = None if top is None else head.y(hk.knots(alphas, top))
        G, _ = hug_shell(head, alphas, y_end, thick, y_top=y_top, n_rows=n_rows, bias=bias,
                         flutes=flutes)
        zones = np.full(G.shape[:2], Z_SCALP)
        hk.grid_mesh(m, G, zones, pole=top is None, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=roll, depth=depth)
    return m.arrays()


# ---------------------------------------------------------------------------
# beards: a sculpted mass on the lower front of the egg, where a jaw would be
# ---------------------------------------------------------------------------
# top line, h by |azimuth|: the moustache's top on the midline, down to the
# corners of the mouth, up the cheeks to the sideburns (where the hair meets it)
BEARD_TOP = [(0, 0.268), (5, 0.285), (14, 0.28), (26, 0.24), (42, 0.27), (62, 0.36), (82, 0.46), (96, 0.52)]
# ... and under a coif (or a hood worn up) the sideburns stop at its edge
BEARD_TOP_TRIM = [(0, 0.268), (5, 0.285), (14, 0.28), (26, 0.24), (42, 0.30), (62, 0.32), (96, 0.32)]
BEARD_SPAN = 96.0          # the beard runs round the front to +-this azimuth
BEARD_SIDE = [(62, 0.04), (80, 0.24), (96, 0.42)]   # every beard's jaw-side bottom line


def beard_author(body, params, bottom, thick_full, n_cols=16, n_rows=6, jut=0.0,
                 chest=False, dense=((0, 22, 1.0),), bulge=0.006):
    """bottom: knots (deg, h) of the lower outline toward the midline (the jaw
    sides, BEARD_SIDE, are common to all); thick_full: thickness (m) over the
    chin and below; jut: the bottom pushed forward on the midline (a pointed
    or forked beard); chest: the lower beard lies on (and is bound to) the
    chest. params['over']: a hood worn DOWN ("chaperon" | "cowl") whose cape
    the beard lies on; params['trim']: "coif" | "hood" -> the sideburns stop
    at its edge."""
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = column_alphas(n_cols, -BEARD_SPAN, BEARD_SPAN, cyclic=False, dense=dense)
    trim = params.get("trim") in ("coif", "hood")
    y_top = head.y(hk.knots(alphas, BEARD_TOP_TRIM if trim else BEARD_TOP))
    last = max(a for a, _ in bottom)
    bot = list(bottom) + [k for k in BEARD_SIDE if k[0] > last + 5]
    y_bot = head.y(hk.knots(alphas, bot))
    y_bot = np.minimum(y_bot, y_top - 0.012)

    def thick(h, yt, a):
        ht = head.h(yt)
        fade = hk.smoothstep(ht, ht - 0.14, h)          # thin where it starts on the cheek
        chin = hk.smoothstep(0.35, 0.05, h)
        # a moustache ridge over the upper lip
        lip = 0.0035 * np.exp(-((h - 0.235) / 0.035) ** 2) * np.cos(a) ** 8
        # and thin toward the sideburns, where it meets the hair
        side = hk.smoothstep(BEARD_SPAN, BEARD_SPAN - 30, np.degrees(abs(a)))
        return 0.0018 + (0.6 * thick_full + 0.4 * thick_full * chin) * fade * (0.35 + 0.65 * side) + lip

    extra = None
    if params.get("over") in ("chaperon", "cowl"):
        # the hood as it is cut: over the wardrobe pieces it is worn on, if any
        hp = {"wear": "down", **({"on": params["on"]} if params.get("on") else {})}
        Vc, Fc = hk.neutral_item_positions(params["over"], hp, body)
        Nc = base.vertex_normals(Vc, Fc)
        Pc, Ncs = hk.dense_samples(Vc, Nc, Fc, k=2)
        extra = Pc + Ncs * 0.012
    if params.get("on"):
        # a mantle's fur collar, a chain of office, a gorget: the beard lies on them
        from .coverkit import worn_points
        W = worn_points(body, params["on"], 0.012)
        extra = W if extra is None else np.vstack([extra, W])
    S, SN = head.S, head.SN
    # what the beard may lie on below the chin: the neck and chest (a long
    # beard), and a hood's cape worn down
    low = S[:, 1] < head.y_chin - 0.03
    obst = S[low] + SN[low] * (0.02 if chest else 0.006)
    if extra is not None:
        obst = np.vstack([obst, extra])
    psi = np.radians(np.linspace(35, 172, 170))
    paths = []
    for j, a in enumerate(alphas):
        # over the face: the skull itself, lifted by the beard's thickness --
        # the egg recedes to its chin and the beard follows it (a beard
        # falling straight from the lip stood off the egg like a beak)
        P, n = head.raycast(head.ray(np.full(len(psi), a), psi))
        L = P + n * thick(head.h(P[:, 1]), y_top[j], a)[:, None]
        ry = head.to_ry(L, a)
        y_c = max(y_bot[j], head.y_chin)
        s0, s1 = hk.arc_at_y(ry, y_top[j]), hk.arc_at_y(ry, y_c)
        seg = hk.at_arc(ry, np.linspace(s0, s1, 16))
        if y_bot[j] < y_c - 1e-4:
            # below the chin: a rounded mass that keeps receding a little,
            # lying on whatever is under it
            rc, yc = seg[-1]
            yy = np.linspace(yc, y_bot[j], 14)[1:]
            u = (yc - yy) / (yc - y_bot[j])
            mid = np.cos(a) ** 6
            rr = rc - 0.2 * (yc - yy) + bulge * np.sin(np.pi * u) * (1 - 0.6 * u) + jut * mid * u ** 2
            ob = head.wedge(obst, a, 5.0)
            for i, y_ in enumerate(yy):
                q = ob[np.abs(ob[:, 1] - y_) < 0.006, 0]
                if len(q):
                    rr[i] = max(rr[i], q.max())
            seg = np.vstack([seg, np.c_[rr, yy]])
        paths.append(head.from_ry(seg, a))
    b = np.array([hk.arc(P)[-1] for P in paths])
    G = hk.sample_grid(paths, np.zeros(len(paths)), b, n_rows, bias=1.0)
    waves = 0.0022 * np.cos(17 * alphas)
    for r in range(G.shape[0]):
        w = hk.smoothstep(head.y_chin + 0.03, head.y_chin - 0.02, G[r, :, 1])
        G[r] += radial(head, G[r]) * (waves * w)[:, None]
    # the underside: turn the bottom row back in under the beard to the throat
    lastrow = G[-1]
    inner = np.zeros_like(lastrow)
    for j, a in enumerate(alphas):
        rb, yb = head.to_ry(lastrow[j][None], a)[0]
        near = head.wedge(S, a, 5.0)
        near = near[np.abs(near[:, 1] - yb) < 0.008]
        r_in = (near[:, 0].max() if len(near) else rb - 0.02) + 0.001
        r_in = min(r_in, rb - 0.006)
        inner[j] = head.from_ry([[r_in, yb + 0.004]], a)[0]
    midrow = 0.5 * (lastrow + inner) + np.array([0.0, 0.002, 0.0])
    G = np.concatenate([G, midrow[None], inner[None]], 0)
    y = G[..., 1]
    zones = np.full(G.shape[:2], hk.Z_FACE)
    if chest:
        zones[y < head.y_chin - 0.06] = hk.Z_CHEST
    zones[-2:] = hk.Z_NAPE
    hk.grid_mesh(m, G, zones, pole=False, cyclic=False,
                 outward=hk.out_from(head.C + np.array([0.0, 0.02, -0.03])))
    hk.roll_all(m, roll=0.0018, depth=0.004)
    return m.arrays()


def moustache_author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = column_alphas(14, -44.0, 44.0, cyclic=False)
    y_top = head.y(hk.knots(alphas, [(0, 0.29), (22, 0.275), (44, 0.2)]))
    y_bot = head.y(hk.knots(alphas, [(0, 0.2), (18, 0.18), (32, 0.11), (44, 0.06)]))
    psi = np.radians(np.linspace(60, 160, 160))
    paths = [hk.hug_path(head, a, psi, 0.0045 + 0.0045 * np.cos(a * 2.0) ** 2) for a in alphas]
    a0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_top)])
    b0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_bot)])
    G = hk.sample_grid(paths, a0, b0, 3)
    hk.grid_mesh(m, G, np.full(G.shape[:2], hk.Z_FACE), pole=False, cyclic=False,
                 outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.003, depth=0.004)
    return m.arrays()


# ---------------------------------------------------------------------------
# what shows under a coif: the hair from inside its edge at the sides and
# nape down to the style's own length
# ---------------------------------------------------------------------------
NAPE_SPAN = (86.0, 274.0)


def nape_author(body, params, y_end_fn, thick=0.0045, clear=0.014, curl_r=0.007,
                n_cols=21, n_rows=6, carved=None, fringe=False):
    """y_end_fn(head, alphas) -> the style's own end heights. The piece hugs
    the skull (thinner than the coif over it) from 1.2 cm inside the coif's
    edge down to that edge, then falls to the style's length.
    carved (default: on the ship bake, where the hair is carved): below the
    edge it is a carved mass like the rest of the hair (carve_under_coif);
    fringe: and a short carved fringe below the coif's brow edge."""
    if carved is None:
        carved = hk.ship_head() is not None
    from .coverkit import COIF_EDGE
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = np.radians(np.linspace(*NAPE_SPAN, n_cols))
    y_edge = head.y(hk.knots(alphas, COIF_EDGE))
    y_end = np.minimum(y_end_fn(head, alphas), y_edge - 0.012)
    S, SN = head.S, head.SN
    low = S[:, 1] < y_edge.min() + 0.02
    obst = S[low] + SN[low] * clear
    if carved:
        # and what is worn under, as the fit leaves it (a shoulder-length bob
        # under a coif went in through the tunic's back)
        from .coverkit import under_points_fitted
        U = under_points_fitted(body, 0.012, y_min=head.y_shoulder - 0.3)
        obst = np.vstack([obst, U[U[:, 1] < y_edge.min() + 0.02]])
    psi = np.radians(np.linspace(40, 172, 200))
    paths = []
    for a, ye, yd in zip(alphas, y_edge, y_end):
        P = hk.hug_path(head, a, psi, thick)
        ry = head.to_ry(P, a)
        s0, s1 = hk.arc_at_y(ry, ye + 0.012), hk.arc_at_y(ry, ye - 0.002)
        seg = hk.at_arc(ry, np.linspace(s0, s1, 6))
        pts = head.wedge(obst, a, 6.0)
        H = hk.fall_path(head, a, seg[-1], yd, pts)
        seg = np.vstack([seg, H[1:]])
        paths.append(head.from_ry(seg, a))
    G = hk.sample_grid(paths, np.zeros(n_cols), np.array([hk.arc(P)[-1] for P in paths]),
                       n_rows if not carved else max(n_rows, 7))
    if carved:
        return carve_under_coif(m, head, G, alphas, y_edge, fringe)
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.02, Z_FALL, Z_BACK)
    hk.grid_mesh(m, G, zones, pole=False, cyclic=False, outward=hk.out_from(head.C))
    F = np.array(m.F)
    loop = base.boundary_loops(F)[0]
    hk.curl(m, loop, curl_r, 2 * curl_r, segs=2)
    return m.arrays()


def carve_under_coif(m, head, G, alphas, y_edge, fringe, cpl=3, groove=0.0065, tips=0.014):
    """What shows of a carved style under a coif, carved like the rest of
    the hair: below the coif's edge the piece thickens to a carved mass
    (grooves, lock points at the ends, the edge curled under to show its
    thickness); above the edge, inside the coif, it stays a thin shell. And
    (fringe) a short carved fringe below the coif's brow edge."""
    from . import hairmass as hm
    from .coverkit import COIF_EDGE
    R, C = G.shape[:2]
    # thicken below the coif's edge (outward from the head's axis)
    ax = np.array([head.axis[0], 0.0, head.axis[1]])
    below = hk.smoothstep(0.0, 0.025, y_edge[None, :] - G[..., 1])
    d = G - ax
    d[..., 1] = 0.0
    d /= np.maximum(np.linalg.norm(d, axis=-1, keepdims=True), 1e-9)
    G = G + d * (0.0065 * below)[..., None]
    # lock points at the ends: the lock centres run on past the grooves
    u = hm.lock_coord(C, cpl)
    c = 1.0 - np.abs((u % 1.0) - 0.5) * 2.0
    last = G[-1].copy()
    prev = G[-2]
    t = last - prev
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-9)
    # (was a point per lock, tips * c ** 0.8) a few big lobes along the last row
    along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(last, axis=0), axis=1))])
    G[-1] = last + t * hm.lock_drop(along, 4.5 * tips, (0.04, 0.08), salt=41)[:, None]
    hm.carve(G, head, cpl, groove * 1.0, "straight", cyclic=False, start=0.012, ramp=0.02)
    # the grooves only below the edge (inside the coif it is a plain shell)
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.02, Z_FALL, Z_BACK)
    hk.grid_mesh(m, G, zones, pole=False, cyclic=False, outward=hk.out_from(head.C))
    hm.finish(m, head, 0.006, 0.010, segs=2)
    if fringe:
        fringe_under_coif(m, head)
    return m.arrays()


# the fringe below a coif's brow edge: h of its lower edge by |azimuth|
COIF_FRINGE = [(0, 0.665), (20, 0.67), (34, 0.69), (46, 0.72)]


def fringe_under_coif(m, head, n_cols=13, cpl=3, n_rows=4):
    """A short carved fringe on the brow, from inside the coif's edge to
    about 3 cm below it, its locks pointed and its edge curled under."""
    from . import hairmass as hm
    from .coverkit import COIF_EDGE
    alphas = np.radians(np.linspace(-46.0, 46.0, n_cols))
    y_top = head.y(hk.knots(alphas, COIF_EDGE) + 0.05)
    y_bot = head.y(hk.knots(alphas, COIF_FRINGE))
    edge = head.y(hk.knots(alphas, COIF_EDGE))
    deg = np.abs(np.degrees(alphas))
    u = hm.lock_coord(n_cols, cpl)
    c = 1.0 - np.abs((u % 1.0) - 0.5) * 2.0
    y_bot = y_bot - hm.lock_drop(alphas * hm.LOCK_R, 0.014, (0.022, 0.04), salt=42) * hk.smoothstep(46, 30, deg)
    # thin inside the coif, a carved 1 cm below its edge
    psi = np.radians(np.linspace(5, 120, 160))
    paths = [hk.hug_path(head, a, psi, lambda P, n, a=a: 0.0045 + 0.0055 * hk.smoothstep(
        0.0, 0.02, float(head.y(hk.knots(np.array([a]), COIF_EDGE))[0]) - P[:, 1])) for a in alphas]
    a0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_top)])
    b0 = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_bot)])
    G = hk.sample_grid(paths, a0, b0, n_rows)
    hm.carve(G, head, cpl, 0.004, "straight", cyclic=False, start=0.03, ramp=0.01)
    n0 = len(m.F)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=False, cyclic=False,
                 outward=hk.out_from(head.C))
    F = np.array(m.F)
    loop = base.boundary_loops(F[n0:])[0]
    hk.curl(m, loop, 0.004, 0.007, segs=2, F=F)
    return m
