import {
  Color3, Constants, Effect, Matrix, Mesh, type Observer, Quaternion, Scene,
  ShaderLanguage, ShaderMaterial, Vector3, VertexData,
} from '@babylonjs/core';
import '@babylonjs/core/Shaders/ShadersInclude/instancesDeclaration.js';
import '@babylonjs/core/Shaders/ShadersInclude/instancesVertex.js';
import '@babylonjs/core/ShadersWGSL/ShadersInclude/instancesDeclaration.js';
import '@babylonjs/core/ShadersWGSL/ShadersInclude/instancesVertex.js';
import { atmosphereOf } from './atmosphere';
import { pushWorldFog } from './ghostShader';

/**
 * THE FAR CROWD (Towns M1; low-poly + WebGPU WGSL upgrade, Epic 2.5 B3 / OI-785, OI-4780).
 *
 * A town's street draws 60-150 souls and a city's 200-300, and a full street
 * pawn costs several draws apiece. So the street is drawn in two layers: the
 * souls near the lord (and every met/written/pinned soul) stay full pawns, and
 * EVERYONE ELSE is one thin-instanced draw here.
 *
 * Unmet street strangers and the far crowd stay faint spectral silhouettes
 * (preserving met-vs-unmet fog-of-war contrast), built from a dedicated
 * procedural `<850`-triangle sculpted cloak-and-head mesh (down ~16x from the
 * 9k-tri ghost figure) grounded with its sole at `y = 0` so promotion and
 * demotion against grounded near pawns and 3D `Person`s never pop vertically.
 *
 * WebGPU-safe by construction:
 *  - `<= 8` vertex buffer slots (`position`, `normal`, packed `aux` vec4,
 *    4x thin-instance `matrix` columns, `instanceColor` = 8 total).
 *  - Native WGSL twin registered alongside GLSL (`ShaderLanguage.WGSL` on WebGPU),
 *    eliminating GLSL->SPIR-V->twgsl fallback warnings.
 */

/** Hard geometry caps for the far street crowd mesh (OI-785 / WebGPU 8-buffer cap). */
export const FAR_FOLK_MAX_TRIS = 850;
export const FAR_FOLK_MAX_VERTEX_BUFFERS = 8;

/** Reference stature (m) of the procedural far silhouette (sole at y=0, crown at y=H). */
export const FAR_FOLK_STATURE = 1.5;

export interface FarFolkGeometry {
  positions: Float32Array;
  normals: Float32Array;
  /** Packed per-vertex vec4: (piece, drapeU, drapeV, shade). */
  aux: Float32Array;
  indices: Uint16Array;
  height: number;
  triCount: number;
  vertexCount: number;
  /** Total vertex buffer slots bound with thin-instanced matrix + instanceColor. */
  vertexBufferSlots: number;
}

const FRONT_THETA = Math.PI / 2;

const clamp01 = (v: number): number => Math.min(1, Math.max(0, v));
const smooth = (a: number, b: number, x: number): number => {
  const t = clamp01((x - a) / (b - a || 1e-6));
  return t * t * (3 - 2 * t);
};

export type FarFolkSex = 'm' | 'f';

/**
 * Procedural `<850`-tri sculpted cloak, rolled hood brim, and featureless head.
 * Grounded with sole at local `y = 0`, hem hovering at `0.075 * H`, crown at `H`.
 * `'m'` wears a pointed medieval cowl + squarer mantle; `'f'` wears a rounded
 * wimple/veil crown (no back-point) + fuller flowing skirt drape.
 * Pure math (no Babylon Scene required) so geometry counts can be audited offline.
 */
