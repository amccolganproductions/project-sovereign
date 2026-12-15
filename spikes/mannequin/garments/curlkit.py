"""curlkit -- CURLY hair as a carved CLOUD of fat spiral RINGLETS (user,
2026-11-11, with a reference drawing: "this currently looks like a barrister's
wig"). Replaces knobkit's lattice of knobs, whose regular rows were the wig.

What the reference is, cut in wood:
  * the CROWN is not curls: broad swept masses from a parting, cut as a few
    deep S-waves over a plain base mass (hairmass.carve, tex wavy, wide locks);
  * from the temples down, the hair is fat SPIRAL RINGLETS that hang and
    overlap in clumps -- each ringlet a column of slanted coils (half-ovoids
    stacked along a path, every coil leaning the same way, the way an archaic
    carver cut a corkscrew curl), growing fatter as it falls, its last coil
    smaller and kicked outward (the loose end that breaks the silhouette);
  * VOLUME: the ringlets stand off the base and splay outward as they fall,
    so the cloud is wider than the head at the jaw and below it.
Irregularity is what keeps it from reading as a wig: every ringlet's length,
size, twist phase and splay is its own (a stable rng, seeded per style --
the binding is authored once on the neutral and fitted to every soul, so the
same person always gets the same curls), neighbours sit at different depths,
and the ring of ringlets is never one even row.

Not a garment; hair_rolled_bob (tex curly) and hair_long_loose (tex curly)
call it. Triangle budget (2026-11-11): <= 3,000 per piece; each coil is 18
triangles (NU 6 x NV 2).
"""
from __future__ import annotations

import numpy as np

from . import tailor, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST

NU, NV = 6, 2          # a coil: 6 sides, 2 rings -> 18 triangles
SLANT = np.radians(34.0)


def _zone_fn(head):
    def f(P):
        y = np.atleast_2d(P)[:, 1]
        return np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    return f


def ringlet(m, P, O, r0, r1, zone_fn, pitch=1.05, hand=1.0, phase=0.0, stand=0.55, kick=True,
            back=120.0):
    """One spiral ringlet along path P (n, 3, top -> end), O (n, 3): the way
    out from what it lies on at each point. Coils of radius r0 -> r1 (m),
    spaced `pitch` x their radius, each leaning SLANT (hand: +1 / -1, the
    twist's direction); `phase` (0..1) shifts the first coil down by that much
    of a pitch. The coil stands `stand` x its radius off the path. Returns the
    number of coils."""
    P = np.asarray(P, float)
    O = np.asarray(O, float)
    L = hk.arc(P)
    total = L[-1]
    if total < 1e-4:
        return 0
    s = phase * pitch * r0
    n = 0
    while s <= total + 1e-9:
        f = s / total
        r = r0 + (r1 - r0) * f
        last = s + pitch * r > total
        if last and kick:
            r *= 0.72
        p = hk.at_arc(P, s)
        o = hk.at_arc(O, s)
        a = hk.at_arc(P, max(s - 0.004, 0.0))
        b = hk.at_arc(P, min(s + 0.004, total))
        t = b - a
        if np.linalg.norm(t) < 1e-9:
            t = np.array([0.0, -1.0, 0.0])
        t /= np.linalg.norm(t)
        o = o - (o @ t) * t
        o /= max(np.linalg.norm(o), 1e-9)
        sv = np.cross(t, o)
        ang = SLANT * hand
        ax = np.cos(ang) * t + np.sin(ang) * sv
        ac = np.cos(ang) * sv - np.sin(ang) * t
        c = p + o * stand * r
        if last and kick:
            # the loose end: kicked out and turned up a little
            c = c + o * 0.5 * r + t * 0.3 * r
            ax = np.cos(ang + 0.6 * hand) * t + np.sin(ang + 0.6 * hand) * sv
            ac = np.cross(o, ax)
        hm.half_ovoid(m, c, ax * 0.70 * r, ac * 1.0 * r, o * 0.95 * r, nu=NU, nv=NV,
                      zone=int(zone_fn(c[None])[0]), back=back)
        n += 1
        if last:
            break
        s += pitch * r
    return n


