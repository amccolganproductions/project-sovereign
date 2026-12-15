"""coverkit -- head coverings built from headkit's columns: the veil, the
wimple, the coif and its ties, the hood (chaperon and cowl) worn up or down
with its shoulder cape and the liripipe. Not a garment; the modules call it.

Shared with the hair modules: COIF_EDGE (a coif's lower edge), so the hair
that shows under a coif starts inside it.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor, hairkit
from . import headkit as hk
from .headkit import (Z_SCALP, Z_FALL, Z_FACE, Z_NAPE, Z_CHEST, Z_SHOULDER, Z_TAIL, Z_BACK)

# a coif's edge, h by |azimuth|: across the forehead at the hairline, down in
# front of where the ears would be (covering them), round the back to the nape
COIF_EDGE = [(0, 0.74), (30, 0.73), (48, 0.64), (64, 0.42), (78, 0.20), (100, 0.17),
             (130, 0.11), (180, 0.07)]


def r_body_at(head, pts_ry, y, tol=0.006):
    q = pts_ry[np.abs(pts_ry[:, 1] - y) < tol, 0]
    return q.max() if len(q) else None


def drape_paths(head, alphas, y_top, y_bot, lift_head, clear, extra=None, land=None,
                top_on_skull=None, half_deg=6.0, bottom_on_body=True, land_extra=None):
    """Cloth columns from a top line down to a bottom line: the taut chain
    over the head (lifted by lift_head(h, alpha)), the body below (lifted by
    `clear`) and `extra` points (anything worn under, already lifted).
    y_top None -> from the crown. top_on_skull[j] -> the column starts ON the
    lifted skull at y_top (a wimple under the chin) rather than wherever the
    chain from the crown passes it. land[j]: stop where the fall lands on the
    body (a shoulder), and run on down over it by land_extra[j] (m) -- a
    veil lies on the shoulders and down the back. bottom_on_body: the hem
    comes to rest on the body at y_bot instead of hanging clear. Returns
    (paths, top arc, bottom arc)."""
    S, SN = head.S, head.SN
    h = head.h(S[:, 1])
    on_head = S[:, 1] > head.y_chin - 0.02
    paths, a0, a1 = [], [], []
    for j, a in enumerate(alphas):
        t = np.where(on_head, lift_head(h, a), clear)
        L = S + SN * t[:, None]
        own = head.wedge(L, a, half_deg)
        pts = own
        if extra is not None and len(extra):
            pts = np.vstack([pts, head.wedge(extra, a, half_deg)])
        yb = y_bot[j]
        if top_on_skull is not None and top_on_skull[j]:
            yt = y_top[j]
            near = own[np.abs(own[:, 1] - yt) < 0.005]
            top = np.array([near[:, 0].max(), yt])
        else:
            top = np.array([0.0, head.y_crown + float(lift_head(np.array([1.0]), a)[0])])
        hp = head.wedge(L[on_head], a, half_deg)
        hp = hp[hp[:, 1] <= top[1] + 1e-9]
        r_fall = max(hp[:, 0].max() if len(hp) else top[0], top[0])
        if land is not None and land[j]:
            below = pts[(pts[:, 1] < head.y_chin - 0.02) & (pts[:, 0] >= r_fall - 0.004)
                        & (pts[:, 1] < top[1])]
            if len(below):
                yb = max(yb, below[:, 1].max() + 0.002)
                if land_extra is not None:
                    yb = min(yb, below[:, 1].max() - land_extra[j])
        rb = None
        if bottom_on_body:
            rbb = r_body_at(head, pts, yb)
            if rbb is not None and rbb < r_fall:
                rb = rbb
        H = hk.fall_path(head, a, top, yb, pts, bottom_r=rb)
        P = head.from_ry(H, a)
        paths.append(P)
        a0.append(0.0 if y_top is None or (top_on_skull is not None and top_on_skull[j])
                  else hk.arc_at_y(P, y_top[j]))
        a1.append(hk.arc(P)[-1])
    return paths, np.array(a0), np.array(a1)


# the body garments a covering must clear when it is AUTHORED on the neutral
# (the loosest tunic's neckline and shoulders); each soul's fit then pushes
# it outside that soul's own garments where they differ
UNDER = [("kirtle", {"len": "floor", "sleeve": "tight"}),
         ("cote", {"len": "knee", "sleeve": "tight"}),
         ("cote", {"len": "ankle", "sleeve": "wide"})]


def under_points(body, lift=0.008, y_min=None, on=None):
    """Dense samples of the UNDER garments on the neutral (rest pose), lifted
    along their normals by `lift`, above y_min; `on` adds the wardrobe pieces
    the item is worn ON (worn_points)."""
    key = ("under", lift, y_min)
    if key not in _UNDER_CACHE:
        out = []
        for gid, prm in UNDER:
            V, F = hk.neutral_item_positions(gid, prm, body)
            N = base.vertex_normals(V, F)
            P, Nn = hk.dense_samples(V, N, F, k=2)
            L = P + Nn * lift
            out.append(L if y_min is None else L[L[:, 1] > y_min])
        _UNDER_CACHE[key] = np.vstack(out)
    if on:
        W = worn_points(body, on, lift)
        W = W if y_min is None else W[W[:, 1] > y_min]
        return np.vstack([_UNDER_CACHE[key], W])
    return _UNDER_CACHE[key]


_UNDER_CACHE = {}


def under_points_fitted(body, lift=0.008, y_min=None, on=None):
    """under_points, but of the UNDER garments as the FIT leaves them on the
    neutral (each alone over the body): on the ship bake a torso garment's
    fit hangs it (fit.hang) and spans its hollows (fit.tension), so its back
    stands up to 3 cm further out than its binding's neutral shape. Long hair
    cut over the binding's shape lay inside the fitted cote, and the fit's
    layer push threw the back panel out by 3-8 cm."""
    key = ("under_fitted", lift, y_min)
    if key not in _UNDER_CACHE:
        from . import build, fit as gfit
        out = []
        for gid, prm in UNDER:
            p = gfit.fit(body, body, [{"binding": build(gid, prm, body),
                                       "extras": {"garment": gid}}])[0]
            V, F = p["positions"], p["indices"]
            N = base.vertex_normals(V, F)
            P, Nn = hk.dense_samples(V, N, F, k=2)
            L = P + Nn * lift
            out.append(L if y_min is None else L[L[:, 1] > y_min])
        _UNDER_CACHE[key] = np.vstack(out)
    if on:
        W = worn_points(body, on, lift)
        W = W if y_min is None else W[W[:, 1] > y_min]
        return np.vstack([_UNDER_CACHE[key], W])
    return _UNDER_CACHE[key]

# The wardrobe pieces (Lane B) a head item can be worn ON, and the params
# they are bound with there (ship/dress_wardrobe.py). Their shape near the
# neck does not depend on these (a mantle's length, say).
ON_PARAMS = {"fur_mantle": {"len": "calf"}, "fur_collar": {}, "plate": {}, "chain_office": {}}
ON_UNDER = ("cote", {"len": "knee", "sleeve": "tight"})
ON_PARAMS["ermine_cape"] = {}  # 2026-12-10 lane P3 (the robe of estate's cape)


def on_names(on):
    return [n for n in str(on or "").split("+") if n in ON_PARAMS]


def worn_fitted(body, on):
    """The wardrobe pieces named in `on` ("fur_mantle+chain_office"), FITTED on
    the neutral over a cote exactly as the wardrobe fits them -- their fur
    and plate are carved on after the fit (wkit), so the bare bindings are
    centimetres short of what is worn. -> list of (V, F)."""
    key = ("worn", on)
    if key not in _UNDER_CACHE:
        from . import REGISTRY, build, fit as gfit, wardrobe_registry, wkit
        wardrobe_registry.register()
        names = on_names(on)
        items = [{"binding": build(ON_UNDER[0], ON_UNDER[1], body),
                  "extras": {"garment": ON_UNDER[0], "hex": "#888888"}}]
        for n in names:
            items.append({"binding": wkit.wbuild(n, ON_PARAMS[n], body),
                          "extras": {"garment": n, "hex": "#888888"}})
        parts = gfit.fit(body, body, items)
        _UNDER_CACHE[key] = [(p["positions"], p["indices"]) for p in parts
                             if p["extras"]["garment"] in names and len(p["indices"])]
    return _UNDER_CACHE[key]


def worn_points(body, on, lift=0.01):
    out = []
    for V, F in worn_fitted(body, on):
        N = base.vertex_normals(V, F)
        P, Nn = hk.dense_samples(V, N, F, k=2)
        out.append(P + Nn * lift)
    return np.vstack(out) if out else np.zeros((0, 3))


def compact(m):
    """Drop vertices no face uses (merged grid rows), keeping every per-vertex
    array in step."""
    F = np.array(m.F)
    used = np.zeros(len(m.V), bool)
    used[F.ravel()] = True
    remap = -np.ones(len(m.V), np.int64)
    remap[used] = np.arange(used.sum())
    m.V = m.V[used]
    m.zone = m.zone[used]
    rs = m.rim_src[used]
    m.rim_src = np.where(rs >= 0, remap[np.maximum(rs, 0)], -1)
    m.F = [tuple(x) for x in remap[F]]
    return m


def tube(m, path, radius, sides=7, zone=Z_TAIL, cap=True, closed=False, toward=None,
         open_deg=70.0):
    """A tube along a 3-D path (radius per point): a liripipe, a rolled
    collar round the neck (closed=True: the path is a ring).
    toward (n, 3): per point, the direction of whatever the tube lies ON (the
    back, the neck); the tube is left OPEN over +-open_deg of that side -- a
    closed tube's hidden underside faces the body, and the fit's skin push,
    finding the body "outside" it, drove it in and flattened the tube."""
    path = np.asarray(path, float)
    n = len(path)
    rad = np.broadcast_to(np.asarray(radius, float), (n,))
    T = np.gradient(path, axis=0) if not closed else (np.roll(path, -1, 0) - np.roll(path, 1, 0))
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)
    if toward is None:
        toward = np.tile([0.0, 0.0, 1.0], (n, 1))
    toward = np.asarray(toward, float).reshape(-1, 3)
    if len(toward) == 1:
        toward = np.repeat(toward, n, 0)
    if toward is not None and open_deg > 0:
        ang = np.linspace(np.radians(open_deg), 2 * np.pi - np.radians(open_deg), sides + 1)
        wrap = False
    else:
        ang = 2 * np.pi * np.arange(sides) / sides
        wrap = True
    rings = []
    for i in range(n):
        u = toward[i] - (toward[i] @ T[i]) * T[i]
        if np.linalg.norm(u) < 1e-6:
            u = np.cross(T[i], [1.0, 0.0, 0.0])
        u /= np.linalg.norm(u)
        v = np.cross(T[i], u)
        P = path[i] + rad[i] * (np.cos(ang)[:, None] * u + np.sin(ang)[:, None] * v)
        rings.append(m.add(P, zone))
    F = []
    last = n if closed else n - 1
    na = len(ang)
    for i in range(last):
        a, b = rings[i], rings[(i + 1) % n]
        for k in range(na if wrap else na - 1):
            k2 = (k + 1) % na
            F += [(a[k], b[k], b[k2]), (a[k], b[k2], a[k2])]
    if cap and not closed:
        tip = m.add(path[-1:] + T[-1:] * rad[-1] * 0.8, zone)[0]
        r = rings[-1]
        F += [(r[k], tip, r[(k + 1) % na]) for k in range(na if wrap else na - 1)]
    F = np.array(F)
    # outward from the centre line
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    own = np.array([np.argmin(np.linalg.norm(path - c, axis=1)) for c in cen])
    if (((cen - path[own]) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return rings


def cover_weights(W, g, neutral, arm_zones=(), iters=8):
    """Smoothed bound weights; no arm weight except on the zones that must
    follow the arms (a shoulder cape over the upper arm)."""
    W = hk.smooth_weights(W, g["F"], iters=iters)
    keep_arm = np.isin(g["zone"], arm_zones)
    for n in hk.ARM_JOINTS:
        W[~keep_arm, neutral.J[n]] = 0.0
    bad = W.sum(1) < 1e-9
    W[bad, neutral.J["head"]] = 1.0
    return W / W.sum(1, keepdims=True)


# ---------------------------------------------------------------------------
# the coif: a close linen cap over the head and ears, tied under the chin
# ---------------------------------------------------------------------------
def coif(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = hairkit.column_alphas(36, dense=((62, 20, 0.9),))
    y_end = head.y(hk.knots(alphas, COIF_EDGE))

    def thick(h, a):
        # a little fuller over the crown and the back, where the hair is under it
        back = 0.5 * (1 - np.cos(a))
        return 0.0075 + 0.004 * hk.smoothstep(0.3, 0.8, h) * (0.4 + 0.6 * back)
    G, _ = hairkit.hug_shell(head, alphas, y_end, thick, n_rows=9)
    if hk.ship_head() is not None:
        # (ship bake, carved hair) behind the ears the coif is drawn over the
        # hair: from the back of the skull it falls straight to its edge
        # instead of following the nape in -- the hair under it hangs from
        # the back of the skull the same way and comes out from under the
        # edge (a coif hugging the nape left the hair standing outside it
        # there, cut off in mid-air)
        paths, _ = hairkit.fall_paths(head, alphas, y_end, lambda h, a: thick(h, a) + 0.004,
                                      clear=0.02)
        Gf = hk.sample_grid(paths, np.zeros(len(alphas)),
                            np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_end)]), 9)
        deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
        w = hk.smoothstep(95.0, 130.0, deg)[None, :, None]
        G = G * (1 - w) + Gf * w
        G[0] = G[0].mean(0)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.004, depth=0.008)
    # the ties: a band from each lower corner of the coif under the chin
    ties(m, head)
    return m.arrays()


def surface_point(head, a, y, lift):
    psi = np.radians(np.linspace(30, 172, 200))
    P, n = head.raycast(head.ray(np.full(len(psi), a), psi))
    k = int(np.argmin(np.abs(P[:, 1] - y)))
    return P[k] + n[k] * lift, n[k]


def ties(m, head, width=0.011, lift=0.006):
    al = np.radians(np.linspace(-80, 80, 17))
    hs = hk.knots(al, [(0, -0.09), (30, -0.05), (55, 0.05), (80, 0.19)])
    C, N = zip(*[surface_point(head, a, head.y(h), lift) for a, h in zip(al, hs)])
    C, N = np.array(C), np.array(N)
    T = np.gradient(C, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    side = np.cross(N, T)
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    G = np.stack([C + side * width / 2, C - side * width / 2], 0)
    G = G + N[None] * 0.0
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_FACE), pole=False, cyclic=False,
                 outward=hk.out_from(head.C))
    F = np.array(m.F)
    loops = base.boundary_loops(F)
    # roll only the ties' own edge (the last loop added)
    loop = max(loops, key=lambda l: l.min())
    e, n = tailor.edge_directions(m.V, F, loop)
    tailor.lip(m, loop, e, n, None, roll=0.0025, depth=0.004)


# ---------------------------------------------------------------------------
# the veil and the wimple
# ---------------------------------------------------------------------------
WIMPLE_TOP = [(0, 0.0), (18, 0.02), (36, 0.08), (54, 0.24), (68, 0.48), (82, 0.64), (180, 0.70)]
VEIL_FRONT = [(0, 0.72), (28, 0.71), (46, 0.63), (60, 0.40)]


def smooth_rows(head, G, rows, iters=3):
    """Even out the last rows of a cyclic grid round the axis: radius and
    height, a circular [1 2 1] average (the hull's bottom point follows the
    body sample by sample and left the lower edge ragged)."""
    ctr = np.array([head.axis[0], 0.0, head.axis[1]])
    for r in rows:
        P = G[r]
        d = P - ctr
        rad = np.hypot(d[:, 0], d[:, 2])
        ang = np.arctan2(d[:, 0], d[:, 2])
        y = P[:, 1].copy()
        for _ in range(iters):
            rad = 0.5 * rad + 0.25 * (np.roll(rad, 1) + np.roll(rad, -1))
            y = 0.5 * y + 0.25 * (np.roll(y, 1) + np.roll(y, -1))
        G[r] = np.c_[ctr[0] + rad * np.sin(ang), y, ctr[2] + rad * np.cos(ang)]
    return G


def wimple_sheet(m, head, n_cols=36, n_rows=9):
    alphas = hairkit.column_alphas(n_cols, dense=((60, 18, 1.0),))
    y_top = head.y(hk.knots(alphas, WIMPLE_TOP))
    # the lower edge: spread a little on the upper chest in front, on the
    # shoulders by the neck at the sides and back
    y_bot = hk.knots(alphas, [(0, head.y_neck - 0.10), (40, head.y_neck - 0.085),
                              (90, head.y_neck - 0.05), (180, head.y_neck - 0.07)])
    land = np.abs(np.degrees(np.angle(np.exp(1j * alphas)))) > 55

    def lift(h, a):
        return 0.006 + 0 * h
    paths, a0, a1 = drape_paths(head, alphas, y_top, y_bot, lift, clear=0.016, land=land,
                                extra=under_points(head.body, 0.008, y_min=head.y_shoulder - 0.2),
                                top_on_skull=np.ones(len(alphas), bool))
    G = hk.sample_grid(paths, a0, a1, n_rows, bias=1.0)
    smooth_rows(head, G, [-1, -2, -3], iters=4)
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.03, Z_FACE, Z_CHEST)
    hk.grid_mesh(m, G, zones, pole=False, outward=hk.out_from_axis(head))
    return G


def veil_sheet(m, head, under=None, n_cols=40, n_rows=14, length="shoulder"):
    alphas = hairkit.column_alphas(n_cols, dense=((52, 16, 1.2),))
    back = head.y_shoulder - (0.10 if length == "shoulder" else 0.2)
    # the linen falls past the face, rests on the tops of the shoulders and
    # hangs down the back: one smooth hem (stopping each side column where it
    # first touched the shoulder left two points standing up, seen from above)
    ends = [(a, head.y(h)) for a, h in VEIL_FRONT] + [(72, head.y_neck - 0.02), (180, back - 0.1)]
    y_bot = hk.knots(alphas, ends)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    land = deg > 62
    land_extra = hk.knots(alphas, [(62, 0.0), (100, 0.03), (140, 0.15 if length == "shoulder" else 0.24),
                                   (180, 0.22 if length == "shoulder" else 0.32)])

    def lift(h, a):
        return 0.011 + 0.004 * hk.smoothstep(0.5, 0.9, h)
    extra = under_points(head.body, 0.01, y_min=head.y_shoulder - 0.25)
    if under is not None:
        Nu = base.vertex_normals(under[0], under[1])
        P, Nn = hk.dense_samples(under[0], Nu, under[1], k=2)
        extra = np.vstack([extra, P + Nn * 0.007])
    paths, a0, a1 = drape_paths(head, alphas, None, y_bot, lift, clear=0.021, extra=extra,
                                land=land,
                                land_extra=land_extra)
    G = hk.sample_grid(paths, a0, a1, n_rows, bias=1.0)
    y = G[..., 1]
    zones = np.where(y > head.y_chin, Z_SCALP, Z_BACK)
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    return G


def veil_wimple(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    wimple_sheet(m, head, n_cols=28, n_rows=6)
    hk.roll_all(m, roll=0.004, depth=0.008)
    under = (m.V.copy(), np.array(m.F))
    nF = len(m.F)
    veil_sheet(m, head, under=under, n_cols=32, n_rows=12)
    # roll the veil's own edge
    F = np.array(m.F)
    Fv = F[nF:]
    loop = base.boundary_loops(Fv)[0]
    e, n = tailor.edge_directions(m.V, F, loop)
    tailor.lip(m, loop, e, n, None, roll=0.004, depth=0.009)
    return m.arrays()


def veil(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    veil_sheet(m, head)
    hk.roll_all(m, roll=0.004, depth=0.009)
    return m.arrays()


# ---------------------------------------------------------------------------
# hoods: chaperon (hood, shoulder cape, liripipe) and cowl, up or down
# ---------------------------------------------------------------------------
FACE = dict(half_deg=56.0, h_c=0.37, h_half=0.43)     # the face opening of a hood worn up
# where the hood leaves the head for the shoulders, h by |azimuth|: under
# the chin, the jaw, the nape
LEAVE = [(0, 0.0), (40, 0.04), (80, 0.14), (130, 0.14), (180, 0.12)]


def face_oval(alphas, face=FACE):
    d = np.degrees(np.angle(np.exp(1j * alphas))) / face["half_deg"]
    k = np.sqrt(np.clip(1 - d ** 2, 0, 1))
    inside = np.abs(d) < 1.0
    return inside, face["h_c"] + face["h_half"] * k, face["h_c"] - face["h_half"] * k


def cape_hem(head, alphas, length):
    drop = {"short": 0.06, "shoulder": 0.085, "long": 0.13}[length]
    return hk.knots(alphas, [(0, head.y_shoulder - drop - 0.015), (60, head.y_shoulder - drop),
                             (100, head.y_shoulder - drop + 0.01), (180, head.y_shoulder - drop - 0.03)])


def hood_paths(head, alphas, lift, y_hem, clear=0.018, extra=None, psi_n=90, leave=None):
    """A hood's columns: the skull HUGGED at lift(h, alpha) from the crown
    down to where the hood leaves the head (LEAVE: the chin, the jaw, the
    nape), then the taut fall from there over the shoulders to the cape's
    hem. (A chain taut from the crown to the shoulder made a tent: a hood
    sits on the head and only then spreads to the shoulders.)
    leave: other (deg, h) knots for that line (2026-12-10 lane P2: the mail
    coif hugs the nape lower, inside a great helm); None = LEAVE."""
    S, SN = head.S, head.SN
    y_leave = head.y(hk.knots(alphas, LEAVE if leave is None else leave))
    psi = np.radians(np.linspace(0.0, 172.0, psi_n))
    low = S[:, 1] < y_leave.max() + 0.01
    obst = S[low] + SN[low] * clear
    if extra is not None:
        obst = np.vstack([obst, extra])
    paths = []
    for a, yl, yh in zip(alphas, y_leave, y_hem):
        P = hk.hug_path(head, a, psi, lambda Q, n, a=a: lift(head.h(Q[:, 1]), a))
        ry = head.to_ry(P, a)
        s1 = hk.arc_at_y(ry, yl)
        top = hk.at_arc(ry, np.linspace(0.0, s1, 24))
        pts = head.wedge(obst, a, 6.0)
        pts = pts[pts[:, 1] < yl - 1e-4]
        H = hk.fall_path(head, a, top[-1], yh, pts)
        paths.append(head.from_ry(np.vstack([top, H[1:]]), a))
    return paths


def roll_edges(m, head, face_roll=0.006, hem_roll=0.004):
    F = np.array(m.F)
    for loop in base.boundary_loops(F):
        e, n = tailor.edge_directions(m.V, F, loop)
        face = m.V[loop][:, 1].mean() > head.y_neck
        tailor.lip(m, loop, e, n, None, roll=face_roll if face else hem_roll,
                   depth=2 * (face_roll if face else hem_roll))


def hood_up(body, params, peak=True, cape="shoulder", ease=0.012, n_cols=34):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = hairkit.column_alphas(n_cols, dense=((56, 12, 1.4),))
    inside, h_top, h_bot = face_oval(alphas)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    y_hem = cape_hem(head, alphas, cape)

    def lift(h, a):
        d = abs(np.degrees(np.angle(np.exp(1j * a))))
        # close round the face opening, a little looser behind it
        near_face = hk.smoothstep(FACE["half_deg"] + 30, FACE["half_deg"] - 5, d) * \
            hk.smoothstep(-0.25, 0.05, h) * hk.smoothstep(0.98, 0.72, h)
        t = ease - (ease - 0.005) * near_face
        if hk.ship_head() is not None:
            # the ship head has EARS (the egg had none): room over them, or
            # their rims came through the hood's sides as dark specks
            t = t + 0.010 * np.exp(-((d - 100.0) / 24.0) ** 2) * np.exp(-((h - 0.42) / 0.16) ** 2)
        if peak:
            # the crown drawn back into the point the liripipe leaves from
            t = t + 0.03 * np.exp(-((d - 180) / 32.0) ** 2) * np.exp(-((h - 0.86) / 0.14) ** 2)
        return t
    paths = hood_paths(head, alphas, lift, y_hem,
                       extra=under_points(body, 0.01, y_min=head.y_shoulder - 0.2))
    k1, n_low = 8, 8
    G = np.zeros((k1 + n_low + 2, len(alphas), 3))
    for j, P in enumerate(paths):
        L = hk.arc(P)[-1]
        if inside[j]:
            st, sb = hk.arc_at_y(P, head.y(h_top[j])), hk.arc_at_y(P, head.y(h_bot[j]))
        else:
            st = sb = hk.arc_at_y(P, head.y(FACE["h_c"]))
        G[:k1 + 1, j] = hk.at_arc(P, np.linspace(0, st, k1 + 1))
        G[k1 + 1:, j] = hk.at_arc(P, np.linspace(sb, L, n_low + 1))
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.01, Z_SCALP, np.where(y > head.y_neck - 0.02, Z_FACE, Z_SHOULDER))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C), hole=(k1, k1 + 1, inside))
    compact(m)
    roll_edges(m, head)
    tip = None
    if peak:
        j180 = int(np.argmin(np.abs(deg - 180)))
        col = G[:, j180]
        r = np.linalg.norm((col - np.array([0, 0, head.zc]))[:, [0, 2]], axis=1)
        k = int(np.argmax(r * (col[:, 1] > head.y(0.6))))
        tip = col[k] + np.array([0.0, 0.0, 0.004])
    return head, m, G, tip


def hood_down(body, params, pouch=True, cape="shoulder", n_cols=30):
    """The hood thrown back: its face opening lies round the neck as a thick
    roll, the cape round the shoulders over the neckline of what is worn
    under it, the hood itself a soft pouch lying on the upper back.
    Returns (head, mesh, the pouch's point)."""
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = hairkit.column_alphas(n_cols)
    # high enough on the neck that every body garment's neckline is under it
    y_col = hk.knots(alphas, [(0, head.y_neck - 0.03), (60, head.y_neck - 0.012),
                              (110, head.y_neck + 0.004), (180, head.y_neck + 0.004)])
    y_hem = cape_hem(head, alphas, cape)

    def lift(h, a):
        return 0.008 + 0 * h
    paths, a0, a1 = drape_paths(head, alphas, y_col, y_hem, lift, clear=0.018,
                                extra=under_points(body, 0.01, y_min=head.y_shoulder - 0.2,
                                                   on=params.get("on")),
                                top_on_skull=np.ones(len(alphas), bool), bottom_on_body=False)
    G = hk.sample_grid(paths, a0, a1, 7, bias=1.25)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SHOULDER), pole=False, outward=hk.out_from_axis(head))
    F = np.array(m.F)
    loops = base.boundary_loops(F)
    hem = min(loops, key=lambda l: m.V[l][:, 1].mean())
    e, n = tailor.edge_directions(m.V, F, hem)
    tailor.lip(m, hem, e, n, None, roll=0.004, depth=0.008)
    # the roll round the neck (the hood's face edge, bunched): a half tube
    # sitting on the cape's top edge, open toward the neck
    top = G[0]
    ctr = np.array([head.axis[0], 0.0, head.axis[1]])
    d = top - ctr
    d[:, 1] = 0
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    R = 0.013
    ring = top + d * (R * 0.55) + np.array([0.0, R * 0.35, 0.0])
    tube(m, ring, R, sides=5, zone=Z_NAPE, closed=True, toward=-d + np.array([0.0, -0.6, 0.0]),
         open_deg=65.0)
    tip = None
    if pouch:
        tip = hood_pouch(m, head, G)
    return head, m, tip