export function buildFarFolkGeometry(sex: FarFolkSex = 'm'): FarFolkGeometry {
  const fem = sex === 'f';
  const H = FAR_FOLK_STATURE;
  const shoulderR = 0.120; // adult shoulder half-width + mantle gap (fraction of H)
  const hoodR = 0.066;     // adult skull half-width + hood clearance
  const faceV = fem ? 0.862 : 0.845;
  const faceVHalfUp = fem ? 0.068 : 0.078;
  const faceThetaHalf = fem ? 0.74 : 0.84;
  const faceSlit = fem ? 0.10 : 0.16;
  const sweepDir = 2 * (Math.PI / 2) + 0.7;

  const pos: number[] = [];
  const aux: number[] = [];
  const idx: number[] = [];

  const pushVert = (
    x: number, y: number, z: number,
    piece: number, u: number, v: number, shade: number,
  ): number => {
    const id = pos.length / 3;
    pos.push(x, y, z);
    aux.push(piece, u, v, shade);
    return id;
  };

  /** Ensure triangles in [fromIdx..idx.length) face outward from per-triangle reference centre. */
  const ensureOutward = (fromIdx: number, refOf: (mx: number, my: number, mz: number) => [number, number, number]): void => {
    let score = 0;
    for (let k = fromIdx; k < idx.length; k += 3) {
      const i0 = idx[k] * 3, i1 = idx[k + 1] * 3, i2 = idx[k + 2] * 3;
      const p12x = pos[i0] - pos[i1], p12y = pos[i0 + 1] - pos[i1 + 1], p12z = pos[i0 + 2] - pos[i1 + 2];
      const p32x = pos[i2] - pos[i1], p32y = pos[i2 + 1] - pos[i1 + 1], p32z = pos[i2 + 2] - pos[i1 + 2];
      const nx = p12y * p32z - p12z * p32y;
      const ny = p12z * p32x - p12x * p32z;
      const nz = p12x * p32y - p12y * p32x;
      const mx = (pos[i0] + pos[i1] + pos[i2]) / 3;
      const my = (pos[i0 + 1] + pos[i1 + 1] + pos[i2 + 1]) / 3;
      const mz = (pos[i0 + 2] + pos[i1 + 2] + pos[i2 + 2]) / 3;
      const [rx, ry, rz] = refOf(mx, my, mz);
      score += nx * (mx - rx) + ny * (my - ry) + nz * (mz - rz);
    }
    if (score < 0) {
      for (let k = fromIdx; k < idx.length; k += 3) {
        const t = idx[k + 1];
        idx[k + 1] = idx[k + 2];
        idx[k + 2] = t;
      }
    }
  };

  // --- 1. Sculpted cloak + hood/veil (14 radial x 14 rings, open face arch) ---
  // [v, heightFraction, halfWidth, depthRatio, zOff, coreShade]
  const RINGS: ReadonlyArray<readonly [number, number, number, number, number, number]> = fem
    ? [
      [0.00, 0.075, shoulderR * 2.26, 0.96,  0.000, 0.08], [0.12, 0.225, shoulderR * 1.88, 0.93,  0.000, 0.18],
      [0.24, 0.390, shoulderR * 1.48, 0.89,  0.000, 0.34], [0.36, 0.545, shoulderR * 1.16, 0.84,  0.000, 0.56],
      [0.48, 0.690, shoulderR * 0.96, 0.78,  0.000, 0.72], [0.58, 0.775, shoulderR * 0.93, 0.75,  0.000, 0.78],
      [0.66, 0.812, shoulderR * 0.80, 0.84, -0.005, 0.68], [0.74, 0.856, hoodR * 1.22,     0.94, -0.012, 0.52],
      [0.81, 0.898, hoodR * 1.14,     1.00, -0.016, 0.44], [0.87, 0.942, hoodR * 1.07,     1.03, -0.020, 0.38],
      [0.92, 0.980, hoodR * 0.86,     1.02, -0.024, 0.30], [0.96, 1.004, hoodR * 0.56,     1.01, -0.028, 0.24],
      [0.99, 1.014, hoodR * 0.26,     1.00, -0.030, 0.18], [1.00, 1.018, hoodR * 0.015,    1.00, -0.030, 0.14],
    ]
    : [
      [0.00, 0.075, shoulderR * 2.00, 0.92,  0.000, 0.08], [0.12, 0.225, shoulderR * 1.68, 0.89,  0.000, 0.18],
      [0.24, 0.390, shoulderR * 1.36, 0.86,  0.000, 0.34], [0.36, 0.545, shoulderR * 1.14, 0.82,  0.000, 0.56],
      [0.48, 0.690, shoulderR * 1.02, 0.77,  0.000, 0.72], [0.58, 0.775, shoulderR * 1.00, 0.72,  0.000, 0.78],
      [0.66, 0.812, shoulderR * 0.76, 0.79, -0.004, 0.68], [0.74, 0.856, hoodR * 1.15,     0.90, -0.010, 0.52],
      [0.81, 0.898, hoodR * 1.07,     0.97, -0.012, 0.44], [0.87, 0.942, hoodR * 1.00,     1.02, -0.015, 0.38],
      [0.92, 0.982, hoodR * 0.84,     1.01, -0.024, 0.30], [0.96, 1.004, hoodR * 0.56,     0.99, -0.044, 0.24],
      [0.99, 0.990, hoodR * 0.28,     0.95, -0.076, 0.18], [1.00, 0.972, hoodR * 0.015,    0.92, -0.098, 0.14],
    ];
  const sampleRing = (v: number): [number, number, number, number, number] => {
    const vc = clamp01(v);
    let k = 0;
    while (k < RINGS.length - 2 && vc > RINGS[k + 1][0]) k++;
    const a = RINGS[k], b = RINGS[k + 1];
    const t = clamp01((vc - a[0]) / (b[0] - a[0] || 1e-6));
    return [a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, a[3] + (b[3] - a[3]) * t,
      a[4] + (b[4] - a[4]) * t, a[5] + (b[5] - a[5]) * t];
  };
  const dTheta = (th: number): number => {
    let d = (th - FRONT_THETA) % (Math.PI * 2);
    if (d > Math.PI) d -= Math.PI * 2;
    if (d < -Math.PI) d += Math.PI * 2;
    return d;
  };
  const faceTH = (v: number): number => faceSlit + (faceThetaHalf - faceSlit) * smooth(0.80, 1.0, clamp01(v / faceV));
  const inHole = (th: number, v: number): boolean => {
    const dth = Math.abs(dTheta(th));
    return v <= faceV ? dth < faceTH(v) : Math.hypot(dth / faceThetaHalf, (v - faceV) / faceVHalfUp) < 1;
  };
  const snapOut = (th: number, v: number): [number, number] => {
    if (!inHole(th, v)) return [th, v];
    const dth = dTheta(th), sgn = dth >= 0 ? 1 : -1;
    if (v <= faceV) return [FRONT_THETA + sgn * faceTH(v), v];
    const dv = v - faceV, e = Math.hypot(Math.abs(dth) / faceThetaHalf, dv / faceVHalfUp);
    return e < 1e-4 ? [FRONT_THETA + faceThetaHalf, faceV] : [FRONT_THETA + dth / e, faceV + dv / e];
  };
  const cowlPt = (th: number, v: number): [number, number, number, number] => {
    const [yf, r, dr, zOff, sh] = sampleRing(v);
    const back = (1 - Math.sin(th)) * 0.5;
    const flare = fem
      ? 1 + 0.24 * back * smooth(0.42, 0.78, v) * (1 - smooth(0.88, 0.97, v))
      : 1 + 0.15 * back * smooth(0.48, 0.80, v);
    const ht = 1 - smooth(0.0, 0.34, v);
    const wave = 0.045 * ht * (Math.sin(3 * th + 3.4) * 0.7 + Math.sin(5 * th - 1.7) * 0.3);
    const sweep = 0.036 * ht;
    return [
      (r * flare * Math.cos(th) + sweep * Math.cos(sweepDir)) * H,
      (yf + wave) * H,
      (r * dr * flare * Math.sin(th) + zOff + sweep * Math.sin(sweepDir)) * H,
      sh,
    ];
  };

  const RAD = 14, cowlBase = pos.length / 3, cowlIdxStart = idx.length;
  const inside: boolean[] = [];
  for (let i = 0; i < RINGS.length; i++) {
    const v = RINGS[i][0];
    for (let j = 0; j < RAD; j++) {
      const th = (j / RAD) * Math.PI * 2;
      const [ts, vs] = snapOut(th, v);
      inside.push(inHole(th, v));
      const [x, y, z, sh] = cowlPt(ts, vs);
      pushVert(x, y, z, 0, ts / (Math.PI * 2), vs, sh);
    }
  }
  const pushTri = (a: number, b: number, c: number): void => {
    const ax = pos[a * 3], ay = pos[a * 3 + 1], az = pos[a * 3 + 2];
    const ex = pos[b * 3] - ax, ey = pos[b * 3 + 1] - ay, ez = pos[b * 3 + 2] - az;
    const fx = pos[c * 3] - ax, fy = pos[c * 3 + 1] - ay, fz = pos[c * 3 + 2] - az;
    const cx = ey * fz - ez * fy, cy = ez * fx - ex * fz, cz = ex * fy - ey * fx;
    if (cx * cx + cy * cy + cz * cz > 1e-12) idx.push(a, b, c);
  };
  for (let i = 0; i < RINGS.length - 1; i++) {
    for (let j = 0; j < RAD; j++) {
      const j2 = (j + 1) % RAD;
      const q = [i * RAD + j, i * RAD + j2, (i + 1) * RAD + j, (i + 1) * RAD + j2];
      if (q.every((k) => inside[k])) continue;
      const [a, b, c, d] = q.map((k) => cowlBase + k);
      pushTri(a, b, c);
      pushTri(b, d, c);
    }
  }
  ensureOutward(cowlIdxStart, (_mx, my) => [0, my, -0.02 * H]);

  // --- 2. Rolled hood brim around the face arch (13 segments x 4-sided tube) ---
  {
    const path: Array<[number, number]> = [];
    const nSide = 4, nCap = 6;
    for (let i = 0; i <= nSide; i++) { const v = 0.66 + (i / nSide) * (faceV - 0.66); path.push([FRONT_THETA + faceTH(v), v]); }
    for (let i = 1; i < nCap; i++) { const ph = (i / nCap) * Math.PI; path.push([FRONT_THETA + faceThetaHalf * Math.cos(ph), faceV + faceVHalfUp * Math.sin(ph)]); }
    for (let i = nSide; i >= 0; i--) { const v = 0.66 + (i / nSide) * (faceV - 0.66); path.push([FRONT_THETA - faceTH(v), v]); }
    const pts = path.map(([th, v]) => cowlPt(th, v));
    const tubeR = 0.0115 * H, TUBE = 4, brimBase = pos.length / 3, brimIdxStart = idx.length;
    const centers: Array<[number, number, number]> = [];
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i], p0 = pts[Math.max(0, i - 1)], p1 = pts[Math.min(pts.length - 1, i + 1)];
      let tx = p1[0] - p0[0], ty = p1[1] - p0[1], tz = p1[2] - p0[2];
      const tl = Math.hypot(tx, ty, tz) || 1;
      tx /= tl; ty /= tl; tz /= tl;
      let ox = p[0], oy = p[1] - 0.925 * H, oz = p[2];
      const dotT = ox * tx + oy * ty + oz * tz;
      ox -= tx * dotT; oy -= ty * dotT; oz -= tz * dotT;
      const ol = Math.hypot(ox, oy, oz) || 1;
      ox /= ol; oy /= ol; oz /= ol;
      const bx = ty * oz - tz * oy, by = tz * ox - tx * oz, bz = tx * oy - ty * ox;
      centers.push([p[0], p[1], p[2]]);
      for (let k = 0; k < TUBE; k++) {
        const a = (k / TUBE) * Math.PI * 2, ca = Math.cos(a), sa = Math.sin(a);
        pushVert(
          p[0] + (ox * ca + bx * sa) * tubeR,
          p[1] + (oy * ca + by * sa) * tubeR,
          p[2] + (oz * ca + bz * sa) * tubeR,
          1, i / (pts.length - 1), k / TUBE, 0.35,
        );
      }
    }
    for (let i = 0; i < pts.length - 1; i++) {
      for (let k = 0; k < TUBE; k++) {
        const k2 = (k + 1) % TUBE;
        const a = brimBase + i * TUBE + k, b = brimBase + i * TUBE + k2;
        const c = brimBase + (i + 1) * TUBE + k, d = brimBase + (i + 1) * TUBE + k2;
        idx.push(a, b, c, b, d, c);
      }
    }
    ensureOutward(brimIdxStart, (mx, my, mz) => {
      let best = centers[0], bd = Infinity;
      for (const c of centers) {
        const d = (mx - c[0]) ** 2 + (my - c[1]) ** 2 + (mz - c[2]) ** 2;
        if (d < bd) { bd = d; best = c; }
      }
      return best;
    });
  }

  // --- 3. Featureless head ellipsoid inside the hood (10 lon x 6 lat = 100 tris) ---
  {
    const hx = 0.048 * H, hy = 0.072 * H, hz = 0.058 * H, hcy = 0.925 * H;
    const LON = 10, LAT = 6, headIdxStart = idx.length;
    const south = pushVert(0, hcy - hy, 0, 2, 0.5, 0, 0);
    const ringBase = pos.length / 3;
    for (let i = 1; i < LAT; i++) {
      const phi = -Math.PI / 2 + (i / LAT) * Math.PI, cp = Math.cos(phi), sp = Math.sin(phi);
      for (let j = 0; j < LON; j++) {
        const th = (j / LON) * Math.PI * 2;
        pushVert(hx * cp * Math.cos(th), hcy + hy * sp, hz * cp * Math.sin(th), 2, j / LON, i / LAT, 0);
      }
    }
    const north = pushVert(0, hcy + hy, 0, 2, 0.5, 1, 0);
    for (let j = 0; j < LON; j++) idx.push(south, ringBase + ((j + 1) % LON), ringBase + j);
    for (let i = 0; i < LAT - 2; i++) {
      for (let j = 0; j < LON; j++) {
        const j2 = (j + 1) % LON;
        const a = ringBase + i * LON + j, b = ringBase + i * LON + j2;
        const c = ringBase + (i + 1) * LON + j, d = ringBase + (i + 1) * LON + j2;
        idx.push(a, b, c, b, d, c);
      }
    }
    const topRing = ringBase + (LAT - 2) * LON;
    for (let j = 0; j < LON; j++) idx.push(north, topRing + j, topRing + ((j + 1) % LON));
    ensureOutward(headIdxStart, () => [0, hcy, 0]);
  }

  const normals: number[] = [];
  VertexData.ComputeNormals(pos, idx, normals);
  for (let i = 0; i < normals.length; i += 3) {
    const l = Math.hypot(normals[i], normals[i + 1], normals[i + 2]);
    if (!Number.isFinite(l) || l < 1e-5) {
      const rx = pos[i], rz = pos[i + 2], rl = Math.hypot(rx, rz);
      normals[i] = rl > 1e-5 ? rx / rl : 0;
      normals[i + 1] = rl > 1e-5 ? 0 : 1;
      normals[i + 2] = rl > 1e-5 ? rz / rl : 0;
    }
  }
  const triCount = idx.length / 3;
  // 3 mesh buffers (position, normal, aux) + 4 thin-instance matrix columns + 1 instanceColor = 8
  const vertexBufferSlots = 3 + 4 + 1;
  if (triCount >= FAR_FOLK_MAX_TRIS) {
    throw new Error(`[townFolk] far crowd mesh exceeds ${FAR_FOLK_MAX_TRIS} tris (got ${triCount})`);
  }
  if (vertexBufferSlots > FAR_FOLK_MAX_VERTEX_BUFFERS) {
    throw new Error(`[townFolk] far crowd mesh exceeds ${FAR_FOLK_MAX_VERTEX_BUFFERS} vertex buffers (got ${vertexBufferSlots})`);
  }
  return {
    positions: new Float32Array(pos),
    normals: new Float32Array(normals),
    aux: new Float32Array(aux),
    indices: new Uint16Array(idx),
    height: H,
    triCount,
    vertexCount: pos.length / 3,
    vertexBufferSlots,
  };
}

