"""longkit -- LONG LOOSE hair as ONE carved mass: the shoulder bob continued
down. Over the head it is the bob exactly (a helmet of hair combed from the
crown, straight planes, a clean parted fringe line, the sides of the face
framed); below the ear the same mass, with the same few deep grooves running
on unbroken, divides over each shoulder:

  * the BACK: a broad panel lying ON the back, a little narrower than the
    shoulders and widening a little as it falls, down to the length the style
    names (the shoulder blades, or the waist);
  * the FRONT: one thick hank each side that comes forward over the top of
    the shoulder close to the neck and lies flat on the chest;
  * over the shoulder top between them the hair ends (it parts there), so the
    neck and collar show between the hanks in profile.

Every end finishes in a row of blunt carved points and every free edge is
curled under to show the mass's thickness (a carved block, not a sheet).

Why not radial columns all the way down (hairmass.fall_mass): a column in a
half-plane round the head's axis at 120 degrees lands on the corner of the
shoulder blade, at the full width of the shoulders -- the hair became a cape
or a hood. Why not separate locks (the old lockkit): two stiff tapering strips
flaring off the neck ("bunny ears"), with a fin where each left the cap.

So below the leave line each column hangs in a VERTICAL SLAB (a plane of
constant x): its x moves from where it leaves the head to its place in the
panel (or the hank), and in that slab it is the taut chain over the body and
whatever is worn there, ending ON the body. Slabs keep neighbouring columns
side by side down a broad back, and never reach the upper arm: the panel's
half-width is a fraction of the shoulder joint's x, and the arms are left out
of everything the hair rests on (it never depends on where they hang).

Not a garment; hair_long_loose calls it.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor, hairkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST

# the face line, h by |azimuth| (the shoulder bob's): the fringe, down the
# side of the face to the jaw; columns past FRONT[0] hang
FACE_LINE = [(0, 0.645), (24, 0.645), (38, 0.60), (48, 0.40), (56, 0.22)]
FRONT = (55.0, 101.0)         # |azimuth| of the columns that come forward onto the chest
BACK0 = 114.0                # from here round the back: the back panel
H_LEAVE = 0.17                # where the hanging columns leave the head (h)
HANG_GROOVE = 1.6           # groove depth down the fall, x the head's
BULGE = 0.012                # how far the middle of the panel / a hank stands proud of its edges


def thick(h, a):
    """The bob's thickness over the head (shoulder bob)."""
    front = np.cos(a) > 0.55
    t = 0.017 + 0.005 * hk.smoothstep(0.75, 0.3, h)
    return np.where(front, t - 0.005 * hk.smoothstep(0.85, 0.66, h), t)


def lengths(head, kind):
    """(y_back, y_front): where the back panel's middle and the front hanks end."""
    if kind == "waist":
        return head.y_hip + 0.07, head.y_chest - 0.17
    return head.y_shoulder - 0.40 * (head.y_shoulder - head.y_hip), head.y_chest - 0.06


def obstacles(head, body, y_max, clear, under_lift, on=None):
    """What the hanging hair rests on (neutral, rest pose), lifted: the body
    without the arms, and the loosest garments worn under (and the wardrobe
    pieces it is worn ON), never the sleeves (the A-pose holds them out)."""
    S, SN = head.no_arms()
    sel = S[:, 1] < y_max
    pts = S[sel] + SN[sel] * clear
    from .coverkit import under_points_fitted as under_points
    under = under_points(body, under_lift, y_min=head.y_hip - 0.1, on=on)
    under = under[under[:, 1] < y_max]
    x_sh = abs(float(body.joint("upperarm.L")[0]))
    under = under[(np.abs(under[:, 0]) < x_sh - 0.01) | (under[:, 1] > head.y_shoulder + 0.03)]
    return np.vstack([pts, under])


