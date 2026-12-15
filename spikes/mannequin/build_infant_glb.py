"""Build the shared sculpted medieval swaddled infant GLB (Babies Epic).

Run headless via Blender 5.1:
    blender -b --factory-startup -P spikes/mannequin/build_infant_glb.py -- \\
        --out game/public/people/infant_swaddle.glb

Produces a single-primitive unskinned packed glTF 2.0 binary for `MannequinPlugin`
Style 'D' (POSITION, NORMAL, linear FLOAT VEC4 COLOR_0; parts: 0=body skin,
1=swaddle, 2=bands, 3=bonnet; Y-up metres, base y=0, head -Z, feet +Z).
"""
from __future__ import annotations

import math
import pathlib
import sys
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import glb  # noqa: E402


def _parse_out() -> pathlib.Path:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    for i, tok in enumerate(argv):
        if tok == "--out" and i + 1 < len(argv):
            return pathlib.Path(argv[i + 1])
    return REPO / "game" / "public" / "people" / "infant_swaddle.glb"


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3.0 - 2.0 * t)


def _gauss(dx: float, dy: float, sx: float, sy: float) -> float:
    return math.exp(-0.5 * ((dx / sx) ** 2 + (dy / sy) ** 2))


def _bm_extract(bm):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    pos = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float32)
    nrm = np.array([[v.normal.x, v.normal.y, v.normal.z] for v in bm.verts], dtype=np.float32)
    idx = np.array([[v.index for v in f.verts] for f in bm.faces], dtype=np.uint32)
    bm.free()
    return pos, nrm, idx


def _uv_grid(nu: int, nv: int, fn, wrap_u: bool = True, cap_lo: bool = True, cap_hi: bool = True):
    bm, rings = bmesh.new(), []
    for iv in range(nv):
        v = iv / (nv - 1)
        if (iv == 0 and cap_lo) or (iv == nv - 1 and cap_hi):
            rings.append([bm.verts.new(fn(0.0, v))])
        else:
            rings.append([bm.verts.new(fn(iu / nu if wrap_u else iu / (nu - 1), v)) for iu in range(nu)])
    bm.verts.ensure_lookup_table()
    for iv in range(nv - 1):
        r0, r1 = rings[iv], rings[iv + 1]
        if len(r0) == 1 and len(r1) > 1:
            n = len(r1)
            for k in range(n if wrap_u else n - 1):
                bm.faces.new((r0[0], r1[(k + 1) % n], r1[k]))
        elif len(r1) == 1 and len(r0) > 1:
            n = len(r0)
            for k in range(n if wrap_u else n - 1):
                bm.faces.new((r0[k], r0[(k + 1) % n], r1[0]))
        else:
            n = len(r0)
            for k in range(n if wrap_u else n - 1):
                kn = (k + 1) % n
                bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    return _bm_extract(bm)


def _face_creases(sx: float, sz: float):
    """Return (eye_lid_line, brow_line, mouth_line, under_nose) masks in [0..1]."""
    ex = abs(sx) - 0.34
    lid = _gauss(ex, 0.0, 0.135, 1.0) * _gauss(sz - (-0.020 - 0.045 * ((ex / 0.16) ** 2)), 0.0, 0.036, 1.0) * _smoothstep(0.16, 0.22, abs(sx))
    brow = _gauss(ex, 0.0, 0.145, 1.0) * _gauss(sz - (-0.215 + 0.036 * ((ex / 0.17) ** 2)), 0.0, 0.038, 1.0) * _smoothstep(0.15, 0.21, abs(sx))
    mouth = _gauss(sx, 0.0, 0.105, 1.0) * _gauss(sz - (0.335 - 0.055 * ((sx / 0.115) ** 2)), 0.0, 0.030, 1.0)
    return lid, brow, mouth, _gauss(sx, sz - 0.180, 0.065, 0.024)