const cachedGeo: Record<FarFolkSex, FarFolkGeometry | null> = { m: null, f: null };
function getFarFolkGeometry(sex: FarFolkSex): FarFolkGeometry {
  return (cachedGeo[sex] ??= buildFarFolkGeometry(sex));
}

/** Build matching GLSL / WGSL vertex shader (single source prevents visual drift). */
export function folkVertexShader(wgsl: boolean): string {
  const V2 = wgsl ? 'vec2f' : 'vec2', V3 = wgsl ? 'vec3f' : 'vec3', V4 = wgsl ? 'vec4f' : 'vec4';
  const d = (t: string, n: string) => (wgsl ? `let ${n} : ${t} =` : `${t} ${n} =`);
  const vi = wgsl ? 'vertexInputs.' : '';
  const vo = wgsl ? 'vertexOutputs.' : '';
  const u = wgsl ? 'uniforms.' : '';
  const head = wgsl
    ? `attribute position : vec3f;\nattribute normal : vec3f;\nattribute aux : vec4f;\n#include<instancesDeclaration>\nuniform viewProjection : mat4x4f;\nuniform uTime : f32;\nvarying vNormalW : vec3f;\nvarying vPosW : vec3f;\nvarying vAux : vec4f;\nvarying vTint : vec4f;\n@vertex\nfn main(input : VertexInputs) -> FragmentInputs {`
    : `precision highp float;\nattribute vec3 position;\nattribute vec3 normal;\nattribute vec4 aux;\n#include<instancesDeclaration>\nuniform mat4 viewProjection;\nuniform float uTime;\nvarying vec3 vNormalW;\nvarying vec3 vPosW;\nvarying vec4 vAux;\nvarying vec4 vTint;\nvoid main(void) {`;
  const F = wgsl ? 'f32' : 'float';
  return `${head}
#include<instancesVertex>
  ${wgsl ? 'var pos : vec3f =' : 'vec3 pos ='} ${vi}position;
  ${d(F, 'cloak')} 1.0 - step(0.5, ${vi}aux.x);
  ${d(F, 'ph')} finalWorld[3].x * 0.37 + finalWorld[3].z * 0.61;
  ${d(F, 'sway')} sin(${u}uTime * 1.3 + ph + pos.x * 2.1) * 0.6 + sin(${u}uTime * 2.2 + ph * 1.7 + pos.z * 3.3) * 0.4;
  ${d(F, 'hemBillow')} cloak * pow(max(1e-5, 1.0 - smoothstep(0.0, 0.55, ${vi}aux.z)), 1.8) * 0.065;
  ${d(V2, 'disp')} ${vi}normal.xz * sway * hemBillow;
  pos = ${V3}(pos.x + disp.x, pos.y, pos.z + disp.y);
  ${d(V4, 'worldPos')} finalWorld * ${V4}(pos, 1.0);
  ${wgsl ? 'vertexOutputs.position' : 'gl_Position'} = ${u}viewProjection * worldPos;
  ${vo}vNormalW = normalize((finalWorld * ${V4}(${vi}normal, 0.0)).xyz);
  ${vo}vPosW = worldPos.xyz;
  ${vo}vAux = ${vi}aux;
#ifdef INSTANCESCOLOR
  ${vo}vTint = ${vi}instanceColor;
#else
  ${vo}vTint = ${V4}(0.57, 0.54, 0.49, 0.74);
#endif
}`;
}