def slab_chain(obs, p0, x_of_y, y_end, sign, n, lie=None):
    """The taut chain from p0 down to y_end in the slab x = x_of_y(y), over the
    obstacle points there; sign +1: the body is behind (the front), -1: the
    back. Ends ON what is under it at y_end. -> (n, 3) points."""
    ys = np.linspace(p0[1], y_end, 90)
    xs = x_of_y(ys)
    pts = []
    for y, x in zip(ys[1:], xs[1:]):
        q = obs[(np.abs(obs[:, 1] - y) < 0.006) & (np.abs(obs[:, 0] - x) < 0.011)]
        if len(q):
            pts.append([(sign * q[:, 2]).max(), y])
    pts = np.array(pts) if pts else np.zeros((0, 2))
    top = np.array([sign * p0[2], p0[1]])
    if lie is not None:
        # LIE on what is there: hang plumb from the head until the body
        # comes out to meet it (the top of the shoulder), then lie on it,
        # easing back toward it by `lie` m per m below an overhang -- a taut
        # chain from the jaw to the bust stood the hank off the side of the
        # neck in the air ("flaring away from the neck")
        yy = np.linspace(p0[1], y_end, 60)
        fl = np.full(len(yy), -np.inf)
        if len(pts):
            for i, y in enumerate(yy):
                q = pts[np.abs(pts[:, 1] - y) < 0.006, 0]
                if len(q):
                    fl[i] = q.max()
        r = np.empty(len(yy))
        r[0] = top[0]
        for i in range(1, len(yy)):
            r[i] = max(fl[i], r[i - 1] - lie * (yy[i - 1] - yy[i]))
        for _ in range(4):
            sm = r.copy()
            sm[1:-1] = 0.5 * r[1:-1] + 0.25 * (r[:-2] + r[2:])
            r = np.maximum(sm, fl)
        H = np.c_[r, yy]
        L = hk.arc(H)
        ry = hk.at_arc(H, np.linspace(0.0, L[-1], n))
        return np.c_[x_of_y(ry[:, 1]), ry[:, 1], sign * ry[:, 0]]
    low = pts[pts[:, 1] < y_end + 0.02] if len(pts) else pts
    if len(low):
        rb = low[:, 0].max()
    elif len(pts):
        rb = pts[:, 0].max()
    else:
        rb = top[0]
    H = tailor._outer_chain(top, np.array([rb, y_end]), pts)
    L = hk.arc(H)
    s = np.linspace(0.0, L[-1], n)
    ry = hk.at_arc(H, s)
    return np.c_[x_of_y(ry[:, 1]), ry[:, 1], sign * ry[:, 0]]