def _build_head():
    """Part 0: Front-dense sculpted sleeping baby head/face (poles hidden in bonnet & collar)."""
    cx, cy, cz, ct, st = 0.0, 0.108, -0.174, math.cos(math.radians(22.0)), math.sin(math.radians(22.0))

    def head_pt(u: float, v: float):
        ang = (u - 0.25) * 2.0 * math.pi
        phi, th = math.pi * 0.5 + ang - 0.36 * math.sin(ang), math.pi * (v + 0.065 * math.sin(2.0 * math.pi * v))
        sx, sy, sz = math.sin(th) * math.cos(phi), math.sin(th) * math.sin(phi), -math.cos(th)
        rx = 0.067 * (1.0 + 0.055 * _smoothstep(-0.15, 0.22, sz) - 0.14 * _smoothstep(0.38, 0.88, sz))
        rz = 0.075 * (1.0 + 0.03 * _smoothstep(0.0, -0.75, sz))
        x, y, z = sx * rx, sy * 0.067, sz * rz
        if sy > 0.0:
            fw, ex = _smoothstep(0.05, 0.40, sy), abs(sx) - 0.34
            lid, brow, mouth, unose = _face_creases(sx, sz)
            y += fw * (0.0052 * _gauss(sx, sz + 0.42, 0.50, 0.25) + 0.0024 * brow
                       - 0.0016 * _gauss(ex, sz + 0.05, 0.16, 0.09) + 0.0040 * _gauss(ex, sz + 0.070, 0.14, 0.055) - 0.0028 * lid
                       + 0.0095 * _gauss(sx, sz - 0.120, 0.095, 0.072) + 0.0036 * _gauss(sx, sz - 0.015, 0.058, 0.078) - 0.0012 * unose
                       + 0.0072 * _gauss(abs(sx) - 0.43, sz - 0.15, 0.21, 0.18)
                       + 0.0032 * _gauss(sx, sz - 0.295, 0.095, 0.032) + 0.0042 * _gauss(sx, sz - 0.380, 0.095, 0.036)
                       - 0.0024 * mouth + 0.0052 * _gauss(sx, sz - 0.49, 0.15, 0.10))
            x += math.copysign(0.0036, sx) * fw * _gauss(abs(sx) - 0.48, sz - 0.15, 0.20, 0.18)
        return Vector((cx + x, cy + y * ct - z * st, cz + y * st + z * ct))

    pos, nrm, idx = _uv_grid(32, 24, head_pt, wrap_u=True, cap_lo=True, cap_hi=True)
    col = np.tile(np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32), (len(pos), 1))
    for i, (px, py, pz) in enumerate(pos):
        dy, dz = py - cy, pz - cz
        sy_l, sz_l, sx_l = (dy * ct + dz * st) / 0.070, (-dy * st + dz * ct) / 0.075, px / 0.068
        if sy_l > 0.22:
            lid, brow, mouth, unose = _face_creases(sx_l, sz_l)
            col[i, 1] = max(0.36, 1.0 - 0.56 * lid - 0.14 * brow - 0.46 * mouth - 0.10 * unose)
    return pos, nrm, idx, col


def _swaddle_radius(s: float):
    env = max(0.10, (_smoothstep(0.0, 0.22, s) ** 0.62) * (_smoothstep(1.0, 0.80, s) ** 0.55))
    return (max(0.012, 0.118 * env * (1.0 - 0.22 * _smoothstep(0.35, 1.0, s))),
            max(0.010, 0.078 * env * (1.0 - 0.18 * _smoothstep(0.4, 1.0, s))))


def _build_swaddle():
    """Part 1: Cozy oval layered swaddle wrap with diagonal lapel fold & collar roll."""
    z0, z1 = -0.145, 0.260

    def body_pt(u: float, s: float):
        ca, sa = math.cos(u * 2.0 * math.pi), math.sin(u * 2.0 * math.pi)
        rx, ry = _swaddle_radius(s)
        z = z0 + (z1 - z0) * s - (0.015 * ((s - 0.85) / 0.15) ** 2 if s > 0.85 else 0.0)
        y_mid = 0.072 * (1.0 - 0.18 * _smoothstep(0.35, 1.0, s))
        x, y = ca * rx, max(0.0, y_mid + sa * ry * (0.76 if sa < 0.0 else 1.0))
        if sa > -0.05:
            tw = _smoothstep(-0.05, 0.35, sa)
            collar = _gauss(s - 0.06, 0.0, 0.052, 1.0) * (0.45 + 0.55 * abs(ca))
            diag = (ca * 0.52) - (s - 0.30) * 1.40
            x *= 1.0 + 0.05 * collar
            y += tw * (0.010 * collar + 0.0052 * _smoothstep(-0.07, 0.07, diag) * _smoothstep(0.70, 0.10, s)
                       + 0.0032 * _gauss(diag, 0.0, 0.05, 1.0) * _smoothstep(0.68, 0.08, s))
        return Vector((x, y, z))

    pos, nrm, idx = _uv_grid(20, 15, body_pt)
    col = np.tile(np.array([0.0, 1.0, 1.0, 1.0 / 255.0], dtype=np.float32), (len(pos), 1))
    for i, (px, py, pz) in enumerate(pos):
        s = (pz - z0) / (z1 - z0)
        diag = (px / 0.115) * 0.52 - (s - 0.30) * 1.40
        if (s < 0.09 and py > 0.065) or (0.07 < s < 0.60 and abs(diag) < 0.075 and py > 0.075):
            col[i, 2] = 0.5
        if abs(diag + 0.09) < 0.065 and py > 0.06 and 0.07 < s < 0.65:
            col[i, 1] = 0.72
    return pos, nrm, idx, col


