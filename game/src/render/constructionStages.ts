import { WX, archAlpha } from './archSurface';
import { WALL, WALL_TINTS } from './settlementKit';
import type { LayoutBuilding, PalisadeRun } from '../net/BackendAPI';

/**
 * STAGED CONSTRUCTION & HONEST RUINS (Epic 1: Living Construction & Honest Town Plots).
 * Thin-instanced geometry strictly on the existing settlement kit (`body` + `trim` on `kit.wallMat`).
 */
export type V3 = [number, number, number];
export type RGB = readonly [number, number, number];
export type BuildStage = 0 | 1 | 2 | 3;
export interface StageFrame { readonly ex: V3; readonly ez: V3; at(lx: number, lz: number): [number, number]; dir(lx: number, ly: number, lz: number): V3; }
export interface StageBuckets {
  pushBody(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void;
  putTrim(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void;
}

const UP: V3 = [0, 1, 0];
const C = {
  fresh: [0.54, 0.42, 0.28] as RGB, scaff: [0.47, 0.37, 0.25] as RGB, plank: [0.58, 0.47, 0.32] as RGB,
  old: [0.35, 0.32, 0.29] as RGB, earth: [0.39, 0.32, 0.24] as RGB, string: [0.72, 0.67, 0.56] as RGB,
  burnt: [0.14, 0.12, 0.11] as RGB, char: [0.09, 0.08, 0.08] as RGB, ash: [0.35, 0.33, 0.31] as RGB, soot: [0.27, 0.23, 0.2] as RGB,
};

export const clampStage = (v: number | undefined | null): BuildStage => Math.max(0, Math.min(3, Math.floor(v ?? 0))) as BuildStage;
const h01 = (a: number, b: number): number => { const n = Math.sin(a * 12.9898 + b * 78.233) * 43758.5453; return n - Math.floor(n); };
const mul = (c: RGB, k: number): RGB => [c[0] * k, c[1] * k, c[2] * k];
const colOf = (t: RGB, layer: number, wx: number = WX.NONE): number[] => [t[0], t[1], t[2], archAlpha(layer, wx)];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a: V3): V3 => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const boxIn = (put: StageBuckets['putTrim'], f: StageFrame, lx: number, y: number, lz: number, sx: number, sy: number, sz: number, col: readonly number[]): void => {
  const [wx, wz] = f.at(lx, lz);
  put(f.ex, UP, sx, sy, sz, [wx, y, wz], col);
};
const beamW = (b: StageBuckets, a: V3, c: V3, w: number, t: number, col: readonly number[]): void => {
  const d: V3 = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
  const len = Math.hypot(d[0], d[1], d[2]);
  if (len < 0.05) return;
  const ay: V3 = [d[0] / len, d[1] / len, d[2] / len];
  const ax = norm(cross(Math.abs(ay[1]) > 0.9 ? [1, 0, 0] : UP, ay));
  b.putTrim(ax, ay, w, len, t, [(a[0] + c[0]) / 2, (a[1] + c[1]) / 2, (a[2] + c[2]) / 2], col);
};
const beamL = (b: StageBuckets, f: StageFrame, a: V3, c: V3, w: number, t: number, col: readonly number[]): void => {
  const [[ax, az], [cx, cz]] = [f.at(a[0], a[2]), f.at(c[0], c[2])];
  beamW(b, [ax, a[1], az], [cx, c[1], cz], w, t, col);
};

function putScaffold(
  b: StageBuckets, f: StageFrame, g: number, len: number, off: number, side: number,
  alongX: boolean, h: number, tiers: number, abandoned: boolean, seed: number,
): void {
  const poleC = colOf(abandoned ? C.old : C.scaff, WALL.BOARD);
  const plankC = colOf(abandoned ? mul(C.old, 0.92) : C.plank, WALL.BOARD);
  const [n, span] = [Math.max(2, Math.round(len / 2.6) + 1), len - 0.3];
  const loc = (u: number, v: number): [number, number] => (alongX ? [u, side * v] : [side * v, u]);
  for (let i = 0; i < n; i++) {
    const [lx, lz] = loc((i / (n - 1) - 0.5) * span, off);
    const sh = h * (0.94 + h01(seed + i, side) * 0.12);
    boxIn(b.putTrim, f, lx, g + sh / 2, lz, 0.11, sh, 0.11, poleC);
  }
  for (let t = 0; t < tiers; t++) {
    const y = g + 1.55 + t * 1.45;
    if (y > g + h - 0.35) break;
    const [lx, lz] = loc(0, off);
    boxIn(b.putTrim, f, lx, y, lz, alongX ? span + 0.3 : 0.09, 0.09, alongX ? 0.09 : span + 0.3, poleC);
    for (let i = 0; i < n; i++) {
      const [px, pz] = loc((i / (n - 1) - 0.5) * span, off - 0.42);
      boxIn(b.putTrim, f, px, y - 0.04, pz, alongX ? 0.1 : 0.95, 0.09, alongX ? 0.95 : 0.1, poleC);
    }
    if (abandoned && h01(seed + t * 7, side) < 0.45) continue;
    const [wx, wz] = loc(0, off - 0.34);
    boxIn(b.putTrim, f, wx, y + 0.06, wz, alongX ? span + 0.1 : 0.52, 0.06, alongX ? 0.52 : span + 0.1, plankC);
  }
}

/** Fallen ruin: tumbled rubble stone footing walls + weathered collapsed timbers (no roof/windows/door). */
export function buildFallenPlot(b: StageBuckets, f: StageFrame, ground: number, W: number, L: number, idx: number): void {
  const stone = mul(WALL_TINTS[WALL.RUBBLE][idx % 4], 0.78);
  const [stoneC, stoneD, timberC] = [colOf(stone, WALL.RUBBLE), colOf(mul(stone, 0.84), WALL.ROUGH), colOf(C.old, WALL.BOARD)];
  boxIn(b.pushBody, f, 0, ground + 0.11, 0, W * 0.94, 0.24, L * 0.94, stoneD);
  const [hw, hl] = [W / 2 - 0.22, L / 2 - 0.22];
  for (const [len, alongX, sign, k0] of [[W, true, 1, 1], [W, true, -1, 2], [L, false, 1, 3], [L, false, -1, 4]] as const) {
    const n = Math.max(2, Math.floor(len / 2.0));
    for (let i = 0; i < n; i++) {
      const r = h01(idx * 3.1 + k0, i * 5.7);
      if (r < 0.22) continue;
      const [u, sl, sh] = [((i + 0.5) / n - 0.5) * (len - 0.45), (len / n) * (0.72 + r * 0.22), 0.42 + h01(idx + i, k0 * 2.3) * 0.88];
      boxIn(b.putTrim, f, alongX ? u : sign * hw, ground + sh / 2, alongX ? sign * hl : u, alongX ? sl : 0.42, sh, alongX ? 0.42 : sl, i % 2 ? stoneC : stoneD);
    }
  }
  for (let i = 0; i < 6; i++) {
    const s = 0.35 + h01(idx, i * 9.1) * 0.45;
    boxIn(b.putTrim, f, (h01(idx + i * 2.1, 11) - 0.5) * W * 0.8, ground + 0.22 + s * 0.25, (h01(idx + i * 3.7, 17) - 0.5) * L * 0.8, s * 1.2, s * 0.55, s, stoneD);
  }
  for (let i = 0; i < 4; i++) {
    const [t0, t1] = [(h01(idx * 2 + i, 23) - 0.5) * W * 0.7, (h01(idx * 5 + i, 29) - 0.5) * L * 0.7];
    const [dx, dz] = [(h01(idx + i, 31) - 0.5) * Math.min(W, L) * 0.65, (h01(idx + i, 37) - 0.5) * Math.min(W, L) * 0.65];
    beamL(b, f, [t0, ground + 0.28, t1], [t0 + dx, ground + 0.55 + h01(i, idx) * 0.45, t1 + dz], 0.16, 0.14, timberC);
  }
}

/** Burnt shell: charred blackened sills/posts, soot chimney stub, ash/char mound (zero lit windows/door). */
export function buildBurntPlot(b: StageBuckets, f: StageFrame, ground: number, W: number, L: number, idx: number): void {
  const [charC, ashC, woodC, sootC] = [colOf(C.char, WALL.ROUGH), colOf(C.ash, WALL.ROUGH), colOf(C.burnt, WALL.BOARD), colOf(C.soot, WALL.RUBBLE)];
  boxIn(b.pushBody, f, 0, ground + 0.1, 0, W * 0.94, 0.22, L * 0.94, charC);
  const [hw, hl] = [W / 2 - 0.18, L / 2 - 0.18];
  for (const s of [-1, 1]) {
    boxIn(b.putTrim, f, 0, ground + 0.26, s * hl, W * 0.92, 0.18, 0.22, woodC);
    boxIn(b.putTrim, f, s * hw, ground + 0.26, 0, 0.22, 0.18, L * 0.92, woodC);
    for (const u of [-1, 1]) {
      const ph = 0.65 + h01(idx + s * 3, u * 7) * 1.1;
      boxIn(b.putTrim, f, u * hw, ground + ph / 2, s * hl, 0.2, ph, 0.2, woodC);
    }
  }
  const [alongX, end, chH] = [W >= L, h01(idx * 1.7, 4.3) < 0.5 ? -1 : 1, 2.3 + h01(idx, 8.9) * 0.85];
  const [cx, cz] = alongX ? [end * Math.max(0.4, hw - 0.5), 0] : [0, end * Math.max(0.4, hl - 0.5)];
  boxIn(b.putTrim, f, cx, ground + chH / 2, cz, 0.92, chH, 0.92, sootC);
  boxIn(b.putTrim, f, cx, ground + chH + 0.08, cz, 1.04, 0.16, 1.04, charC);
  boxIn(b.putTrim, f, -cx * 0.25, ground + 0.28, -cz * 0.25, W * 0.52, 0.34, L * 0.52, ashC);
  boxIn(b.putTrim, f, cx * 0.15, ground + 0.4, cz * 0.15, W * 0.32, 0.26, L * 0.32, charC);
  for (let i = 0; i < 4; i++) {
    const [px, pz] = [(i % 2 ? 1 : -1) * hw * 0.78, (i < 2 ? 1 : -1) * hl * 0.78];
    beamL(b, f, [px, ground + 0.32, pz], [px * 0.15, ground + 0.65 + h01(idx, i) * 0.3, pz * 0.15], 0.14, 0.14, woodC);
  }
}

/** Staged construction plot (0..3); `abandoned` renders greyed weathered timber with no active ladder/fresh planks. */
export function buildConstructionPlot(
  b: StageBuckets, f: StageFrame, ground: number, W: number, L: number, idx: number, stage: BuildStage, abandoned: boolean,
): void {
  const stoneC = colOf(mul(WALL_TINTS[WALL.RUBBLE][idx % 4], abandoned ? 0.8 : 0.94), WALL.RUBBLE);
  const timberC = colOf(abandoned ? C.old : C.fresh, WALL.BOARD);
  const wallC = colOf(mul(WALL_TINTS[WALL.FRAME][idx % 4], abandoned ? 0.8 : 1), WALL.FRAME);
  const [hw, hl, alongX] = [W / 2 - 0.18, L / 2 - 0.18, W >= L];

  if (stage === 0) {
    boxIn(b.pushBody, f, 0, ground + 0.05, 0, W * 0.94, 0.12, L * 0.94, colOf(C.earth, WALL.ROUGH));
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) boxIn(b.putTrim, f, sx * hw, ground + 0.42, sz * hl, 0.1, 0.9, 0.1, timberC);
    const strC = colOf(C.string, WALL.RENDER);
    for (const s of [-1, 1]) {
      boxIn(b.putTrim, f, 0, ground + 0.62, s * hl, W - 0.36, 0.03, 0.03, strC);
      boxIn(b.putTrim, f, s * hw, ground + 0.62, 0, 0.03, 0.03, L - 0.36, strC);
    }
    for (let k = 0; k < 2; k++) boxIn(b.putTrim, f, -hw * 0.45, ground + 0.25 + k * 0.38, -hl * 0.28, 1.5 - k * 0.25, 0.36, 1.0, stoneC);
    for (let k = 0; k < 3; k++) boxIn(b.putTrim, f, hw * 0.36, ground + 0.22 + k * 0.19, hl * 0.22, 1.9, 0.16, 0.72 - k * 0.1, timberC);
    return;
  }

