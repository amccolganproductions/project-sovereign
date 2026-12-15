"""The ship mesh, applied to a body.

    import apply as ship
    V, N = ship.ship_body(full_V)     # full_V: (13718, 3) Anny full-mesh vertices, any frame

V = M @ full_V (M sparse, rows sum to 1, built once by build_ship.py); N are
smooth vertex normals taken from the operated FULL-resolution skin of the same
body (so the shading is the full surface's, not the decimated facets'), with
a few neighbour-averaging passes (build_ship.NRM_ITERS_HEAD / _BODY: 2 on the
head, 3 elsewhere; 10, as bodies.py used, washed out the bellies and chests of
the heavy bodies).

Constants: FACES (T,3), N_VERTS, N_TRIS, M (scipy CSR, ship x full), JIDX/JW
(top-4 skin weights, GLB joint order JOINT_NAMES: column 0 = floor root),
DENSE (dense weights), REGION (per vertex index into REGION_NAMES),
DENSITY_CLASS / CLASS_NAMES, TEMPLATE (the neutral body's ship vertices,
Anny frame).
"""
from __future__ import annotations

import json
import pathlib

import numpy as np
import scipy.sparse as sp

HERE = pathlib.Path(__file__).resolve().parent
OP_PATH = HERE.parent / "out" / "ship" / "ship_op.npz"

_z = np.load(OP_PATH, allow_pickle=False)
FACES = _z["faces"].astype(np.int64)
_shape = tuple(int(x) for x in _z["M_shape"])
M = sp.coo_matrix((_z["M_val"], (_z["M_row"], _z["M_col"])), shape=_shape).tocsr()
N_VERTS, N_FULL = _shape
N_TRIS = len(FACES)
USED = _z["used"].astype(np.int64)
SKIN_FACES = _z["skin_faces"].astype(np.int64)
_nc = len(USED)
B = sp.coo_matrix((_z["B_val"], (_z["B_row"], _z["B_col"])), shape=(N_VERTS, _nc)).tocsr()
OP = sp.coo_matrix((_z["Op_val"], (_z["Op_row"], _z["Op_col"])), shape=(_nc, _nc)).tocsr()
JIDX, JW, DENSE = _z["jidx"], _z["jw"], _z["dense"]
JOINT_NAMES = [str(s) for s in _z["joint_names"]]
REGION = _z["region"].astype(np.int64)
REGION_NAMES = [str(s) for s in _z["region_names"]]
DENSITY_CLASS = _z["density_class"].astype(np.int64)
CLASS_NAMES = [str(s) for s in _z["class_names"]]
TEMPLATE = _z["template"]
REPORT = json.loads(str(_z["report"]))
_NRM_ITERS = _z["nrm_iters"].astype(np.int64)

# uniform neighbour averaging on the compact skin, for the normal smoothing
_e = np.concatenate([SKIN_FACES[:, [0, 1]], SKIN_FACES[:, [1, 2]], SKIN_FACES[:, [2, 0]]])
_A = sp.coo_matrix((np.ones(len(_e)), (_e[:, 0], _e[:, 1])), shape=(_nc, _nc)).tocsr()
_A = ((_A + _A.T) > 0).astype(np.float64)
_AVG = (sp.diags(1.0 / np.maximum(np.asarray(_A.sum(axis=1)).ravel(), 1)) @ _A).tocsr()


def _vertex_normals(V, F):
    n = np.zeros_like(V)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-15)


def operated_skin(full_V):
    """The full-resolution skin of this body after the face operator (eyes and
    inner lips filled, ears smoothed), compact skin indexing (SKIN_FACES)."""
    return OP @ np.asarray(full_V, dtype=np.float64)[USED]


def ship_body(full_V):
    """full_V (13718, 3) -> (V (N_VERTS, 3), N (N_VERTS, 3) unit normals)."""
    Vop = operated_skin(full_V)
    V = B @ Vop
    n = _vertex_normals(Vop, SKIN_FACES)
    for it in range(int(_NRM_ITERS.max())):
        act = (_NRM_ITERS > it)[:, None]
        m = 0.5 * n + 0.5 * (_AVG @ n)
        m /= np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-15)
        n = np.where(act, m, n)
    N = B @ n
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-15)
    return V, N