/** Build matching GLSL / WGSL fragment shader (single source prevents visual drift). */
export function folkFragmentShader(wgsl: boolean): string {
  const F = wgsl ? 'f32' : 'float', V3 = wgsl ? 'vec3f' : 'vec3', V4 = wgsl ? 'vec4f' : 'vec4';
  const d = (t: string, n: string) => (wgsl ? `let ${n} : ${t} =` : `${t} ${n} =`);
  const mv = (t: string, n: string) => (wgsl ? `var ${n} : ${t} =` : `${t} ${n} =`);
  const fi = wgsl ? 'fragmentInputs.' : '';
  const u = wgsl ? 'uniforms.' : '';
  const head = wgsl
    ? `uniform cameraPosition : vec3f;\nuniform uFog : vec4f;\nuniform uFogColor : vec3f;\nuniform uSunDir : vec3f;\nuniform uSunCol : vec3f;\nuniform uSkyCol : vec3f;\nuniform uLightMix : f32;\nuniform uBodyTone : f32;\nvarying vNormalW : vec3f;\nvarying vPosW : vec3f;\nvarying vAux : vec4f;\nvarying vTint : vec4f;\n@fragment\nfn main(input : FragmentInputs) -> FragmentOutputs {`
    : `precision highp float;\nuniform vec3 cameraPosition;\nuniform vec4 uFog;\nuniform vec3 uFogColor;\nuniform vec3 uSunDir;\nuniform vec3 uSunCol;\nuniform vec3 uSkyCol;\nuniform float uLightMix;\nuniform float uBodyTone;\nvarying vec3 vNormalW;\nvarying vec3 vPosW;\nvarying vec4 vAux;\nvarying vec4 vTint;\nvoid main(void) {`;
  return `${head}
  ${d(V3, 'nrm')} normalize(${fi}vNormalW);
  ${d(V3, 'view')} normalize(${u}cameraPosition - ${fi}vPosW);
  ${d(V3, 'cloth')} ${fi}vTint.rgb;
  ${d(F, 'piece')} ${fi}vAux.x;
  ${d(F, 'shade')} ${fi}vAux.w;
  ${d(F, 'isHead')} step(1.5, piece) * step(piece, 2.5);
  ${d(F, 'isBrim')} step(0.5, piece) * step(piece, 1.5);
  ${d(F, 'ndv')} clamp(abs(dot(nrm, view)), 0.0, 1.0);
  ${d(F, 'fres')} pow(max(1e-5, 1.0 - ndv), 1.45);
  ${d(V3, 'sheen')} mix(cloth, ${V3}(1.0, 0.98, 0.94), 0.40);
  ${mv(V3, 'col')} (cloth * 0.72 + sheen * fres * 0.55) * (1.0 - 0.70 * shade);
  ${mv(F, 'a')} (0.36 + 0.64 * pow(max(1e-5, fres), 0.9)) * (1.0 + shade * 0.63) * 0.86;
  ${d(F, 'ang')} ${fi}vAux.y * 6.2831853;
  ${d(F, 'dy')} ${fi}vAux.z + (sin(ang * 7.0 + ${fi}vPosW.x) * 0.5 + sin(ang * 13.0) * 0.25) * 0.055;
  a = a * mix(1.0, smoothstep(0.0, 0.16, dy), 1.0 - isHead - isBrim);
  a = mix(a, 1.0, isBrim * 0.10) * ${fi}vTint.a;
  col = mix(col, mix(${V3}(0.88, 0.85, 0.79), cloth, 0.30) * (0.30 + 0.28 * ndv) * 0.62, isHead);
  a = mix(a, 0.94, isHead);
  ${d(F, 'wrap')} clamp(dot(nrm, ${u}uSunDir) * 0.5 + 0.5, 0.0, 1.0);
  col = col * mix(${V3}(1.0), ${u}uSkyCol + ${u}uSunCol * wrap, ${u}uLightMix) * ${u}uBodyTone;
  ${d(F, 'rimEdge')} pow(max(1e-5, fres), 3.0) * (1.0 - isHead);
  col = col + ${V3}(0.86, 0.84, 0.80) * rimEdge * 0.30;
  a = max(a, rimEdge * 0.45 * ${fi}vTint.a);
  if (${u}uFog.z > 0.5) {
    ${d(F, 'fd')} length(${u}cameraPosition - ${fi}vPosW);
    ${mv(F, 'fogK')} 1.0;
    if (${u}uFog.z > 2.5) {
      fogK = clamp((${u}uFog.y - fd) / max(${u}uFog.y - ${u}uFog.x, 0.001), 0.0, 1.0);
    } else if (${u}uFog.z > 1.5) {
      ${d(F, 'f')} fd * ${u}uFog.x;
      fogK = clamp(1.0 / exp(f * f), 0.0, 1.0);
    } else {
      fogK = clamp(1.0 / exp(fd * ${u}uFog.x), 0.0, 1.0);
    }
    col = mix(col, ${u}uFogColor, (1.0 - fogK) * ${u}uFog.w);
    a = a * mix(fogK, mix(0.55, 1.0, fogK), ${u}uFog.w);
  }
  ${wgsl ? 'fragmentOutputs.color' : 'gl_FragColor'} = ${V4}(col, clamp(a, 0.0, 1.0));
}`;
}

