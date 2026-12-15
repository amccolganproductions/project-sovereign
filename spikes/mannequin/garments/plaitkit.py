"""plaitkit -- the braided heads: the smooth carved cap the hair is drawn
back into (parted in the middle, a few grooves running back from the
parting), and the paths the plaits hang along. Not a garment; hair_plait,
hair_plaits and hair_braids_coiled call it."""
from __future__ import annotations

import numpy as np

from . import hairmass as hm
from . import headkit as hk

# the cap's edge, h by |azimuth|: the forehead, the temples, in front of the
# ear, over it, behind it to the nape
CAP_LINE = [(0, 0.79), (24, 0.78), (40, 0.74), (56, 0.63), (68, 0.52), (76, 0.45), (84, 0.42),
            (92, 0.50), (100, 0.56), (112, 0.55), (122, 0.44), (134, 0.30), (150, 0.18),
            (180, 0.13)]
CAP_THICK = 0.008
# the grooves authored down the cap from the crown: faint. The hair's lines are cut by carve.py,
# and those run to the plait or the coils (user 11-15), ACROSS grooves that run down from the crown
CAP_GROOVE = 0.0012


def cap(body, n_locks=12, cpl=4):
    return hm.hug_mass(body, line=hm.line_fn(CAP_LINE),
                       thick=lambda h, a: CAP_THICK + 0.003 * hk.smoothstep(0.5, 0.85, h),
                       n_locks=n_locks, cpl=cpl, n_rows=11, groove=CAP_GROOVE, part=True,
                       part_depth=0.006, curl=(0.0045, 0.007), start=0.02, ramp=0.05,
                       # lobes on the brow and temples only: behind the ears the plaits and
                       # the coils are laid against this edge
                       locks=0.011, locks_w=lambda deg: hk.smoothstep(95.0, 70.0, deg))


def obstacles(head, y_min, clear=0.006, on=None):
    """Body and under-garment samples (neutral), lifted: what a plait lies on.
    on (2026-12-10 lane H1): and the wardrobe pieces it is worn ON (head_plan.HAIR_ON)."""
    S = head.S[head.S[:, 1] > y_min]
    N = head.SN[head.S[:, 1] > y_min]
    pts = S + N * clear
    under = hm.surface_samples_under(head.body, y_min, lift=0.010)
    if on:                                                      # 2026-12-10 lane H1
        from .coverkit import worn_points
        W = worn_points(head.body, on, 0.010)
        under = np.vstack([under, W[W[:, 1] > y_min]])
    return np.vstack([pts, under])


def skull_point(head, alpha, h, lift):
    psi = np.radians(np.linspace(20, 170, 200))
    P, n = head.raycast(head.ray(np.full(len(psi), alpha), psi))
    k = int(np.argmin(np.abs(head.h(P[:, 1]) - h)))
    return P[k] + n[k] * lift, n[k]


# Where a plait leaves the head (user 11-15, "the point of connection ... still isn't connected to
# the head"): it starts IN the cap's hair, where the hair is gathered -- the occiput for one plait,
# behind the ear for two -- and lies on the cap and then the neck until it reaches the clothes.
# A lobe (hairmass.plait: a half-ovoid, open behind) reaches only ~0.2 r behind its path, so a path
# root_lift() off the skull seats its lobes half into the cap; ROOT_H is how high on the back of
# the head the single plait starts (h: 0 the chin, 1 the crown; the cap's edge there is h 0.13).
ROOT_H = 0.40
NECK_CLEAR = 0.004           # a plait's inner face off the bare neck it lies on
ROOT_BEND = 0.07             # the hanging lobes this far below the head's turn with it, eased out


def root_weights(W, g, neutral, hang_zone, iters=6):
    """weights() for a plaited style: hk.head_weights, and the top of the hanging plait eased
    toward the head joint over ROOT_BEND, so a turned head bends the plait where it leaves the
    head instead of tearing it there (its root lobes are Z_SCALP, on the head; the next lobe
    down, on the neck, did not follow them: a step of a lobe's width at a 45-degree turn)."""
    W = hk.head_weights(W, g, neutral, iters=iters)
    zone = np.asarray(g["zone"])
    hang = zone == hang_zone
    if not hang.any():
        return W
    y = np.asarray(g["V"])[:, 1]
    top = y[hang].max()
    s = np.where(hang, 0.85 * hk.smoothstep(top - ROOT_BEND, top, y), 0.0)
    H = np.zeros_like(W)
    H[:, neutral.J["head"]] = 1.0
    W = (1 - s[:, None]) * W + s[:, None] * H
    return W / W.sum(1, keepdims=True)


