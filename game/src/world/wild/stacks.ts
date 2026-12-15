import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Mesh, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { MaterialPluginBase, ShaderLanguage, VertexData } from '@babylonjs/core';
import { Mesh as BMesh } from '@babylonjs/core';
import { NAT_NOISE_GLSL } from '../../render/natureGlsl';
import { frontWinding } from '../../render/settlementMeshes';
import type { WildRock } from './layout';
import { hash2, rngOf, smooth01 } from './layout';
import type { SprayEmitter } from './spray';
import type { WildTerrain } from './terrain';
import { fbm2 } from './terrain';

/**
 * SEA STACKS — what is left of a headland when the sea has had it for ten
 * thousand years: never a drum. Each stack is a column of the stone's beds,
 *
 *   - TAPERING and LEANING, its axis wandering as it climbs (a broken
 *     buttress, not a turned post), its plan lobed and cut by a cleft or two;
 *   - BEDDED unevenly: every bed has its own thickness and its own reach (some
 *     stand proud as ledges, some are recessed), dipping across the stack;
 *   - UNDERCUT at the waterline: a notch the waves have gnawed, deepest on
 *     the side the sea comes from, the foot flaring into its own apron of
 *     fallen stone below the surface;
 *   - with a RAGGED crown: the top slopes and breaks (it is the old cliff-top
 *     tilted), a turf cap rolling over the lip on the big ones, with the earth
 *     showing under it, the guano band pale below;
 *   - with BROKEN STUMPS beside it (one to three, the stacks that already fell);
 *   - and now and then an ARCH: the sea has cut clean through, two legs under
 *     one mass — the stack with a hole in it.
 *
 * All of a place's stacks are ONE mesh on their own rock material (`stackMaterial`),
 * the guano one more on the settlement kit's detail material. Their vertex
 * colours are the rock shader's masks (R wet, G turf, B earth).
 */

type V3 = [number, number, number];

function windTri(pos: number[], idx: number[], a: number, b: number, c: number, out: V3): void {
  const w = frontWinding();
  const ux = pos[b * 3] - pos[a * 3];
  const uy = pos[b * 3 + 1] - pos[a * 3 + 1];
  const uz = pos[b * 3 + 2] - pos[a * 3 + 2];
  const vx = pos[c * 3] - pos[a * 3];
  const vy = pos[c * 3 + 1] - pos[a * 3 + 1];
  const vz = pos[c * 3 + 2] - pos[a * 3 + 2];
  const nx = uy * vz - uz * vy;
  const ny = uz * vx - ux * vz;
  const nz = ux * vy - uy * vx;
  if ((nx * out[0] + ny * out[1] + nz * out[2]) * w >= 0) idx.push(a, b, c);
  else idx.push(a, c, b);
}

/** One column of stone (a stack, a stump, an arch's leg or its upper mass). */
interface Column {
  x: number;
  z: number;
  /** Mean radius at the foot, metres. */
  r: number;
  /** Plan elongation: radius × a along `axis`, × b across it. */
  a: number;
  b: number;
  axis: number;
  /** The column runs from yBot to its crown (yTop, before the ragged break). */
  yBot: number;
  yTop: number;
  /** The level the taper and lean are measured from (the sea). */
  base: number;
  /** 0..1: how far the top narrows (0.5 = half the foot's girth). */
  taper: number;
  /** The lean: the crown's offset from the foot, metres (x, z). */
  lean: [number, number];
  /** How ragged the crown: the drop across it, metres. */
  crownDrop: number;
  /** A turf cap on top (the big ones), else bare broken stone. */
  turf: boolean;
  /** A soffit closing the column's foot (an arch's upper mass). */
  soffit: boolean;
  seed: number;
  /** Angle (radians) the sea comes from: the notch is deepest there. */
  seaFrom: number;
}

interface Sink {
  pos: number[];
  col: number[];
  idx: number[];
  /** Guano: pale streaks a hand proud of the stone under a turf cap. */
  gpos: number[];
  gcol: number[];
  gidx: number[];
}

