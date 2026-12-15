"""ao.ray_hits on NVIDIA Warp (a BVH, on the GPU when there is one).

The spike's ray caster (ao.ray_hits) is a brute-force Moller-Trumbore over
every triangle, written for a GPU torch. On the CPU torch the venv actually
has, the ship mesh (8.7k body triangles, 4.3k vertices x 64 AO rays, plus the
garments) took minutes per figure. Warp ships with Anny (anny depends on
it) and builds a BVH; same answer -- the nearest hit with t in (1e-4, max_t)
-- in milliseconds.

Opt-in: ao.ray_hits uses this only when MANNEQUIN_RAYS=warp is set
(ship/bake_ship.py sets it), so the September bake runs exactly as before.
"""
from __future__ import annotations

import numpy as np
import warp as wp

wp.config.quiet = True
wp.init()
DEVICE = "cuda" if wp.is_cuda_available() else "cpu"


@wp.kernel
def _cast(mesh: wp.uint64, orig: wp.array(dtype=wp.vec3), dirs: wp.array(dtype=wp.vec3),
          max_t: float, out: wp.array(dtype=float)):
    i = wp.tid()
    o = orig[i]
    d = dirs[i]
    t0 = float(0.0)
    res = float(1.0e30)
    # the nearest hit beyond 1e-4 (ao.ray_hits' self-hit guard): step past any
    # hit closer than that and ask again
    for k in range(4):
        q = wp.mesh_query_ray(mesh, o + d * t0, d, max_t - t0)
        if not q.result:
            break
        t = t0 + q.t
        if t > 1.0e-4:
            if t < max_t:
                res = t
            break
        t0 = t + 1.0e-5
    out[i] = res


@wp.kernel
def _closest(mesh: wp.uint64, pts: wp.array(dtype=wp.vec3), max_d: float,
             face: wp.array(dtype=int), bary: wp.array(dtype=wp.vec3), q: wp.array(dtype=wp.vec3)):
    i = wp.tid()
    r = wp.mesh_query_point_no_sign(mesh, pts[i], max_d)
    if r.result:
        face[i] = r.face
        bary[i] = wp.vec3(r.u, r.v, 1.0 - r.u - r.v)
        q[i] = wp.mesh_eval_position(mesh, r.face, r.u, r.v)
    else:
        face[i] = -1


def closest_points(P, V, F):
    """garments.base.closest_points on a BVH: for points P, the closest point
    on the mesh (V, F). Returns (face index, barycentric (G,3) on F's corner
    order, point, distance), float64 like the brute-force version."""
    P = np.asarray(P, np.float64)
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    n = len(P)
    # float32 on the GPU: work relative to the mesh's centre
    c = V.mean(0)
    mesh = wp.Mesh(points=wp.array((V - c).astype(np.float32), dtype=wp.vec3, device=DEVICE),
                   indices=wp.array(F.astype(np.int32).ravel(), dtype=int, device=DEVICE))
    face = wp.zeros(n, dtype=int, device=DEVICE)
    bary = wp.zeros(n, dtype=wp.vec3, device=DEVICE)
    q = wp.zeros(n, dtype=wp.vec3, device=DEVICE)
    wp.launch(_closest, dim=n, inputs=[mesh.id, wp.array((P - c).astype(np.float32), dtype=wp.vec3,
                                                          device=DEVICE), 1.0e6, face, bary, q], device=DEVICE)
    f = face.numpy().astype(np.int64)
    assert (f >= 0).all()
    bc = np.clip(bary.numpy().astype(np.float64), 0.0, 1.0)
    bc /= bc.sum(1, keepdims=True)
    # the point from the float64 corners (exact on the mesh), its distance
    qq = np.einsum("gk,gkd->gd", bc, V[F[f]])
    d = np.linalg.norm(qq - P, axis=1)
    return f, bc, qq, d


def ray_hits(orig, dirs, tri, max_t):
    """orig, dirs (R,3) numpy or torch; tri (T,3,3). -> (R,) numpy, inf = no hit."""
    to_np = lambda a: a.detach().cpu().numpy() if hasattr(a, "detach") else np.asarray(a)
    o = np.ascontiguousarray(to_np(orig), dtype=np.float32)
    d = np.ascontiguousarray(to_np(dirs), dtype=np.float32)
    # unit directions: t is then a distance, as in the brute-force caster
    # (whose callers all pass unit directions)
    T = np.ascontiguousarray(to_np(tri), dtype=np.float32).reshape(-1, 3)
    if len(T) == 0 or len(o) == 0:
        return np.full(len(o), np.inf, np.float32)
    mesh = wp.Mesh(points=wp.array(T, dtype=wp.vec3, device=DEVICE),
                   indices=wp.array(np.arange(len(T), dtype=np.int32), dtype=int, device=DEVICE))
    out = wp.zeros(len(o), dtype=float, device=DEVICE)
    wp.launch(_cast, dim=len(o), inputs=[mesh.id, wp.array(o, dtype=wp.vec3, device=DEVICE),
                                         wp.array(d, dtype=wp.vec3, device=DEVICE), float(max_t), out],
              device=DEVICE)
    r = out.numpy()
    r[r >= 1.0e29] = np.inf
    return r
