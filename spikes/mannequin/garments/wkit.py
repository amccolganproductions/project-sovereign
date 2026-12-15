"""wkit -- the WARDROBE lane's shared kit (Lane B). Not a garment, not registered.

Strictly additive: base.py / cut.py / tailor.py / fit.py are called as they
stand (another lane is reworking them in parallel), and every shaping step of
this lane lives here or in its own garment modules.

THREE PER-VERTEX CHANNELS the framework does not carry. wbuild() is the
framework's build() plus these keys in the binding file (base.load_binding
returns every key it finds; fit() ignores the ones it does not know):

  trim   (G,) 0/1   painted extras.trim_hex: COLOR_0.B = 0.5 instead of 1 (the
                    chemise edge at a neckline, a buckle on a belt, a jewel)
  carve  (G,)  m    an OUTWARD relief added along the FITTED normals at the very
                    end (fit_over): the carved ridges, cuffs and fur lumps. Added
                    after the fit because fit.tension fills every concavity of
                    cloth lying on the body -- a groove authored into the shape
                    comes back filled.
  hook   (G,) int   rigid pieces: the vertex follows its hook vertex (a spine
                    point, a band vertex) by pure translation, its authored
                    offset scaled by height. A buckle, a stud, a cross stays a
                    rigid carved form on every body. Hooked vertices also take
                    their hook's skin weights (so the piece moves as one).

Plus any `x_*` array a module returns (kept as-is for its own fit_over).

SPINE POINTS: a module may add vertices no face uses (cut.relayer and
fit.resolve_layers push them outside the layers underneath like any vertex) and
hook pieces to them: the chain of office, the pendant's cord.
"""
from __future__ import annotations

import json

import numpy as np

from . import base, cut, tailor, tune
from . import fit as gfit
from .base import Z_BODICE, Z_SLEEVE

EXTRA = ("trim", "carve", "hook")


# ---------------------------------------------------------------------------
# the mesh, with this lane's channels
# ---------------------------------------------------------------------------
class WMesh(tailor.Mesh):
    def __init__(self):
        super().__init__()
        self.trim = np.zeros(0)
        self.carve = np.zeros(0)
        self.hook = np.zeros(0, np.int64)
        self.x = {}

    def add(self, P, zone, src=None, trim=0.0, carve=0.0, hook=-1):
        ids = super().add(P, zone, src)
        n = len(ids)
        # tailor.Mesh (the cloth lane) keeps a trim column of its own now and has
        # just appended n zeros to it: write this piece's trim INTO those, or the
        # column runs to twice the vertex count
        if len(self.trim) == len(self.V):
            self.trim[len(self.trim) - n:] = np.broadcast_to(np.asarray(trim, float), (n,))
        else:
            self.trim = np.r_[self.trim, np.broadcast_to(np.asarray(trim, float), (n,))]
        self.carve = np.r_[self.carve, np.broadcast_to(np.asarray(carve, float), (n,))]
        self.hook = np.r_[self.hook, np.broadcast_to(np.asarray(hook, np.int64), (n,))]
        return ids

    def add_piece(self, V, F, zone, trim=0.0, hook=-1):
        ids = self.add(V, zone, trim=trim, hook=hook)
        self.faces(np.asarray(F) + ids[0])
        return ids

    def arrays(self):
        d = super().arrays()
        d.update(trim=self.trim.copy(), carve=self.carve.copy(), hook=self.hook.copy())
        n = len(self.V)
        for k, v in self.x.items():
            d[f"x_{k}"] = v
        assert all(len(d[k]) == n for k in EXTRA)
        return d


def inherit_rim(m, ids, carve_scale=1.0):
    """Lip vertices (rim) take the trim and carve of the edge vertex they roll from."""
    ids = np.asarray(ids)
    src = m.rim_src[ids]
    m.trim[ids] = m.trim[src]
    m.carve[ids] = m.carve[src] * carve_scale


def lip(m, loop, zone=None, roll=0.005, depth=0.012, carve_out=(1.0, 0.25)):
    """tailor.lip that also carries trim/carve onto both lip rings: the outer
    roll takes the edge's carve x carve_out[0], the inner x carve_out[1] (so a
    carved, thick edge reads as a wall falling back to the base)."""
    e, n = tailor.edge_directions(m.V, np.array(m.F), loop)
    n0 = len(m.V)
    r2 = tailor.lip(m, loop, e, n, zone, roll=roll, depth=depth)
    r1 = np.arange(n0, n0 + len(loop))
    inherit_rim(m, r1, carve_out[0])
    inherit_rim(m, r2, carve_out[1])
    return r1, r2


def compact(m):
    remap = cut.compact(m)
    keep = np.nonzero(remap >= 0)[0]
    m.trim, m.carve = m.trim[keep], m.carve[keep]
    h = m.hook[keep]
    h[h >= 0] = remap[h[h >= 0]]
    m.hook = h
    for k in list(m.x):
        m.x[k] = m.x[k][keep]
    return remap


def channels(g):
    """Give a framework-authored garment dict (a belt from belting.author_belt,
    the mantle) this lane's channels, zero."""
    n = len(g["V"])
    g = dict(g)
    g.setdefault("trim", np.zeros(n))
    g.setdefault("carve", np.zeros(n))
    g.setdefault("hook", np.full(n, -1, np.int64))
    g.setdefault("rim_src", np.full(n, -1, np.int64))
    return g