def long_grid(body, kind="long", n_locks=12, cpl=4, n_up=11, n_low=None, tips=0.022,
              clear=0.016, groove=0.011, on=None, thick_fn=None, face_line=None, face_fn=None,
              hank_w=0.40, front=None, back0=None):
    """The mass as one grid (rows, cols, 3) and its masks. Returns dict:
    G, alphas, u (lock coordinate), R1 (the leave row), strips (lists of
    column indices hanging below it, in order), side (+1 front / -1 back per
    strip), head. thick_fn / face_line: the head part's thickness and the
    face columns' ends (under a coif: thin, and the fringe below its edge);
    face_fn(alphas) -> h: the face columns' ends when they are not the same
    both sides (a side parting). hank_w: each front hank's width, x the
    shoulder joint's x. front / back0 (2026-12-10 lane H1, hair_half_up): the |azimuth| span
    of the front hanks and where the back panel begins (default FRONT, BACK0); an empty span
    (front=(a, a)) makes no front hanks, every column before `a` a face column."""
    FRONT_ = FRONT if front is None else front          # 2026-12-10 lane H1
    BACK0_ = BACK0 if back0 is None else back0          # 2026-12-10 lane H1
    thick_ = thick if thick_fn is None else thick_fn
    face_line = FACE_LINE if face_line is None else face_line
    head = hk.Head(body)
    alphas = hm.columns(n_locks, cpl)
    C = len(alphas)
    u = hm.lock_coord(C, cpl, part=False)        # (the bob's: a lock on the brow, no parting)
    a_s = np.angle(np.exp(1j * alphas))                  # signed azimuth (+ = the figure's left)
    deg = np.abs(np.degrees(a_s))
    y_leave = head.y(H_LEAVE)
    y_back, y_front = lengths(head, kind)
    if n_low is None:
        n_low = 16 if kind == "waist" else 11

    is_front = (deg >= FRONT_[0]) & (deg < FRONT_[1])
    is_back = deg >= BACK0_
    hang = is_front | is_back
    # the radial part: crown -> the face line (face columns) or the leave
    # line (everything else; the shoulder columns end there, with points)
    c = 1.0 - np.abs((u % 1.0) - 0.5) * 2.0               # 0 at a groove, 1 at a lock centre
    h_face = hk.knots(alphas, face_line) if face_fn is None else face_fn(alphas)
    y_rad = np.where(deg < FRONT_[0], head.y(h_face), y_leave)
    shoulder = ~hang & (deg >= FRONT_[0])
    w_face = hk.smoothstep(34.0, 52.0, deg)
    # (the ends were a point per lock, tips * c ** 0.8: a row of fine teeth. Now a few big
    # lobes of uneven length, hm.lock_drop, seeded per soul)
    rad_drop = hm.lock_drop(alphas * hm.LOCK_R, 1.1 * tips, (0.028, 0.05), salt=31, period=2 * np.pi * hm.LOCK_R)
    y_rad = np.where(hang, y_rad, y_rad - rad_drop * np.where(shoulder, 1.0, w_face))
    from .coverkit import under_points_fitted as under_points
    extra = under_points(body, 0.010 + 0.6 * groove, y_min=head.y_hip, on=on)
    extra = extra[extra[:, 1] < head.y_neck - 0.035]
    x_sh = abs(float(body.joint("upperarm.L")[0]))
    extra = extra[(np.abs(extra[:, 0]) < x_sh - 0.01) | (extra[:, 1] > head.y_shoulder + 0.03)]
    paths, _ = hairkit.fall_paths(head, alphas, y_rad, thick_, clear=0.013, extra=extra)
    b = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_rad)])
    Gu = hk.sample_grid(paths, np.zeros(C), b, n_up, bias=1.0)
    Gu[0] = Gu[0].mean(0)

    # the hanging part: per column a slab from where it leaves the head
    obs = obstacles(head, body, y_leave + 0.01, clear, 0.010 + 0.6 * groove, on=on)
    obs_front = obs[obs[:, 1] < head.y_chin - 0.012]       # (not the jaw: hair goes beside it)
    hw = head.half_w
    G = np.repeat(Gu[-1:], n_low, 0)
    G = np.concatenate([Gu, G], 0)
    # the back panel: its half-width under the shoulders, widening a little
    W_top = 0.60 * x_sh
    W_bot = 0.70 * x_sh
    back_cols = np.nonzero(is_back)[0]
    front_cols = np.nonzero(is_front)[0]
    span = 180.0 - BACK0_
    y_ends = np.zeros(C)
    x_back = np.sign(a_s) * (180.0 - deg) / span * W_bot          # metres across the back panel
    drop = np.zeros(C)
    drop[back_cols] = hm.lock_drop(x_back[back_cols], 3.5 * tips, (0.05, 0.09), salt=32)
    for sgn_, salt_ in ((1.0, 33), (-1.0, 34)):
        cols = front_cols[np.sign(a_s[front_cols]) == sgn_]
        if len(cols):
            f_ = (deg[cols] - FRONT_[0]) / (FRONT_[1] - FRONT_[0])
            drop[cols] = hm.lock_drop(f_ * hank_w * x_sh, 2.2 * tips, (0.03, 0.05), salt=salt_)
    for j in back_cols:
        w = (180.0 - deg[j]) / span                       # 0 on the midline, 1 at the panel's edge
        sgn = np.sign(a_s[j]) if deg[j] < 179.9 else 0.0
        # the ends: a shallow U (the middle longest) and the lock points
        y_ends[j] = y_back + 0.05 * w ** 2 - drop[j]
    for j in front_cols:
        f = (deg[j] - FRONT_[0]) / (FRONT_[1] - FRONT_[0])   # 0 by the face, 1 at the shoulder
        # a blunt end (a pointed one read as a necktie), lock points on it
        y_ends[j] = y_front + 0.012 * (2 * f - 1) ** 2 - drop[j]
    settle_b, settle_f = 0.10, 0.12
    for j in np.nonzero(hang)[0]:
        p0 = Gu[-1, j]
        if is_back[j]:
            w = (180.0 - deg[j]) / span
            sgn = np.sign(a_s[j])
            Wy = lambda y: W_top + (W_bot - W_top) * hk.smoothstep(head.y_shoulder, y_back, y)
            tx = lambda y, w=w, sgn=sgn: sgn * w * Wy(y)
            sign, O, st = -1.0, obs, settle_b
        else:
            f = (deg[j] - FRONT_[0]) / (FRONT_[1] - FRONT_[0])
            sgn = np.sign(a_s[j])
            x_in = 0.62 * hw + 0.010
            tx = lambda y, f=f, sgn=sgn: sgn * (x_in + f * hank_w * x_sh * (1 + 0.12 * hk.smoothstep(
                head.y_shoulder, y_front, y)))
            sign, O, st = 1.0, obs_front, settle_f
        x0 = p0[0]
        xf = lambda y, tx=tx, x0=x0, st=st, y0=p0[1]: x0 + (tx(y) - x0) * hk.smoothstep(y0, y0 - st, y)
        P = slab_chain(O, p0, xf, y_ends[j], sign, n_low + 1, lie=0.25 if sign > 0 else None)
        # a carved mass is round across, not a flat sheet: the panel and each
        # hank stand proud along the middle, coming in to the edges
        wcross = w if is_back[j] else abs(2 * f - 1)
        bul = (BULGE if is_back[j] else 1.4 * BULGE) * (1.0 - wcross ** 2) * \
            hk.smoothstep(p0[1], p0[1] - 0.10, P[:, 1])
        P[:, 2] += sign * bul
        G[n_up + 1:, j] = P[1:]

    # the knee where each hanging column leaves the head for its slab (over a
    # mantle's collar or a gorget it turns out sharply): eased round, only
    # ever outward
    ax = np.array([head.axis[0], 0.0, head.axis[1]])
    for j in np.nonzero(hang)[0]:
        col = G[:, j]
        r0 = np.linalg.norm((col - ax)[:, [0, 2]], axis=1)
        lo, hi = max(n_up - 4, 1), min(n_up + 5, len(col) - 1)
        for _ in range(6):
            sm = col.copy()
            sm[lo:hi] = 0.5 * col[lo:hi] + 0.25 * (col[lo - 1:hi - 1] + col[lo + 1:hi + 1])
            r1 = np.linalg.norm((sm - ax)[:, [0, 2]], axis=1)
            ok = r1 >= r0 - 0.0005
            col = np.where(ok[:, None], sm, col)
        G[:, j] = col

    # strips: the back (one run of columns through 180) and each front hank
    def runs(cols):
        cols = sorted(cols)
        out, cur = [], [cols[0]]
        for k in cols[1:]:
            if k == cur[-1] + 1:
                cur.append(k)
            else:
                out.append(cur)
                cur = [k]
        out.append(cur)
        return out
    strips, sides = [], []
    for r in (runs(front_cols) if len(front_cols) else []):     # (none: lane H1's half-up)
        strips.append(r)
        sides.append(1.0)
    br = runs(back_cols)
    if len(br) == 1:
        strips.append(br[0])
    else:
        # the run wraps through the last column to the first: join them in order
        lo = [r for r in br if r[0] > C // 2]
        hi = [r for r in br if r[0] <= C // 2]
        strips.append(sum(lo, []) + sum(hi, []))
    sides.append(-1.0)
    return dict(G=G, alphas=alphas, u=u, R1=n_up, strips=strips, sides=sides, head=head,
                hang=hang, front=is_front, back=is_back)


def carve_long(D, cpl, groove, tex="straight", wave=(0.25, 0.10), start=0.035, ramp=0.06,
               part_depth=0.0):
    """The bob's carving over the whole mass, the grooves running on unbroken
    from the head down each strip. Straight: plain planes and V grooves;
    wavy: every row slides sideways by a sine of the arc length (the grooves
    run as S-curves)."""
    G, head, R1 = D["G"], D["head"], D["R1"]
    u = D["u"]
    R, C = G.shape[:2]
    s = hm.arc_rows(G)
    w = hk.smoothstep(start, start + ramp, s)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * D["alphas"]))))
    if tex == "wavy":
        amp, lam = wave
        shift = amp * cpl * np.sin(2 * np.pi * s / lam) * w
        shift = shift * hk.smoothstep(55.0, 85.0, deg)[None, :]
        Gu = hm.slide_rows(G[:R1 + 1], shift[:R1 + 1], cyclic=True)
        G[:R1 + 1] = Gu
        for cols in D["strips"]:
            sub = G[R1:, cols]
            sub = hm.slide_rows(sub, shift[R1:, cols], cyclic=False)
            G[R1 + 1:, cols] = sub[1:]
        s = hm.arc_rows(G)
    N = normals(D)
    U = u[None, :].repeat(R, 0)
    depth = groove * hm.groove_profile(U, 0.35) * w
    # down the fall the locks are rounder and the grooves deeper: they must
    # still read on a broad panel seen from behind in a dim hall
    hang = np.zeros((R, 1))
    hang[R1 + 1:] = 1.0
    hang[R1 + 1:R1 + 3] = [[0.4], [0.8]]
    depth = depth * (1 - hang) + hang * HANG_GROOVE * groove * hm.groove_profile(U, 0.18, 1.2) * w
    if part_depth:
        nl = C / cpl
        d = np.abs(((u + nl / 2) % nl) - nl / 2)
        pz = part_depth * np.exp(-(d / 0.3) ** 2)[None, :] * hk.smoothstep(0.0, 0.03, s)
        depth = np.maximum(depth, pz)
    G -= N * depth[..., None]
    return G