  const plinthH = 0.52;
  boxIn(b.pushBody, f, 0, ground + plinthH / 2 - 0.04, 0, W * 0.96, plinthH + 0.08, L * 0.96, stoneC);
  if (stage === 1) {
    for (const s of [-1, 1]) {
      boxIn(b.putTrim, f, 0, ground + plinthH + 0.24, s * hl, W - 0.2, 0.48, 0.34, stoneC);
      boxIn(b.putTrim, f, s * hw, ground + plinthH + 0.24, 0, 0.34, 0.48, L - 0.2, stoneC);
    }
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) boxIn(b.putTrim, f, sx * (hw - 0.06), ground + plinthH + 1.02, sz * (hl - 0.06), 0.2, 2.05, 0.2, timberC);
    boxIn(b.putTrim, f, 0, ground + plinthH + 0.72, 0, 1.6, 0.12, 0.45, timberC);
    for (const s of [-0.62, 0.62]) boxIn(b.putTrim, f, s, ground + plinthH + 0.36, 0, 0.1, 0.72, 0.48, timberC);
    if (!abandoned) boxIn(b.putTrim, f, -hw * 0.35, ground + plinthH + 0.22, hl * 0.32, 1.6, 0.34, 0.7, timberC);
    return;
  }

  const [wallH, t] = [stage === 2 ? 2.15 : 3.05, 0.34];
  const [wy, topY, doorW] = [ground + plinthH + wallH / 2, ground + plinthH + wallH, Math.min(1.25, W * 0.28)];
  const sideW = Math.max(0.4, (W - doorW) / 2);
  boxIn(b.pushBody, f, 0, wy, -hl, W, wallH, t, wallC);
  for (const s of [-1, 1]) {
    boxIn(b.pushBody, f, s * (doorW / 2 + sideW / 2), wy, hl, sideW, wallH, t, wallC);
    boxIn(b.pushBody, f, s * hw, wy, 0, t, wallH, L - t, wallC);
  }
  if (stage === 3) boxIn(b.putTrim, f, 0, topY - 0.35, hl, doorW + 0.3, 0.7, t, wallC);
  const nj = Math.max(2, Math.floor((alongX ? W : L) / 1.45));
  for (let i = 0; i < nj; i++) {
    const u = ((i + 0.5) / nj - 0.5) * ((alongX ? W : L) - 0.7);
    boxIn(b.putTrim, f, alongX ? u : 0, topY - 0.08, alongX ? 0 : u, alongX ? 0.14 : W - 0.3, 0.16, alongX ? L - 0.3 : 0.14, timberC);
  }
  for (const side of [-1, 1]) {
    putScaffold(b, f, ground, alongX ? W : L, (alongX ? hl : hw) + 0.92, side, alongX, wallH + (stage === 3 ? 1.1 : 0.8), stage === 3 ? 2 : 1, abandoned, idx * 13 + side);
  }
  if (stage === 3) {
    const [span, run] = alongX ? [L, W] : [W, L];
    const [rise, ridgeY, nr] = [(span / 2) * 0.82, topY + (span / 2) * 0.82, Math.max(3, Math.floor(run / 1.35) + 1)];
    boxIn(b.putTrim, f, 0, ridgeY, 0, alongX ? run + 0.3 : 0.16, 0.18, alongX ? 0.16 : run + 0.3, timberC);
    for (let i = 0; i < nr; i++) {
      const u = (i / (nr - 1) - 0.5) * (run - 0.3);
      for (const s of [-1, 1]) {
        beamL(b, f, alongX ? [u, topY - 0.05, s * (span / 2 + 0.25)] : [s * (span / 2 + 0.25), topY - 0.05, u],
          alongX ? [u, ridgeY, 0] : [0, ridgeY, u], 0.12, 0.14, timberC);
      }
    }
    for (const f0 of [0.35, 0.68]) {
      const bO = (span / 2) * (1 - f0);
      boxIn(b.putTrim, f, alongX ? 0 : bO, topY + rise * f0 + 0.08, alongX ? bO : 0, alongX ? run * 0.72 : 0.08, 0.07, alongX ? 0.08 : run * 0.72, timberC);
    }
    if (!abandoned) {
      const [lx0, lz0] = alongX ? [-W * 0.22, hl + 1.35] : [hw + 1.35, -L * 0.22];
      const [lx1, lz1] = alongX ? [-W * 0.22, hl + 0.38] : [hw + 0.38, -L * 0.22];
      for (const sd of [-0.22, 0.22]) beamL(b, f, [lx0 + (alongX ? sd : 0), ground, lz0 + (alongX ? 0 : sd)], [lx1 + (alongX ? sd : 0), topY + 0.55, lz1 + (alongX ? 0 : sd)], 0.07, 0.07, timberC);
      for (let r = 0.35; r < topY - ground + 0.3; r += 0.36) {
        const t0 = r / (topY - ground + 0.55);
        boxIn(b.putTrim, f, lx0 + (lx1 - lx0) * t0, ground + r, lz0 + (lz1 - lz0) * t0, alongX ? 0.46 : 0.05, 0.05, alongX ? 0.05 : 0.46, timberC);
      }
    }
  }
}