def append_piece(g, V, F, zone, trim=0.0, hook=-1):
    """Append a closed piece to a garment dict (arrays), every channel padded."""
    n0, k = len(g["V"]), len(V)
    g["V"] = np.vstack([g["V"], V])
    g["F"] = np.vstack([np.asarray(g["F"]).reshape(-1, 3), np.asarray(F) + n0])
    g["zone"] = np.r_[g["zone"], np.full(k, zone, np.int64)]
    g["rim_src"] = np.r_[g["rim_src"], np.full(k, -1, np.int64)]
    g["trim"] = np.r_[g["trim"], np.full(k, float(trim))]
    g["carve"] = np.r_[g["carve"], np.zeros(k)]
    g["hook"] = np.r_[g["hook"], np.full(k, hook, np.int64)]
    if "grid_rc" in g:
        g["grid_rc"] = np.vstack([g["grid_rc"], -np.ones((k, 2), np.int64)])
    for key in [x for x in g if x.startswith("x_")]:
        a = g[key]
        pad = np.full((k,) + a.shape[1:], -1 if a.dtype.kind == "i" else np.nan, a.dtype)
        g[key] = np.concatenate([a, pad])
    return np.arange(n0, n0 + k)


#: belt-slot garments whose names do not end in "belt" (fit.py names a part "garment:<id>").
BELT_PARTS = frozenset({"garment:girdle", "garment:jewel_girdle", "garment:cord"})