def corkscrew(m, P, O, r0, r1, zone_fn, pitch=0.034, hand=1.0, phase=0.0, ecc=0.38, sides=6,
              per_turn=4, groove=0.30, stand=0.3, kick=0.6):
    """One spiral RINGLET along path P (n, 3, top -> end) as a carved twisted
    column: a tube whose cross-section (radius r0 -> r1) circles the path
    (eccentricity `ecc` x radius) once every `pitch` m and is grooved on the
    side away from that offset -- a corkscrew with a deep spiral groove, the
    way a carver cuts a ringlet. O (n, 3): the way out from what it lies on.
    The top is open (it starts buried in the base mass); the end is closed,
    smaller, kicked outward by `kick` x its radius (the loose spiral end).
    sides x 2 triangles per ring, `per_turn` rings a turn."""
    P = np.asarray(P, float)
    O = np.asarray(O, float)
    L = hk.arc(P)
    total = L[-1]
    if total < 0.01:
        return 0
    # any of radius / pitch / eccentricity / stand may vary down the ringlet:
    # a callable of the arc length s (m) -- pressed flat and long-waved where
    # it lies over the crown, a fat tight spiral where it hangs free
    fn = lambda v: v if callable(v) else (lambda s, v=v: v)
    pitch_f, ecc_f, stand_f = fn(pitch), fn(ecc), fn(stand)
    rad_f = r0 if callable(r0) else (lambda s: r0 + (r1 - r0) * min(s / total / 0.7, 1.0))
    # rings `per_turn` a turn: march the twist angle, not the arc
    s, sk, phis = [0.0], 0.0, [0.0]
    while sk < total:
        ds = pitch_f(sk) / per_turn
        sk = min(sk + ds, total)
        phis.append(phis[-1] + 2 * np.pi * (sk - s[-1]) / pitch_f(sk))
        s.append(sk)
    if len(s) < 4:
        return 0
    th = 2 * np.pi * (np.arange(sides) + 0.5) / sides
    rings = []
    for k, sk in enumerate(s):
        f = sk / total
        R = rad_f(sk)
        R *= 1.0 - 0.45 * hk.smoothstep(0.80, 1.0, f)       # the end narrows
        ecc, stand = ecc_f(sk), stand_f(sk)
        p = hk.at_arc(P, sk)
        o = hk.at_arc(O, sk)
        a = hk.at_arc(P, max(sk - 0.004, 0.0))
        b = hk.at_arc(P, min(sk + 0.004, total))
        t = b - a
        t /= max(np.linalg.norm(t), 1e-9)
        o = o - (o @ t) * t
        o /= max(np.linalg.norm(o), 1e-9)
        sv = np.cross(t, o)
        phi = hand * phis[k] + 2 * np.pi * phase
        e = np.cos(phi) * o + np.sin(phi) * sv
        c = p + o * stand * R + e * ecc * R + o * kick * R * hk.smoothstep(0.75, 1.0, f) ** 2
        # the groove: deepest opposite the offset (where the coil turns in)
        rad = R * (1.0 - groove * np.clip(-np.cos(th - phi), 0.0, None) ** 1.5)
        ring = c + rad[:, None] * (np.cos(th)[:, None] * o + np.sin(th)[:, None] * sv)
        rings.append(m.add(ring, int(zone_fn(c[None])[0])))
    F = []
    for r_a, r_b in zip(rings[:-1], rings[1:]):
        for i in range(sides):
            i2 = (i + 1) % sides
            F += [(r_a[i], r_b[i], r_b[i2]), (r_a[i], r_b[i2], r_a[i2])]
    # the closed end: a fan to a point just past the last ring
    last = rings[-1]
    tip = m.V[last].mean(0) + (P[-1] - P[-2]) / max(np.linalg.norm(P[-1] - P[-2]), 1e-9) * 0.5 * rad_f(total)
    tid = m.add(tip[None], int(zone_fn(tip[None])[0]))[0]
    for i in range(sides):
        F.append((last[i], tid, last[(i + 1) % sides]))
    F = np.array(F, np.int64)
    # outward: away from the path
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    mids = np.array([m.V[r].mean(0) for r in rings])
    near = mids[np.argmin(np.linalg.norm(cen[:, None] - mids[None], axis=2), axis=1)]
    if (((cen - near) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return len(F)


def _column_path(Gc, Nc, s0, n=24):
    """Points and normals of a column polyline from arc s0 to its end."""
    L = hk.arc(Gc)
    s = np.linspace(min(s0, L[-1]), L[-1], n)
    P = hk.at_arc(Gc, s)
    N = hk.at_arc(Nc, s)
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
    return P, N


def surface_path(head, G, N, alphas, ctrl, n=24):
    """A path over the base grid through (azimuth deg, h) control points:
    each point on the base surface at that azimuth (between the two nearest
    columns) and height. -> (points, normals)."""
    C = G.shape[1]
    P, Q = [], []
    for a_deg, h in ctrl:
        a = np.radians(a_deg) % (2 * np.pi)
        x = a / (2 * np.pi) * C
        j0 = int(np.floor(x)) % C
        j1 = (j0 + 1) % C
        f = x - np.floor(x)
        y = head.y(h)
        pts, nrm = [], []
        for j in (j0, j1):
            s = hk.arc_at_y(G[:, j], y)
            pts.append(hk.at_arc(G[:, j], s))
            nrm.append(hk.at_arc(N[:, j], s))
        P.append(pts[0] * (1 - f) + pts[1] * f)
        Q.append(nrm[0] * (1 - f) + nrm[1] * f)
    Ps = hm.smooth_path(np.array(P), n)
    Ns = hm.smooth_path(np.array(Q), n)
    Ns /= np.maximum(np.linalg.norm(Ns, axis=1, keepdims=True), 1e-9)
    return Ps, Ns


def _extend(head, P, N, ext, splay, y_min=None, n=6):
    """Continue a path below its end by `ext` m: straight down, splaying
    outward by `splay` m per m; never below y_min."""
    if ext <= 0.002:
        return P, N
    ax = np.array([head.axis[0], 0.0, head.axis[1]])
    p = P[-1]
    rad = p - ax
    rad[1] = 0.0
    rad /= max(np.linalg.norm(rad), 1e-9)
    if y_min is not None:
        ext = min(ext, max(p[1] - y_min, 0.0))
    if ext <= 0.002:
        return P, N
    t = np.linspace(0.0, ext, n + 1)[1:]
    Q = p[None] + np.c_[np.zeros(n), -t, np.zeros(n)] + rad[None] * (splay * t)[:, None]
    return np.vstack([P, Q]), np.vstack([N, np.repeat(rad[None], n, 0)])


def _splay(head, P, N, s_from, splay):
    """Push a path outward along its normals by `splay` m per m of arc past
    s_from: the cloud widens as it falls."""
    L = hk.arc(P)
    d = np.clip(L - s_from, 0.0, None) * splay
    return P + N * d[:, None]


# ---------------------------------------------------------------------------
# the curly bob (collar or shoulder)
# ---------------------------------------------------------------------------
# where the ringlets start, h by |azimuth|: at the temple beside the face,
# lower round the back (above them the crown's swept waves show)
ROOT = [(36, 0.68), (60, 0.64), (100, 0.58), (140, 0.54), (180, 0.54)]
# the ringlets' azimuths (degrees, one side; mirrored, and one at the back)
BOB_RINGLETS = (58.0, 84.0, 110.0, 137.0, 162.0)


def profiles(emerge, total, r0, r1, stand_hang=0.45, p_hang=0.046):
    """Radius, pitch, eccentricity and stand down a ringlet that EMERGES from
    the base mass over its first `emerge` m (buried, thin, then out) and
    hangs as a fat spiral below, growing r0 -> r1."""
    w = lambda s: hk.smoothstep(0.0, emerge, s)
    rad = lambda s: (0.45 + 0.55 * w(s)) * (r0 + (r1 - r0) * np.clip(s / max(total, 1e-6), 0, 1))
    pitch = lambda s: p_hang * (1.4 - 0.4 * w(s))
    ecc = lambda s: 0.38 * w(s)
    stand = lambda s: -0.5 + (0.5 + stand_hang) * w(s)
    return rad, pitch, ecc, stand


def bob_curly(body, length, thick, kind="collar", seed=11):
    """A plain base (the bob's own grid, fuller low down), its crown cut in
    broad swept waves from a centre parting, and a ring of fat corkscrew
    ringlets from the temples round the back, hanging past the base."""
    rng = np.random.default_rng(seed)
    long_ = kind == "shoulder"
    cpl = 4

    def thick_b(h, a):
        # volume low down: the cloud is widest at the jaw
        return thick(h, a) + 0.010 * hk.smoothstep(0.70, 0.25, h) * (np.cos(a) < 0.6)
    head, G, alphas, deg = hm.fall_grid(body, length=length, thick=thick_b,
                                        n_locks=6, cpl=4, n_rows=7, groove=0.014, clear=0.010,
                                        tips=0.014, tuck=0.55 if long_ else 0.35, part=True)
    # the crown: a few broad swept waves from the parting, cut deep (the
    # ringlets run on the uncarved columns: the wave slides each row
    # sideways, and a ringlet laid on a carved column snaked twice its length)
    G0 = G.copy()
    N0 = hm.grid_normals(G0, head, cyclic=True)
    hm.carve(G, head, 4, 0.015, "wavy", part=True, cyclic=True, wave=(0.45, 0.10), start=0.015,
             ramp=0.04, flat=0.15, wave_w=hk.smoothstep(30.0, 70.0, deg))
    zone_fn = _zone_fn(head)
    m = tailor.Mesh()
    zones = zone_fn(G.reshape(-1, 3)).reshape(G.shape[:2])
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    hm.finish(m, head, 0.006, 0.010, segs=1)
    G, N = G0, N0
    # the ringlets, coming out of the mass at the temples and round the back,
    # each its own length, size, twist and depth (an outer and an inner
    # layer, by turns), hanging past the base's ends
    y_min = head.y_shoulder + 0.03
    az = [s * a for a in BOB_RINGLETS for s in (1, -1)] + [180.0]
    for k, a_deg in enumerate(az):
        a_deg += rng.uniform(-4, 4)
        j = int(np.argmin(np.abs(np.angle(np.exp(1j * (alphas - np.radians(a_deg)))))))
        d = deg[j]
        Gc, Nc = G[:, j], N[:, j]
        h0 = float(hk.knots(np.array([alphas[j]]), ROOT)[0]) + rng.uniform(-0.04, 0.03)
        emerge = 0.035
        s0 = max(hk.arc_at_y(Gc, head.y(h0)) - emerge, 0.0)
        P, Nn = _column_path(Gc, Nc, s0, n=24)
        ext = (0.035 if d < 60 else 0.05) * (1.7 if long_ else 1.0) + rng.uniform(-0.015, 0.02)
        P, Nn = _extend(head, P, Nn, ext, 0.30, y_min=y_min if 60 < d < 150 else None)
        # beside the face: smaller, closer, no splay (on the child's small
        # head a full-size ringlet there swung across the cheek)
        by_face = d < 70.0
        P = _splay(head, P, Nn, emerge, (0.10 + rng.uniform(0.0, 0.12)) * (0.3 if by_face else 1.0))
        total = hk.arc(P)[-1]
        r0 = (0.018 + rng.uniform(-0.002, 0.002)) * (0.8 if by_face else 1.0)
        r1 = (0.025 + rng.uniform(-0.003, 0.004)) * (0.85 if by_face else 1.0)
        st = 0.2 + 0.4 * ((k // 2) % 2 == 0) + rng.uniform(0, 0.15)
        rad, pitch, ecc, stand = profiles(emerge, total, r0, r1, stand_hang=0.2 if by_face else st,
                                          p_hang=(0.052 + rng.uniform(-0.004, 0.006))
                                          * max(1.0, total / 0.24))      # (a longer bob: looser, same budget)
        hand = 1.0 if a_deg > 0 else -1.0
        corkscrew(m, P, Nn, rad, None, zone_fn, pitch=pitch, ecc=ecc, stand=stand, hand=hand,
                  phase=rng.uniform(0, 1), per_turn=3.5)
    # broad swept curls lying over the crown: two from the parting over the
    # front to the temples (the reference's swoops; they break the cap's
    # clean edge), three down the back of the crown into the ringlets (a
    # smooth cap above a row of ringlets read as a wig from behind)
    swoops = [[(sgn * 6.0, 0.93), (sgn * 22.0, 0.84), (sgn * 40.0, 0.74), (sgn * 54.0, 0.64)]
              for sgn in (1, -1)]
    swoops += [[(a, 0.96), (a + 4, 0.84), (a + 10, 0.70), (a + 12, 0.60)] for a in (128.0, 180.0, 232.0)]
    for k, ctrl in enumerate(swoops):
        sgn = 1.0 if k % 2 == 0 else -1.0
        P, Nn = surface_path(head, G, N, alphas, ctrl)
        corkscrew(m, P, Nn, lambda s: 0.0125 + 0.004 * hk.smoothstep(0.0, 0.06, s), None, zone_fn,
                  pitch=0.075, ecc=0.30, stand=-0.05, hand=sgn, phase=0.3 * k, per_turn=3.0, kick=0.4)
    return m.arrays()


# ---------------------------------------------------------------------------
# long curly hair: the long mass (longkit) as the base, ringlets down it
# ---------------------------------------------------------------------------
LONG_RINGLETS = (60.0, 84.0, 112.0, 144.0)


def long_curly(body, kind="long", on=None, seed=17):
    """longkit's one mass (the head part, the front hanks on the chest, the
    back panel) as a plain base, two swept curls over the front of the
    crown, and long loose corkscrew ringlets from the temples down each hank
    and the back panel. Where a ringlet lies on the body it sits wholly
    outside the base (a tube sunk into a mass lying on a gown went through
    the gown, and the fit's layer push then crumpled it)."""
    from . import longkit as lk
    rng = np.random.default_rng(seed)
    D = lk.long_grid(body, kind, n_locks=11, cpl=2, n_up=6, n_low=6 if kind == "long" else 8,
                     tips=0.0, clear=0.012, groove=0.004, on=on)
    head = D["head"]
    G, R1, hang = D["G"], D["R1"], D["hang"]
    N = lk.normals(D)
    G[1:R1 + 1] -= N[1:R1 + 1] * 0.004         # the head part a little inside the curls
    N = lk.normals(D)
    zone_fn = _zone_fn(head)
    m = tailor.Mesh()
    ids = lk.mesh_long(m, D, zone_fn)
    for cols in [c for c, sd in zip(D["strips"], D["sides"]) if sd > 0]:
        sub = ids[R1 + 1:, cols].ravel()
        low = m.V[sub, 1] < head.y_neck - 0.03
        m.zone[sub[low]] = Z_CHEST
    hm.finish(m, head, 0.006, 0.010, segs=1)
    alphas = D["alphas"]
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    y_leave = G[R1, :, 1]

    def chest_zone(P):
        y = np.atleast_2d(P)[:, 1]
        z = zone_fn(P)
        return np.where((y < head.y_neck - 0.03) & (np.atleast_2d(P)[:, 2] > head.axis[1]), Z_CHEST, z)
    az = [s * a for a in LONG_RINGLETS for s in (1, -1)] + [180.0]
    for k, a_deg in enumerate(az):
        a_deg += rng.uniform(-3, 3)
        j = int(np.argmin(np.abs(np.angle(np.exp(1j * (alphas - np.radians(a_deg)))))))
        Gc = G[:, j] if hang[j] else G[:R1 + 1, j]
        Nc = N[:, j] if hang[j] else N[:R1 + 1, j]
        keep = np.r_[True, np.linalg.norm(np.diff(Gc, axis=0), axis=1) > 1e-7]
        Gc, Nc = Gc[keep], Nc[keep]
        h0 = float(hk.knots(np.array([alphas[j]]), ROOT)[0]) + rng.uniform(-0.04, 0.02)
        emerge = 0.04
        s0 = max(hk.arc_at_y(Gc, head.y(h0)) - emerge, 0.0)
        P, Nn = _column_path(Gc, Nc, s0, n=36)
        if not hang[j]:
            # the face and shoulder columns end on the head: hang on a little
            P, Nn = _extend(head, P, Nn, 0.05 + rng.uniform(0, 0.03), 0.25,
                            y_min=head.y_shoulder + 0.03 if deg[j] > 70 else None)
        total = hk.arc(P)[-1]
        r0 = 0.017 + rng.uniform(-0.002, 0.002)
        r1 = 0.024 + rng.uniform(-0.002, 0.004)
        # stand: off the base where it hangs in the air by the face, wholly
        # outside it where the hank / panel lies on the body
        s_body = hk.arc_at_y(P, head.y_neck - 0.02)
        st0 = 0.25 + 0.35 * ((k // 2) % 2 == 0)
        # (waist-length: the same number of turns, looser -- the budget)
        rad, pitch, ecc, _ = profiles(emerge, total, r0, r1,
                                      p_hang=(0.074 + rng.uniform(-0.005, 0.008)) * max(1.0, total / 0.48))
        stand = lambda s, st0=st0, s_body=s_body: (-0.5 + (0.5 + st0) * hk.smoothstep(0.0, emerge, s)
                                                   + (1.45 - st0) * hk.smoothstep(s_body - 0.02, s_body + 0.04, s))
        corkscrew(m, P, Nn, rad, None, chest_zone, pitch=pitch, ecc=ecc, stand=stand,
                  hand=1.0 if a_deg > 0 else -1.0, phase=rng.uniform(0, 1), per_turn=3.0)
    for sgn in (1, -1):
        ctrl = [(sgn * 6.0, 0.93), (sgn * 22.0, 0.84), (sgn * 40.0, 0.74), (sgn * 58.0, 0.62)]
        P, Nn = surface_path(head, G[:R1 + 1], N[:R1 + 1], alphas, ctrl)
        corkscrew(m, P, Nn, lambda s: 0.0125 + 0.004 * hk.smoothstep(0.0, 0.06, s), None, zone_fn,
                  pitch=0.075, ecc=0.30, stand=-0.05, hand=float(sgn), phase=0.3, per_turn=3.0, kick=0.4)
    return m.arrays()