/** Angle difference wrapped to [-π, π]. */
const angDiff = (a: number, b: number): number => {
  let d = (a - b) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d < -Math.PI) d += Math.PI * 2;
  return d;
};

function buildColumn(c: Column, sea: number | null, out: Sink): void {
  const sd = (c.seed * 7.13) % 50;
  const H = Math.max(1, c.yTop - c.base);
  const SEG = Math.max(20, Math.min(56, Math.round(c.r * Math.max(c.a, c.b) * 5.5)));
  const ROW = 0.55;
  // the crown: a sloping, broken top (the old land surface tilted as the stack settled)
  const tiltDir = sd * 1.7;
  const crownAt = (a: number): number => {
    const tilt = Math.cos(a - tiltDir) * c.crownDrop * 0.5;
    const brk = (fbm2(Math.cos(a) * 1.6 + sd, Math.sin(a) * 1.6 - sd, 141, 3) - 0.5) * c.crownDrop * 0.9;
    return c.yTop - c.crownDrop * 0.3 + tilt + brk;
  };
  // clefts: one or two vertical gullies down the faces, where a joint has been worked open
  const clefts: { a: number; w: number; k: number }[] = [];
  const nCleft = c.r > 2.5 ? 1 + (hash2(c.seed, 3, 151) < 0.5 ? 1 : 0) : 0;
  for (let i = 0; i < nCleft; i++) clefts.push({ a: hash2(c.seed, i, 153) * Math.PI * 2, w: 0.16 + 0.12 * hash2(c.seed, i, 155), k: 0.1 + 0.12 * hash2(c.seed, i, 157) });
  // the beds: each its own thickness and reach (proud ledge or recessed), dipping across the stack
  const dipDir = sd * 0.9 + 1.1;
  const dip = 0.08 + 0.1 * hash2(c.seed, 5, 159);
  const bedOf = (y: number, a: number, rr: number): { id: number; f: number } => {
    const yy = y + Math.cos(a - dipDir) * rr * dip + (fbm2(Math.cos(a) * 0.9 + sd, y * 0.05, 161, 2) - 0.5) * 0.9;
    // uneven thicknesses: a monotonic warp of the bed coordinate
    const s0 = yy / 1.9;
    const s = s0 + 0.32 * Math.sin(s0 * 1.37 + sd) + 0.16 * Math.sin(s0 * 3.3 + 1.0);
    return { id: Math.floor(s), f: s - Math.floor(s) };
  };
  const centre = (y: number): [number, number] => {
    const t = Math.max(0, (y - c.base) / H);
    const k = Math.pow(t, 1.4);
    const wx = (fbm2(t * 2.2 + sd, 0.5, 163, 2) - 0.5) * c.r * 0.35 * t;
    const wz = (fbm2(0.5, t * 2.2 - sd, 165, 2) - 0.5) * c.r * 0.35 * t;
    return [c.x + c.lean[0] * k + wx, c.z + c.lean[1] * k + wz];
  };
  const rad = (a: number, y: number): number => {
    const t = Math.min(1, Math.max(0, (y - c.base) / H));
    // the taper: a waist low down, narrowing to the crown
    let prof = 1 - c.taper * Math.pow(t, 1.15) + 0.06 * Math.sin(t * Math.PI * 1.3);
    // below the sea the foot flares into its own apron of fallen stone
    if (sea !== null && y < sea - 0.4) prof *= 1 + 0.32 * Math.min(1, (sea - 0.4 - y) / 2.5);
    // the plan: an ellipse, lobed by noise that wanders with height
    const ea = a - c.axis;
    const ell = 1 / Math.sqrt((Math.cos(ea) / c.a) ** 2 + (Math.sin(ea) / c.b) ** 2);
    const n1 = fbm2(Math.cos(a) * 1.25 + sd + y * 0.035, Math.sin(a) * 1.25 + y * 0.055, 167, 3);
    const lobe = 0.18 * Math.cos(2 * a + sd + y * 0.04) + 0.12 * Math.cos(3 * a + sd * 1.7 - y * 0.06) + 0.06 * Math.cos(5 * a + sd * 0.3 + y * 0.1);
    let rr = c.r * prof * ell * (0.72 + 0.5 * n1 + lobe);
    // the beds: a proud ledge or a recess per bed, the lower part of each bed weathered back
    const bed = bedOf(y, a, rr);
    const reach = (hash2(bed.id, c.seed, 171) - 0.42) * 0.55 * Math.min(1.4, c.r / 4);
    const lip = smooth01(0.0, 0.25, bed.f) * (1 - smooth01(0.82, 1.0, bed.f) * 0.6);
    rr += reach * (0.4 + 0.6 * lip) - (1 - smooth01(0.0, 0.18, bed.f)) * 0.22;
    // the clefts
    for (const cl of clefts) {
      const d = angDiff(a, cl.a);
      rr *= 1 - cl.k * Math.exp(-((d / cl.w) ** 2)) * smooth01(c.base - 1, c.base + 2, y);
    }
    // the notch the waves have cut, deepest toward the sea, ragged along the face
    if (sea !== null) {
      const facing = 0.55 + 0.45 * Math.cos(angDiff(a, c.seaFrom));
      const nz = 0.75 + 0.5 * fbm2(Math.cos(a) * 2.4 + sd, Math.sin(a) * 2.4, 173, 2);
      const notch = Math.exp(-((y - (sea + 1.1)) ** 2) / (2 * 0.85 * 0.85)) * 0.3 * facing * nz;
      rr *= 1 - notch;
    }
    // small relief at the metre scale (smooth: a per-vertex jitter shaded as a grid of blocks)
    rr += (fbm2(Math.cos(a) * 6 + sd, y * 0.45 + Math.sin(a) * 6, 185, 2) - 0.5) * 0.35 * Math.min(1, c.r / 3);
    return Math.max(0.35, rr);
  };
  const turfDepth = (a: number): number => (c.turf ? 0.35 + 1.1 * fbm2(Math.cos(a) * 2.1 + sd, Math.sin(a) * 2.1, 175, 2) : 0);
  const mask = (y: number, a: number, top: number): [number, number, number] => {
    const wet = sea !== null ? 1 - smooth01(sea + 0.3, sea + 1.9, y) : 0;
    if (!c.turf) return [wet, 0, smooth01(top - 0.35, top, y) * 0.35];
    const td = turfDepth(a);
    const turf = smooth01(top - td * 0.55, top - td * 0.2, y);
    const earth = smooth01(top - td - 0.5, top - td * 0.55, y);
    return [wet, turf, earth];
  };

  const { pos, col, idx } = out;
  const base0 = pos.length / 3;
  const tops: number[] = [];
  for (let s = 0; s < SEG; s++) tops.push(crownAt((s / SEG) * Math.PI * 2));
  const maxTop = Math.max(...tops);
  const rows = Math.max(4, Math.ceil((maxTop - c.yBot) / ROW));
  const vy: number[] = [];
  for (let j = 0; j <= rows; j++) {
    const v = j / rows;
    for (let s = 0; s < SEG; s++) {
      const a = (s / SEG) * Math.PI * 2;
      const y = c.yBot + (tops[s] - c.yBot) * v;
      const rr = rad(a, y);
      const [cx, cz] = centre(y);
      pos.push(cx + Math.cos(a) * rr, y, cz + Math.sin(a) * rr);
      const [w, g, e] = mask(y, a, tops[s]);
      col.push(w, g, e, 1);
      vy.push(y);
    }
  }
  for (let j = 0; j < rows; j++) {
    for (let s = 0; s < SEG; s++) {
      const s1 = (s + 1) % SEG;
      const a = base0 + j * SEG + s;
      const b = base0 + j * SEG + s1;
      const cc = base0 + (j + 1) * SEG + s1;
      const d = base0 + (j + 1) * SEG + s;
      const am = ((s + 0.5) / SEG) * Math.PI * 2;
      const o: V3 = [Math.cos(am), 0, Math.sin(am)];
      windTri(pos, idx, a, b, cc, o);
      windTri(pos, idx, a, cc, d, o);
    }
  }
  // the crown: a lip of turf rolling over the edge, then a lumpy cap (or bare broken stone)
  const top0 = base0 + rows * SEG;
  const rings = [1.04, 0.72, 0.4];
  let prev = top0;
  const [tcx, tcz] = centre(maxTop);
  let meanTop = 0;
  for (const t of tops) meanTop += t / SEG;
  for (let k = 0; k < rings.length; k++) {
    const ring = pos.length / 3;
    for (let s = 0; s < SEG; s++) {
      const a = (s / SEG) * Math.PI * 2;
      const lift = c.turf ? (k === 0 ? 0.22 : 0.28 + 0.35 * fbm2(Math.cos(a) * 2 + sd + k, Math.sin(a) * 2, 177, 2)) : 0.05 * k;
      // inner rings blend from the broken rim toward the crown's mean (the cap is a surface, not a cone)
      const ky = k === 0 ? tops[s] : tops[s] * (1 - k * 0.3) + meanTop * k * 0.3;
      pos.push(tcx + (pos[(top0 + s) * 3] - tcx) * rings[k], ky + lift, tcz + (pos[(top0 + s) * 3 + 2] - tcz) * rings[k]);
      col.push(0, c.turf ? 1 : 0, c.turf ? 0 : 0.3, 1);
    }
    for (let s = 0; s < SEG; s++) {
      const s1 = (s + 1) % SEG;
      windTri(pos, idx, prev + s, prev + s1, ring + s1, [0, 1, 0]);
      windTri(pos, idx, prev + s, ring + s1, ring + s, [0, 1, 0]);
    }
    prev = ring;
  }
  const mid = pos.length / 3;
  pos.push(tcx, meanTop + (c.turf ? 0.55 : 0.1), tcz);
  col.push(0, c.turf ? 1 : 0, c.turf ? 0 : 0.3, 1);
  for (let s = 0; s < SEG; s++) windTri(pos, idx, prev + s, prev + ((s + 1) % SEG), mid, [0, 1, 0]);

  // an arch's upper mass: close its foot with a soffit vaulting up into it
  if (c.soffit) {
    let sPrev = base0;
    const [bcx, bcz] = centre(c.yBot);
    for (const [k, up] of [[0.72, 1.3], [0.4, 2.3]] as [number, number][]) {
      const ring = pos.length / 3;
      for (let s = 0; s < SEG; s++) {
        const px = pos[(base0 + s) * 3];
        const pz = pos[(base0 + s) * 3 + 2];
        pos.push(bcx + (px - bcx) * k, c.yBot + up, bcz + (pz - bcz) * k);
        col.push(sea !== null && c.yBot < sea + 3 ? 0.6 : 0.2, 0, 0, 1);
      }
      for (let s = 0; s < SEG; s++) {
        const s1 = (s + 1) % SEG;
        windTri(pos, idx, sPrev + s, sPrev + s1, ring + s1, [0, -1, 0]);
        windTri(pos, idx, sPrev + s, ring + s1, ring + s, [0, -1, 0]);
      }
      sPrev = ring;
    }
    const m2 = pos.length / 3;
    pos.push(bcx, c.yBot + 2.8, bcz);
    col.push(0.2, 0, 0, 1);
    for (let s = 0; s < SEG; s++) windTri(pos, idx, sPrev + s, sPrev + ((s + 1) % SEG), m2, [0, -1, 0]);
  }

  // guano: under a turf cap on a tall column, in streaks running down from the ledges
  if (c.turf && H >= 8) {
    const { gpos, gcol, gidx } = out;
    for (let j = 0; j < rows; j++) {
      for (let s = 0; s < SEG; s++) {
        const y0 = vy[j * SEG + s];
        const y1 = vy[(j + 1) * SEG + s];
        const top = tops[s];
        const lo = top - Math.min(8, H * 0.5);
        const hi = top - turfDepth((s / SEG) * Math.PI * 2) - 0.4;
        if (y1 < lo || y0 > hi) continue;
        const a0 = (s / SEG) * Math.PI * 2;
        const streak = fbm2(Math.cos(a0) * 5 + sd, Math.sin(a0) * 5 - sd, 179, 2);
        const k = (y0 - lo) / Math.max(0.1, hi - lo);
        if (streak + k * 0.35 < 0.64) continue;
        const s1 = (s + 1) % SEG;
        const b = gpos.length / 3;
        for (const [jj, ss] of [[j, s], [j, s1], [j + 1, s1], [j + 1, s]] as [number, number][]) {
          const vi = base0 + jj * SEG + ss;
          const px = pos[vi * 3];
          const py = pos[vi * 3 + 1];
          const pz = pos[vi * 3 + 2];
          const [cx, cz] = centre(py);
          const dx = px - cx;
          const dz = pz - cz;
          const l = Math.hypot(dx, dz) || 1;
          gpos.push(px + (dx / l) * 0.07, py, pz + (dz / l) * 0.07);
          const t = 0.8 + 0.14 * fbm2(px * 0.7, py * 0.8, 181, 2);
          gcol.push(t, t * 0.985, t * 0.92, 1);
        }
        const am = ((s + 0.5) / SEG) * Math.PI * 2;
        const o: V3 = [Math.cos(am), 0, Math.sin(am)];
        windTri(gpos, gidx, b, b + 1, b + 2, o);
        windTri(gpos, gidx, b, b + 2, b + 3, o);
      }
    }
  }
}

