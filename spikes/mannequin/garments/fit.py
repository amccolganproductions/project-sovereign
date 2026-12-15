"""Fitting a soul: bindings -> positions on that soul's body, layers resolved,
the covered body dropped, AO and the leg fade baked, parts ready for the GLB.

Per soul, in this order (all in the REST pose, glTF frame):
  1. apply each garment's binding to the soul's body            (base.apply_binding)
  2. smooth the fit displacement                                  (post_smooth)
  3. push "surface" zones >= 4 mm outside the skin, and lift the
     cloth wherever the skin still pokes through between vertices (push_out, reverse_push)
  4. the same between layers, 8 mm; an outer layer (a cloak) is also checked
     in the arms-down pose, where the arms come back under it    (resolve_layers)
  5. hide mask: drop body faces an opaque garment covers         (hide_mask)
  6. AO over the whole figure, leg fade from the body's joints   (dress.assemble)
"""
from __future__ import annotations

import os

import numpy as np
import torch

from . import base, tailor, tune

# the fit's numbers live in tune.py (one store, adjustable from the Fit Studio);
# these two names stay for the head lane's own steps, which read them directly
SKIN_GAP = 0.004
LAYER_GAP = 0.008


def resolve_layers(P, F, under_V, under_F, gap=LAYER_GAP, iters=2, reach=0.25):
    """Push vertices P that sit closer than `gap` outside (or inside) the
    surface (under_V, under_F) out along that surface's normal."""
    if len(under_F) == 0:
        return P
    Nu = base.vertex_normals(under_V, under_F)
    for _ in range(iters):
        f, bc, q, d = base.closest_points(P, under_V, under_F)
        n = (bc[:, :, None] * Nu[under_F[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        sd = ((P - q) * n).sum(1)
        move = np.clip(gap - sd, 0, None)
        # only near the under-layer: a cloak's hem far below a tunic is left alone
        # (`reach`: a garment module's LAYER_REACH, see fit())
        move[d > reach] = 0
        # ... and only where the cloth is really ON that surface, i.e. off it
        # along its normal: a nearest point far off to one side (the hose's
        # top 20 cm below a belly, whose normal tilts down there) gave sd < 0
        # by geometry alone and threw the hauberk's and jupon's bellies out
        # by 5 cm (the rim trap one face further in)
        move[(d > 2 * gap) & (np.abs(sd) < 0.6 * d)] = 0
        P = P + move[:, None] * n
        # relax the pushed region a little so it does not dent
        sel = move > 0
        if sel.any():
            grown = sel.copy()
            E = base.mesh_edges(F)
            grown[E[sel[E[:, 0]], 1]] = True
            grown[E[sel[E[:, 1]], 0]] = True
            P = base.laplacian_smooth(P, F, grown, iters=1)
    return P


def surface_samples(V, F, near=None):
    """Vertices, edge midpoints and face centroids of a mesh (restricted to
    faces touching `near` vertices): where one surface can poke through
    another between vertices, it does so mid-edge or mid-face."""
    if near is not None:
        F = F[near[F].any(axis=1)]
    E = base.mesh_edges(F)
    return np.vstack([V[np.unique(F)], 0.5 * (V[E[:, 0]] + V[E[:, 1]]), V[F].mean(axis=1)])


def reverse_push(P, F, S, gap, rim_src, iters=3, max_out=0.015, edge_margin=0.03, step=0.01, face_ok=None):
    """Make every under-surface sample S sit >= gap INSIDE the cloth (P, F):
    where one does not, lift the three vertices of the cloth triangle over it
    (least-squares share by barycentric weight). The vertex push-out alone
    leaves the chords: a curvier body's long LOD triangle poked out through
    the middle of a bodice triangle whose corners were all clear. Samples far
    outside the cloth (the neck above a collar) or at its very edge are
    openings, not faults, and are left alone -- and so is every face of a
    rolled edge (a lip, a collar): lifting those along their own normals, which
    turn inward over the roll, threw the first collars up over the head."""
    bd = _boundary_distance(P, F)
    rim = rim_src >= 0
    fixed = rim.copy()
    fixed[rim_src[rim]] = True
    movable = ~fixed[F].any(axis=1)
    if face_ok is not None:
        movable &= face_ok
    for _ in range(iters):
        f, bc, q, d = base.closest_points(S, P, F, movable)
        Nn = base.vertex_normals(P, F)
        n = (bc[:, :, None] * Nn[F[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        sd = ((S - q) * n).sum(1)                 # > 0: sample outside the cloth
        bq = (bc * bd[F[f]]).sum(1)
        need = np.minimum(sd + gap, step) * ((sd > -gap) & (sd < max_out) & (d < 0.03) & (bq > edge_margin))
        if not (need > 0).any():
            break
        acc = np.zeros(len(P))
        for k in range(3):
            w = bc[:, k] / np.maximum((bc ** 2).sum(1), 1e-9)
            np.maximum.at(acc, F[f, k], need * w * (need > 0))
        P = P + acc[:, None] * Nn
    return P


def _ray_hits(orig, dirs, V, F, max_t=1.0):
    from ao import ray_hits
    tri = torch.tensor(V[F], dtype=torch.float32, device=base.DEV)
    o = torch.tensor(orig, dtype=torch.float32, device=base.DEV)
    d = torch.tensor(dirs, dtype=torch.float32, device=base.DEV)
    return ray_hits(o, d, tri, max_t).cpu().numpy()


def _boundary_distance(V, F):
    """Distance (m) from each garment vertex to the nearest open edge."""
    loops = base.boundary_loops(F)
    if not loops:
        return np.full(len(V), np.inf)
    B = V[np.concatenate(loops)]
    return np.min(np.linalg.norm(V[:, None] - B[None], axis=2), axis=1)


def _dense(joints, weights, n_j):
    D = np.zeros((len(joints), n_j))
    np.add.at(D, (np.repeat(np.arange(len(joints)), joints.shape[1]), joints.ravel()), weights.ravel())
    return D


def hide_kwargs(file_extras, skin, body_part):
    """hide_mask's extra arguments for a body GLB baked in the relaxed-standing
    rest (file extras `rest`); {} for any other (the A-pose, the September LOD)."""
    if (file_extras or {}).get("rest") != "relaxed_standing":
        return {}
    follow = [skin["names"].index(n) for n in ("forearm.L", "forearm.R", "hand.L", "hand.R")]
    return {"body_skin": (body_part["joints"], body_part["weights"]), "follow": follow}


def hide_mask(body_V, body_F, body_N, garments, body_skin=None, follow=()):
    """Body vertices an opaque garment covers, for dropping faces.

    body_skin = (JOINTS_0, WEIGHTS_0) of the body and `follow` = joint indices
    (optional, the relaxed-standing rest: ship/relaxed.py): a body vertex whose
    weight lies mostly on those joints (the forearms and hands) is hidden only
    by cloth that moves WITH it -- at least half its skin weight shared with
    the closest cloth point. The hanging hands lie against a skirt or a girdle
    at the hips in that rest; hidden by them, they were dropped and the figure
    showed hollow hands (and holes wherever the arm moved away).

    A vertex is hidden if EITHER
      (a) it lies under the cloth: its closest garment point is within 3 cm of
          it (inside or out -- this catches skin that pokes through between
          the vertices of a fitted bodice on a curvier body than the neutral)
          and at least 4 cm from any open edge of that garment -- or only
          1.5 cm if the skin is at or through the cloth already (straight
          under it: within 5 mm of the cloth's normal line through that
          point; skin a few cm BELOW a curled-under edge has its closest point
          on the curl, with the curl's normal level with it, and was dropped
          as "through" it -- the forehead under a coif's fringe, bug
          20261115-120454); OR
      (b) every sight line a game camera could use -- the normal and eight
          directions tipped 50 degrees off it, nothing looking up from below
          the floor plane -- is blocked by cloth or by the body itself, and
          the normal's own line is blocked by cloth (legs under a skirt).
    (b) is then eroded one edge-ring so a garment's openings never show a gap
    when the figure moves; and (b) never hides a vertex whose closest cloth
    point lies within 1.5 cm of that cloth's open edge -- the opening shows
    it. (Bug 20261115-120454, "missing a chunk of her forehead": the forehead
    just under a coif's rolled brow edge had every upward and sideways sight
    line blocked by the coif's brow and its sides down to the chin, and its
    normal by the roll's lip, so it was dropped; the camera sees it straight
    on, under the edge: a hole.)"""
    Vb = body_V
    hidden_a = np.zeros(len(Vb), bool)
    GV = [g["positions"] for g in garments if g["opaque"]]
    GF = [g["indices"] for g in garments if g["opaque"]]
    if not GV:
        return hidden_a
    E = base.mesh_edges(body_F)
    GO = [g for g in garments if g["opaque"]]
    strict = np.zeros(len(Vb), bool)
    if body_skin is not None and len(follow):
        n_j = int(max(body_skin[0].max(), max(int(g["joints"].max()) for g in GO))) + 1
        Wb = _dense(body_skin[0], body_skin[1], n_j)
        strict = Wb[:, list(follow)].sum(1) > 0.5
        best_d = np.full(len(Vb), np.inf)
        agree = np.zeros(len(Vb), bool)
    near_d = np.full(len(Vb), np.inf)     # the closest opaque cloth point ...
    near_bq = np.full(len(Vb), np.inf)    # ... and its distance to that cloth's open edge
    for gi, (Pg, Fg) in enumerate(zip(GV, GF)):
        f, bc, q, d = base.closest_points(Vb, Pg, Fg)
        if strict.any():
            Wg = _dense(GO[gi]["joints"], GO[gi]["weights"], n_j)
            Wq = (bc[strict, :, None] * Wg[Fg[f[strict]]]).sum(1)
            ok = np.minimum(Wq, Wb[strict]).sum(1) >= 0.5
            closer = d[strict] < best_d[strict]
            idx = np.nonzero(strict)[0]
            agree[idx[closer]] = ok[closer]
            best_d[idx[closer]] = d[strict][closer]
        bd = _boundary_distance(Pg, Fg)
        bq = (bc * bd[Fg[f]]).sum(1)
        Ng = base.vertex_normals(Pg, Fg)
        ng = (bc[:, :, None] * Ng[Fg[f]]).sum(1)
        sd = ((Vb - q) * ng).sum(1)          # > 0: skin outside the cloth
        nearer = d < near_d
        near_d[nearer], near_bq[nearer] = d[nearer], bq[nearer]
        tang = np.sqrt(np.maximum(d * d - sd * sd, 0.0))   # how far off the normal line through q
        deep = (d < 0.03) & (bq > 0.04)
        at = (sd < 0.003) & (d < 0.03) & (bq > 0.015) & (tang < 0.005) & ~deep
        if at.any():
            # "at or through" only where the cloth really is on the skin's own
            # normal line: in front of it (a few cm) or right at it (+-4 mm, skin
            # poking through). Skin a few mm below a curled-under edge has its
            # closest point on the curl's underside, "behind" it by the curl's
            # normal, with nothing in front: the brow just under a coif's hair
            # fringe was dropped and showed a hole (the notch at the brow's centre
            # in the fringe band, Nichola of Deepford, 2026-11-15).
            k = np.nonzero(at)[0]
            nk = body_N[k]
            front = np.isfinite(_ray_hits(Vb[k] + nk * 0.002, nk, Pg, Fg, 0.03))
            on = np.isfinite(_ray_hits(Vb[k] + nk * 0.004, -nk, Pg, Fg, 0.008))
            at[k[~(front | on)]] = False
        a = deep | at
        if strict.any():
            a[idx[~ok]] = False
        # grow one ring, but never toward an opening: skin that pokes through
        # between a bodice's vertices sits next to hidden skin
        grow = a.copy()
        grow[E[a[E[:, 0]], 1]] = True
        grow[E[a[E[:, 1]], 0]] = True
        hidden_a |= a | (grow & (bq > 0.06))
    # (b) sight lines
    allV = np.concatenate(GV)
    offs = np.cumsum([0] + [len(v) for v in GV])
    allF = np.concatenate([f + o for f, o in zip(GF, offs[:-1])])
    n = body_N
    t = np.cross(n, np.where(np.abs(n[:, 1:2]) < 0.9, [[0, 1, 0]], [[1, 0, 0]]))
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    b = np.cross(n, t)
    dirs = [n]
    for k in range(8):
        a = 2 * np.pi * k / 8
        d = np.cos(np.radians(50)) * n + np.sin(np.radians(50)) * (np.cos(a) * t + np.sin(a) * b)
        dirs.append(d)
    orig = Vb + n * 0.002
    cloth_on_normal = np.isfinite(_ray_hits(orig, n, allV, allF, 0.6))
    blocked = np.ones(len(Vb), bool)
    comb_V = np.concatenate([allV, Vb])
    comb_F = np.concatenate([allF, body_F + len(allV)])
    for d in dirs:
        d = d / np.linalg.norm(d, axis=1, keepdims=True)
        down = d[:, 1] < -0.05             # game cameras look from above or level
        hit = np.isfinite(_ray_hits(orig, d, comb_V, comb_F, 0.8))
        blocked &= hit | down
    hidden_b = blocked & cloth_on_normal & (near_bq > 0.015)
    for _ in range(1):
        keep = hidden_b.copy()
        keep[E[~hidden_b[E[:, 1]], 0]] = False
        keep[E[~hidden_b[E[:, 0]], 1]] = False
        hidden_b = keep
    if strict.any():
        # (the grown ring of (a) included)
        hidden_a &= ~strict | agree
        hidden_b &= ~strict | agree
    return hidden_a | hidden_b


SMOOTH_SURFACE = 4     # Taubin passes over the fit displacement, everywhere
SMOOTH_HANG = 12       # ... in all, for cloth hanging clear of the body


def post_smooth(P, b, scale=1.0):
    """Smooth the FIT, not the garment: D = fitted - neutral positions is
    smoothed over the garment's own mesh, and added back to the neutral shape.
    The binding reproduces the neutral exactly, but on a curvier body a bodice
    vertex can bind to one breast and its neighbour to the other, and a skirt
    vertex's three anchors move unevenly: small folds and lumps, all of them
    high-frequency in D. Smoothing D removes them and leaves every authored
    detail -- flutes, rolled edges, the collar -- untouched, because those live
    in the neutral shape. A fixed linear operator on the binding's output, so
    it is part of the map (the client runs the same few passes)."""
    F = b["faces"]
    D = P - b["neutral_V"]
    # scale: Body.smooth_scale, the same passes on a finer body mesh (1 on the LOD)
    D = base.laplacian_smooth(D, F, np.ones(len(P), bool), iters=int(round(SMOOTH_SURFACE * scale)))
    hang = b["mode"] > 0
    if hang.any():
        D = base.laplacian_smooth(D, F, hang, iters=int(round((SMOOTH_HANG - SMOOTH_SURFACE) * scale)))
    return b["neutral_V"] + D


TENSION_ITERS = 60


REVERSE_MAX = 0.010


def layer_clear(Q, b, body, uV, uF, uA, reach=0.25):
    """fit's two layering steps (resolve_layers, reverse_push) against the
    lower layers (uV, uF; uA = each lower vertex's arm weight). Relaxed rest
    (Lane T): as skin_clear does with the skin, the torso's cloth clears the
    torso of the layers under it and the sleeve's their sleeves -- at the
    armpit folds the nearest lower surface was often the other one, and an
    over garment (a lady's cotehardie over her kirtle) folded there."""
    F = b["faces"]
    lgap = tune.v("gap.layer", b, body)
    if not (cut_arms_hang(body) and OWN_SKIN):
        Q = resolve_layers(Q, F, uV, uF, gap=lgap, reach=reach)
        return reverse_push(Q, F, surface_samples(uV, uF), lgap, b["rim_src"], max_out=0.03)
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    fa_u = uA[uF].mean(1)
    out = Q.copy()
    for sel, fok in ((armw < 0.3, fa_u < 0.7), (armw > 0.7, fa_u > 0.3),
                     ((armw >= 0.3) & (armw <= 0.7), np.ones(len(uF), bool))):
        if sel.any() and fok.any():
            R = resolve_layers(Q, F, uV, uF[fok], gap=lgap, reach=reach)
            out[sel] = R[sel]
    Q0 = out.copy()
    fa = armw[F].mean(1)
    av = uA > 0.5
    for verts, ok in ((~av, fa < 0.7), (av, fa > 0.3)):
        Fs = uF[verts[uF].all(axis=1)]
        if len(Fs) and ok.any():
            out = reverse_push(out, F, surface_samples(uV, Fs), lgap, b["rim_src"], max_out=0.03,
                               face_ok=ok)
    D = out - Q0
    L = np.linalg.norm(D, axis=1)
    return Q0 + D * (np.minimum(L, 1.5 * REVERSE_MAX) / np.maximum(L, 1e-12))[:, None]


def skin_clear(P, b, body, gap=None):
    """Cloth ON the body held `gap` off the skin (tailor.push_out), and lifted
    where the skin pokes through between its vertices (reverse_push) -- the
    fit's skin step, shared by fit(), cut.relayer and wkit.clear_under.

    Relaxed rest (Lane T): under the armpit the inner arm lies up to 1 cm
    INSIDE the flank (the armpit fold closes through itself however far the
    bind holds the arm out: still crossing at 16 degrees out,
    ship/tailor_bind_test.py), so the nearest skin of a torso garment's cloth
    there was often the ARM's, and push_out threw the cloth onto the arm
    (and the sleeve's onto the flank) -- folds at the front and back of the
    armpit. So each cloth vertex clears its OWN skin: the torso's cloth (arm
    weight < 0.3) the skin that is not arm, the sleeve's (> 0.7) the arm's,
    the rest all of it; and the armpit crease's skin does not lift cloth
    through reverse_push (one side's skin is inside the other's cloth there,
    hidden in the closed armpit)."""
    if gap is None:
        gap = tune.v("gap.skin", b, body)
    surf = b["mode"] == 0
    P = P.copy()
    near = np.zeros(len(body.V), bool)
    if cut_arms_hang(body) and OWN_SKIN:
        arm_j = [body.J[n] for n in ARM_JOINTS]
        armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
        armw_b = body.weight(*ARM_JOINTS)
        on_arm = (armw_b[body.F] > 0.5).all(axis=1)
        for sel, ok in ((surf & (armw < 0.3), ~on_arm), (surf & (armw > 0.7), on_arm),
                        (surf & (armw >= 0.3) & (armw <= 0.7), None)):
            if sel.any():
                P[sel] = tailor.push_out(P[sel], body, gap, face_ok=ok)
        from .cut import crease_weight
        skip = crease_weight(body) > 0.3
        _, _, _, dn = base.closest_points(body.V, P, b["faces"])
        near = (dn < 0.03) & ~skip
        # ... and the skin pokes through only its own cloth
        fa = armw[b["faces"]].mean(1)
        arm_v = armw_b > 0.5
        P0 = P.copy()
        for skin, ok in ((near & ~arm_v, fa < 0.7), (near & arm_v, fa > 0.3)):
            if skin.any() and ok.any():
                P = reverse_push(P, b["faces"], surface_samples(body.V, body.F, skin), gap, b["rim_src"],
                                 face_ok=ok)
        # at most REVERSE_MAX in all: round the armpit folds, where the cloth
        # lies close, the lifts of a few passes added up to 5 cm and threw up
        # the wing of cloth at the front of the armpit (the placket tunic)
        D = P - P0
        L = np.linalg.norm(D, axis=1)
        P = P0 + D * (np.minimum(L, REVERSE_MAX) / np.maximum(L, 1e-12))[:, None]
        return P
    P[surf] = tailor.push_out(P[surf], body, gap)
    _, _, _, dn = base.closest_points(body.V, P, b["faces"])
    near[dn < 0.03] = True
    return reverse_push(P, b["faces"], surface_samples(body.V, body.F, near), gap, b["rim_src"])


def cut_arms_hang(body):
    from .cut import arms_hang
    return getattr(body, "mesh", "lod") != "lod" and arms_hang(body)


def arm_fade(P, body, near=0.015, far=0.04):
    """1, fading to 0 within `far` of the hanging arm's skin and in the
    armpit crease: where the torso's shaping steps (fit.hang's hull, the
    calming in wkit.hang_torso) must leave the cloth alone in a relaxed rest
    (Lane T). 1 everywhere on an A-pose rest and on the LOD."""
    if not cut_arms_hang(body):
        return np.ones(len(P))
    armw_b = body.weight(*ARM_JOINTS)
    Fa = body.F[(armw_b[body.F] > 0.5).all(axis=1)]
    _, _, _, da = base.closest_points(P, body.V, Fa)
    return base.smoothstep(near, far, da) * (1.0 - cloth_crease(P, body))


def cloth_crease(P, body):
    """The armpit-crease weight (cut.crease_weight) of the skin under each
    cloth vertex (0 everywhere on an A-pose rest and on the LOD)."""
    from .cut import crease_weight
    c = crease_weight(body)
    if not c.any():
        return np.zeros(len(P))
    f, bc, q, d = base.closest_points(P, body.V, body.F)
    return (bc * c[body.F[f]]).sum(1)


def tension(P, b, iters=TENSION_ITERS, lam=0.5, max_out=0.035, body=None):
    """Cloth spans hollows, it does not follow them (ship mesh only, see fit()):
    every free vertex of the cloth ON the body moves along its normal by the
    OUTWARD part of its Laplacian, never inward -- so an under-bust crease,
    a cleavage, the fold over a belly or a dent the binding made fill in, and
    the bust, shoulders and belly themselves are left as they are. The ship's
    body keeps detail the LOD's facets used to bridge for free; a soul's
    binding brings that detail back onto the cloth however the neutral was
    smoothed. Openings and rolled edges stay put."""
    F = b["faces"]
    E = base.mesh_edges(F)
    deg = np.bincount(E.ravel(), minlength=len(P)).astype(float)
    deg[deg == 0] = 1
    free = b["mode"] == 0
    rim = b["rim_src"] >= 0
    free &= ~rim
    free[b["rim_src"][rim]] = False
    for l in base.boundary_loops(F):
        free[l] = False
    # the armpit crease of a hanging arm is not a hollow to span: filled, it
    # webbed the flank to the inner arm (Lane T; cut.crease_weight)
    keep = 1.0 - cloth_crease(P, body) if body is not None else np.ones(len(P))
    moved = np.zeros(len(P))
    for _ in range(iters):
        N = base.vertex_normals(P, F)
        acc = np.zeros_like(P)
        np.add.at(acc, E[:, 0], P[E[:, 1]])
        np.add.at(acc, E[:, 1], P[E[:, 0]])
        s = ((acc / deg[:, None] - P) * N).sum(1)
        s = np.where(free & (s > 0), lam * s * keep, 0.0)
        # never more than max_out in all: an armpit or the fork must not web
        s = np.minimum(s, max_out - moved)
        moved += s
        P = P + s[:, None] * N
    return P


def drape_front(P, b, body, slope=0.45, iters=60):
    """Cloth falls from an overhang, it does not tuck under it (ship mesh
    only): on the FRONT of a torso garment, between the hips and the
    shoulders, a vertex may not sit further back than the one above it by
    more than `slope` x the drop -- so a bodice hangs from the bust or a
    heavy chest down to where the belly meets it, instead of following the
    crease beneath (which the ship body has and the LOD's facets bridged).
    A waist that tapers gently (under the slope) keeps its shape. Moves only
    forward (+z); rolled edges and openings stay put."""
    F = b["faces"]
    E = base.mesh_edges(F)
    N = base.vertex_normals(P, F)
    y_top = body.joint("upperarm.L")[1]
    m = (b["zone"] == base.Z_BODICE) & (N[:, 2] > 0.25) & (P[:, 1] > body.y_hip) & (P[:, 1] < y_top)
    rim = b["rim_src"] >= 0
    m &= ~rim
    m[b["rim_src"][rim]] = False
    for l in base.boundary_loops(F):
        m[l] = False
    E = E[m[E].all(axis=1)]
    d = P[E[:, 0]] - P[E[:, 1]]
    E = E[np.abs(d[:, 1]) > np.abs(d[:, 0])]               # mostly vertical edges
    up = np.where(P[E[:, 0], 1] > P[E[:, 1], 1], E[:, 0], E[:, 1])
    lo = np.where(P[E[:, 0], 1] > P[E[:, 1], 1], E[:, 1], E[:, 0])
    dy = P[up, 1] - P[lo, 1]
    z = P[:, 2].copy()
    for _ in range(iters):
        np.maximum.at(z, lo, z[up] - slope * dy)
    P = P.copy()
    P[:, 2] = z
    return P


ARM_JOINTS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")


def _ray_hull_radius(xz, thetas):
    """Radius, along each azimuth (from +Z toward +X), of the plan convex hull
    of the points xz (k, 2) as (x, z) about the origin (inside the hull)."""
    from scipy.spatial import ConvexHull
    H = xz[ConvexHull(xz).vertices]
    a, b = H, np.roll(H, -1, axis=0)
    nrm = np.c_[b[:, 1] - a[:, 1], -(b[:, 0] - a[:, 0])]
    h = (nrm * a).sum(1)
    flip = h < 0
    nrm[flip] *= -1
    h[flip] *= -1
    u = np.c_[np.sin(thetas), np.cos(thetas)]
    d = u @ nrm.T                                  # (n_theta, edges)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(d > 1e-9, h[None] / d, np.inf)
    return t.min(axis=1)


def hang(P, b, body, cinch_y=None, pull_in=None, dy=0.015, n_theta=72, relax=40, gathers=None, max_lift=None):
    """Cloth HANGS, it does not cling (ship mesh, torso garments; replaces
    drape_front). The torso part of the garment between the hip line and
    the armpits is replaced by its own ENVELOPE:
      * in plan, each height's ring is its convex hull round the torso's
        vertical axis -- so cleavage, the spine's groove, the pectoral line
        and a rib crease are spanned, not followed;
      * down each azimuth, the cloth is the taut outer chain from the armpit
        line down to the CINCH (the waist or belt line where the garment is
        held in; its own radius there is kept), so a bodice spans from the
        bust's or chest's high point straight down to the belt instead of
        tucking under it (the old under-bust shelf: drape_front chose the
        front by normal, and the normals under a heavy bust point DOWN);
      * below the cinch (or everywhere, with no cinch) the cloth falls from
        the widest ring above it: a running maximum downward, so on a fat
        belly it rides the belly's front and falls from it.
    The envelope is built from the garment's OWN fitted vertices, so each
    garment keeps its ease. Vertices only move outward, except that one
    standing proud of the envelope (a nipple's bump through the cloth) may
    come in by `pull_in`. Arms (by skin weight), rolled edges and openings
    stay put, and the hip line (the skirt's top ring) is pinned; the cloth is
    relaxed along itself onto the envelope (`relax` rounds) so nothing folds
    where a bust's or belly's underside is lifted onto it."""
    F = b["faces"]
    if pull_in is None:
        pull_in = tune.v("hang.pull_in", b, body)
    if max_lift is None:
        max_lift = tune.v("hang.max_lift", b, body)
    strength = tune.v("hang.strength", b, body)
    if strength <= 0:
        return P
    # (tune) the ring made convex round the trunk -- what spans the back from
    # shoulder to shoulder and makes a barrel -- and how much of the hang the
    # BACK takes: the front falling from a bust or a belly is one thing, the
    # back bridging from the shoulder blades to the seat another
    hull = tune.v("hang.hull", b, body)
    back = tune.v("hang.back", b, body)
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    rim = b["rim_src"] >= 0
    pinned = rim.copy()
    pinned[b["rim_src"][rim]] = True
    loops = base.boundary_loops(F)
    for l in loops:
        pinned[l] = True
    torso = (b["zone"] == base.Z_BODICE) & (b["mode"] == 0)
    if torso.sum() < 20:
        return P
    # the armpit line: above it the plan hull bridges the gap the arm leaves
    # and lifted the back's upper corners into steps (seen on the busty body)
    y_top = body.joint("upperarm.L")[1] - 0.05
    y_bot = float(P[torso, 1].min())
    samp = torso & (armw < 0.3) & ~rim & (P[:, 1] <= y_top + 0.03)
    if samp.sum() < 20:
        return P
    zc = 0.5 * (P[samp, 2].min() + P[samp, 2].max())
    axis = np.array([0.0, zc])
    d = P[:, [0, 2]] - axis
    r = np.linalg.norm(d, axis=1)
    th = np.arctan2(d[:, 0], d[:, 1])
    ys = np.arange(y_bot, y_top + dy, dy)
    thetas = 2 * np.pi * np.arange(n_theta) / n_theta
    dth = thetas[1]
    R = np.full((len(ys), n_theta), np.nan)
    js = np.clip(np.round((P[:, 1] - y_bot) / dy).astype(int), 0, len(ys) - 1)
    ic = np.round(th / dth).astype(int)
    for k in (-1, 0, 1):
        i = (ic + k) % n_theta
        dt = np.angle(np.exp(1j * (th - thetas[i])))
        ok = samp & (np.abs(dt) < 1.5 * dth)
        val = r * np.cos(dt)
        for j_, i_, v_ in zip(js[ok], i[ok], val[ok]):
            if not (R[j_, i_] >= v_):
                R[j_, i_] = v_
    # fill the gaps: round each ring, then up and down each column
    for j in range(len(ys)):
        ok = np.isfinite(R[j])
        if ok.sum() >= 3:
            R[j] = np.interp(thetas, thetas[ok], R[j, ok], period=2 * np.pi)
    for i in range(n_theta):
        ok = np.isfinite(R[:, i])
        if ok.any():
            R[:, i] = np.interp(ys, ys[ok], R[ok, i])
    R = np.nan_to_num(R, nan=np.nanmean(R))
    # conservative: each bin at least its neighbours' max, so the bilinear
    # envelope never dips under a bust's or belly's apex (it did, by a few mm,
    # and the skin push then raised lumps there)
    from scipy.ndimage import maximum_filter
    R = maximum_filter(R, size=3, mode=("nearest", "wrap"))
    # plan: each ring to its convex hull
    for j in range(len(ys)):
        xz = np.c_[R[j] * np.sin(thetas), R[j] * np.cos(thetas)]
        try:
            if hull >= 1.0:
                R[j] = np.maximum(R[j], _ray_hull_radius(xz, thetas))
            elif hull > 0.0:
                R[j] = R[j] + hull * np.clip(_ray_hull_radius(xz, thetas) - R[j], 0.0, None)
        except Exception:
            pass
    # down each column: taut over the high points, falling from the widest
    jc = None if cinch_y is None else int(np.clip(np.round((cinch_y - y_bot) / dy), 0, len(ys) - 1))
    from .tailor import _outer_chain, chain_r
    for i in range(n_theta):
        col = R[:, i].copy()
        lo = 0 if jc is None else jc
        if len(ys) - 1 - lo >= 2:
            pts = np.c_[col[lo:], ys[lo:]]
            H = _outer_chain(np.array([col[-1], ys[-1]]), np.array([col[lo], ys[lo]]), pts)
            col[lo:] = np.maximum(col[lo:], chain_r(H, ys[lo:]))
        if jc is not None and jc >= 2:
            pts = np.c_[col[:jc + 1], ys[:jc + 1]]
            H = _outer_chain(np.array([col[jc], ys[jc]]), np.array([col[0], ys[0]]), pts)
            col[:jc + 1] = np.maximum(col[:jc + 1], chain_r(H, ys[:jc + 1]))
            # below the cinch: falls from the widest ring above
            for j in range(jc - 1, -1, -1):
                col[j] = max(col[j], col[j + 1])
        else:
            # no cinch: below the widest point, straight down
            top = int(np.argmax(col))
            for j in range(top - 1, -1, -1):
                col[j] = max(col[j], col[j + 1])
        R[:, i] = col
    if gathers and cinch_y is not None:
        # gathers: soft ridges standing out just above and below the belt,
        # fading within a few cm (outward only: they never cut into the cloth)
        n_g, amp = gathers
        a = np.exp(-((ys - (cinch_y + 0.035)) / 0.025) ** 2) + np.exp(-((ys - (cinch_y - 0.03)) / 0.022) ** 2)
        R = R + amp * a[:, None] * 0.5 * (1 + np.cos(n_g * thetas))[None]

    def target(X):
        """The envelope's radius at points X (bilinear in height and azimuth)."""
        dd = X[:, [0, 2]] - axis
        tt = np.arctan2(dd[:, 0], dd[:, 1])
        fy = np.clip((X[:, 1] - y_bot) / dy, 0, len(ys) - 1)
        j0 = np.floor(fy).astype(int)
        j1 = np.minimum(j0 + 1, len(ys) - 1)
        wy = fy - j0
        fx = np.mod(tt, 2 * np.pi) / dth
        i0 = np.floor(fx).astype(int) % n_theta
        i1 = (i0 + 1) % n_theta
        wx = fx - np.floor(fx)
        Rt = ((1 - wy) * ((1 - wx) * R[j0, i0] + wx * R[j0, i1])
              + wy * ((1 - wx) * R[j1, i0] + wx * R[j1, i1]))
        return dd, np.linalg.norm(dd, axis=1), Rt

    w = (1 - base.smoothstep(0.12, 0.3, armw)) \
        * base.smoothstep(y_top + 0.01, y_top - 0.06, P[:, 1]) \
        * base.smoothstep(y_bot, y_bot + 0.035, P[:, 1])
    w = np.where(torso & ~pinned, w, 0.0)
    # relaxed rest (Lane T): not at the hanging arm. The plan hull bridges the
    # armpit from the front fold to the back fold, and lifted the cloth there
    # out into the sleeve; the arm wall then shoved it back and it folded
    # (the notch at the front of each armpit). Faded out within 4 cm of the
    # arm's skin and in the armpit crease.
    w = w * arm_fade(P, body)
    # how freely the cloth hangs (tune 'hang.strength': 1 = the whole envelope)
    wm = w if strength == 1.0 else w * strength
    if back != 1.0:
        wm = wm * (back + (1.0 - back) * base.smoothstep(-0.35, 0.45, np.cos(th)))

    def project(X, first=False):
        dd, rr, Rt = target(X)
        rn = np.maximum(Rt, rr - pull_in) if first else np.maximum(Rt, rr)
        # never more than max_lift out in one go (the plan hull across a gap)
        rn = np.minimum(rn, r + max_lift)
        rn = rr + wm * (rn - rr)
        u = dd / np.maximum(rr, 1e-9)[:, None]
        Y = X.copy()
        Y[:, 0] = axis[0] + u[:, 0] * rn
        Y[:, 2] = axis[1] + u[:, 1] * rn
        return Y

    Q = project(P, first=True)
    sel = w > 0
    E = base.mesh_edges(F)
    grown = sel.copy()
    for _ in range(2):
        g2 = grown.copy()
        g2[E[grown[E[:, 0]], 1]] = True
        g2[E[grown[E[:, 1]], 0]] = True
        grown = g2
    grown &= ~pinned
    # the projection alone folds: the underside of a bust (or a belly) maps
    # onto the envelope ABOVE the front of it, and its triangles flip (flaps
    # under the bust). Relax the cloth along itself and put it back on the
    # envelope, a few times: the vertices spread down the hung surface.
    # (a plain Laplacian, mu = 0: it untangles folds; the shrink it brings is
    # undone by the projection, and the unprojected ring round the region
    # gets a volume-keeping Taubin pass instead)
    inner = grown & (w > 0.5)
    outer_ring = grown & ~inner
    for _ in range(relax):
        Q = base.laplacian_smooth(Q, F, inner, iters=1, mu=0.0)
        Q = base.laplacian_smooth(Q, F, outer_ring, iters=1)
        Q = project(Q)
    return Q


def shape_on_body(P, b, body):
    """The ship-mesh shaping of cloth ON the body, shared by fit() and
    cut.relayer: tension (spans hollows; LAYER >= 1), then a torso garment
    hangs (hang(), with its module's optional `cinch(body)` -> y), then its
    shoulders are tailored (tailor_shoulders)."""
    if getattr(body, "mesh", "lod") == "lod" or b["meta"]["layer"] < 1:
        return P
    P = tension(P, b, body=body, max_out=tune.v("hang.bridge", b, body))
    if b["meta"]["slot"] in ("body", "over", "outer"):
        from . import REGISTRY
        mod = REGISTRY[b["meta"]["id"]]
        if getattr(mod, "HANG", True) and (b["zone"] == base.Z_BODICE).any():
            c = getattr(mod, "cinch", None)
            # GATHERS = (count, metres): soft folds where a belt gathers the cloth
            P = hang(P, b, body, tune.cinch_y(c(body), b, body) if c else None,
                     gathers=getattr(mod, "GATHERS", None))
        if getattr(mod, "TAILOR", True) and (b["zone"] == base.Z_BODICE).any():
            P = tailor_shoulders(P, b, body)
    return P


# ---------------------------------------------------------------------------
# the tailored shoulder (Lane T; ship mesh)
# ---------------------------------------------------------------------------
# Cut from the body's surface and lifted by its ease along the skin normal,
# a garment's shoulder was the OFFSET of the body's round shoulder: the ease
# (2.6 cm on a loose cote) stood on top of the shoulder as well as round the
# deltoid, so the corner grew rounder by the ease and the cloth ran from the
# neck in one slope over a pad, and the sleeve then followed the deltoid's
# bulge in and out (a balloon below the pad). Cloth does neither: it RESTS on
# the top of the shoulder (it hangs from it), and a set-in sleeve falls
# straight from the shoulder point. So, per soul, after the fit's own shaping:
#   1. the cloth over the top of the shoulders -- where the skin under it
#      faces up -- lies SHOULDER_REST off the skin, whatever the garment's
#      ease (the looseness shows below, on the chest and flanks);
#   2. the sleeve HANGS from its widest point: round the upper arm, each
#      azimuth's radius about the arm's axis is carried down from the
#      shoulder point to the elbow as a running maximum (outward only, at
#      most SLEEVE_FALL_MAX; not on the inner side, which lies on the flank)
#      -- so the deltoid shows as a squared shoulder point and the sleeve
#      below it is straight;
#   3. a SEAM: a groove round the armscye, where the sleeve zone meets the
#      bodice (set-in sleeves only), SEAM_DEPTH deep.
# The body's own shoulder decides the shape: a broad or massive man's deltoid
# and acromion sit further out and the cloth now lies on them instead of
# rounding them away; a sloped person's shoulder line is her own.
SHOULDER_REST = 0.007
SLEEVE_FALL_MAX = 0.016
SEAM_DEPTH = 0.005


def _follow_rims(P0, P1, b):
    rim = b["rim_src"] >= 0
    P1 = P1.copy()
    P1[rim] = P0[rim] + (P1 - P0)[b["rim_src"][rim]]
    return P1


def _smooth_disp(P0, P1, F, sel, iters=3):
    D = base.laplacian_smooth(P1 - P0, F, sel, iters=iters)
    return P0 + D


def shoulder_rest(P, b, body, rest=None):
    F = b["faces"]
    used = np.zeros(len(P), bool)
    used[F.ravel()] = True
    rim = b["rim_src"] >= 0
    head = body.region([("head",)])
    face_ok = ~head[body.F].any(axis=1)
    f, bc, q, d = base.closest_points(P, body.V, body.F, face_ok)
    n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    s = ((P - q) * n).sum(1)
    ys = 0.5 * (body.joint("upperarm.L")[1] + body.joint("upperarm.R")[1])
    w = base.smoothstep(0.3, 0.75, n[:, 1]) * base.smoothstep(ys - 0.06, ys - 0.015, P[:, 1])
    w = np.where(used & ~rim & (b["mode"] == 0), w, 0.0)
    # an over garment rests on the one under it: one layer gap per layer
    # (the layering push measures without the under layer's rolled edges, so
    # an overtunic laid at the shirt's own rest sank under the shirt's collar)
    if rest is None:
        rest = tune.v("shoulder.rest", b, body)
    rest = rest + (tune.v("gap.layer", b, body) + 0.001) * max(0.0, float(b["meta"]["layer"]) - 1.0)
    # (a garment whose ease is under `rest` there keeps its own)
    ds = -w * np.clip(s - rest, 0, None)
    Q = P + ds[:, None] * n
    sel = used & ~rim & (w > 0)
    grown = sel.copy()
    E = base.mesh_edges(F)
    for _ in range(2):
        g = grown.copy()
        g[E[grown[E[:, 0]], 1]] = True
        g[E[grown[E[:, 1]], 0]] = True
        grown = g
    for l in base.boundary_loops(F):
        grown[l] = False
    Q = _smooth_disp(P, Q, F, grown & ~rim, iters=3)
    return _follow_rims(P, Q, b)


def sleeve_fall(P, b, body, max_out=None, n_phi=24, dt=0.01):
    if max_out is None:
        max_out = tune.v("sleeve.fall", b, body)
    if max_out <= 0:
        return P
    F = b["faces"]
    used = np.zeros(len(P), bool)
    used[F.ravel()] = True
    rim = b["rim_src"] >= 0
    sleeve = (b["zone"] == base.Z_SLEEVE) & used & ~rim & (b["mode"] == 0)
    if sleeve.sum() < 20:
        return P
    Q = P.copy()
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        S, E = body.joint(f"upperarm.{side}"), body.joint(f"forearm.{side}")
        L = float(np.linalg.norm(E - S))
        a = (E - S) / L
        X = np.array([sgn, 0.0, 0.0])
        e1 = X - (X @ a) * a
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(a, e1)
        sel = sleeve & (np.sign(P[:, 0]) == sgn)
        idx = np.nonzero(sel)[0]
        D = P[idx] - S
        t = D @ a
        rv = D - np.outer(t, a)
        rad = np.linalg.norm(rv, axis=1)
        phi = np.arctan2(rv @ e2, rv @ e1)
        t0 = -0.03
        nt = int(np.ceil((L - t0) / dt)) + 1
        ti = np.clip(np.round((t - t0) / dt).astype(int), 0, nt - 1)
        pi_ = np.round((phi + np.pi) / (2 * np.pi) * n_phi).astype(int) % n_phi
        R = np.full((n_phi, nt), -np.inf)
        ok = (t >= t0) & (t <= L)
        np.maximum.at(R, (pi_[ok], ti[ok]), rad[ok])
        # neighbouring azimuths share (a bin can be empty or thin)
        R = np.maximum(R, np.maximum(np.roll(R, 1, 0), np.roll(R, -1, 0)))
        R = np.maximum.accumulate(R, axis=1)            # falls from the widest above
        tgt = R[pi_, ti]
        w = base.smoothstep(L * 0.95, L * 0.7, t) * base.smoothstep(t0 - 0.01, t0 + 0.01, t)
        # the outer half only: the front and back of the sleeve meet the
        # chest and the back in the armpit folds, and lifted there they folded
        w *= base.smoothstep(-0.2, 0.3, np.cos(phi))
        lift = np.clip(np.nan_to_num(tgt - rad, neginf=0.0), 0, max_out * body.height / 1.661) * w
        u = rv / np.maximum(rad, 1e-9)[:, None]
        Q[idx] = P[idx] + u * lift[:, None]
    near = sleeve.copy()
    Q = _smooth_disp(P, Q, F, near, iters=2)
    return _follow_rims(P, Q, b)


def seam_groove(P, b, body, depth=None):
    """A carved seam round the armscye: the bodice vertices bordering the
    sleeve zone (and the sleeve's first ring) sunk a little along the
    cloth's normal; set-in sleeves only (a garment with a sleeve zone)."""
    if depth is None:
        depth = tune.v("armpit.seam", b, body)
    F = b["faces"]
    zone = b["zone"]
    if not (zone == base.Z_SLEEVE).any():
        return P
    rim = b["rim_src"] >= 0
    E = base.mesh_edges(F)
    zs = zone == base.Z_SLEEVE
    zb = zone == base.Z_BODICE
    cross = zs[E[:, 0]] != zs[E[:, 1]]
    seam = np.zeros(len(P), bool)
    for k in (0, 1):
        e = E[cross]
        v = e[:, k]
        seam[v[zb[v] | zs[v]]] = True
    seam &= ~rim
    # only round the armscye (above the elbow, not where a cuff meets the zone)
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        S, El = body.joint(f"upperarm.{side}"), body.joint(f"forearm.{side}")
        # (the visible armscye: over the cap and down the front and back to
        # the armpit folds; under the arm it is hidden, and lies in the crease)
        far = (np.sign(P[:, 0]) == sgn) & (P[:, 1] < S[1] - 0.06)
        seam &= ~far
    for l in base.boundary_loops(F):
        seam[l] = False
    if not seam.any():
        return P
    N = base.vertex_normals(P, F)
    Q = P - (depth * body.height / 1.661) * seam[:, None] * N
    return _follow_rims(P, Q, b)


POINT_RADIUS = 0.020      # the shoulder point's corner radius (m, neutral height)
POINT_POWER = 2.8         # its superellipse power (2 = round; higher = squarer)
POINT_MAX = 0.009         # the most the corner is filled out (m, neutral height)


def shoulder_point(P, b, body, radius=None, power=None, dz=0.015, half=0.075):
    """The shoulder POINT: seen from the front, the cloth's top line (resting
    on the shoulder) and the sleeve's outer wall (falling from the deltoid)
    meet in a corner, which the offset of a round shoulder had rounded off by
    several cm. Per side, in 1.5 cm slices front to back over the shoulder,
    the corner is read off the cloth itself -- the wall: the sleeve's
    outermost cloth 1.5-6 cm under the joint; the top: the cloth's height
    3.5 cm inside the wall, carried out to it along its own fall -- the
    slices' corners are smoothed front to back, and the cloth in each corner
    goes OUT (never in) along the ray from an anchor inside the shoulder onto
    the rounded rectangle (corner `radius`, superellipse `power`), at most
    POINT_MAX: a squared point over the acromion, the body's own breadth and
    slope kept. Sleeveless garments (no sleeve wall) are left alone."""
    if radius is None:
        radius = tune.v("shoulder.point_radius", b, body)
    if power is None:
        power = tune.v("shoulder.point_power", b, body)
    F = b["faces"]
    used = np.zeros(len(P), bool)
    used[F.ravel()] = True
    rim = b["rim_src"] >= 0
    ok = used & ~rim & (b["mode"] == 0)
    s = body.height / 1.661
    r = radius * s
    Q = P.copy()
    moved = np.zeros(len(P), bool)
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        S = body.joint(f"upperarm.{side}")
        u = sgn * P[:, 0]
        mine = ok & (u > 0.04 * s)
        zs = np.arange(S[2] - half, S[2] + half + 1e-9, dz)
        UW = np.full(len(zs), np.nan)
        VT = np.full(len(zs), np.nan)
        for i, z0 in enumerate(zs):
            band = mine & (np.abs(P[:, 2] - z0) < dz)
            wall_sel = band & (P[:, 1] < S[1] - 0.015 * s) & (P[:, 1] > S[1] - 0.06 * s) \
                & (b["zone"] == base.Z_SLEEVE)
            if wall_sel.sum() < 2:
                continue
            uw = float(np.percentile(u[wall_sel], 75))
            top_sel = band & (np.abs(u - (uw - 0.035 * s)) < 0.008 * s)
            top2 = band & (np.abs(u - (uw - 0.065 * s)) < 0.008 * s)
            if top_sel.sum() < 1 or top2.sum() < 1:
                continue
            yb, ya = float(P[top_sel, 1].max()), float(P[top2, 1].max())
            vt = yb + min(yb - ya, 0.0) * (0.035 / 0.03)
            if vt >= S[1]:
                UW[i], VT[i] = uw, vt
        good = np.isfinite(UW)
        if good.sum() < 3:
            continue
        # smoothed front to back (one slice's odd reading made a horn)
        for A in (UW, VT):
            A[~good] = np.interp(zs[~good], zs[good], A[good])
            A[:] = np.convolve(np.r_[A[0], A, A[-1]], np.ones(3) / 3, mode="valid")
        for i, z0 in enumerate(zs):
            uw, vt = UW[i], VT[i]
            band = mine & (np.abs(P[:, 2] - z0) < 0.5 * dz + 1e-9)
            fz = 1.0 - base.smoothstep(half * 0.5, half, abs(z0 - S[2]))
            Au, Av = uw - 0.04 * s, vt - 0.05 * s
            cs = band & (u > Au) & (P[:, 1] > Av) & (u <= uw + 0.002) & (P[:, 1] <= vt + 0.002)
            if not cs.any() or fz <= 0:
                continue
            idx = np.nonzero(cs)[0]
            pu, pv = u[idx] - Au, P[idx, 1] - Av
            L0 = np.hypot(pu, pv)
            du_, dv_ = pu / np.maximum(L0, 1e-9), pv / np.maximum(L0, 1e-9)
            Ou, Ov = uw - r, vt - r
            best = L0.copy()
            for t in np.arange(0.0005, tune.v("shoulder.point", b, body) * s + 1e-9, 0.0005):
                qu, qv = Au + du_ * (L0 + t), Av + dv_ * (L0 + t)
                inside = (qu <= uw) & (qv <= vt)
                cq = (qu > Ou) & (qv > Ov)
                sup = (np.abs((qu - Ou) / r) ** power + np.abs((qv - Ov) / r) ** power) <= 1.0
                inside &= ~cq | sup
                best = np.where(inside & (best >= L0 + t - 0.0006), L0 + t, best)
            grow = (best - L0) * fz
            Q[idx, 0] += sgn * du_ * grow
            Q[idx, 1] += dv_ * grow
            moved[idx[grow > 1e-5]] = True
    if moved.any():
        grown = moved.copy()
        E = base.mesh_edges(F)
        for _ in range(2):
            g = grown.copy()
            g[E[grown[E[:, 0]], 1]] = True
            g[E[grown[E[:, 1]], 0]] = True
            grown = g
        Q = _smooth_disp(P, Q, F, (grown & ok).astype(float), iters=2)
    return _follow_rims(P, Q, b)


def tailor_shoulders(P, b, body):
    """The tailored shoulder (see above): rest, sleeve fall, point, seam. Ship
    mesh, torso garments of LAYER >= 1 with a bodice; a module may opt out
    with TAILOR = False."""
    if getattr(body, "mesh", "lod") == "lod":
        return P
    P = shoulder_rest(P, b, body)
    P = sleeve_fall(P, b, body)
    mod = REGISTRY_get(b)
    if getattr(mod, "POINT", True):
        P = shoulder_point(P, b, body)
    # (the seam is cut last of all, in fit(): seam_final)
    return P


def seam_final(P, b, body):
    """The armscye seam (seam_groove), cut at the very end of the fit so the
    skin and layer pushes after it do not fill it again; no deeper than the
    cloth stands off the skin less 2 mm. Ship mesh, LAYER 1 torso garments
    with a bodice and sleeves (an over garment's seam would sink into the
    layer under it), modules without SEAM = False."""
    if getattr(body, "mesh", "lod") == "lod" or b["meta"]["slot"] not in ("body", "over", "outer"):
        return P
    if not (1 <= float(b["meta"]["layer"]) < 2) or not (b["zone"] == base.Z_BODICE).any():
        return P
    mod = REGISTRY_get(b)
    if not getattr(mod, "SEAM", True) or not getattr(mod, "TAILOR", True):
        return P
    Q = seam_groove(P, b, body)
    mv = np.nonzero(np.linalg.norm(Q - P, axis=1) > 1e-7)[0]
    if not len(mv):
        return P
    f, bc, q, d = base.closest_points(Q[mv], body.V, body.F)
    n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    sd = ((Q[mv] - q) * n).sum(1)
    short = np.clip(0.002 - sd, 0, None)              # back out to 2 mm off the skin
    Q[mv] = Q[mv] + short[:, None] * n
    return Q


def REGISTRY_get(b):
    from . import REGISTRY
    return REGISTRY.get(b["meta"]["id"])


# ---------------------------------------------------------------------------
# the arm wall (ship bake, relaxed-standing rest: ship/relaxed.py)
# ---------------------------------------------------------------------------
# A torso garment's flank is cut from the body's surface and lifted by its
# ease along the normal. In the A-pose rest the arm stood ~6 cm off the flank
# at the armpit; with the arms HANGING in the rest pose it lies 0-2 cm off,
# so a loose tunic's flank (3.6 cm of ease) was lifted through the upper arm,
# wrapped it, rose outside the sleeve in lumps, and its containment test then
# dropped the shirt sleeve's faces inside it (holes in the sleeve). The wall:
# the cloth of the TORSO (little arm weight) may not pass the upper arm's
# inner side -- it is pressed in between arm and flank, as cloth is under a
# hanging arm. The gap leaves room for every sleeve under it (lower LAYER, a
# larger gap). Only where the upper arm hangs within ARM_WALL_MAX_DEG of
# vertical, so an A-pose rest (42 degrees) never takes it.
ARM_WALL_MAX_DEG = 30.0
ARM_WALL_GAP = 0.012          # + 0.006 per LAYER below 2.5


def _hanging(A, B):
    a = (B - A) / np.linalg.norm(B - A)
    return np.degrees(np.arccos(np.clip(-a[1], -1, 1))) <= ARM_WALL_MAX_DEG


# The viewer's `stand` (mqPose.ts): the bind plus these deltas on the arms
# (left; the right mirrors y and z) -- a COPY, as ship/relaxed.py keeps one.
STAND_DELTA = {"upperarm": [("z", -10.0), ("x", 3.0)], "forearm": [("x", 9.0), ("y", -35.0)],
               "hand": [("x", 4.0)]}
_ARMS = {}
# Also wall the cloth against the arm in `stand` (10 degrees further in)?
# Tried (Lane T): it pressed a flank's cloth up to 6 cm in and showed as a
# dark slot between sleeve and bodice; off. The env switches are for A/B.
ARM_WALL_STAND = os.environ.get("TAILOR_WALL_STAND", "0") == "1"
# each cloth clears its own skin / layer at the armpit (skin_clear, layer_clear)
OWN_SKIN = os.environ.get("TAILOR_OWN", "1") == "1"


def _arm_surfaces(body):
    """The body's arm skin (faces wholly on arm/hand joints) in the bind and
    in the viewer's `stand` (the bind's upper arms drawn in 10 degrees, where
    the figures stand nearly all the time): [(V, F, vertex normals)]."""
    key = (id(body), len(body.V))
    if key in _ARMS:
        return _ARMS[key]
    import json
    import glb
    armw = body.weight(*ARM_JOINTS)
    Fa = body.F[(armw[body.F] > 0.5).all(axis=1)]
    out = [(body.V, Fa, body.N)]
    p = base.OUT / "poses.json"
    if p.exists():
        tab = {k: np.array(v, float) for k, v in json.loads(p.read_text())["arms_down"].items()}
        for side, sgn in ((".L", 1.0), (".R", -1.0)):
            for j, ds in STAND_DELTA.items():
                q = tab[j + side]
                for a, deg in ds:
                    ax = np.array({"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[a], float)
                    q = glb.quat_mul(q, glb.axis_angle_quat(ax, deg * (1.0 if a == "x" else sgn)))
                tab[j + side] = q
        W0, par = body.worlds, body.parents
        order = sorted(range(len(W0)), key=lambda i: _depth_of(par, i))
        Wp = [None] * len(W0)
        for i in order:
            L = W0[i].copy() if par[i] < 0 else np.linalg.inv(W0[par[i]]) @ W0[i]
            if body.names[i] in tab:
                L[:3, :3] = glb.quat_to_mat(tab[body.names[i]])
            Wp[i] = L if par[i] < 0 else Wp[par[i]] @ L
        M = np.stack([Wp[i] @ np.linalg.inv(W0[i]) for i in range(len(W0))])
        Vh = np.c_[body.V, np.ones(len(body.V))]
        Vs = np.einsum("vj,jab,vb->va", body.dense, M, Vh)[:, :3]
        out.append((Vs, Fa, base.smooth_vertex_normals(Vs, body.F, iters=2)))
    _ARMS[key] = out
    return out


def _depth_of(par, i):
    d = 0
    while par[i] >= 0:
        i = par[i]
        d += 1
    return d


def _press_surface(P, b, body):
    """One press of the wall (Lane T): the torso cloth is pushed out of the
    arm's real skin (+ the gap), along the arm surface's own normal at the
    nearest point -- the nearest way out -- in the bind AND in `stand`, where
    the upper arm hangs 10 degrees further in. In the bind the inner arm
    already lies up to 1 cm INSIDE the flank under the armpit (the closed
    armpit fold), so a flank's cloth was always inside the sleeve; the old
    wall (circles round the arm's axis, the cloth dragged straight in along
    x) moved the cloth of the front armpit fold 7-9 cm across the chest and
    folded it there -- the dark notch at the front of each armpit. Never
    out through the arm's OUTER side: a nearest exit pointing away from the
    body becomes a push straight in. Same selection as before: under the
    armpit to the elbow (all torso cloth), elbow to wrist (cloth ON the body)."""
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    gap = tune.v("armpit.wall", b, body) + 0.006 * max(0.0, 2.5 - float(b["meta"]["layer"]))
    surf = b["mode"] == 0
    P = P.copy()
    moved = np.zeros(len(P), bool)
    sel = np.zeros(len(P), bool)
    fade = np.zeros(len(P))
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        S, E, W = (body.joint(f"{n}.{side}") for n in ("upperarm", "forearm", "hand"))
        if not _hanging(S, E):
            continue
        y_top = S[1] - 0.045
        y_bot = W[1] + 0.02
        s = (armw < 0.3) & (np.sign(P[:, 0]) == sgn) & (P[:, 1] < y_top) & (P[:, 1] >= y_bot)
        s &= (P[:, 1] >= E[1]) | surf
        sel |= s
        fade = np.where(s, base.smoothstep(y_top, y_top - 0.025, P[:, 1]), fade)
    if not sel.any():
        return P, moved
    idx = np.nonzero(sel)[0]
    surfaces = _arm_surfaces(body)
    if not ARM_WALL_STAND:
        surfaces = surfaces[:1]
    for Va, Fa, Na in surfaces:
        for _ in range(2):
            f, bc, q, d = base.closest_points(P[idx], Va, Fa)
            n = (bc[:, :, None] * Na[Fa[f]]).sum(1)
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
            sd = ((P[idx] - q) * n).sum(1)
            # only cloth at (or in) the arm: a nearest point further off is
            # often on the arm patch's open edge (armpit, shoulder), whose
            # normal means nothing
            need = np.clip(gap - sd, 0, None) * (d < gap + 0.03) * fade[idx]
            outward = n[:, 0] * np.sign(P[idx, 0]) > 0.3
            need[outward] = 0.0
            mv = n * need[:, None]
            P[idx] += mv
            moved[idx[np.linalg.norm(mv, axis=1) > 1e-5]] = True
    return P, moved


def arm_wall(P, b, body):
    """Hold a torso garment's cloth inside the hanging upper arms (see above).
    Ship mesh, garments of LAYER 1-2.9 with a bodice, relaxed rest only."""
    if getattr(body, "mesh", "lod") == "lod":
        return P
    layer = float(b["meta"]["layer"])
    if layer < 1 or layer >= 3 or b["meta"]["slot"] not in ("body", "over"):
        return P
    if not (b["zone"] == base.Z_BODICE).any():
        return P
    P0 = P
    P, moved = _press_surface(P, b, body)
    if not moved.any():
        return P
    # ease the step round the pressed region (smooth it with its neighbours),
    # then press again: the wall has the last word
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    E_ = base.mesh_edges(b["faces"])
    near = moved.copy()
    for _ in range(3):
        n2 = near.copy()
        n2[E_[near[E_[:, 0]], 1]] = True
        n2[E_[near[E_[:, 1]], 0]] = True
        near = n2
    rim = b["rim_src"] >= 0
    near &= ~rim & (armw < 0.3)
    near[b["rim_src"][rim]] = False
    for l in base.boundary_loops(b["faces"]):
        near[l] = False
    if near.any():
        P = base.laplacian_smooth(P, b["faces"], near, iters=2)
    Q = _press_surface(P, b, body)[0]
    # ... but never INTO the trunk: pressed away from the arm by a wide gap
    # the flank's cloth went through the ribs (a cavity under the armpit) and
    # through the hip beside the hanging hand, where the skin then showed
    # (user's studio settings, 2026-11-11). Cloth the wall moved keeps the
    # skin gap off the trunk's own skin.
    mv = np.linalg.norm(Q - P0, axis=1) > 1e-6
    if mv.any():
        armw_b = body.weight(*ARM_JOINTS)
        trunk = ~(armw_b[body.F] > 0.5).all(axis=1)
        Q[mv] = tailor.push_out(Q[mv], body, tune.v("gap.skin", b, body), face_ok=trunk)
    return Q


def pose_positions(P, joints, weights, skin, table):
    import glb
    Wp = glb.pose_worlds(skin, table)
    part = {"positions": P, "normals": np.zeros_like(P) + [0, 1, 0],
            "joints": joints.astype(np.int64), "weights": weights}
    V, _ = glb.skin_part(part, skin, Wp)
    return V


# ---------------------------------------------------------------------------
# the belt (user, 2026-11-11: the see-through view showed a belt riding as a
# hoop on a barrel of cloth 8 cm off the back)
# ---------------------------------------------------------------------------
BELTS = ("buckle_belt", "hip_belt", "waist_belt", "cord", "girdle", "jewel_girdle")


def belt_line(body, neutral, items):
    """The line a worn belt lies on, as (a, bx, bz, layer): y = a + bx*x + bz*z
    (a hip belt tilts), from the belt's own binding laid on this body; None
    when no belt is worn."""
    for it in sorted(items, key=lambda i: i["binding"]["meta"]["layer"]):
        bb = it["binding"]
        if bb["meta"]["id"] not in BELTS:
            continue
        Pb = base.apply_binding(bb, body, neutral)
        used = np.zeros(len(Pb), bool)
        used[np.asarray(bb["faces"]).ravel()] = True
        ring = used & (np.asarray(bb["zone"]) == base.Z_BODICE)
        if ring.sum() < 12:
            continue
        X = Pb[ring]
        ok = np.ones(len(X), bool)
        coef = np.array([float(np.median(X[:, 1])), 0.0, 0.0])
        for _ in range(2):
            A = np.c_[np.ones(ok.sum()), X[ok, 0], X[ok, 2]]
            coef = np.linalg.lstsq(A, X[ok, 1], rcond=None)[0]
            ok = np.abs(X[:, 1] - (coef[0] + coef[1] * X[:, 0] + coef[2] * X[:, 2])) < 0.03
            if ok.sum() < 12:
                break
        return float(coef[0]), float(coef[1]), float(coef[2]), float(bb["meta"]["layer"])
    return None


def cinch_in(P, b, body, line, lower):
    """A belt HOLDS the cloth: along the belt's line the garment is drawn in
    onto what is under it (the trunk's skin, or the garments already fitted
    beneath) to `belt.gap`, fully at the line and easing back to the
    garment's own looseness over `belt.blouse` above it (the cloth blouses
    over the belt) and half that below (the skirt springs from it). Without
    this the hang carried the cloth straight from the chest and the shoulder
    blades past the waist, and the belt lay on that barrel. `belt.cinch` 0 =
    off."""
    amt = tune.figure_v("belt.cinch", body)
    if amt <= 0 or line is None:
        return P
    a, bx, bz, _ = line
    s = body.height / 1.661
    gap = tune.figure_v("belt.gap", body) * s
    up = max(tune.figure_v("belt.blouse", body) * s, 1e-3)
    dy = P[:, 1] - (a + bx * P[:, 0] + bz * P[:, 2])
    w = np.where(dy >= 0, 1.0 - base.smoothstep(0.0, up, dy), 1.0 - base.smoothstep(0.0, 0.5 * up, -dy))
    arm_j = [body.J[n] for n in ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    w = w * (1.0 - base.smoothstep(0.12, 0.3, armw)) * amt
    used = np.zeros(len(P), bool)
    used[np.asarray(b["faces"]).ravel()] = True
    m = used & (w > 0.01)
    if m.sum() < 8:
        return P
    # what is under the cloth here: the trunk and the cut layers below it, as
    # RADII about the trunk's axis by height and azimuth. (The first version
    # pulled each vertex toward its CLOSEST point of skin: at the back of the
    # waist that is the top of the seat, below and behind, so the cloth in
    # the hollow of the back went down instead of in and the belt stood off
    # it as a hoop -- "look at this gap, it's still there", user 2026-11-11.)
    ys, thetas, R, axis, _ = tune.trunk_profile(body)
    Ru = R
    layers = 0
    for p in lower:
        if not len(p["indices"]) or p["extras"].get("slot") not in tune.EASE_SLOTS:
            continue
        pa = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
        V = p["positions"][pa < 0.3]
        if len(V):
            Ru = np.fmax(Ru, tune.radial_grid(V, ys, thetas, axis))
            layers += 1
    d = P[:, [0, 2]] - axis
    r = np.maximum(np.linalg.norm(d, axis=1), 1e-9)
    th = np.arctan2(d[:, 0], d[:, 1])
    # over another garment the cloth keeps the layer gap as well
    # ... and never closer to the skin than the skin gap: drawn to a 1 mm
    # slack, a gown's skirt (hanging cloth, which the skin clearance does not
    # reach) lay in the hips' own surface and a band of bare skin showed
    # under the bodice (the lady's gown on the first bake with the user's
    # saved settings)
    lay = max(gap, tune.v("gap.skin", b, body) * s) + (tune.v("gap.layer", b, body) * s if layers else 0.0)
    under_r = tune.grid_at(Ru, ys, thetas, th, P[:, 1])
    tgt = under_r + lay
    # The garment comes in AS ONE: by how far its own outermost cloth at that
    # height and azimuth stands off the target, every sheet there alike. Each
    # vertex drawn to the target on its own, a skirt's top tucked under the
    # bodice's edge stayed where it was while the edge over it came in past
    # it, and bare skin showed between the two (the lady's pointed bodice).
    trunk_cloth = used & (armw < 0.3)
    Renv = tune.radial_grid(P[trunk_cloth], ys, thetas, axis)
    env = tune.grid_at(np.where(np.isfinite(Renv), Renv, -1.0), ys, thetas, th, P[:, 1])
    env = np.maximum(env, r)
    pull = np.where(m, w * np.clip(env - tgt, 0.0, None), 0.0)
    # ... and no sheet goes nearer what is under it than half a skin gap: a
    # skirt's top just below the bodice's edge shares its bin and would be
    # drawn in by the bodice's own stand-off, into the hips
    floor = under_r + 0.5 * tune.v("gap.skin", b, body) * s
    pull = np.minimum(pull, np.clip(r - floor, 0.0, None))
    D = np.zeros_like(P)
    D[:, 0] = -d[:, 0] / r * pull
    D[:, 2] = -d[:, 1] / r * pull
    # one smooth pull round the body, never vertex by vertex
    D = base.laplacian_smooth(D, b["faces"], m, iters=body.iters(2))
    return _follow_rims(P, P + D, b)


def sleeve_lie(P, b, body):
    """A sleeve LIES on the arm, it does not float round it (user, three
    times by 2026-11-11: "like his hands have magnetic fields repelling the
    fabric"; a habit's wide sleeve "floats above his forearm"). A sleeve is
    authored as a tube or a cone centred on the arm and skinned to it, so
    with the forearm raised the cloth stood as far above the arm as below it.
    No cloth is simulated here, so the sleeve is HUNG once, in the rest pose,
    toward the side that is DOWN when the elbow bends: each cross-section of
    the sleeve is slid, whole, until its wall on the flexion side (the side
    of the forearm that turns upward as the elbow flexes) lies on the arm,
    and all its fullness hangs on the other side. Standing, the sleeve
    trails a little behind the hanging arm; gesturing, it rests on top of
    the forearm and bags below it. From mid upper arm (nothing) to the elbow
    and on to the cuff (in full); `sleeve.lie` 0 = off."""
    amt = tune.v("sleeve.lie", b, body)
    if amt <= 0 or getattr(body, "mesh", "lod") == "lod":
        return P
    s = body.height / 1.661
    lay = (tune.v("rest.gap", b, body)
           + (tune.v("gap.layer", b, body) + 0.001) * max(0.0, float(b["meta"]["layer"]) - 1.0)) * s
    used = np.zeros(len(P), bool)
    used[np.asarray(b["faces"]).ravel()] = True
    Q = P.copy()
    step = 0.02 * s
    for side in ("L", "R"):
        names = [f"{n}.{side}" for n in ("upperarm", "forearm", "hand")]
        Sh, El, Wr = (body.joint(n) for n in names)
        Lu, Lf = float(np.linalg.norm(El - Sh)), float(np.linalg.norm(Wr - El))
        a = (Wr - El) / max(Lf, 1e-9)
        # the way the hand goes when the elbow flexes (+X of the forearm's
        # joint frame is its flexion axis: CONTRACT.md), square to the forearm
        X = body.worlds[body.J[names[1]]][:3, 0]
        d = np.cross(X, a)
        d = d - (d @ a) * a
        if np.linalg.norm(d) < 1e-6:
            continue
        d /= np.linalg.norm(d)
        if d[2] < 0:                       # flexion carries the hand forward
            d = -d
        cw = (b["weights"] * np.isin(b["joints"], [body.J[n] for n in names])).sum(1)
        sel = used & (cw > 0.5)
        if sel.sum() < 12:
            continue
        t = (P - El) @ a
        od = (P - El - t[:, None] * a) @ d
        bw = body.weight(*names) > 0.5
        ts = (body.V[bw] - El) @ a
        ods = (body.V[bw] - El - ts[:, None] * a) @ d
        lo, hi = -0.6 * Lu, float(t[sel].max()) + step
        edges = np.arange(lo, hi + step, step)
        if len(edges) < 3:
            continue
        mid = 0.5 * (edges[:-1] + edges[1:])
        slide = np.full(len(mid), np.nan)
        arm_top = np.full(len(mid), np.nan)
        for k in range(len(mid)):
            ms = (ts >= edges[k] - step) & (ts < edges[k + 1] + step)
            if ms.any():
                arm_top[k] = ods[ms].max()
        okb = np.isfinite(arm_top)
        if not okb.any():
            continue
        arm_top = np.interp(mid, mid[okb], arm_top[okb])       # past the fingertips: the last skin
        for k in range(len(mid)):
            mc = sel & (t >= edges[k]) & (t < edges[k + 1])
            if mc.any():
                slide[k] = max(0.0, float(od[mc].max()) - arm_top[k] - lay)
        okc = np.isfinite(slide)
        if not okc.any():
            continue
        slide = np.interp(mid, mid[okc], slide[okc])
        slide = np.convolve(np.r_[slide[0], slide, slide[-1]], [0.25, 0.5, 0.25], mode="valid")
        w = base.smoothstep(lo, 0.0, t) * base.smoothstep(0.5, 0.8, cw) * amt
        mv = np.interp(t, mid, slide) * w
        Q[sel] = P[sel] - mv[sel, None] * d
    return _follow_rims(P, Q, b)


_CLOAK_W: dict = {}


def cloak_rest(P, b, body, lower):
    """A cloak LIES on the shoulders (user, 2026-11-11: "the cloak is not
    actually touching the body ... the front of the cloak is not touching the
    shoulders"). A mantle's fall is bound to three anchors with fixed offsets:
    a stiff cone set over the figure, never laid on it, so on any shoulders
    but the neutral's it stood clear by centimetres and its front edges rose
    off the chest like wings. Here its upper part -- everything above the
    armpits, fading out over the next hand's breadth down -- is laid onto
    what is under it (the shoulders, the upper chest and back and the clothes
    over them; not the neck or the head: the opening stays an opening) to the layer gap, each vertex drawn along the
    line to its nearest point there. Before the garment's own fit_over, so a
    fur collar's carved thickness goes on top afterwards. `cloak.rest` 0 =
    the cone as it was."""
    amt = tune.figure_v("cloak.rest", body)
    mode = np.asarray(b["mode"])
    if amt <= 0 or not (mode == 2).any() or getattr(body, "mesh", "lod") == "lod":
        return P
    s = body.height / 1.661
    y_sh = 0.5 * (body.joint("upperarm.L")[1] + body.joint("upperarm.R")[1])
    w = base.smoothstep(y_sh - 0.16 * s, y_sh - 0.04 * s, P[:, 1]) * amt
    used = np.zeros(len(P), bool)
    used[np.asarray(b["faces"]).ravel()] = True
    m = used & (w > 0.01)
    if m.sum() < 8:
        return P
    # The ARMS are under it too, but kept at the cloak's arm clearance
    # (gap.pose), not the layer gap: left out, the cloak was drawn in to the
    # flank straight through the upper arms; laid close on them, the sleeve
    # came through it in shards the moment an arm lifted.
    neck = body.weight("neck", "head")
    armw_b = body.weight(*ARM_JOINTS)
    arm_j = [body.J[n] for n in ARM_JOINTS]
    Fb = body.F[(neck[body.F] < 0.5).all(axis=1)]
    uV, uF = [body.V], [Fb]
    is_arm = [(armw_b[Fb] > 0.5).any(axis=1)]
    off = len(body.V)
    for p in lower:
        if not len(p["indices"]) or p["extras"].get("slot") not in tune.EASE_SLOTS:
            continue
        pa = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
        uV.append(p["positions"])
        uF.append(p["indices"] + off)
        is_arm.append((pa[p["indices"]] > 0.5).any(axis=1))
        off += len(p["positions"])
    UF = np.vstack(uF)
    f, bc, q, d = base.closest_points(P[m], np.vstack(uV), UF)
    on_arm = np.concatenate(is_arm)[f]
    # ... and it MOVES with what it lies on. A cloak's own weights are the
    # trunk's alone, so when a shoulder turned or an arm lifted the clothes
    # under it moved and the cloak did not: its edge stood off that shoulder
    # and one saw under it (user: "I can still see his necklace through the
    # gap"). The laid part takes the skin weights of the point it rests on.
    n_j = len(body.names)
    Wu = [body.dense]
    for p in lower:
        if not len(p["indices"]) or p["extras"].get("slot") not in tune.EASE_SLOTS:
            continue
        Wp = np.zeros((len(p["positions"]), n_j))
        np.add.at(Wp, (np.repeat(np.arange(len(Wp)), p["joints"].shape[1]), np.asarray(p["joints"]).ravel()),
                  np.asarray(p["weights"], float).ravel())
        Wu.append(Wp)
    Wu = np.vstack(Wu)
    Wc = (bc[:, :, None] * Wu[UF[f]]).sum(1)
    W = np.zeros((len(P), n_j))
    np.add.at(W, (np.repeat(np.arange(len(W)), b["joints"].shape[1]), np.asarray(b["joints"]).ravel()),
              np.asarray(b["weights"], float).ravel())
    W[m] = (1.0 - w[m])[:, None] * W[m] + w[m][:, None] * Wc
    E = base.mesh_edges(b["faces"])
    deg = np.maximum(np.bincount(E.ravel(), minlength=len(P)).astype(float), 1.0)
    for _ in range(3):                                   # no seam where the laid part ends
        acc = np.zeros_like(W)
        np.add.at(acc, E[:, 0], W[E[:, 1]])
        np.add.at(acc, E[:, 1], W[E[:, 0]])
        W = np.where(m[:, None], 0.5 * W + 0.5 * acc / deg[:, None], W)
    rs = np.asarray(b["rim_src"])
    W[rs >= 0] = W[rs[rs >= 0]]
    W /= np.maximum(W.sum(1, keepdims=True), 1e-9)
    _CLOAK_W[id(b["tri"])] = base.top4(W)
    lay = np.where(on_arm, tune.v("gap.pose", b, body), tune.v("gap.layer", b, body) + 0.002) * s
    newd = d - w[m] * np.clip(d - lay, 0.0, None)
    D = np.zeros_like(P)
    D[m] = (P[m] - q) * ((newd / np.maximum(d, 1e-9)) - 1.0)[:, None]
    D = base.laplacian_smooth(D, b["faces"], m, iters=body.iters(2))
    return _follow_rims(P, P + D, b)


def settle_rims(P, b, body, gap):
    """A rolled edge needs room to roll. Its turned-under rings keep their
    authored offset from the edge (a centimetre toward the body), so where
    the cloth is cut or drawn close to the skin they went INTO it, and the
    skin clearance then threw each one back out its own way: a torn, ragged
    edge (a gown's neckline on a thin body, user 2026-11-11). Each such ring
    vertex is slid back along its own line toward the edge vertex it rolls
    from, just far enough to keep `gap` off the skin; an edge with room is
    not touched."""
    rs = np.asarray(b["rim_src"])
    rim = rs >= 0
    if not rim.any() or getattr(body, "mesh", "lod") == "lod":
        return P
    P = P.copy()

    def signed(X):
        f, bc, q, _ = base.closest_points(X, body.V, body.F)
        n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
        return ((X - q) * n).sum(1)
    for _ in range(2):                                   # a ring rolled from a ring
        idx = np.nonzero(rim)[0]
        src = rs[idx]
        sd_r, sd_s = signed(P[idx]), signed(P[src])
        low = sd_r < gap
        if not low.any():
            break
        t = np.clip((sd_s - gap) / np.maximum(sd_s - sd_r, 1e-9), 0.0, 1.0)
        t = np.where(low, t, 1.0)
        P[idx] = P[src] + t[:, None] * (P[idx] - P[src])
    return P


def fit(body, neutral, items, skin=None, check_poses=()):
    """items: list of dict(binding, extras). Returns list of garment parts
    (positions, normals, joints, weights, indices, extras, layer, opaque).

    check_poses: pose tables (absolute local rotations) in which an OUTER
    layer (LAYER >= 3) must also clear what is under it. The rest pose is the
    A-pose, where arms stand clear of a cloak that is shaped for arms hanging
    down; so each such pose is applied to the lower layers, the cloak is
    pushed clear of them there, and the push is carried back to the rest pose
    for every cloak vertex the pose does not move (all of a cloak's, since its
    weights sit on the torso)."""
    parts = []
    line = belt_line(body, neutral, items) if tune.active("belt.cinch") else None
    # a HIP belt or girdle rides on the hips and draws nothing in (as it is
    # not raised to the waist: tune.belt_rise). Cinched there, a lady's gown
    # was squeezed under its pointed bodice and showed its lining in a band.
    if line is not None and line[0] < float(body.joint("hips")[1]) + 0.04 * body.height / 1.661:
        line = None
    for it in sorted(items, key=lambda i: i["binding"]["meta"]["layer"]):
        b = it["binding"]
        P = base.apply_binding(b, body, neutral)
        P = post_smooth(P, b, getattr(body, "smooth_scale", 1.0))
        # ship mesh: tension, then a torso garment hangs (hose and footwear,
        # LAYER 0, stay skin-tight)
        P = shape_on_body(P, b, body)
        P = skin_clear(P, b, body)
        # every lower layer already fitted
        lower = [p for p in parts if p["layer"] < b["meta"]["layer"]]
        if lower and getattr(body, "mesh", "lod") != "lod" and b["meta"]["slot"] != "head":
            # ship mesh: the rim trap (cut.relayer) hit the framework's own
            # cote too -- the hose's rolled top threw its flank in by 3 cm; so
            # the lower layers go in WITHOUT their rolled edges, as relayer does
            from .cut import RIM_CLEAR
            lower = [dict(p, indices=p["indices"][(_boundary_distance(p["positions"], p["indices"])
                                                   > RIM_CLEAR)[p["indices"]].all(axis=1)])
                     for p in lower]
            lower = [p for p in lower if len(p["indices"])]
        if lower:
            uV = np.concatenate([p["positions"] for p in lower])
            offs = np.cumsum([0] + [len(p["positions"]) for p in lower])
            uF = np.concatenate([p["indices"] + o for p, o in zip(lower, offs[:-1])])
            # a module may limit the push to what lies within LAYER_REACH of the
            # layers under it (head items: hair over a crown is 10 cm from a
            # neckline, whose rolled-edge normals then threw it about)
            from . import REGISTRY as _registry
            reach = getattr(_registry[b["meta"]["id"]], "LAYER_REACH", 0.25)
            lgap = tune.v("gap.layer", b, body)
            pgap = tune.v("gap.pose", b, body)
            P = resolve_layers(P, b["faces"], uV, uF, gap=lgap, reach=reach)
            P = reverse_push(P, b["faces"], surface_samples(uV, uF), lgap, b["rim_src"], max_out=0.03)
            if b["meta"]["layer"] >= 3 and skin is not None:
                bodyW = skin["body_part"]
                for table in check_poses:
                    Pp = pose_positions(P, b["joints"], b["weights"], skin, table)
                    still = np.linalg.norm(Pp - P, axis=1) < 1e-3
                    uVp = [pose_positions(p["positions"], p["joints"], p["weights"], skin, table)
                           for p in lower]
                    uVp.append(pose_positions(bodyW["positions"], bodyW["joints"], bodyW["weights"],
                                              skin, table))
                    offs2 = np.cumsum([0] + [len(v) for v in uVp])
                    uF2 = np.concatenate([p["indices"] for p in lower] + [bodyW["indices"]])
                    uF2 = np.concatenate([f + o for f, o in zip(
                        [p["indices"] for p in lower] + [bodyW["indices"]], offs2[:-1])])
                    Pq = resolve_layers(Pp, b["faces"], np.concatenate(uVp), uF2, gap=pgap, iters=3)
                    Pq = reverse_push(Pq, b["faces"], surface_samples(np.concatenate(uVp), uF2), 0.6 * pgap,
                                      b["rim_src"], max_out=0.04)
                    # ... but only where the cloak HANGS. This clearance is for the
                    # arms at its sides; applied all over it also held the cloak
                    # that far off the shoulder tops and the upper back, where it
                    # rests (the layer gap above is its clearance there): a cloak
                    # floating over the shoulders (user, 2026-11-11, and his first
                    # note on pass 4: "the cape comes up so high off his shoulders").
                    up = base.smoothstep(0.25, 0.65, base.vertex_normals(P, b["faces"])[:, 1])
                    P[still] = P[still] + ((Pq - Pp) * (1.0 - up)[:, None])[still]
        from . import REGISTRY
        mod = REGISTRY[b["meta"]["id"]]
        if hasattr(mod, "post_fit"):
            P = mod.post_fit(P, b, body)
        # a cloak is laid on the shoulders (tune 'cloak.rest')
        if b["meta"]["slot"] == "outer":
            P = cloak_rest(P, b, body, [p for p in parts if p["layer"] < b["meta"]["layer"]])
        if hasattr(mod, "fit_over"):
            # optional (the clothes lane): shaping that must see the fitted
            # layers it sits ON -- the layer push above measures against the
            # NEAREST lower surface: under a belt often the hose inside the
            # skirt, not the cotehardie it is buckled over; at a lower
            # layer's rolled edge a normal pointing down and in (cut.relayer)
            P = mod.fit_over(P, b, body, [p for p in parts if p["layer"] < b["meta"]["layer"]])
        # a belt worn over this garment draws it in (tune 'belt.cinch'; off at 0)
        if line is not None and b["meta"]["slot"] in tune.EASE_SLOTS and b["meta"]["layer"] < line[3]:
            P = cinch_in(P, b, body, line, [p for p in parts if p["layer"] < b["meta"]["layer"]])
        # a sleeve lies on the arm (tune 'sleeve.lie'; off at 0)
        if b["meta"]["slot"] in tune.EASE_SLOTS:
            P = sleeve_lie(P, b, body)
        # relaxed-standing rest: a torso garment's flank stays inside the
        # hanging upper arms (a no-op on the A-pose rest and the LOD)
        P = arm_wall(P, b, body)
        # the armscye seam, carved last (Lane T; ship mesh, LAYER 1 sleeves)
        P = seam_final(P, b, body)
        # the last word: no skin through the cloth. Every step since the
        # skin was cleared (the layers, a belt's pull, the arm wall, the seam)
        # may have laid cloth back onto it, and with cloth resting close a
        # coarse triangle of the shoulder stood through between the cloth's
        # vertices (user's studio settings, 2026-11-11). Half the skin gap:
        # nothing that keeps its distance is touched.
        if getattr(body, "mesh", "lod") != "lod" and b["meta"]["slot"] in tune.EASE_SLOTS \
                and b["meta"]["layer"] >= 1:
            P = settle_rims(P, b, body, 1.05 * tune.v("gap.skin", b, body))
            P = skin_clear(P, b, body, gap=0.5 * tune.v("gap.skin", b, body))
        if getattr(body, "mesh", "lod") != "lod":
            # ship bake: nothing below the floor in the rest pose (a floor-length
            # kirtle on a shorter man's proof went 1 cm under it), as cut.relayer
            P[:, 1] = np.maximum(P[:, 1], 0.0)
        jw = _CLOAK_W.pop(id(b["tri"]), None) or (b["joints"], b["weights"])
        parts.append({
            "name": f"garment:{b['meta']['id']}", "positions": P,
            "normals": base.vertex_normals(P, b["faces"]),
            "joints": jw[0], "weights": jw[1], "indices": b["faces"],
            "extras": it["extras"], "layer": b["meta"]["layer"], "opaque": b["meta"]["opaque"],
            # TRIM band vertices (tailor.edge_band; older bindings have none)
            "trim": np.asarray(b["trim"], float) if "trim" in b else np.zeros(len(P)),
        })
    return parts