let registered = false;
function registerFolkShaders(): void {
  if (registered) return;
  Effect.RegisterShader('townFolk', folkFragmentShader(false), folkVertexShader(false), ShaderLanguage.GLSL);
  Effect.RegisterShader('townFolk', folkFragmentShader(true), folkVertexShader(true), ShaderLanguage.WGSL);
  registered = true;
}

/** How a far soul looks: its station dye, how known it is (0 met .. 1 stranger), its size & silhouette sex. */
export interface FolkLook {
  cloth: Color3;
  /** 1 = a stranger: the dye drains to its luminance (x0.9) and the body thins (x0.74), as the ghost's. */
  unknown: number;
  /** Grounded stature scale relative to FAR_FOLK_STATURE (1.5 m). */
  scale: number;
  /** 'm' pointed cowl (default) or 'f' rounded wimple/veil + fuller skirt. */
  sex?: FarFolkSex;
}

interface FolkBucket {
  mesh: Mesh;
  mats: Float32Array;
  cols: Float32Array;
}

interface Folk {
  id: string;
  x: number;
  z: number;
  yaw: number;
  look: FolkLook;
  /** Waypoints still ahead, and the pace. */
  route: { x: number; z: number }[];
  speed: number;
  /** Leaving the street: free the slot on arrival. */
  leaving: boolean;
  /** A per-soul phase for the step's bob. */
  phase: number;
}

