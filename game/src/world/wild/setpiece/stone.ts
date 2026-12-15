import { rngOf } from '../layout';
import type { SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { rectAlong, vary } from './kit';

/**
 * A QUARRY'S CUT STONE (S2) — the "Stone Block" prop as the quarrymen leave
 * it: squared blocks fresh from the face, pale and sharp-arrised, one to three
 * stacked on bearers (two short timbers, so a bar can get under them), a few
 * spalls and a wedge or two lying round. The face it came from is the
 * heightmap's and the ground shader's.
 */

const STONE: readonly [number, number, number] = [0.7, 0.67, 0.6];
const BEARER: readonly [number, number, number] = [0.4, 0.33, 0.25];

export function layStoneBlocks(kit: SetPieceKit, x: number, z: number, yaw: number, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 31 + 7);
  const ax: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const az: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const up: V3 = [0, 1, 0];
  const L = 1.2 + r() * 0.6;
  const W = 0.62 + r() * 0.2;
  const H = 0.5 + r() * 0.2;
  const g = Math.min(groundAt(x, z), groundAt(x + ax[0] * L * 0.5, z + ax[2] * L * 0.5), groundAt(x - ax[0] * L * 0.5, z - ax[2] * L * 0.5));
  // the bearers
  for (const sd of [-1, 1]) {
    const p: V3 = [x + ax[0] * sd * L * 0.3, g + 0.06, z + ax[2] * sd * L * 0.3];
    kit.box(p, az, up, W + 0.3, 0.13, 0.14, vary(BEARER, r(), 0.15));
  }
  let y = g + 0.12;
  const n = 1 + Math.floor(r() * 2.6);
  let l = L;
  for (let i = 0; i < n; i++) {
    const tw = (r() - 0.5) * 0.12;
    const bx: V3 = [Math.cos(yaw + tw), 0, -Math.sin(yaw + tw)];
    const off = (r() - 0.5) * 0.12;
    kit.box([x + az[0] * off, y + H / 2, z + az[2] * off], bx, up, l, H, W, vary(STONE, r(), 0.06));
    y += H;
    l *= 0.85 + r() * 0.1;
  }
  // spalls and an iron wedge or two in the grass
  for (let i = 0; i < 6; i++) {
    const a = r() * Math.PI * 2;
    const d = 0.7 + r() * 1.4;
    const px = x + Math.cos(a) * d;
    const pz = z + Math.sin(a) * d;
    const s = 0.08 + r() * 0.14;
    const b = r() * Math.PI;
    kit.box([px, groundAt(px, pz) + s * 0.25, pz], [Math.cos(b), 0, Math.sin(b)], up, s * 1.6, s * 0.5, s, vary(STONE, r(), 0.1));
  }
  return [rectAlong(x, z, ax[0], ax[2], L / 2 + 0.15, W / 2 + 0.2)];
}