def _build_bands():
    """Part 2: Layered criss-cross medieval swaddling ribbons (fasciae)."""
    z0, z1, parts_p, parts_n, parts_i, offset = -0.145, 0.260, [], [], [], 0
    for s_a, s_b, width, lift in [(0.22, 0.44, 0.022, 0.0040), (0.44, 0.22, 0.022, 0.0056),
                                  (0.50, 0.72, 0.022, 0.0040), (0.72, 0.50, 0.022, 0.0056), (0.79, 0.81, 0.020, 0.0044)]:
        def strap_pt(u: float, v: float, sa0=s_a, sb0=s_b, w0=width, l0=lift):
            ang = (u - 0.5) * 1.72 * math.pi + 0.5 * math.pi
            ca, sa = math.cos(ang), math.sin(ang)
            s = max(0.08, min(0.88, sa0 + (sb0 - sa0) * (0.5 + 0.5 * ca) + (v - 0.5) * w0 / (z1 - z0)))
            rx, ry = _swaddle_radius(s)
            y_mid, crown = 0.072 * (1.0 - 0.18 * _smoothstep(0.35, 1.0, s)), l0 + 0.0028 * math.sin(v * math.pi)
            y = max(0.002, y_mid + sa * (ry + crown) * (0.76 if sa < 0.0 else 1.0) + (0.003 if sa > 0.2 else 0.0))
            return Vector((ca * (rx + crown), y, z0 + (z1 - z0) * s))
        p, n, i = _uv_grid(12, 3, strap_pt, wrap_u=False, cap_lo=False, cap_hi=False)
        parts_p.append(p); parts_n.append(n); parts_i.append(i + offset); offset += len(p)
    pos, nrm, idx = np.concatenate(parts_p), np.concatenate(parts_n), np.concatenate(parts_i)
    return pos, nrm, idx, np.tile(np.array([0.0, 0.96, 1.0, 2.0 / 255.0], dtype=np.float32), (len(pos), 1))


def _build_bonnet():
    """Part 3: Smooth medieval linen biggin bonnet with soft rolled framing cuff."""
    cx, cy, cz = 0.0, 0.108, -0.174
    ct, st = math.cos(math.radians(22.0)), math.sin(math.radians(22.0))

    def cap_pt(u: float, v: float):
        phi = u * 2.0 * math.pi
        sz_dir = math.sin(phi)
        max_th = math.radians(118.0 - 20.0 * max(0.0, sz_dir) - 6.0 * _smoothstep(-0.2, 0.6, sz_dir))
        if v <= 0.76:
            t = v / 0.76
            theta, thick = math.pi - t * max_th, 0.0055 + 0.0048 * _smoothstep(0.55, 1.0, t)
        else:
            t = (v - 0.76) / 0.24
            theta = math.pi - max_th * (1.0 + 0.025 * math.sin(t * math.pi))
            thick = 0.0103 * math.cos(t * math.pi * 0.5) + 0.0004
        x = math.sin(theta) * math.cos(phi) * (0.070 + thick)
        z = math.sin(theta) * math.sin(phi) * (0.077 + thick)
        y = math.cos(theta) * (0.069 + thick)
        return Vector((cx + x, max(0.002, cy + y * ct - z * st), cz + y * st + z * ct))

    pos, nrm, idx = _uv_grid(36, 10, cap_pt, wrap_u=True, cap_lo=True, cap_hi=False)
    col = np.tile(np.array([0.0, 1.0, 1.0, 3.0 / 255.0], dtype=np.float32), (len(pos), 1))
    col[len(pos) - 36 * 3:, 2] = 0.5
    return pos, nrm, idx, col