/** The angle (radians, atan2 of z, x) the sea comes FROM toward a point: the layout's bearing, else downhill. */
export function seaFromAngle(waterBearing: number | null | undefined, terrain: WildTerrain, x: number, z: number): number {
  if (waterBearing !== null && waterBearing !== undefined && Number.isFinite(waterBearing)) {
    const b = (waterBearing * Math.PI) / 180;
    return Math.atan2(-Math.cos(b), Math.sin(b));
  }
  const e = 10;
  const gx = terrain.heightAt(x + e, z) - terrain.heightAt(x - e, z);
  const gz = terrain.heightAt(x, z + e) - terrain.heightAt(x, z - e);
  return Math.atan2(-gz, -gx);
}

export interface WildStacks {
  body: Mesh | null;
  guano: Mesh | null;
  /** Where the sea breaks on them (their seaward faces). */
  spray: SprayEmitter[];
  /** The stones standing in the sea (the surf's rock distance), stumps included. */
  foot: { x: number; z: number; r: number }[];
}

/**
 * Every sea stack of the layout, as one mesh: the stack itself (an arch now
 * and then), with its broken stumps about it.
 */
export function buildStacks(scene: Scene, stacks: WildRock[], sea: number | null, terrain: WildTerrain, waterBearing: number | null | undefined): WildStacks {
  const sink: Sink = { pos: [], col: [], idx: [], gpos: [], gcol: [], gidx: [] };
  const spray: SprayEmitter[] = [];
  const foot: { x: number; z: number; r: number }[] = [];
  // the biggest stack of a place is the likeliest arch
  let biggest = -1;
  stacks.forEach((s, i) => {
    if (biggest < 0 || s.r * s.h > stacks[biggest].r * stacks[biggest].h) biggest = i;
  });
  stacks.forEach((rk, i) => {
    const seed = 4001 + i * 97 + Math.round(Math.abs(rk.x) * 3 + Math.abs(rk.z) * 7);
    const r = rngOf(seed);
    const base = sea ?? terrain.heightAt(rk.x, rk.z);
    const H = Math.max(4, rk.h);
    let yBot = base;
    for (let k = 0; k < 8; k++) {
      const a = (k / 8) * Math.PI * 2;
      yBot = Math.min(yBot, terrain.heightAt(rk.x + Math.cos(a) * rk.r * 1.3, rk.z + Math.sin(a) * rk.r * 1.3));
    }
    yBot -= 1.5;
    const seaFrom = seaFromAngle(waterBearing, terrain, rk.x, rk.z);
    // it leans away from the sea's side a little, or along the coast
    const leanA = seaFrom + Math.PI + (r() - 0.5) * 1.6;
    const leanM = rk.r * (0.2 + 0.35 * r());
    const lean: [number, number] = [Math.cos(leanA) * leanM, Math.sin(leanA) * leanM];
    const axis = r() * Math.PI;
    const archAxis = seaFrom + Math.PI / 2 + (r() - 0.5) * 0.5;
    const arch = rk.r >= 5 && H >= 12 && (i === biggest ? hash2(seed, 1, 191) < 0.55 : hash2(seed, 1, 191) < 0.25);
    if (arch) {
      // two legs under one mass: the sea runs through between them
      const span = rk.r * 0.92;
      const legR = rk.r * 0.52;
      const yArch = base + Math.max(4.5, Math.min(H * 0.45, 10));
      const ux = Math.cos(archAxis);
      const uz = Math.sin(archAxis);
      for (const sgn of [-1, 1]) {
        buildColumn(
          {
            x: rk.x + ux * span * sgn,
            z: rk.z + uz * span * sgn,
            r: legR,
            a: 1.1,
            b: 0.85,
            axis: archAxis,
            yBot,
            yTop: yArch + 3,
            base,
            taper: 0.32,
            // the legs lean in toward each other: the opening closes to a round head
            lean: [lean[0] * 0.3 - ux * sgn * span * 0.32, lean[1] * 0.3 - uz * sgn * span * 0.32],
            crownDrop: 0.3,
            turf: false,
            soffit: false,
            seed: seed + (sgn > 0 ? 11 : 23),
            seaFrom,
          },
          sea,
          sink,
        );
        foot.push({ x: rk.x + ux * span * sgn, z: rk.z + uz * span * sgn, r: legR });
      }
      buildColumn(
        { x: rk.x + lean[0] * 0.3, z: rk.z + lean[1] * 0.3, r: rk.r * 0.8, a: 1.5, b: 0.8, axis: archAxis, yBot: yArch + 0.6, yTop: base + H, base: yArch - 2, taper: 0.32, lean: [lean[0] * 0.7, lean[1] * 0.7], crownDrop: Math.min(4.5, H * 0.16), turf: true, soffit: true, seed, seaFrom },
        sea,
        sink,
      );
    } else {
      buildColumn(
        { x: rk.x, z: rk.z, r: rk.r * 1.12, a: 1 + r() * 0.35, b: 0.8 + r() * 0.15, axis, yBot, yTop: base + H, base, taper: 0.3 + r() * 0.18, lean, crownDrop: Math.min(4, H * (0.08 + 0.08 * r())), turf: H >= 7, soffit: false, seed, seaFrom },
        sea,
        sink,
      );
      foot.push({ x: rk.x, z: rk.z, r: rk.r });
    }
    // the stumps: the ones that fell before it, broken off low, on the sea's side or along the line
    const nStump = 1 + Math.floor(r() * (rk.r > 5 ? 3 : 2));
    for (let k = 0; k < nStump; k++) {
      const a = seaFrom + (r() - 0.5) * 2.4;
      const d = rk.r * (1.5 + r() * 1.4);
      const sr = Math.max(0.9, rk.r * (0.18 + r() * 0.28));
      const sh = Math.min(H * 0.45, 1.2 + r() * r() * 7);
      const sx = rk.x + Math.cos(a) * d;
      const sz = rk.z + Math.sin(a) * d;
      let sb = base;
      for (let q = 0; q < 6; q++) {
        const qa = (q / 6) * Math.PI * 2;
        sb = Math.min(sb, terrain.heightAt(sx + Math.cos(qa) * sr * 1.3, sz + Math.sin(qa) * sr * 1.3));
      }
      buildColumn(
        { x: sx, z: sz, r: sr, a: 1 + r() * 0.4, b: 0.75 + r() * 0.2, axis: r() * Math.PI, yBot: sb - 1.2, yTop: base + sh, base, taper: 0.25 + r() * 0.25, lean: [(r() - 0.5) * sr * 0.6, (r() - 0.5) * sr * 0.6], crownDrop: Math.min(sh * 0.7, 0.6 + r() * 1.8), turf: false, soffit: false, seed: seed + 301 + k * 13, seaFrom },
        sea,
        sink,
      );
      foot.push({ x: sx, z: sz, r: sr });
      if (sea !== null && r() < 0.5) spray.push({ x: sx + Math.cos(seaFrom) * sr, z: sz + Math.sin(seaFrom) * sr, y: sea, r: sr * 1.5, weight: 0.5 });
    }
    // the sea breaks on its seaward face (two or three places), never round its lee
    if (sea !== null) {
      const k = 2 + (rk.r > 6 ? 1 : 0);
      for (let q = 0; q < k; q++) {
        const a = seaFrom + (q - (k - 1) / 2) * 0.75 + (r() - 0.5) * 0.3;
        spray.push({ x: rk.x + Math.cos(a) * rk.r * 1.0, z: rk.z + Math.sin(a) * rk.r * 1.0, y: sea, r: rk.r, weight: 1 });
      }
    }
  });
  const meshOf = (name: string, pos: number[], idx: number[], col: number[], rockMask: boolean): Mesh | null => {
    if (!idx.length) return null;
    const nrm: number[] = new Array(pos.length).fill(0);
    VertexData.ComputeNormals(pos, idx, nrm);
    const m = new BMesh(name, scene);
    const vd = new VertexData();
    vd.positions = pos;
    vd.normals = nrm;
    vd.colors = col;
    vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
    vd.applyToMesh(m);
    m.isPickable = false;
    m.receiveShadows = true;
    if (rockMask) m.metadata = { ...(m.metadata ?? {}), rockMask: true };
    return m;
  };
  return {
    body: meshOf('wild:rock:stacks', sink.pos, sink.idx, sink.col, true),
    guano: meshOf('wild:rock:guano', sink.gpos, sink.gidx, sink.gcol, false),
    spray,
    foot,
  };
}