export class TownFolk {
  private readonly buckets: Record<FarFolkSex, FolkBucket>;
  private readonly mat: ShaderMaterial;
  private readonly folk: Folk[] = [];
  private readonly slot = new Map<string, number>();
  private colsDirty = true;
  private readonly tmpM = new Matrix();
  private readonly tmpQ = new Quaternion();
  private readonly tmpS = new Vector3();
  private readonly tmpP = new Vector3();
  private t0 = performance.now();
  private obs: Observer<Scene> | null = null;

  constructor(
    private readonly scene: Scene,
    private readonly groundAt: (x: number, z: number) => number,
    /** Ground offset for the figure's sole (0 = soles directly on cobbles, aligned with 3D Persons). */
    private readonly lift = 0,
  ) {
    registerFolkShaders();
    const wgsl = scene.getEngine().isWebGPU;
    const m = new ShaderMaterial('mat:townfolk', scene, 'townFolk', {
      attributes: ['position', 'normal', 'aux'],
      uniforms: ['viewProjection', 'cameraPosition', 'uTime', 'uFog', 'uFogColor',
        'uSunDir', 'uSunCol', 'uSkyCol', 'uLightMix', 'uBodyTone', 'world'],
      needAlphaBlending: true,
      shaderLanguage: wgsl ? ShaderLanguage.WGSL : ShaderLanguage.GLSL,
    });
    m.alphaMode = Constants.ALPHA_COMBINE;
    m.backFaceCulling = true;
    // as the ghost: a depth pre-pass keeps each body's own hood and gown clean,
    // and lets the nearer of two far souls cover the farther without a sort
    m.needDepthPrePass = true;
    m.setFloat('uTime', 0);
    m.setVector3('uSunDir', new Vector3(0, 1, 0));
    m.setColor3('uSkyCol', new Color3(1, 1, 1));
    m.setColor3('uSunCol', Color3.Black());
    m.setFloat('uLightMix', 0);
    m.setFloat('uBodyTone', 0.55);
    pushWorldFog(m, scene);
    atmosphereOf(scene)?.bind(m);
    this.mat = m;
    const makeBucket = (sex: FarFolkSex): FolkBucket => {
      const geo = getFarFolkGeometry(sex);
      const mesh = new Mesh(`townfolk:far:${sex}`, scene);
      const vd = new VertexData();
      vd.positions = geo.positions;
      vd.normals = geo.normals;
      vd.indices = geo.indices;
      vd.applyToMesh(mesh);
      mesh.setVerticesData('aux', geo.aux, false, 4);
      mesh.isPickable = false;
      mesh.alwaysSelectAsActiveMesh = true;
      // bounds are never used (always active, unpickable): skip the per-upload CPU recompute
      mesh.doNotSyncBoundingInfo = true;
      // bodies sort among themselves like the pawns' (wisps: figure alphaIndex 1)
      mesh.alphaIndex = 1;
      mesh.material = m;
      const mats = new Float32Array(16 * 64);
      const cols = new Float32Array(4 * 64);
      mesh.thinInstanceSetBuffer('matrix', mats, 16, false);
      mesh.thinInstanceSetBuffer('color', cols, 4, false);
      mesh.thinInstanceCount = 0;
      mesh.setEnabled(false);
      return { mesh, mats, cols };
    };
    this.buckets = { m: makeBucket('m'), f: makeBucket('f') };
    this.obs = scene.onBeforeRenderObservable.add(() => this.frame());
    scene.onDisposeObservable.addOnce(() => this.unhook());
  }