def _bake_ao(pos: np.ndarray, nrm: np.ndarray, idx: np.ndarray, crease_g: np.ndarray) -> np.ndarray:
    verts = [Vector((float(x), float(y), float(z))) for x, y, z in pos]
    bvh = BVHTree.FromPolygons(verts, [(int(a), int(b), int(c)) for a, b, c in idx])
    ga = math.pi * (3.0 - math.sqrt(5.0))
    dirs = [(math.sqrt(max(0.0, 1.0 - ((k + 0.5) / 20.0) ** 2)) * math.cos(ga * k),
             math.sqrt(max(0.0, 1.0 - ((k + 0.5) / 20.0) ** 2)) * math.sin(ga * k), (k + 0.5) / 20.0) for k in range(20)]
    ao = np.empty(len(pos), dtype=np.float32)
    for i, p in enumerate(verts):
        nn = Vector((float(nrm[i, 0]), float(nrm[i, 1]), float(nrm[i, 2])))
        if nn.length_squared < 1e-8:
            ao[i] = 0.85; continue
        nn.normalize()
        t1 = (Vector((0.0, 1.0, 0.0)) if abs(nn.y) < 0.9 else Vector((1.0, 0.0, 0.0))).cross(nn).normalized()
        t2, orig = nn.cross(t1), p + nn * 0.0018
        hits = sum(1 for dx, dy, dz in dirs
                   if (res := bvh.ray_cast(orig, (t1 * dx + t2 * dy + nn * dz).normalized(), 0.14))[0] is not None and res[3] > 0.002)
        ao[i] = max(0.28, min(1.0, (1.0 - (hits / 20.0) * 0.54) * (0.68 + 0.32 * _smoothstep(0.0, 0.04, float(pos[i, 1]))) * float(crease_g[i])))
    return ao


def main():
    out_path, parts_raw = _parse_out(), [_build_head(), _build_swaddle(), _build_bands(), _build_bonnet()]
    min_y = min(float(p[:, 1].min()) for p, _, _, _ in parts_raw)
    if abs(min_y) > 1e-5:
        for p, _, _, _ in parts_raw:
            p[:, 1] -= min_y
    specs = [
        ("body", {"part": "body"}),
        ("swaddle", {"garment": "swaddle", "slot": "body", "hex": "#E4D8BE", "trim_hex": "#C8AE7E", "lining_hex": "#D2C3A5", "fabric": "linen"}),
        ("band", {"garment": "band", "slot": "belt", "hex": "#4E6B8A", "fabric": "wool"}),
        ("bonnet", {"garment": "bonnet", "slot": "head", "hex": "#EFE6D2", "trim_hex": "#D4C09A", "lining_hex": "#DDD0B6", "fabric": "linen"}),
    ]
    pos_all, nrm_all, col_all, idx_all, parts_meta, v_off = [], [], [], [], [], 0
    for pi, ((p, n, idx, col), (name, extras)) in enumerate(zip(parts_raw, specs)):
        pos_all.append(p); nrm_all.append(n); col_all.append(col); idx_all.append(idx + v_off)
        parts_meta.append({"index": pi, "name": name, "extras": extras, "vertices": int(len(p)), "triangles": int(len(idx))})
        v_off += len(p)
    pos, nrm, col, idx = np.concatenate(pos_all), np.concatenate(nrm_all), np.concatenate(col_all), np.concatenate(idx_all)
    col[:, 1] = _bake_ao(pos, nrm, idx, col[:, 1])
    packed = {"name": "infant", "positions": pos, "normals": nrm, "colors": col, "indices": idx, "extras": {}}
    extras = {"packed": 1, "asset": "infant_swaddle", "axes": {"up": "+Y", "head": "-Z", "feet": "+Z", "base_y": 0.0}, "parts": parts_meta}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    nbytes = glb.write_glb(out_path, [packed], [], file_extras=extras, skinned=False)
    lo, hi = pos.min(axis=0), pos.max(axis=0)
    print(f"[infant-glb] {out_path} ({nbytes}B) | v={len(pos)} t={len(idx)} | bbox=[{lo[0]:.3f}..{hi[0]:.3f}, {lo[1]:.3f}..{hi[1]:.3f}, {lo[2]:.3f}..{hi[2]:.3f}]")


if __name__ == "__main__":
    main()
