"""lockkit -- LONG hair as carved LOCKS: a thick carved cap on the skull (the
hair over the crown, parted, framing the face and covering the ears) from
whose lower edge separate heavy locks hang -- two framing the face that fall
in front of the shoulders onto the chest, one over each shoulder blade, and a
row down the back. Each lock is a broad, flattened, tapering bundle lying on
the body (or on what is worn), ending in a point; neighbours overlap, so the
crevices between them are deep and clean. That is how long hair is carved:
a sheet hung from the head, tried first (hairmass.fall_mass), read as a hood
or a shawl however it was tucked.

Not a garment; hair_long_loose calls it. Texture: straight locks run plumb;
wavy locks swing side to side in an S as they fall; curly locks are chains of
rounded knobs (ringlets).
"""
from __future__ import annotations

import numpy as np

from . import tailor, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST

# the cap of a long-haired head: parted, down beside the face, over the ears,
# to the nape
CAP_LINE = [(0, 0.80), (22, 0.79), (36, 0.70), (46, 0.52), (54, 0.34), (64, 0.24), (80, 0.22),
            (100, 0.24), (125, 0.20), (150, 0.14), (180, 0.12)]


def cap(body, tex="straight"):
    kw = dict(knob=0.042, knob_depth=0.010) if tex == "curly" else {}
    return hm.hug_mass(body, line=hm.line_fn(CAP_LINE),
                       thick=lambda h, a: 0.012 + 0.006 * hk.smoothstep(0.4, 0.85, h)
                       + 0.008 * hk.smoothstep(0.55, 0.25, h),
                       n_locks=14, cpl=4, n_rows=16 if tex == "curly" else 11,
                       groove=0.008, tex=tex, part=True, part_depth=0.008,
                       curl=(0.008, 0.012), wave=(0.2, 0.08), start=0.02, ramp=0.05, **kw)


def obstacles(head, body, y_min):
    S, SN = head.no_arms()
    sel = S[:, 1] > y_min
    pts = S[sel] + SN[sel] * 0.006
    under = hm.surface_samples_under(body, y_min, lift=0.010)
    x_sh = abs(float(body.joint("upperarm.L")[0]))
    under = under[(np.abs(under[:, 0]) < x_sh - 0.01) | (under[:, 1] > head.y_shoulder + 0.03)]
    return np.vstack([pts, under])


def cap_point(head, alpha, h, lift):
    psi = np.radians(np.linspace(20, 172, 220))
    P, n = head.raycast(head.ray(np.full(len(psi), alpha), psi))
    k = int(np.argmin(np.abs(head.h(P[:, 1]) - h)))
    return P[k] + n[k] * lift, n[k]


def hang_path(head, obs, alpha, h_start, y_end, depth, lift, slope=1.0, n=26):
    """A lock hanging in the half-plane at azimuth alpha (round the head's
    axis) from the cap edge: it falls in toward the body at `slope` and
    rests on it (never closer than half its depth)."""
    p0, n0 = cap_point(head, alpha, h_start, lift)
    ob = head.wedge(obs, alpha, 7.0)
    r0, y0 = head.to_ry(p0[None], alpha)[0]
    ys = np.linspace(y0, y_end, n)
    rr = np.zeros(n)
    rr[0] = r0
    for i in range(1, n):
        q = ob[np.abs(ob[:, 1] - ys[i]) < 0.008, 0]
        floor = (q.max() if len(q) else 0.0) + 0.5 * depth
        rr[i] = max(floor, rr[i - 1] - slope * (ys[i - 1] - ys[i]))
    for _ in range(2):
        rr[1:-1] = np.maximum(0.5 * rr[1:-1] + 0.25 * (rr[:-2] + rr[2:]), rr[1:-1] - 0.002)
    P = head.from_ry(np.c_[rr, ys], alpha)
    out = P - np.array([head.axis[0], P[0, 1], head.axis[1]])
    out[:, 1] = 0.0
    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)
    return P, out


def slab_path(head, obs, p0, x0, y_end, depth, sign, slope=1.0, n=20, settle=0.08):
    """A lock hanging in a vertical slab: from p0 it moves across to x = x0
    over the first `settle` m of its fall, and hangs toward the body (front:
    sign +1, the body is behind it; back: sign -1), resting on whatever is
    there, never nearer than half its depth. Slabs keep neighbouring locks
    side by side down a back or a chest (planes round the head's axis fan
    apart on a broad back and left gaps between them)."""
    ys = np.linspace(p0[1], y_end, n)
    P = [np.asarray(p0, float)]
    b_prev = sign * p0[2]
    for y in ys[1:]:
        f = hk.smoothstep(p0[1], p0[1] - settle, y)
        x = p0[0] + (x0 - p0[0]) * f
        q = obs[(np.abs(obs[:, 0] - x) < 0.012) & (np.abs(obs[:, 1] - y) < 0.008)]
        floor = (sign * q[:, 2]).max() + 0.5 * depth if len(q) else -np.inf
        b = max(floor, b_prev - slope * (P[-1][1] - y))
        P.append(np.array([x, y, sign * b]))
        b_prev = b
    P = np.array(P)
    for _ in range(2):
        P[1:-1, 2] = np.where(sign * (0.5 * P[1:-1, 2] + 0.25 * (P[:-2, 2] + P[2:, 2]))
                              >= sign * P[1:-1, 2] - 0.002,
                              0.5 * P[1:-1, 2] + 0.25 * (P[:-2, 2] + P[2:, 2]), P[1:-1, 2])
    out = np.tile([0.0, 0.0, float(sign)], (n, 1))
    return P, out