  get count(): number {
    return this.folk.length;
  }

  has(id: string): boolean {
    return this.slot.has(id);
  }

  ids(): string[] {
    return this.folk.map((f) => f.id);
  }

  /** Where a far soul stands now (its walk interpolated), or null. */
  pos(id: string): { x: number; z: number } | null {
    const i = this.slot.get(id);
    if (i === undefined) return null;
    return { x: this.folk[i].x, z: this.folk[i].z };
  }

  /** Current heading (radians) of a far soul, or null. */
  yawOf(id: string): number | null {
    const i = this.slot.get(id);
    return i === undefined ? null : this.folk[i].yaw;
  }

  /** The waypoints a far soul still has ahead (its destination last), or null when it stands. */
  routeOf(id: string): { x: number; z: number }[] | null {
    const i = this.slot.get(id);
    if (i === undefined) return null;
    const r = this.folk[i].route;
    return r.length ? r.slice() : null;
  }

  /** A departing soul seen again in /life: no longer bound to vanish at a door. */
  cancelLeave(id: string): void {
    const i = this.slot.get(id);
    if (i !== undefined) this.folk[i].leaving = false;
  }

  isLeaving(id: string): boolean {
    const i = this.slot.get(id);
    return i !== undefined && this.folk[i].leaving;
  }

  /** Put a soul down at (x, z), or move it there at once. */
  place(id: string, x: number, z: number, look: FolkLook, yaw?: number): void {
    let i = this.slot.get(id);
    if (i === undefined) {
      i = this.folk.length;
      this.folk.push({ id, x, z, yaw: yaw ?? 0, look, route: [], speed: 1.6, leaving: false,
        phase: (hash(id) % 628) / 100 });
      this.slot.set(id, i);
    } else {
      const f = this.folk[i];
      f.x = x;
      f.z = z;
      f.route = [];
      f.leaving = false;
      if (yaw !== undefined) f.yaw = yaw;
      f.look = look;
    }
    this.colsDirty = true;
  }

  setLook(id: string, look: FolkLook): void {
    const i = this.slot.get(id);
    if (i === undefined) return;
    const o = this.folk[i].look;
    if (o.scale === look.scale && o.unknown === look.unknown
        && (o.sex ?? 'm') === (look.sex ?? 'm') && o.cloth.equals(look.cloth)) return;
    this.folk[i].look = look;
    this.colsDirty = true;
  }

  /** Walk along `pts` (the last is the destination) at `speed` m/s. */
  walk(id: string, pts: { x: number; z: number }[], speed: number): void {
    const i = this.slot.get(id);
    if (i === undefined || !pts.length) return;
    const f = this.folk[i];
    f.route = pts.map((p) => ({ x: p.x, z: p.z }));
    f.speed = speed;
    f.leaving = false;
  }

  /** Walk to a door (or off down the road) and go: the slot is freed on arrival. */
  leave(id: string, pts: { x: number; z: number }[], speed: number): void {
    const i = this.slot.get(id);
    if (i === undefined) return;
    if (!pts.length) {
      this.remove(id);
      return;
    }
    this.walk(id, pts, speed);
    this.folk[i].leaving = true;
  }