def belt_anchor(lower, body, theta, y_default):
    """Where a thing hangs from the belt at azimuth theta: the outermost point
    of the fitted belt (a part whose name ends in 'belt') in that wedge, at its
    middle height; with no belt, the cloth at y_default plus a belt's depth."""
    axis = np.array([0.0, body.joint("hips")[2]])
    # 2026-11-15 (bug 20261115-000732, "the satchels hover"): a woman's
    # girdle, a jewelled girdle and a cord are belts too (slot belt), but only
    # names ending in "belt" were found, so everything hung from a girdle was
    # set at the hips' default height, ~5 cm below and outside the girdle
    # actually worn: straps on nothing.
    belts = [p for p in lower if (p["name"].endswith("belt") or p["name"] in BELT_PARTS)
             and len(p["indices"])]
    for p in belts:
        V = p["positions"][np.unique(p["indices"])]
        d = V[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        dt = np.abs(np.angle(np.exp(1j * (th - theta))))
        k = dt < np.radians(8)
        if p["name"] in BELT_PARTS:
            # a girdle's / a cord's long end hangs to the knee (belting `end`):
            # only the ring round the waist is the belt a thing hangs from
            k &= np.abs(V[:, 1] - np.median(V[:, 1])) < 0.06
        if k.sum() >= 4:
            r = (np.linalg.norm(d[k], axis=1) * np.cos(dt[k])).max()
            y = 0.5 * (V[k, 1].min() + V[k, 1].max())
            return np.array([axis[0] + r * np.sin(theta), y, axis[1] + r * np.cos(theta)]), True
    S = cloth_samples(lower, body)
    r = wedge_radius(S, axis, np.array([theta]), np.array([y_default]))[0] + 0.012
    return np.array([axis[0] + r * np.sin(theta), y_default, axis[1] + r * np.cos(theta)]), False


# ---------------------------------------------------------------------------
# build: the framework's build() plus this lane's channels
# ---------------------------------------------------------------------------
@tune.authoring
def wbuild(gid, params, neutral, force=False):
    from . import REGISTRY, _targets
    mod = REGISTRY[gid]
    key = base.binding_key(gid, params)
    path = base.GOUT / f"{key}.npz"
    if path.exists() and not force:
        return base.load_binding(key)
    g = mod.author(neutral, params)
    n = len(g["V"])
    tri, bary, off, mode = base.bind(g, neutral, _targets(mod, neutral))
    b = {"tri": tri, "bary": bary, "offset": off, "mode": mode}
    W = base.bound_weights(b, neutral)
    hook = np.asarray(g.get("hook", np.full(n, -1)), np.int64)
    hk = hook >= 0
    if getattr(mod, "SKIRT_ZONES", ()) and not hasattr(mod, "weights"):
        sk = np.isin(g["zone"], mod.SKIRT_ZONES)
        W2 = base.blend_skirt(W, g["V"], neutral)
        W = np.where(sk[:, None], W2, W)
    W[hk] = W[hook[hk]]
    if hasattr(mod, "weights"):
        W = mod.weights(W, g, neutral)
        if getattr(mod, "HOOK_WEIGHTS", True):
            W[hk] = W[hook[hk]]           # the anchor's FINAL weights (a belt's rigid columns)
    joints, weights = base.top4(W)
    data = dict(tri=tri, bary=bary, offset=off, mode=mode, faces=g["F"], zone=g["zone"],
                rim_src=g.get("rim_src", np.full(n, -1)),
                joints=joints, weights=weights, neutral_V=g["V"],
                trim=np.asarray(g.get("trim", np.zeros(n)), float),
                carve=np.asarray(g.get("carve", np.zeros(n)), float), hook=hook)
    if "grid_rc" in g:
        data["grid_rc"] = g["grid_rc"]
    for k, v in g.items():
        if k.startswith("x_"):
            data[k] = v
    meta = {"id": gid, "slot": mod.SLOT, "layer": mod.LAYER, "opaque": mod.OPAQUE,
            "params": params, "neutral_height": neutral.height,
            "zones": base.ZONE_NAMES, "vertices": int(n),
            "triangles": int(len(g["F"]))}
    base.save_binding(key, data, meta)
    return base.load_binding(key)


# ---------------------------------------------------------------------------
# the fit: what this lane adds after the framework's own steps
# ---------------------------------------------------------------------------
def apply_carve(P, b, scale=1.0, body=None):
    """The carved relief along the fitted normals; `scale` = the soul's height
    over the neutral's (height_ratio), so a child's fur tufts and bands are a
    child's size, not an adult's on a smaller body.

    body (given): round the shoulders and neck the relief comes DOWN to
    nothing at the garment's open edges. A carved piece is a hollow shell:
    its fur is the shell itself moved out, with air under it, so a fur
    collar 2 cm thick stood 2 cm clear of the shoulders all round its neck
    opening and its front edges -- from above one looked straight under it
    ("the cloak is not actually touching the body", user 2026-11-11). Thick
    in the middle, closing onto the clothes at its edges; by tune
    'cloak.rest'. Below the shoulders (cuffs, hems, belts) nothing changes."""
    c = b.get("carve")
    if c is None or not np.any(c):
        return P
    c = c * scale
    F = b["faces"]
    if body is not None and getattr(body, "mesh", "lod") != "lod":
        amt = tune.figure_v("cloak.rest", body)
        if amt > 0:
            s = body.height / 1.661
            y_sh = 0.5 * (body.joint("upperarm.L")[1] + body.joint("upperarm.R")[1])
            up = base.smoothstep(y_sh - 0.14 * s, y_sh - 0.06 * s, P[:, 1])
            edge = base.smoothstep(0.0, 0.035 * s, gfit._boundary_distance(P, F))
            c = c * (1.0 - amt * up * (1.0 - edge))
    N = base.vertex_normals(P, F)
    # a little smoothing so the relief runs evenly over the fitted surface
    E = base.mesh_edges(F)
    deg = np.bincount(E.ravel(), minlength=len(P)).astype(float)
    deg[deg == 0] = 1
    for _ in range(2):
        acc = np.zeros_like(N)
        np.add.at(acc, E[:, 0], N[E[:, 1]])
        np.add.at(acc, E[:, 1], N[E[:, 0]])
        N = 0.5 * N + 0.5 * acc / deg[:, None]
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    rim = b["rim_src"] >= 0
    N[rim] = N[b["rim_src"][rim]]
    # optional per-vertex NORMAL SOURCE (x_nsrc): carve along another vertex's
    # normal (a strip folded flat, whose own normals point every way)
    ns = b.get("x_nsrc")
    if ns is not None:
        k = ns >= 0
        N[k] = N[ns[k]]
    return P + c[:, None] * N


def height_ratio(b, body):
    return body.height / float(b["meta"]["neutral_height"])


def apply_hooks(P, b, body):
    hook = b.get("hook")
    if hook is None:
        return P
    h = hook >= 0
    if not h.any():
        return P
    V0 = b["neutral_V"]
    P = P.copy()
    P[h] = P[hook[h]] + height_ratio(b, body) * (V0[h] - V0[hook[h]])
    return P


def lift_spine(P, b, body, lower, gap=0.010, iters=3):
    """Spine points pushed `gap` outside the layers under them INCLUDING their
    rolled edges (place_spine leaves those out, as the framework does, and a
    chain crossing a fur mantle's pressed-down collar roll sank into the fur
    there), then the rigid pieces put back on their hooks. Only outward."""
    used = np.zeros(len(P), bool)
    used[b["faces"].ravel()] = True
    sp = np.nonzero(~used)[0]
    if not len(sp):
        return P
    uV, uF = lower_surface(lower, body, rims=True)
    Nu = base.vertex_normals(uV, uF)
    Q = P[sp].copy()
    for _ in range(iters):
        f, bc, q, d = base.closest_points(Q, uV, uF)
        n = (bc[:, :, None] * Nu[uF[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        sd = ((Q - q) * n).sum(1)
        # pushed only where the nearest surface faces OUT (n has an outward
        # horizontal or upward part): a rolled edge's underside is skipped
        out = np.c_[Q[:, 0], np.zeros(len(Q)), Q[:, 2] - body.joint("neck")[2]]
        ok = ((n * out).sum(1) > 0) | (n[:, 1] > 0.3)
        move = np.clip(gap - sd, 0, 0.05) * (d < 0.08) * ok
        Q = Q + move[:, None] * n
    P = P.copy()
    P[sp] = Q
    return apply_hooks(P, b, body)


def lower_surface(lower, body, with_body=True, rims=False):
    """The fitted layers under a garment WITHOUT their rolled edges (as
    cut.relayer hands them over; `rims`: with them), plus the body: one (V, F)."""
    Vs, Fs, off = [], [], 0
    if with_body:
        Vs.append(body.V)
        Fs.append(body.F)
        off = len(body.V)
    for p in lower:
        V, F = p["positions"], p["indices"]
        if len(F) == 0:
            continue
        ok = gfit._boundary_distance(V, F) > cut.RIM_CLEAR if not rims else np.ones(len(V), bool)
        Fk = F[ok[F].all(axis=1)]
        if len(Fk):
            Vs.append(V)
            Fs.append(Fk + off)
            off += len(V)
    return np.vstack(Vs), np.vstack(Fs)


def place_spine(P, b, body, lower, gap=0.010):
    """Spine points (vertices no face uses): the framework's fit smooths the
    fit DISPLACEMENT over the garment's mesh, and a vertex with no neighbours
    has its displacement smoothed away to nothing -- it would stay where it
    was on the neutral. So they are placed here: the binding alone, then
    pushed `gap` outside every layer under them (and the body)."""
    used = np.zeros(len(P), bool)
    used[b["faces"].ravel()] = True
    sp = ~used
    if not sp.any():
        return P
    from types import SimpleNamespace
    Q = base.apply_binding(b, body, SimpleNamespace(height=float(b["meta"]["neutral_height"])))[sp]
    uV, uF = lower_surface(lower, body)
    Nu = base.vertex_normals(uV, uF)
    for _ in range(3):
        f, bc, q, d = base.closest_points(Q, uV, uF)
        n = (bc[:, :, None] * Nu[uF[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        sd = ((Q - q) * n).sum(1)
        move = np.clip(gap - sd, 0, None) * (d < 0.25)
        Q = Q + move[:, None] * n
    P = P.copy()
    P[sp] = Q
    return P


def follow_rims(P0, P1, b):
    """Rolled-edge vertices that a shaping step did not move go with the edge
    vertex they roll from."""
    rim = b["rim_src"] >= 0
    d = P1 - P0
    moved = np.abs(d).sum(1) > 0
    take = rim & ~moved & moved[b["rim_src"].clip(0)]
    P1 = P1.copy()
    P1[take] = P0[take] + d[b["rim_src"][take]]
    return P1


def bridge_front(P, b, body, slope=0.18, xmax=0.16, max_lift=0.12):
    """Cloth on the front of the torso is not a second skin: it does not go
    into the cleavage, between the pectorals or into the crease under a bust
    or a belly. Across the front each 1.2 cm height band is lifted to its
    convex hull in plan; down the front, in 1.5 cm columns, no point sits
    further back than `slope` x the drop below anything above it (cloth falls
    from the bust or the belly). Bodice-zone vertices only, forward only;
    rolled edges follow (follow_rims)."""
    F, zone = b["faces"], b["zone"]
    rim = b["rim_src"] >= 0
    zc = body.joint("spine_mid")[2]
    y_top = body.joint("upperarm.L")[1] - 0.02
    y_bot = body.crotch_y + 0.02
    sel = (zone == Z_BODICE) & ~rim & (P[:, 2] > zc + 0.03) & (P[:, 1] < y_top) & (P[:, 1] > y_bot) \
        & (b["trim"] < 0.5) & (np.abs(P[:, 0]) < xmax * height_ratio(b, body)) & (b["hook"] < 0)
    used = np.zeros(len(P), bool)
    used[F.ravel()] = True
    sel &= used
    z = P[:, 2].copy()
    idx = np.nonzero(sel)[0]
    if len(idx) < 10:
        return P
    for _ in range(2):
        yb = np.floor(P[idx, 1] / 0.012).astype(int)
        for k in np.unique(yb):
            ii = idx[yb == k]
            if len(ii) >= 3:
                z[ii] = np.maximum(z[ii], _upper_hull(P[ii, 0], z[ii]))
        xb = np.floor(P[idx, 0] / 0.015).astype(int)
        for k in np.unique(xb):
            ii = idx[xb == k]
            ii = ii[np.argsort(-P[ii, 1])]
            y = P[ii, 1]
            z[ii] = np.maximum.accumulate(z[ii] + slope * y) - slope * y
    dz = np.clip(z - P[:, 2], 0, max_lift)
    m = np.zeros(len(P), bool)
    m[idx] = True
    dzs = base.laplacian_smooth(np.c_[dz, dz, dz], F, m, iters=4)[:, 0]
    dz = np.maximum(dz, dzs) * m
    # a trim band at an edge (the chemise) is its own strip: it goes with the
    # nearest lifted cloth
    fol = (b["trim"] > 0.5) & (b["hook"] < 0) & used & ~rim
    if fol.any():
        from scipy.spatial import cKDTree
        dd, j = cKDTree(P[idx]).query(P[fol])
        dz[fol] = np.where(dd < 0.03, dz[idx][j], 0.0)
    Q = P.copy()
    Q[:, 2] = P[:, 2] + dz
    Q = unflip(P, Q, F, m)
    return follow_rims(P, Q, b)


def face_normals(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-15)


def unflip(P0, Q, F, movable, rounds=8):
    """Where moving the cloth forward turned faces over (the shelf under a
    bust: its back vertices pushed out past its front ones), smooth those
    faces' neighbourhood until none is turned more than ~70 degrees from
    where it faced: the shelf becomes a curtain."""
    n0 = face_normals(P0, F)
    E = base.mesh_edges(F)
    for _ in range(rounds):
        bad = (n0 * face_normals(Q, F)).sum(1) < 0.35
        if not bad.any():
            break
        reg = np.zeros(len(Q), bool)
        reg[F[bad].ravel()] = True
        for _ in range(3):
            g = reg.copy()
            g[E[reg[E[:, 0]], 1]] = True
            g[E[reg[E[:, 1]], 0]] = True
            reg = g
        reg &= movable
        if not reg.any():
            break
        Q = base.laplacian_smooth(Q, F, reg, iters=6)
    return Q


def _upper_hull(x, z):
    o = np.argsort(x)
    h = []
    for p in zip(x[o], z[o]):
        while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                               - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) >= 0:
            h.pop()
        h.append(p)
    h = np.array(h)
    return np.interp(x, h[:, 0], h[:, 1])


def clear_under(Q, b, body, lower):
    """cut.relayer's clearance steps alone (no binding, no shaping): >= SKIN_GAP
    off the skin, chords lifted over it, then >= LAYER_GAP outside the lower
    layers handed over WITHOUT their rolled edges (the rim trap); a SLEEVELESS
    garment is not layered against the sleeves under it."""
    from . import REGISTRY
    Q = gfit.skin_clear(Q, b, body)          # push_out + reverse_push (own skin: relaxed rest)
    skip_arms = getattr(REGISTRY[b["meta"]["id"]], "SLEEVELESS", False)
    arm_j = [body.J[n] for n in ARM_JOINTS]
    uV, uF, uA, off = [], [], [], 0
    for p in lower:
        V, F = p["positions"], p["indices"]
        if len(F) == 0:
            continue
        ok = gfit._boundary_distance(V, F) > cut.RIM_CLEAR
        aw = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
        if skip_arms:
            ok &= aw < 0.3
        Fk = F[ok[F].all(axis=1)]
        if len(Fk):
            uV.append(V)
            uF.append(Fk + off)
            uA.append(aw)
            off += len(V)
    if uF:
        uV, uF, uA = np.vstack(uV), np.vstack(uF), np.concatenate(uA)
        Q = gfit.layer_clear(Q, b, body, uV, uF, uA)    # (own layer at the armpit: Lane T)
    Q[:, 1] = np.maximum(Q[:, 1], 0.0)
    return Q


CALM_ITERS = 14        # Taubin passes (x Body.smooth_scale) over the torso before it hangs
HANG_PASSES = 2
SIDE_CAP = 0.006       # how far fit.hang may move the cloth out at the flanks (m, neutral height)


def hang_torso(P, b, body, lower, iters=None):
    """This lane's torso garments HANG as the framework's do (fit.hang, with
    the module's `cinch` and `GATHERS`) -- with one step first that fit.hang
    lacks: the body's RELIEF is calmed out of the cloth. fit.hang builds its
    envelope from the garment's own fitted vertices as a per-bin MAXIMUM, so
    a bump the binding carried onto the cloth (a nipple, the pectoral line, a
    rib crease, the navel's rim) is a local maximum the envelope keeps -- and
    widens. So the torso is Taubin-smoothed first (rims, openings, trim bands
    and hooked pieces pinned; arms by skin weight left alone), then hung, then
    cleared of the skin and the layers under it again (clear_under).
    The framework could expose this as a `CALM` (passes) module attribute read
    by fit.shape_on_body before hang(); until then it lives here."""
    from . import REGISTRY
    mod = REGISTRY[b["meta"]["id"]]
    F = b["faces"]
    used = np.zeros(len(P), bool)
    used[F.ravel()] = True
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    rim = b["rim_src"] >= 0
    pinned = rim.copy()
    pinned[b["rim_src"][rim]] = True
    for l in base.boundary_loops(F):
        pinned[l] = True
    pinned |= np.asarray(b.get("trim", np.zeros(len(P))), float) > 0.5
    pinned |= np.asarray(b.get("hook", np.full(len(P), -1))) >= 0
    torso = (b["zone"] == Z_BODICE) & (b["mode"] == 0) & used
    y_top = body.joint("upperarm.L")[1] - 0.02
    w = (1 - base.smoothstep(0.12, 0.3, armw)) * base.smoothstep(y_top + 0.05, y_top - 0.03, P[:, 1])
    w = np.where(torso & ~pinned, w, 0.0)
    # (not in the armpit crease of a hanging arm: the cloth there is cut close
    # on its own skin -- cut.crease_weight -- and the calming dragged it back
    # across to the arm, the notch at the front of the armpit; Lane T)
    w = w * gfit.arm_fade(P, body)
    if iters is None:
        iters = tune.n("hang.calm", b, body)
    S = base.laplacian_smooth(P, F, w, iters=body.iters(iters))
    c = getattr(mod, "cinch", None)
    # twice: one pass leaves dents a few cm deep where a bust's underside
    # was lifted onto the envelope (its relax rounds pull the cloth along
    # itself); a second pass, built from the first one's cloth, fills them
    Q = S
    for _ in range(HANG_PASSES):
        Q = gfit.hang(Q, b, body, tune.cinch_y(c(body), b, body) if c else None,
                      gathers=getattr(mod, "GATHERS", None))
    # ... but not out at the SIDES: hang's plan hull, spanning a heavy bust or
    # belly round to the back, pushed the flanks out 2-4 cm, and the hanging
    # arm (arms-down pose) then cut through the bodice in a jagged seam. The
    # outward move is capped by azimuth: free on the front and back, a few mm
    # at the sides, where the arm lies.
    axis = np.array([0.0, body.joint("spine_mid")[2]])
    d = S[:, [0, 2]] - axis
    r = np.maximum(np.linalg.norm(d, axis=1), 1e-9)
    u = d / r[:, None]
    th = np.arctan2(u[:, 0], u[:, 1])
    dq = (Q - S)[:, [0, 2]]
    dr = (dq * u).sum(1)
    # (no cap at all within ~60 degrees of the front or back: the underside of
    # a bust is carried 8-10 cm along the hung surface there, and a cap made
    # a dent under it)
    cap = tune.v("hang.side_cap", b, body) * height_ratio(b, body) + base.smoothstep(0.25, 0.55, np.abs(np.cos(th))) * 1.0
    dr2 = np.minimum(dr, cap)
    Q = Q.copy()
    Q[:, [0, 2]] = S[:, [0, 2]] + dq + u * (dr2 - dr)[:, None]
    return clear_under(Q, b, body, lower)


def finish(P, b, body, lower, relayer=True, hang=False):
    """The fit_over for this lane's garments: the framework's own relayer
    (layering clear of the rim trap), the torso hung (`hang`: hang_torso),
    the spine points placed, then the carved relief, then the rigid pieces on
    their hooks; nothing under the floor."""
    if relayer:
        P = cut.relayer(P, b, body, lower)
    if hang:
        P = hang_torso(P, b, body, lower)
    P = place_spine(P, b, body, lower)
    P = apply_carve(P, b, height_ratio(b, body) * tune.v("carve.depth", b, body), body)
    P = apply_hooks(P, b, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P


# ---------------------------------------------------------------------------
# poses (a rigid map for pieces that follow one bone)
# ---------------------------------------------------------------------------
_POSES = {}


def pose_table(name):
    if name not in _POSES:
        poses = json.loads((base.OUT / "poses.json").read_text())
        _POSES[name] = {k: np.array(v) for k, v in poses[name].items()}
    return _POSES[name]


def posed_worlds(body, table):
    """World transforms of body's joints with the pose's local rotations, as
    glb.pose_worlds does from a file (here from the rest worlds in the cache)."""
    import glb
    W0, par = body.worlds, body.parents
    out = [None] * len(W0)

    def depth(i):
        d = 0
        while par[i] >= 0:
            i = par[i]
            d += 1
        return d

    for i in sorted(range(len(W0)), key=depth):
        p = par[i]
        L = W0[i].copy() if p < 0 else np.linalg.inv(W0[p]) @ W0[i]
        nm = body.names[i]
        if nm in table:
            L[:3, :3] = glb.quat_to_mat(table[nm])
        out[i] = L if p < 0 else out[p] @ L
    return np.stack(out)


def xform(M, P):
    return P @ M[:3, :3].T + M[:3, 3]


_NEUTRAL = {}


def neutral_body():
    if "n" not in _NEUTRAL:
        _NEUTRAL["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL["n"]


# ---------------------------------------------------------------------------
# a bodice cut by clean clipped lines (cut.extract), any number of openings
# ---------------------------------------------------------------------------
def bodice(body, fields, ease, y_floor, smooth_iters=10, loop_keep=None, min_gap=0.004,
           tsnap=0.25, attrs=None, n_loops=4):
    """The body's surface above y_floor, clipped where every field >= 0, lifted
    by ease(V, A) along the skin normal, smoothed (openings pinned), each
    opening low-passed to loop_keep[i] harmonics (None: left as clipped).
    Returns (WMesh, loops {"neck", "arm_L", "arm_R", "hem"}, A): the arm
    openings are the two whose centroid lies out past the neck's width, the
    neck the highest of the others, the hem the lowest."""
    keep = cut.above_with_arms(body, y_floor)    # (+ the hanging arms: relaxed rest)
    at = {"wneck": body.weight("neck", "head"), "crease": cut.crease_weight(body)}
    at.update(attrs or {})
    V, N, F, A = cut.extract(body, keep, fields, attrs=at, tsnap=tsnap)
    V, F, A = cut.armscye_split(body, V, F, A)              # the sleeve's seam line (Lane T)
    N = A["N"] / np.maximum(np.linalg.norm(A["N"], axis=1, keepdims=True), 1e-12)
    ls = sorted(base.boundary_loops(F), key=len, reverse=True)[:n_loops]
    cen = [V[l].mean(0) for l in ls]
    arms = [i for i, c in enumerate(cen) if abs(c[0]) > 0.1]
    rest = sorted([i for i in range(len(ls)) if i not in arms], key=lambda i: cen[i][1])
    loops = {"hem": ls[rest[0]], "neck": ls[rest[-1]]}
    for i in arms:
        loops["arm_L" if cen[i][0] > 0 else "arm_R"] = ls[i]
    # the armpit crease (cut.crease_weight): close on its own skin, held
    # through the smoothing
    P = V + cut.crease_ease(ease(V, A), A["crease"])[:, None] * N
    on_loop = cut.loop_mask(len(P), loops.values())
    held = (~on_loop) * (1.0 - A["crease"])          # smoothing weight: 0 = held
    P = base.laplacian_smooth(P, F, held, iters=body.iters(smooth_iters))
    for name, l in loops.items():
        k = (loop_keep or {}).get(name)
        if k and len(l) > 2 * k + 2:
            P[l] = P[l] + 0.85 * (base.lowpass_loop(P[l], keep=k) - P[l])
    P = base.laplacian_smooth(P, F, held, iters=2)
    P = cut.push_own(P, body, min_gap, A["arm"])
    m = WMesh()
    s = m.add(P, Z_BODICE)
    m.zone[s] = np.where(A["arm"] > 0.5, Z_SLEEVE, Z_BODICE)
    m.faces(F)
    return m, loops, A


def along_arm(body, V, a="upperarm", b="hand"):
    """0 at joint a .. 1 at joint b (either side, by |x|)."""
    p = V.copy()
    p[:, 0] = np.abs(p[:, 0])
    s, w = body.joint(f"{a}.L"), body.joint(f"{b}.L")
    d = w - s
    return ((p - s) @ d) / (d @ d)


def full_sleeve(body, V, base_ease=0.012, bag=0.032, cuff=0.006):
    """Ease for a full sleeve gathered into a narrow cuff: close at the shoulder,
    widening down the arm to a bag that blouses over the wrist band, then
    pinched to the cuff in the last few centimetres."""
    t = np.clip(along_arm(body, V), 0, 1.05)
    grow = base_ease + bag * base.smoothstep(0.15, 0.85, t)
    pinch = base.smoothstep(0.90, 0.985, t)
    return grow * (1 - pinch) + cuff * pinch


def wrist_distance(body, V):
    """Distance (m) back up the forearm from the wrist joint (either side)."""
    p = V.copy()
    p[:, 0] = np.abs(p[:, 0])
    el, wr = body.joint("forearm.L"), body.joint("hand.L")
    d = (wr - el) / np.linalg.norm(wr - el)
    return (wr - p) @ d


# ---------------------------------------------------------------------------
# a trim band at an edge (the chemise showing at a neckline or a cuff)
# ---------------------------------------------------------------------------
def trim_band(m, loop, width=0.013, tuck=0.008, sink=0.007, frill=0.0, frill_period=0.03,
              lip_roll=0.003, lip_depth=0.006):
    """A strip of trim vertices from under the edge `loop` (tucked `tuck`
    behind it) out past it by `width`, sunk `sink` toward the body, its free
    edge rolled; `frill` waves the free edge (a gathered chemise). Faces turn
    the same way as the garment there."""
    F = np.array(m.F)
    e, n = tailor.edge_directions(m.V, F, loop)
    P = m.V[loop]
    zl = m.zone[loop].copy()
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    wave = frill * np.cos(2 * np.pi * s / frill_period) if frill else 0.0
    A = P - e * tuck - n * (0.6 * sink)
    B = P + e * (width + (wave[:, None] if frill else 0.0)) - n * sink
    a = m.add(A, 0, trim=1.0)
    b_ = m.add(B, 0, trim=1.0)
    m.zone[a] = zl
    m.zone[b_] = zl
    f = base.strip(a, b_)
    V = m.V
    fa = np.array(f)
    fn = np.cross(V[fa[:, 1]] - V[fa[:, 0]], V[fa[:, 2]] - V[fa[:, 0]])
    # base.strip emits two faces per loop vertex, in loop order
    k = np.arange(len(fa)) // 2
    if (fn * n[k]).sum(1).mean() < 0:
        f = [(x, z, y) for x, y, z in f]
    m.faces(f)
    if lip_roll:
        lip(m, b_, None, roll=lip_roll, depth=lip_depth)
    return a, b_


# ---------------------------------------------------------------------------
# small closed solids (accessories)
# ---------------------------------------------------------------------------
def _sq(w, e):
    c, s = np.cos(w), np.sin(w)
    return np.sign(c) * np.abs(c) ** e, np.sign(s) * np.abs(s) ** e


def superq(c, R, h, e=0.35, nu=8, nv=5):
    """A superellipsoid: half sizes h=(hx, hy, hz) along R's columns, e -> 0 a
    box with rounded edges, 1 an ellipsoid. Shared vertices (soft edges read
    as a chisel's rounded arris). Returns V, F (outward)."""
    c = np.asarray(c, float)
    R = np.asarray(R, float)
    h = np.asarray(h, float)
    us = -np.pi + 2 * np.pi * np.arange(nu) / nu + np.pi / nu
    vs = np.linspace(-np.pi / 2, np.pi / 2, nv + 1)[1:-1]
    pts = [np.array([0.0, -h[1], 0.0])]
    for v in vs:
        cv, sv = _sq(v, e)
        for u in us:
            cu, su = _sq(u, e)
            pts.append(np.array([h[0] * cv * cu, h[1] * sv, h[2] * cv * su]))
    pts.append(np.array([0.0, h[1], 0.0]))
    L = np.array(pts)
    V = c + L @ R.T
    F = []
    nr = len(vs)
    ring = lambda r: 1 + r * nu + np.arange(nu)
    top = len(L) - 1
    for i in range(nu):
        F.append((0, ring(0)[i], ring(0)[(i + 1) % nu]))
        F.append((top, ring(nr - 1)[(i + 1) % nu], ring(nr - 1)[i]))
    for r in range(nr - 1):
        a, b = ring(r), ring(r + 1)
        for i in range(nu):
            j = (i + 1) % nu
            F += [(a[i], b[i], a[j]), (a[j], b[i], b[j])]
    F = orient_out(V, np.array(F), c)
    return V, F


def orient_out(V, F, centre):
    F = np.array(F)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(axis=1)
    cc = np.broadcast_to(np.asarray(centre, float), cen.shape)
    bad = ((cen - cc) * fn).sum(1) < 0
    F[bad] = F[bad][:, [0, 2, 1]]
    return F


def frames_along(path, up):
    """Per point: tangent t, side b = t x up, normal n = b x t (all unit)."""
    t = np.gradient(path, axis=0)
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)
    b = np.cross(t, up)
    b /= np.maximum(np.linalg.norm(b, axis=1, keepdims=True), 1e-12)
    n = np.cross(b, t)
    return t, b, n


def tube(path, up, w, h, sides=6, closed=False, caps=True, phase=0.0):
    """A tube along `path` (k,3): elliptical section, half-width w (across,
    along t x up) and half-height h (along up), each per point or scalar.
    closed: the path is a loop. Returns V, F, rings (k, sides) local ids."""
    path = np.asarray(path, float)
    k = len(path)
    if closed:
        ext = np.vstack([path[-1:], path, path[:1]])
        t = (ext[2:] - ext[:-2])
        t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)
        b = np.cross(t, up)
        b /= np.maximum(np.linalg.norm(b, axis=1, keepdims=True), 1e-12)
        n = np.cross(b, t)
    else:
        t, b, n = frames_along(path, up)
    w = np.broadcast_to(np.asarray(w, float), (k,))
    h = np.broadcast_to(np.asarray(h, float), (k,))
    ph = phase + 2 * np.pi * np.arange(sides) / sides
    V = (path[:, None, :] + b[:, None, :] * (w[:, None] * np.cos(ph))[:, :, None]
         + n[:, None, :] * (h[:, None] * np.sin(ph))[:, :, None]).reshape(-1, 3)
    rings = np.arange(k * sides).reshape(k, sides)
    F = []
    cent = []
    segs = range(k) if closed else range(k - 1)
    for i in segs:
        a, c2 = rings[i], rings[(i + 1) % k]
        for j in range(sides):
            jj = (j + 1) % sides
            F += [(a[j], c2[j], a[jj]), (a[jj], c2[j], c2[jj])]
            cm = 0.5 * (path[i] + path[(i + 1) % k])
            cent += [cm, cm]
    if not closed and caps:
        V = np.vstack([V, path[0], path[-1]])
        c0, c1 = len(V) - 2, len(V) - 1
        for j in range(sides):
            jj = (j + 1) % sides
            F.append((c0, rings[0][jj], rings[0][j]))
            F.append((c1, rings[-1][j], rings[-1][jj]))
            cent += [path[0] - t[0] * 0.01, path[-1] + t[-1] * 0.01]
    F = np.array(F)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(axis=1)
    bad = ((cen - np.array(cent)) * fn).sum(1) < 0
    F[bad] = F[bad][:, [0, 2, 1]]
    return V, F, rings


def rot_cols(x, y, z):
    """A rotation with these (normalised, re-orthogonalised) columns."""
    z = np.asarray(z, float) / np.linalg.norm(z)
    x = np.asarray(x, float)
    x = x - (x @ z) * z
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return np.stack([x, y, z], axis=1)


def necklace(body, n, rx, rz, below_neck, drop_front, ease, width=1.6):
    """A closed path lying over the shoulders and hanging in a U on the chest
    (index 0 = the lowest point, centre front), on the neutral: an ellipse
    round the base of the neck (rx, rz), `below_neck` under the neck joint
    behind and dipping by `drop_front` at the front, each point put on the
    body's surface and lifted `ease` along its normal. Returns points, normals."""
    neck = body.joint("neck")
    ph = 2 * np.pi * np.arange(n) / n
    c = np.cos(ph)
    P = np.c_[neck[0] + rx * np.sin(ph),
              neck[1] - below_neck - drop_front * np.clip(c, 0, 1) ** width,
              neck[2] + rz * c]
    keep = ~body.region([("head",)])
    f, bc, q, d = base.closest_points(P, body.V, body.F, keep[body.F].all(axis=1))
    N = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    # smooth the normals along the path (the chest's detail is not wanted)
    for _ in range(3):
        N = 0.5 * N + 0.25 * (np.roll(N, 1, 0) + np.roll(N, -1, 0))
        N /= np.linalg.norm(N, axis=1, keepdims=True)
    return q + N * ease, N


# ---------------------------------------------------------------------------
# hanging things round the hips: cloth radius in a wedge, rigid clearance
# ---------------------------------------------------------------------------
ARM_JOINTS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")


def cloth_samples(lower, body, with_body=True, skip_arms=True, skip=()):
    """Surface samples of the fitted layers under a piece (and the body's
    vertices): what a rigid accessory must sit outside. Sleeves are left out
    (in the rest pose they hang at hip height)."""
    arm = [body.J[n] for n in ARM_JOINTS]
    pts = [body.V[~body.region([ARM_JOINTS])]] if with_body else []
    # a barycentric grid on every face (a skirt's rings are a hand apart: its
    # vertices alone leave height bands with no sample in them)
    k = 4
    g = np.array([(i, j, k - i - j) for i in range(k + 1) for j in range(k + 1 - i)], float) / k
    for p in lower:
        if any(p["name"].endswith(s) for s in skip):
            continue
        V, F = p["positions"], p["indices"]
        if len(F) == 0:
            continue
        if skip_arms:
            armw = (p["weights"] * np.isin(p["joints"], arm)).sum(1)
            F = F[(armw < 0.3)[F].all(axis=1)]
        if len(F):
            pts.append(np.einsum("gk,fkd->fgd", g, V[F]).reshape(-1, 3))
    return np.vstack(pts)


def wedge_radius(S, axis, theta, y, half_w=np.radians(7), half_h=0.02, default=np.nan):
    """Largest radius about the vertical axis (x, z) of the samples S in the
    wedge round azimuth theta (0 = +Z front, +pi/2 = +X the figure's left) and
    height band y +- half_h."""
    d = S[:, [0, 2]] - axis
    th = np.arctan2(d[:, 0], d[:, 1])
    r = np.linalg.norm(d, axis=1)
    out = np.full(np.shape(theta), default, float)
    th_ = np.atleast_1d(theta)
    y_ = np.broadcast_to(np.atleast_1d(y), th_.shape)
    o = out.reshape(-1)
    for i, (t, yy) in enumerate(zip(th_, y_)):
        dt = np.abs(np.angle(np.exp(1j * (th - t))))
        k = (dt < half_w) & (np.abs(S[:, 1] - yy) < half_h)
        if k.any():
            o[i] = (r[k] * np.cos(dt[k])).max()
    return out


def clear_rigid(Q, S, axis, gap=0.008, iters=3):
    """Translate the rigid piece Q radially (about the vertical axis, along its
    mean azimuth) until every vertex is >= gap outside the samples S."""
    for _ in range(iters):
        d = Q[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wedge_radius(S, axis, th, Q[:, 1], half_w=np.radians(5), half_h=0.015)
        need = np.nan_to_num(rc + gap - r, nan=-1.0).max()
        if need <= 0:
            break
        u = np.angle(np.exp(1j * th).mean())
        Q = Q + np.array([np.sin(u), 0.0, np.cos(u)]) * (need + 0.001)
    return Q