def normals(D):
    """Outward normals of the mass: the cyclic head part, then each strip on
    its own (its neighbours across the parting are not its neighbours)."""
    G, head, R1 = D["G"], D["head"], D["R1"]
    N = np.zeros_like(G)
    N[:R1 + 1] = hm.grid_normals(G[:R1 + 1], head, cyclic=True)
    for cols, side in zip(D["strips"], D["sides"]):
        sub = G[R1 - 1:, cols]
        n = hm.grid_normals(sub, head, cyclic=False)
        # outward = away from the body: +z on the front, -z on the back
        flip = (n[..., 2] * side) < 0
        n[flip] *= -1
        N[R1 + 1:, cols] = n[2:]
    return N


def mesh_long(m, D, zone_fn):
    """Faces of the mass: the head part round the crown (a pole), each strip
    below its leave row. Returns the (rows, cols) vertex ids."""
    G, R1 = D["G"], D["R1"]
    R, C = G.shape[:2]
    ids = -np.ones((R, C), np.int64)
    ids[0, :] = m.add(G[0].mean(0, keepdims=True), int(zone_fn(G[0, :1])[0]))[0]
    for r in range(1, R1 + 1):
        ids[r] = m.add(G[r], 0)
        m.zone[ids[r]] = zone_fn(G[r])
    for cols in D["strips"]:
        for r in range(R1 + 1, R):
            ids[r, cols] = m.add(G[r, cols], 0)
            m.zone[ids[r, cols]] = zone_fn(G[r, cols])
    F = []
    for r in range(R1):
        for j in range(C):
            j2 = (j + 1) % C
            a_, b_, c_, d_ = ids[r, j], ids[r, j2], ids[r + 1, j], ids[r + 1, j2]
            for f in ((a_, c_, b_), (b_, c_, d_)):
                if len(set(f)) == 3:
                    F.append(f)
    for cols in D["strips"]:
        for r in range(R1, R - 1):
            for k in range(len(cols) - 1):
                j, j2 = cols[k], cols[k + 1]
                a_, b_, c_, d_ = ids[r, j], ids[r, j2], ids[r + 1, j], ids[r + 1, j2]
                F += [(a_, c_, b_), (b_, c_, d_)]
    F = np.array(F, np.int64)
    # one winding for the whole sheet: the head part says which way is out
    V = m.V
    nh = 2 * C * R1
    fn = np.cross(V[F[:nh, 1]] - V[F[:nh, 0]], V[F[:nh, 2]] - V[F[:nh, 0]])
    cen = V[F[:nh]].mean(1)
    if (((cen - D["head"].C) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return ids


# WAVY long hair (user, 2026-11-11, with a reference drawing): a SIDE
# parting, the hair close and smooth over the crown, swept off the brow, then
# falling in a few broad S-ribbons that swing in and out past the shoulders,
# widening and loosening toward the ends. (The straight mass with its grooves
# slid sideways read as straight hair under a hood.)
PART_AZ = 20.0           # the parting, degrees toward the figure's left
WAVY_FACE = [(0, 0.74), (16, 0.75), (30, 0.70), (42, 0.56), (50, 0.42), (56, 0.28)]


def wavy_face(alphas):
    """Where the face columns end, h: the hairline rises to the parting; on
    the far side the hair is swept across the top of the brow."""
    h = hk.knots(alphas, WAVY_FACE)
    a = np.degrees(np.angle(np.exp(1j * np.asarray(alphas, float))))
    sweep = hk.smoothstep(PART_AZ, PART_AZ - 25.0, a) * hk.smoothstep(52.0, 30.0, np.abs(a))
    near = np.exp(-((a - PART_AZ) / 16.0) ** 2)
    return h - 0.07 * sweep + 0.04 * near


def wavy_thick(h, a):
    """Close over the crown, fuller below the ears."""
    return 0.012 + 0.008 * hk.smoothstep(0.75, 0.30, h)


def carve_wavy(D, cpl, groove, lam=0.14, part_az=PART_AZ):
    """Broad S-ribbons: every row slides sideways by a sine of the arc length
    whose amplitude grows down the fall (close at the crown, loose at the
    ends); neighbouring ribbons swing out and in by turns (the silhouette
    waves, not only the grooves); deep rounded grooves between; a side
    parting cut over the crown."""
    G, head, R1, u = D["G"], D["head"], D["R1"], D["u"]
    R, C = G.shape[:2]
    s = hm.arc_rows(G)
    w = hk.smoothstep(0.035, 0.095, s)
    loose = hk.smoothstep(0.06, 0.32, s)
    a_s = np.degrees(np.angle(np.exp(1j * D["alphas"])))
    deg = np.abs(a_s)
    shift = (0.12 + 0.40 * loose) * cpl * np.sin(2 * np.pi * s / lam) * w
    shift = shift * hk.smoothstep(55.0, 80.0, deg)[None, :]
    G[:R1 + 1] = hm.slide_rows(G[:R1 + 1], shift[:R1 + 1], cyclic=True)
    for cols in D["strips"]:
        sub = hm.slide_rows(G[R1:, cols], shift[R1:, cols], cyclic=False)
        G[R1 + 1:, cols] = sub[1:]
    # the whole hank / panel swings out past the shoulders and back in, a
    # little wider as it falls
    for cols in D["strips"]:
        sub = G[R1 + 1:, cols]
        ls = loose[R1 + 1:, cols]
        ph = np.sin(2 * np.pi * s[R1 + 1:, cols] / lam + 0.5 * np.pi)
        # (scaled about the midline, not shifted by the sign of x: columns
        # either side of the back's midline moved apart and tore the panel)
        sub[..., 0] *= 1.0 + (0.10 + 0.12 * ph) * ls
        G[R1 + 1:, cols] = sub
    s = hm.arc_rows(G)
    N = normals(D)
    U = u[None, :].repeat(R, 0)
    depth = groove * hm.groove_profile(U, 0.22, 1.3) * w
    hang = np.zeros((R, 1))
    hang[R1 + 1:] = 1.0
    hang[R1 + 1:R1 + 3] = [[0.4], [0.8]]
    depth = depth * (1 - hang) + hang * HANG_GROOVE * groove * hm.groove_profile(U, 0.18, 1.2) * w
    # the parting: over the crown, from the brow back
    y = G[..., 1]
    # (stopping short of the hairline: cut to the edge it left a notch)
    crown = (np.arange(R)[:, None] <= R1) * hk.smoothstep(head.y(0.80), head.y(0.86), y)
    pz = 0.009 * np.exp(-((a_s[None, :] - part_az) / 8.0) ** 2) * crown * (deg[None, :] < 100.0)
    depth = np.maximum(depth, pz)
    # in and out: the ribbons swing out by turns
    lock = np.floor(U)
    # (never beside the face: the face columns lie close over the cheek, and
    # swung in they went into it -- the fit then pushed them out ON it)
    bulge = 0.012 * loose * np.sin(2 * np.pi * s / lam + np.pi * (lock % 2))
    bulge = bulge * hk.smoothstep(55.0, 80.0, deg)[None, :]
    G += N * (bulge - depth)[..., None]
    return G


def wavy_long(body, kind="long", on=None):
    cpl, groove = 4, 0.013
    # (rows close enough to carry the waves: at 11 the back panel's S-curves
    # broke into crumpled facets)
    D = long_grid(body, kind, n_locks=8, cpl=cpl, groove=groove, on=on, thick_fn=wavy_thick,
                  face_fn=wavy_face, tips=0.018, n_low=16 if kind == "long" else 22, hank_w=0.55)
    carve_wavy(D, cpl, groove)
    head = D["head"]

    def zone_fn(P):
        y = P[:, 1]
        return np.where(y > head.y_chin - 0.02, Z_SCALP,
                        np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    m = tailor.Mesh()
    ids = mesh_long(m, D, zone_fn)
    for cols in [c for c, sd in zip(D["strips"], D["sides"]) if sd > 0]:
        sub = ids[D["R1"] + 1:, cols].ravel()
        low = m.V[sub, 1] < head.y_neck - 0.03
        m.zone[sub[low]] = Z_CHEST
    curl_edges(m, head)
    return m.arrays()


def long_hair(body, kind="long", tex="straight", on=None):
    """long_loose's author: the grid, carved, meshed, the edges curled under."""
    if tex == "wavy":
        return wavy_long(body, kind, on=on)
    if tex == "curly":
        # spiral ringlets down the mass (curlkit; knobkit's lattice of knobs
        # read as a barrister's wig -- user, 2026-11-11)
        from . import curlkit
        return curlkit.long_curly(body, kind, on=on)
    cpl, groove = 4, 0.011
    D = long_grid(body, kind, n_locks=10, cpl=cpl, groove=groove, on=on)
    carve_long(D, cpl, groove, tex)
    head = D["head"]
    front = D["front"]

    def zone_fn(P):
        y = P[:, 1]
        return np.where(y > head.y_chin - 0.02, Z_SCALP,
                        np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    m = tailor.Mesh()
    ids = mesh_long(m, D, zone_fn)
    # the front hanks bind to the torso and neck (the chest), not the back
    for cols in [c for c, sd in zip(D["strips"], D["sides"]) if sd > 0]:
        sub = ids[D["R1"] + 1:, cols].ravel()
        low = m.V[sub, 1] < head.y_neck - 0.03
        m.zone[sub[low]] = Z_CHEST
    curl_edges(m, head)
    return m.arrays()


def under_coif(body, kind="long", on=None):
    """Long hair under a COIF: the same mass, thin over the skull (inside the
    coif), coming out under its edge as the carved mass -- the front hanks
    and the back panel exactly as worn bare -- and a short carved fringe
    below its brow edge. What the coif covers is left out."""
    from .coverkit import COIF_EDGE
    from .hairkit import COIF_FRINGE
    cpl, groove = 4, 0.011
    probe = hk.Head(body)

    def edge_y(P):
        a = np.arctan2(P[..., 0] - probe.axis[0], P[..., 2] - probe.axis[1])
        return probe.y(hk.knots(a.ravel(), COIF_EDGE)).reshape(a.shape)

    def thin(h, a):
        # inside the coif (thinner than it is); a carved 1.1 cm once out
        # from under its edge
        e = hk.knots(np.array([a]), COIF_EDGE)[0]
        return 0.0045 + 0.0065 * hk.smoothstep(e, e - 0.06, h)
    face = [(a, h) for a, h in COIF_FRINGE] + [(54, 0.52)]
    D = long_grid(body, kind, n_locks=10, cpl=cpl, groove=groove, on=on, thick_fn=thin,
                  face_line=face)
    head = D["head"]
    G = D["G"]
    # no grooves inside the coif: carve, then put the covered part back
    G0 = G.copy()
    carve_long(D, cpl, groove)
    inside = G0[..., 1] > edge_y(G0) + 0.004
    G[inside] = G0[inside]
    # the head part's free edge (the fringe, the ends by the cheeks) uncut
    hm.calm_hem(G, G0, np.nonzero(~D["hang"])[0], D["R1"])

    def zone_fn(P):
        y = P[:, 1]
        return np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    m = tailor.Mesh()
    ids = mesh_long(m, D, zone_fn)
    for cols in [c for c, sd in zip(D["strips"], D["sides"]) if sd > 0]:
        sub = ids[D["R1"] + 1:, cols].ravel()
        low = m.V[sub, 1] < head.y_neck - 0.03
        m.zone[sub[low]] = Z_CHEST
    # drop what the coif covers (every corner 1.5 cm or more inside its edge)
    F = np.array(m.F)
    deep = m.V[:, 1] > edge_y(m.V) + 0.015
    m.F = [tuple(f) for f in F[hm.keep_no_bowties(F, ~deep[F].all(axis=1))]]
    from .coverkit import compact
    compact(m)
    curl_edges(m, head, inner=lambda P: P[:, 1] > edge_y(P) - 0.002)
    return m.arrays()


def curl_edges(m, head, inner=None):
    """Every free edge curled under: the bob's small curl round the face (a
    big one went into the brow under the fringe), a thick one on the
    hanging ends, where the mass's thickness should show."""
    def size(P, small, big):
        s = small + (big - small) * hk.smoothstep(head.y_chin + 0.01, head.y_chin - 0.04, P[:, 1])
        if inner is not None:
            # (the cut edge inside a coif: barely turned, it is never seen)
            s = np.where(inner(P), 0.002, s)
        return s
    hm.finish(m, head, lambda P: size(P, 0.007, 0.011), lambda P: size(P, 0.012, 0.017), segs=2)