def hood_pouch(m, head, cape_G, span=62.0, n_cols=15, n_rows=6):
    """The hood lying on the upper back over the cape: a soft rounded pouch
    from under the neck roll to a point between the shoulder blades."""
    alphas = np.radians(np.linspace(180 - span, 180 + span, n_cols))
    under = cape_G.reshape(-1, 3)
    cen = np.array([head.axis[0], 0.0, head.axis[1]])
    d = under - cen
    d[:, 1] = 0
    under = under + d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9) * 0.01
    y_top = hk.knots(alphas, [(180 - span, head.y_neck - 0.01), (180, head.y_neck + 0.0)])
    y_bot = hk.knots(alphas, [(180 - span, head.y_neck - 0.035), (180 - 0.6 * span, head.y_shoulder - 0.05),
                              (180, head.y_shoulder - 0.12)])
    paths = []
    for a, yt, yb in zip(alphas, y_top, y_bot):
        pts = head.wedge(under, a, 6.0)
        near = pts[np.abs(pts[:, 1] - yt) < 0.01]
        top = np.array([near[:, 0].max() if len(near) else 0.1, yt])
        H = hk.fall_path(head, a, top, yb, pts)
        paths.append(head.from_ry(H, a))
    G = hk.sample_grid(paths, np.zeros(n_cols), np.array([hk.arc(P)[-1] for P in paths]), n_rows)
    # soft fullness: the folded hood stands off the cape in the middle
    for j, a in enumerate(alphas):
        u = np.linspace(0, 1, n_rows + 1)
        w = np.cos((np.degrees(a) - 180) / span * np.pi / 2) ** 1.5
        G[:, j] += hairkit.radial(head, G[:, j]) * (0.026 * w * np.sin(np.pi * np.clip(u * 1.1, 0, 1)))[:, None]
    n0 = len(m.F)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_BACK), pole=False, cyclic=False,
                 outward=hk.out_from(np.array([0.0, head.y_neck - 0.1, head.zc])))
    F = np.array(m.F)
    loop = base.boundary_loops(F[n0:])[0]
    e, n = tailor.edge_directions(m.V, F, loop)
    tailor.lip(m, loop, e, n, None, roll=0.005, depth=0.009)
    return G[-1, n_cols // 2]


def liripipe(m, head, tip, length_y, r0=0.013, r1=0.006, segs=12, on=None):
    """The hood's long tail from `tip`, down the back: a half tube, open
    against the back it lies on (and on a mantle worn under: `on`)."""
    S = head.S
    L = S + head.SN * 0.034
    if on:
        L = np.vstack([L, worn_points(head.body, on, 0.012)])
    back = head.wedge(L, np.pi, 8.0)
    ys = np.linspace(tip[1], length_y, segs + 1)
    r_tip = head.to_ry(tip[None], np.pi)[0, 0]
    # it hangs straight from the tip until the back comes out to meet it, then
    # lies on the back
    rr = []
    for y in ys:
        q = back[np.abs(back[:, 1] - y) < 0.008, 0]
        rr.append(max(r_tip, (q.max() if len(q) else 0.0) + r0 * 0.4))
    path = head.from_ry(np.c_[np.array(rr), ys], np.pi)
    path[0] = tip + np.array([0.0, 0.004, 0.0])
    rad = np.linspace(r0, r1, len(path))
    tube(m, path, rad, sides=6, zone=Z_TAIL, toward=np.array([[0.0, 0.0, 1.0]]), open_deg=60.0)


# ---------------------------------------------------------------------------
# barbette and fillet
# ---------------------------------------------------------------------------
FILLET_BASE = [(0, 0.71), (60, 0.66), (110, 0.62), (180, 0.62)]


def band(m, head, alphas, hs, width, lift, zone=Z_FACE):
    """A flat band on the skull along (alphas, heights): ties, a barbette.
    `lift` may be a scalar or one float per sample in `alphas`."""
    lifts = np.broadcast_to(np.asarray(lift, dtype=float), len(alphas))
    C, N = zip(*[surface_point(head, a, head.y(h), float(lf))
                 for a, h, lf in zip(alphas, hs, lifts)])
    C, N = np.array(C), np.array(N)
    T = np.gradient(C, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    side = np.cross(N, T)
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    G = np.stack([C + side * width / 2, C, C - side * width / 2], 0)
    n0 = len(m.F)
    hk.grid_mesh(m, G, np.full(G.shape[:2], zone), pole=False, cyclic=False,
                 outward=hk.out_from(head.C))
    F = np.array(m.F)
    loop = base.boundary_loops(F[n0:])[0]
    e, n = tailor.edge_directions(m.V, F, loop)
    tailor.lip(m, loop, e, n, None, roll=0.0025, depth=0.004)


def barbette_fillet(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    # the fillet: a stiff band round the brow, a flat top just over the crown.
    # Lifted over hair cut at barbette_fillet.BAND_H (bug 20261120-104516):
    # clears brow hair (~13-15 mm) and fuller side/back hair (~18-21 mm) so
    # hair mass never pokes through the fillet wall.
    alphas = hairkit.column_alphas(32)
    hb = hk.knots(alphas, FILLET_BASE)
    fl = hk.knots(alphas, [(0, 0.018), (45, 0.019), (75, 0.023), (180, 0.023)])
    base_pts = np.array([surface_point(head, a, head.y(h), float(lf))[0]
                         for a, h, lf in zip(alphas, hb, fl)])
    ctr = np.array([head.axis[0], 0.0, head.axis[1]])
    d = base_pts - ctr
    d[:, 1] = 0
    rad = d / np.linalg.norm(d, axis=1, keepdims=True)
    y_top = head.y_crown + 0.018
    rows = []
    for u in np.linspace(0, 1, 4):
        P = base_pts.copy()
        P[:, 1] = base_pts[:, 1] + (y_top - base_pts[:, 1]) * u
        P += rad * (0.007 * u)          # flaring a little to the top
        rows.append(P)
    top = rows[-1]
    cen = top.mean(0)
    inner = cen + 0.55 * (top - cen) + np.array([0.0, 0.003, 0.0])
    G = np.stack(rows + [inner, np.repeat(cen[None] + [0, 0.004, 0], len(top), 0)], 0)
    G = G[::-1]                           # rows run down from the top's centre
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    compact(m)
    hk.roll_all(m, roll=0.003, depth=0.006)
    # the barbette: snug under the bare chin, lifting over the side hair along
    # the cheeks and tucking cleanly inside the lifted fillet rim at the temples
    al = np.radians(np.linspace(-70, 70, 19))
    hs = hk.knots(al, [(0, -0.09), (30, -0.04), (50, 0.12), (62, 0.40), (70, 0.70)])
    bl = hk.knots(al, [(0, 0.0055), (30, 0.006), (48, 0.012), (60, 0.021), (70, 0.0215)])
    band(m, head, al, hs, 0.028, bl)
    return m.arrays()