/**
 * STONE AT THE SCALE OF A STACK. The rock shader's tile repeats every 4.5 m
 * and its beds are regular — on a cliff face that reads as stone, on a
 * free-standing column 20 m tall it reads as a stack of drums with wallpaper.
 * This plugin, added after the rock surface on the stacks' own material,
 * breaks it at the stack's scale: broad mottling (weathered and fresh stone),
 * dark vertical rain-and-weed streaks running down from the ledges, and the
 * waterline's black band of weed and wet. GLSL (the rock material is
 * forceGLSL; Babylon converts it for WebGPU).
 */
export class StackBreakupPlugin extends MaterialPluginBase {
  constructor(material: Material) {
    super(material, 'StackBreakup', 240, { STACKBREAKUP: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'StackBreakupPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['STACKBREAKUP'] = true;
  }
  override bindForSubMesh(_ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {}
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: NAT_NOISE_GLSL,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  vec3 Pb = vPositionW;
  vec3 Nb = normalize(vNormalW);
  float sideB = 1.0 - smoothstep(0.55, 0.85, abs(Nb.y));
  // along the face: its own horizontal tangent, so streaks run straight down every face
  vec2 tB = normalize(vec2(-Nb.z, Nb.x) + vec2(1e-4, 0.0));
  float alongB = dot(Pb.xz, tB);
  // broad mottling: weathered sheets and fresh scars, at the stack's own scale
  float mot = natNoise(vec2(alongB * 0.07, Pb.y * 0.05) + 5.3) * 0.65 + natNoise(Pb.xz * 0.19 + Pb.y * 0.11) * 0.35;
  // streaks: rain and weed run down from every ledge
  float stk = natNoise(vec2(alongB * 0.32, Pb.y * 0.022 + 2.0)) * 0.75 + natNoise(vec2(alongB * 0.9, Pb.y * 0.06)) * 0.25;
  float streak = smoothstep(0.56, 0.82, stk) * sideB;
  baseColor.rgb *= (0.74 + 0.42 * mot) * (1.0 - 0.2 * streak);
  // iron and lichen tones in patches, so the pale stone is never one flat grey
  float warm = smoothstep(0.55, 0.85, natNoise(vec2(alongB * 0.05, Pb.y * 0.08) + 9.1));
  baseColor.rgb = mix(baseColor.rgb, baseColor.rgb * vec3(1.02, 0.92, 0.78), warm * 0.45 * sideB);
}`,
    };
  }
}