  /** Free a soul's slot now (gone, or promoted to a pawn): never left as a statue. */
  remove(id: string): void {
    const i = this.slot.get(id);
    if (i === undefined) return;
    const last = this.folk.length - 1;
    if (i !== last) {
      const moved = this.folk[last];
      this.folk[i] = moved;
      this.slot.set(moved.id, i);
    }
    this.folk.pop();
    this.slot.delete(id);
    this.colsDirty = true;
  }

  clear(): void {
    this.folk.length = 0;
    this.slot.clear();
    this.colsDirty = true;
  }

  private growBucket(b: FolkBucket, need: number): void {
    if (need * 16 <= b.mats.length) return;
    let cap = b.mats.length / 16;
    while (cap < need) cap *= 2;
    const m = new Float32Array(cap * 16);
    m.set(b.mats);
    const c = new Float32Array(cap * 4);
    c.set(b.cols);
    b.mats = m;
    b.cols = c;
    b.mesh.thinInstanceSetBuffer('matrix', b.mats, 16, false);
    b.mesh.thinInstanceSetBuffer('color', b.cols, 4, false);
    this.colsDirty = true;
  }

  private frame(): void {
    const n = this.folk.length;
    if (n === 0) {
      for (const b of [this.buckets.m, this.buckets.f]) {
        if (b.mesh.isEnabled()) b.mesh.setEnabled(false);
        b.mesh.thinInstanceCount = 0;
      }
      return;
    }
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    const now = (performance.now() - this.t0) / 1000;
    this.mat.setFloat('uTime', now);
    pushWorldFog(this.mat, this.scene, 1);
    let needM = 0;
    let needF = 0;
    for (let i = 0; i < n; i++) {
      if (this.folk[i].look.sex === 'f') needF++;
      else needM++;
    }
    if (needM > 0) this.growBucket(this.buckets.m, needM);
    if (needF > 0) this.growBucket(this.buckets.f, needF);
    const gone: string[] = [];
    let idxM = 0;
    let idxF = 0;
    const dirtyCols = this.colsDirty;
    for (let i = 0; i < n; i++) {
      const f = this.folk[i];
      let walking = false;
      let budget = f.speed * dt;
      while (f.route.length && budget > 0) {
        const p = f.route[0];
        const dx = p.x - f.x;
        const dz = p.z - f.z;
        const d = Math.hypot(dx, dz);
        if (d > 1e-4) f.yaw = Math.atan2(dx, dz);
        if (d <= budget) {
          f.x = p.x;
          f.z = p.z;
          budget -= d;
          f.route.shift();
        } else {
          f.x += (dx / d) * budget;
          f.z += (dz / d) * budget;
          budget = 0;
        }
        walking = true;
      }
      if (!f.route.length && f.leaving) gone.push(f.id);
      // A subtle stride lift while walking; minimal grounded breath while standing.
      const bob = walking ? Math.abs(Math.sin(now * 5.2 + f.phase)) * 0.04
        : Math.sin(now * 1.4 + f.phase) * 0.012;
      const isF = f.look.sex === 'f';
      const b = isF ? this.buckets.f : this.buckets.m;
      const kIdx = isF ? idxF++ : idxM++;
      const s = f.look.scale;
      this.tmpS.set(s, s, s);
      Quaternion.RotationYawPitchRollToRef(f.yaw, 0, 0, this.tmpQ);
      this.tmpP.set(f.x, this.groundAt(f.x, f.z) + this.lift + bob, f.z);
      Matrix.ComposeToRef(this.tmpS, this.tmpQ, this.tmpP, this.tmpM);
      this.tmpM.copyToArray(b.mats as unknown as number[], kIdx * 16);
      if (dirtyCols) {
        const l = f.look;
        const lum = l.cloth.r * 0.2126 + l.cloth.g * 0.7152 + l.cloth.b * 0.0722;
        const k = Math.min(1, Math.max(0, l.unknown)) * 0.9;
        b.cols[kIdx * 4] = l.cloth.r + (lum - l.cloth.r) * k;
        b.cols[kIdx * 4 + 1] = l.cloth.g + (lum - l.cloth.g) * k;
        b.cols[kIdx * 4 + 2] = l.cloth.b + (lum - l.cloth.b) * k;
        b.cols[kIdx * 4 + 3] = 1 + (0.74 - 1) * Math.min(1, Math.max(0, l.unknown));
      }
    }
    for (const [b, count] of [[this.buckets.m, idxM], [this.buckets.f, idxF]] as const) {
      b.mesh.thinInstanceCount = count;
      if (count > 0) {
        b.mesh.thinInstanceBufferUpdated('matrix');
        if (dirtyCols) b.mesh.thinInstanceBufferUpdated('color');
        if (!b.mesh.isEnabled()) b.mesh.setEnabled(true);
      } else if (b.mesh.isEnabled()) {
        b.mesh.setEnabled(false);
      }
    }
    this.colsDirty = false;
    for (const id of gone) this.remove(id);
  }

  private unhook(): void {
    if (this.obs) this.scene.onBeforeRenderObservable.remove(this.obs);
    this.obs = null;
    atmosphereOf(this.scene)?.unbind(this.mat);
  }

  dispose(): void {
    this.unhook();
    this.clear();
    this.buckets.m.mesh.dispose();
    this.buckets.f.mesh.dispose();
    this.mat.dispose();
  }
}

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}