/** Staged stone courses & scaffolding along castle `palRuns` / `reserved_curtain` (or existing stone slots on upgrades). */
export function buildCastleWallStage(
  b: StageBuckets, palRuns: PalisadeRun[] | undefined, palRing: [number, number][] | undefined,
  wallSlots: LayoutBuilding[], groundAt: (x: number, z: number) => number,
  stage: BuildStage, wallTint: RGB, wallStyle: number, wxFoot: number,
): void {
  const upgrade = !palRuns?.length && !(palRing && palRing.length >= 3) && wallSlots.length > 0;
  const runs: PalisadeRun[] = palRuns?.length ? palRuns : palRing && palRing.length >= 3 ? [{ pts: palRing, closed: true }] : wallSlots.map((w) => {
    const rad = (-w.angle * Math.PI) / 180 + (w.w >= w.l ? 0 : Math.PI / 2);
    const hl = Math.max(w.w, w.l) / 2;
    return { pts: [[w.x - Math.cos(rad) * hl, w.z + Math.sin(rad) * hl], [w.x + Math.cos(rad) * hl, w.z - Math.sin(rad) * hl]], closed: false };
  });
  const [stoneC, poleC, plankC] = [colOf(wallTint, wallStyle, wxFoot), colOf(C.scaff, WALL.BOARD), colOf(C.plank, WALL.BOARD)];
  const [H, T] = [stage === 1 ? 1.6 : stage === 2 ? 3.5 : 5.5, 1.9];
  for (const run of runs) {
    const pts = run.pts;
    for (let i = 0; i < (run.closed ? pts.length : pts.length - 1); i++) {
      const [[ax, az], [bx, bz]] = [pts[i], pts[(i + 1) % pts.length]];
      const len = Math.hypot(bx - ax, bz - az);
      if (len < 1.2) continue;
      const [ux, uz] = [(bx - ax) / len, (bz - az) / len];
      const [nx, nz, ex] = [-uz, ux, [ux, 0, uz] as V3];
      if (stage === 0) {
        const stacks = Math.max(1, Math.floor(len / 9));
        for (let k = 0; k < stacks; k++) {
          const s = ((k + 0.5) / stacks) * len;
          const [px, pz] = [ax + ux * s + nx * 1.45, az + uz * s + nz * 1.45];
          const g = groundAt(px, pz);
          b.putTrim(ex, UP, 2.0, 0.65, 1.15, [px, g + 0.32, pz], stoneC);
          b.putTrim(ex, UP, 1.5, 0.45, 0.85, [px, g + 0.85, pz], stoneC);
          b.putTrim(ex, UP, 0.12, 1.0, 0.12, [px - ux * 1.3, g + 0.5, pz - uz * 1.3], poleC);
        }
        continue;
      }
      const steps = Math.max(1, Math.round(len / 4.2));
      for (let k = 0; k < steps; k++) {
        const l = len / steps;
        const [cx, cz] = [ax + ux * ((k + 0.5) * l), az + uz * ((k + 0.5) * l)];
        const g = groundAt(cx, cz);
        if (!upgrade) b.putTrim(ex, UP, l + 0.04, H + 0.4, T, [cx, g + H / 2 - 0.2, cz], stoneC);
        if (stage >= 2) {
          const off = upgrade ? 1.55 : T / 2 + 0.85;
          const [sx, sz, sh] = [cx + nx * off, cz + nz * off, upgrade ? 6.2 : H + 0.9];
          b.putTrim(ex, UP, 0.14, sh, 0.14, [sx - ux * l * 0.4, g + sh / 2, sz - uz * l * 0.4], poleC);
          b.putTrim(ex, UP, l, 0.1, 0.6, [sx, g + Math.min(sh - 0.8, 3.0), sz], plankC);
          if (stage === 3) {
            b.putTrim(ex, UP, 0.14, 0.14, T + 1.6, [cx, g + (upgrade ? 5.6 : H - 0.3), cz], poleC);
            if (k % 3 === 0) for (const sd of [-0.9, 0.9]) beamW(b, [sx + nx * 0.2 + ux * sd, g, sz + nz * 0.2 + uz * sd], [sx + nx * 0.2, g + sh + 1.2, sz + nz * 0.2], 0.14, 0.14, poleC);
          }
        }
      }
    }
  }
}

/** Light tumbled rubble accent at the foot of a built but ruined (`work_condition <= 0`) structure. */
export function addRubbleAccent(b: StageBuckets, f: StageFrame, ground: number, W: number, L: number, idx: number): void {
  const stoneC = colOf(mul(WALL_TINTS[WALL.RUBBLE][idx % 4], 0.72), WALL.ROUGH);
  const [hw, hl] = [W / 2 + 0.25, L / 2 + 0.25];
  for (let i = 0; i < 4; i++) {
    const side = i < 2 ? 1 : -1;
    const lx = i % 2 ? side * hw : (h01(idx + i, 5.1) - 0.5) * W * 0.75;
    const lz = i % 2 ? (h01(idx + i, 8.3) - 0.5) * L * 0.75 : side * hl;
    const s = 0.32 + h01(idx, i * 4.7) * 0.36;
    boxIn(b.putTrim, f, lx, ground + s * 0.26, lz, s * 1.2, s * 0.52, s, stoneC);
  }
}