def root_lift(r):
    return 0.6 * CAP_THICK + 0.2 * r


def scalp_lift(r):
    return 0.2 * r + NECK_CLEAR


def back_path(head, r, y_end, h_start=ROOT_H, on=None):
    """One plait: from the occiput, where the hair is gathered into it, down over the cap and the
    nape, then down the middle of the back, lying on it. Returns (path, out, y_scalp): the path's
    lobes above y_scalp lie on the cap (bound to the head, Z_SCALP). on: obstacles()."""
    obs = obstacles(head, y_end - 0.05, on=on)
    back = head.wedge(obs, np.pi, 7.0)
    skin = head.wedge(head.S, np.pi, 7.0)
    # the cap, from the root down to its edge at the nape: lying on it, half sunk into it
    y_edge = hm.line_fn(CAP_LINE)(head, np.array([np.pi]))[0]
    pts = []
    for h in np.linspace(h_start, head.h(y_edge) + 0.01, 5):
        pts.append(skull_point(head, np.pi, h, root_lift(r))[0])
    y_scalp = float(pts[-1][1]) + 0.005
    # ... the bare neck below it, on the skin (the neutral's loose under-garments stand ~4.5 cm off
    # the neck: a plait hung over their collar stood off the nape as a stalk, and hairmass.settle
    # eases in below where a hanging zone starts, so it stayed) ...
    ys = np.linspace(pts[-1][1] - 0.015, y_end, 16)
    for y in ys:
        q = skin[np.abs(skin[:, 1] - y) < 0.008, 0]
        rr = (q.max() if len(q) else head.to_ry(pts[-1][None], np.pi)[0, 0]) + scalp_lift(r)
        # ... and the clothes it hangs over, eased in from the neck to below the shoulders (settled
        # onto the soul's own clothes; a step out at the shoulders left a kink in the settled plait)
        w = float(hk.smoothstep(head.y_neck, head.y_shoulder - 0.12, y))
        q = back[np.abs(back[:, 1] - y) < 0.01, 0]
        if w > 0 and len(q):
            rr = max(rr, rr + w * (q.max() + 0.85 * r - rr))
        pts.append(head.from_ry([[rr, y]], np.pi)[0])
    path = hm.smooth_path(np.array(pts), 60)
    out = np.tile([0.0, 0.0, -1.0], (len(path), 1))
    over = path[:, 1] > y_scalp
    if over.any():
        # over the cap: out along the skull's own normal there
        d = path[over] - head.C
        _, nn = head.raycast(d / np.linalg.norm(d, axis=1, keepdims=True))
        out[over] = nn
    return path, out, y_scalp