def lock(m, path, out_dir, width, depth, zone, tex="straight", phase=0.0, sides=7,
         tip=0.35, wave=(0.010, 0.09), n=None):
    """A broad flattened tapering bundle along `path`, open on the body side
    (half-ellipse section, a closed one's hidden back face got driven into
    the body by the fit's skin push); the end drawn to a blunt point."""
    path = np.asarray(path, float)
    n = n or len(path)
    if tex == "curly":
        # three rings to every knob
        n = max(n, int(hk.arc(path)[-1] / (0.75 * width) * 3) + 1)
    path = hm.resample(path, n)
    od = hm.resample(np.asarray(out_dir, float), n)
    T = np.gradient(path, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    od = od - (od * T).sum(1, keepdims=True) * T
    od /= np.linalg.norm(od, axis=1, keepdims=True)
    S = np.cross(T, od)
    s = hk.arc(path)
    L = s[-1]
    u = s / L
    if tex == "wavy":
        amp, lam = wave
        path = path + S * (amp * np.sin(2 * np.pi * s / lam + phase) * hk.smoothstep(0.0, 0.12, u))[:, None]
    # width: full, then tapering over the last `tip` to a blunt point
    wf = np.where(u < 1 - tip, 1.0,
                  np.clip(np.cos(0.5 * np.pi * np.clip(u - (1 - tip), 0, None) / tip), 0, 1) ** 0.7)
    wf = np.maximum(wf, 0.08) * (0.5 + 0.5 * hk.smoothstep(0.0, 0.25, u))
    df = np.maximum(wf, 0.25)
    if tex == "curly":
        # ringlets: the bundle swells and pinches into knobs down its length
        knob = 0.5 + 0.5 * np.cos(2 * np.pi * s / (0.75 * width) + phase)
        wf = wf * (0.62 + 0.38 * knob)
        df = df * (0.45 + 0.55 * knob)
    ang = np.linspace(-np.pi / 2 - 0.35, np.pi / 2 + 0.35, sides)
    rings = []
    for i in range(n):
        Q = (path[i] + np.sin(ang)[:, None] * S[i] * (0.5 * width * wf[i])
             + (np.cos(ang)[:, None] - 0.25) * od[i] * (0.5 * depth * df[i]))
        rings.append(m.add(Q, zone))
    F = []
    for i in range(n - 1):
        a, b = rings[i], rings[i + 1]
        for k in range(sides - 1):
            F += [(a[k], b[k], b[k + 1]), (a[k], b[k + 1], a[k + 1])]
    # close the end
    tipv = m.add((path[-1] + T[-1] * 0.004)[None], zone)[0]
    r = rings[-1]
    F += [(r[k], tipv, r[k + 1]) for k in range(sides - 1)]
    F = np.array(F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    own = np.array([np.argmin(np.linalg.norm(path - c, axis=1)) for c in cen])
    if ((cen - path[own]) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return m


def long_hair(body, kind="long", tex="straight"):
    head = hk.Head(body)
    if kind == "waist":
        y_back = head.y_hip + 0.08
        y_front = head.y_chest - 0.16
    else:
        y_back = head.y_shoulder - 0.40 * (head.y_shoulder - head.y_hip)
        y_front = head.y_chest - 0.05
    obs = obstacles(head, body, y_back - 0.08)
    pieces = [cap(body, tex)]
    m = tailor.Mesh()
    depth = 0.024
    lift = 0.010
    hw = head.half_w
    # the back: a row of broad overlapping locks from the nape, side by side
    # (each in its own vertical slab), the middle ones longest
    back = [(0.0, 0.064, 0.0), (0.42, 0.060, 0.03), (-0.42, 0.060, 0.03),
            (0.84, 0.056, 0.08), (-0.84, 0.056, 0.08)]
    for j, (xf, w, dy) in enumerate(back):
        a = np.pi - np.arcsin(np.clip(xf * 0.8, -1, 1))
        h0 = hk.knots(np.array([a]), CAP_LINE)[0] + 0.08
        p0, _ = cap_point(head, a, h0, lift)
        P, out = slab_path(head, obs, p0, xf * hw * 0.95, y_back + dy, depth, -1, n=16)
        lock(m, P, out, w, depth, Z_BACK, tex, phase=1.3 * j)
    # framing the face: from beside the cheek down in front of each shoulder
    # onto the chest
    for side in (1, -1):
        p0, _ = cap_point(head, side * np.radians(80.0), 0.30, 0.004)
        P, out = slab_path(head, obs, p0, side * (0.55 * hw + 0.030), y_front, depth, +1,
                           n=16, settle=0.14)
        # the lock leaves the side of the head facing sideways and turns to
        # face front as it comes onto the chest (a constant facing stood its
        # first span up on edge beside the cheek)
        f = hk.smoothstep(p0[1], p0[1] - 0.16, P[:, 1])[:, None]
        out = (1 - f) * np.array([side * 0.95, 0.0, 0.3]) + f * np.array([0.0, 0.0, 1.0])
        out /= np.linalg.norm(out, axis=1, keepdims=True)
        lock(m, P, out, 0.058, depth * 0.95, Z_CHEST, tex, phase=2.0 + side)
    a = m.arrays()
    y = a["V"][:, 1]
    a["zone"] = np.where(y > head.y_chin, np.where(a["zone"] == Z_CHEST, Z_FALL, a["zone"]), a["zone"])
    pieces.append(a)
    return hm.merge(*pieces)
