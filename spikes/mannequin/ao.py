"""Cheap baked ambient occlusion: cosine-weighted hemisphere rays per vertex,
brute-force Moller-Trumbore against every triangle on the GPU (a few thousand
triangles, so no BVH is worth building), a distance falloff, then two passes
of mesh smoothing to take the noise out. 1 = open, lower in folds, armpits,
between the legs and under garment layers.
"""
from __future__ import annotations

import os

import numpy as np
import torch

from common import DEV


def _hemisphere(n, k, gen):
    """k cosine-weighted directions round each normal. n: (V,3) -> (V,k,3)."""
    u1 = torch.rand(n.shape[0], k, generator=gen, device=n.device)
    u2 = torch.rand(n.shape[0], k, generator=gen, device=n.device)
    r = torch.sqrt(u1)
    phi = 2 * np.pi * u2
    local = torch.stack([r * torch.cos(phi), r * torch.sin(phi), torch.sqrt(1 - u1)], -1)
    a = torch.where(n[:, :1].abs() < 0.9,
                    torch.tensor([1.0, 0, 0], device=n.device).expand_as(n),
                    torch.tensor([0, 1.0, 0], device=n.device).expand_as(n))
    t = torch.nn.functional.normalize(torch.cross(a, n, dim=-1), dim=-1)
    b = torch.cross(n, t, dim=-1)
    return local[..., :1] * t[:, None] + local[..., 1:2] * b[:, None] + local[..., 2:] * n[:, None]


def ray_hits(orig, dirs, tri, max_t, chunk=4096):
    """orig, dirs (R,3); tri (T,3,3). -> nearest hit distance (R,) or inf."""
    if os.environ.get("MANNEQUIN_RAYS") == "warp":
        # opt-in BVH caster (warp_rays.py; the ship bake sets it): same answer
        import warp_rays
        return torch.from_numpy(warp_rays.ray_hits(orig, dirs, tri, max_t)).to(orig.device)
    v0, e1, e2 = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    out = torch.full((orig.shape[0],), float("inf"), device=orig.device)
    for s in range(0, orig.shape[0], chunk):
        o = orig[s:s + chunk, None]
        d = dirs[s:s + chunk, None]
        p = torch.cross(d.expand(-1, e2.shape[0], -1), e2[None].expand(d.shape[0], -1, -1), dim=-1)
        det = (e1[None] * p).sum(-1)
        ok = det.abs() > 1e-9
        inv = 1.0 / torch.where(ok, det, torch.ones_like(det))
        tv = o - v0[None]
        u = (tv * p).sum(-1) * inv
        q = torch.cross(tv, e1[None].expand_as(tv), dim=-1)
        v = (d * q).sum(-1) * inv
        t = (e2[None] * q).sum(-1) * inv
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-4) & (t < max_t)
        t = torch.where(hit, t, torch.full_like(t, float("inf")))
        out[s:s + chunk] = t.min(dim=1).values
    return out


def ao_pose(poses):
    """The pose table AO is baked in: poses.json's `a_pose` where the bake has
    one (the relaxed-standing rest), else None (bake in the rest pose)."""
    t = (poses or {}).get("a_pose")
    return None if t is None else {k: np.array(v) for k, v in t.items()}


def bake_ao_parts(parts, skin=None, table=None):
    """AO for every part of a figure against the whole figure (the part's own
    triangles + every other part), only over the faces each part keeps. With
    `skin` and a pose `table` (absolute local rotations) the figure is first
    posed into that table by its own skin and baked THERE: the ship bake's
    relaxed-standing rest (ship/relaxed.py) bakes in `poses.json["a_pose"]`,
    arms out, so a hanging hand is not darkened by the skirt it hangs beside
    (nor the skirt by the hand) -- occlusion between parts that move apart
    must not be baked. Returns a list of (V,) arrays, 1 = open."""
    import glb
    P = []
    for p in parts:
        if skin is not None and table is not None and p.get("joints") is not None:
            W = glb.pose_worlds(skin, table)
            V, N = glb.skin_part(p, skin, W)
        else:
            V, N = p["positions"], p["normals"]
        P.append((V, N))
    out = []
    for i, p in enumerate(parts):
        others = [j for j in range(len(parts)) if j != i]
        oV = np.concatenate([P[j][0] for j in others]) if others else None
        offs = np.cumsum([0] + [len(P[j][0]) for j in others])
        oF = np.concatenate([parts[j]["indices"] + o for j, o in zip(others, offs[:-1])]) if others else []
        used = np.zeros(len(p["positions"]), bool)
        used[p["indices"].ravel()] = True
        ao = np.ones(len(p["positions"]))
        if used.any():
            ao[used] = bake_ao(P[i][0], P[i][1], p["indices"], oV, oF)[used]
        out.append(ao)
    return out


def bake_ao(V, N, F, occluder_V=None, occluder_F=None, rays=64, max_dist=0.30,
            strength=1.0, gamma=1.6, seed=7, smooth_iters=2, offset=0.0015):
    """AO for vertices V (normals N), occluded by the triangles (F over V) plus
    an optional extra occluder mesh (e.g. the garments over a body)."""
    gen = torch.Generator(device=DEV)
    gen.manual_seed(seed)
    Vt = torch.tensor(V, dtype=torch.float32, device=DEV)
    Nt = torch.nn.functional.normalize(torch.tensor(N, dtype=torch.float32, device=DEV), dim=-1)
    tris = [torch.tensor(V[F], dtype=torch.float32, device=DEV)]
    if occluder_V is not None and len(occluder_F):
        tris.append(torch.tensor(occluder_V[occluder_F], dtype=torch.float32, device=DEV))
    tri = torch.cat(tris)
    dirs = _hemisphere(Nt, rays, gen)                     # (V,k,3)
    orig = (Vt + Nt * offset)[:, None].expand_as(dirs)
    t = ray_hits(orig.reshape(-1, 3), dirs.reshape(-1, 3), tri, max_dist).reshape(len(V), rays)
    # near hits occlude fully, far ones fade out
    occ = torch.where(torch.isfinite(t), 1.0 - (t / max_dist) ** 3, torch.zeros_like(t))
    ao = (1.0 - strength * occ.mean(dim=1)).clamp(0, 1) ** gamma
    ao = ao.cpu().numpy().astype(np.float64)
    # smooth over the mesh
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    deg = np.bincount(e.ravel(), minlength=len(V)).astype(float)
    deg[deg == 0] = 1
    for _ in range(smooth_iters):
        acc = np.zeros(len(V))
        np.add.at(acc, e[:, 0], ao[e[:, 1]])
        np.add.at(acc, e[:, 1], ao[e[:, 0]])
        ao = 0.5 * ao + 0.5 * acc / deg
    return np.clip(ao, 0.0, 1.0)