def front_path(head, side, r, y_end):
    """Two plaits: from behind the ear, down beside the neck and over the
    front of the shoulder onto the chest. Returns (path, out, y_scalp) as back_path.
    It starts in the cap behind the ear (whose edge there is at h ~0.5; it started at h 0.30 on
    the bare skin under it, 1.7 cm off the hair), lies on the skin behind the ear, and then hangs."""
    a = side * np.radians(116.0)
    h_edge = float(head.h(hm.line_fn(CAP_LINE)(head, np.array([a]))[0]))
    root, _ = skull_point(head, a, h_edge + 0.05, root_lift(r))
    on_edge, _ = skull_point(head, a, h_edge - 0.03, scalp_lift(r) + 0.5 * CAP_THICK)
    y_scalp = float(on_edge[1]) + 0.005
    p0, n0 = skull_point(head, a, 0.30, scalp_lift(r))
    obs = obstacles(head, y_end - 0.05)
    x0 = side * (0.55 * head.half_w + 0.045)
    sl = obs[np.abs(obs[:, 0] - x0) < 0.012]
    pts = [root, on_edge, p0]
    y_first = None
    for y in np.linspace(p0[1] - 0.05, y_end, 16):
        q = sl[np.abs(sl[:, 1] - y) < 0.008]
        if not len(q):
            continue
        z = q[:, 2].max() + 0.85 * r
        if y_first is None:
            y_first = y
            # bridge from behind the ear to the top of the shoulder
            mid = 0.5 * (p0 + np.array([x0, y, z])) + np.array([side * 0.012, 0.012, 0.0])
            pts.append(mid)
        pts.append(np.array([x0, y, z]))
    path = hm.smooth_path(np.array(pts), 60)
    out = np.tile([0.0, 0.0, 1.0], (len(path), 1))
    k = max(3, len(path) // 6)
    out[:k] = np.array([side * 0.8, 0.1, 0.4])
    over = path[:, 1] > float(p0[1]) - 0.01
    if over.any():
        # on the head: out along the skull's own normal there
        d = path[over] - head.C
        _, nn = head.raycast(d / np.linalg.norm(d, axis=1, keepdims=True))
        out[over] = nn
    return path, out, y_scalp


# 2026-12-10 lane H1: a wound KNOT of hair anywhere on the head (the chignon at the nape, the
# maiden's small knot at the back of the crown, the knot of a Norse tail). The coil of
# hair_braids_coiled (a ring of plait lobes round a domed centre, each point of the ring drawn
# in along the axis until the lobe there rests `rest` off what it sits on -- user 11-15, "the
# buns on the ears are still floating"), at any place and size, with an optional second, smaller
# ring wound on top of the first (a bun, not a flat coil). Nothing older calls it.
def knot(m, head, p, nn, R1, r1, lean=(0.0, 0.0, 0.0), rest=0.003, near=None, dome_h=0.011,
         second=0.0, n_lobes=9, zone=hk.Z_SCALP):
    """A knot sitting on the surface point p (outward normal nn): ring radius R1, lobe radius
    r1; `lean` is added to nn for its axis; near = the points it rests on (default the skin
    within 9 cm of p); second = a second ring's radius as a share of R1 (0: none).
    Returns the axis."""
    from . import hairkit
    ax = np.asarray(nn, float) + np.asarray(lean, float)
    ax /= np.linalg.norm(ax)
    c = p + ax * (0.016 + 0.6 * r1)
    ref = [0.0, 1.0, 0.0] if abs(ax[1]) < 0.9 else [0.0, 0.0, 1.0]
    t1 = np.cross(ax, ref)
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(ax, t1)
    u = np.linspace(0, 2 * np.pi, 41)
    if near is None:
        near = head.S[np.linalg.norm(head.S - p, axis=1) < 0.09]
    rad = np.cos(u)[:, None] * t1 + np.sin(u)[:, None] * t2
    across = np.array([-0.9, -0.45, 0.0, 0.45, 0.9]) * r1
    behind = -0.2 * r1

    def rest_gap(P, R):
        F = P[:, None] + across[None, :, None] * R[:, None] + behind * ax
        return np.linalg.norm(F.reshape(-1, 3)[:, None] - near[None], axis=2).min(1).reshape(len(P), -1).min(1)

    ring = c + R1 * rad
    for _ in range(4):
        t = rest_gap(ring, rad) - rest
        for _ in range(3):
            t = np.minimum(t, 0.5 * t + 0.25 * (np.roll(t, 1) + np.roll(t, -1)))
        ring = ring - ax * t[:, None]
    ring[-1] = ring[0]
    hm.plait(m, ring, np.repeat(ax[None], len(ring), 0), r1, r1, n_lobes, zone=zone, tuft=False)
    top_c = c + ax * float(np.mean((ring - c) @ ax))
    Rd = R1 - 0.6 * r1
    if second > 0:
        # the second turn, wound on top of the first, a little smaller
        R2 = second * R1
        ring2 = top_c + ax * (0.9 * r1) + R2 * rad
        ring2[-1] = ring2[0]
        hm.plait(m, ring2, np.repeat(ax[None], len(ring2), 0), 0.9 * r1, 0.9 * r1,
                 max(6, int(round(n_lobes * second))), zone=zone, tuft=False)
        top_c = top_c + ax * (0.9 * r1)
        Rd = R2 - 0.5 * r1
    # the domed centre, on the (top) ring's plane
    hairkit.dome(m, top_c - ax * 0.4 * r1, ax, Rd, max(0.004, dome_h), nu=10, nv=3, zone=zone)
    return ax
