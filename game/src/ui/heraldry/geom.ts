/**
 * A charge's true extent, measured from its primitives - so the renderer can
 * fit and centre the INK, not the nominal 100-box (a rampant beast's ink sits
 * low and to one side of its box; centring the box let it drift into the
 * shield's narrowing base, and crescents rode low).
 *
 * Paths are sampled: absolute M L H V C Q Z only (the charge style rule; no
 * arcs - a curve that wants one is written as cubics).
 */
import type { Prim } from './charges';

export type Box = [number, number, number, number]; // x0, y0, x1, y1

function grow(b: Box, x: number, y: number, r = 0): void {
  if (x - r < b[0]) b[0] = x - r;
  if (y - r < b[1]) b[1] = y - r;
  if (x + r > b[2]) b[2] = x + r;
  if (y + r > b[3]) b[3] = y + r;
}

/** Every point the path passes through, sampled along its curves. */
export function pathPoints(d: string): [number, number][] {
  const tok = d.match(/[MLHVCQZ]|-?\d*\.?\d+(?:e-?\d+)?/g) ?? [];
  const pts: [number, number][] = [];
  let i = 0, cmd = 'M', x = 0, y = 0, sx = 0, sy = 0;
  const num = () => Number(tok[i++]);
  const STEPS = 12;
  while (i < tok.length) {
    if (/[A-Z]/.test(tok[i])) cmd = tok[i++];
    switch (cmd) {
      case 'M': x = num(); y = num(); sx = x; sy = y; pts.push([x, y]); cmd = 'L'; break;
      case 'L': x = num(); y = num(); pts.push([x, y]); break;
      case 'H': x = num(); pts.push([x, y]); break;
      case 'V': y = num(); pts.push([x, y]); break;
      case 'C': {
        const x1 = num(), y1 = num(), x2 = num(), y2 = num(), x3 = num(), y3 = num();
        for (let s = 1; s <= STEPS; s++) {
          const t = s / STEPS, u = 1 - t;
          pts.push([u * u * u * x + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3,
                    u * u * u * y + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3]);
        }
        x = x3; y = y3;
        break;
      }
      case 'Q': {
        const x1 = num(), y1 = num(), x2 = num(), y2 = num();
        for (let s = 1; s <= STEPS; s++) {
          const t = s / STEPS, u = 1 - t;
          pts.push([u * u * x + 2 * u * t * x1 + t * t * x2, u * u * y + 2 * u * t * y1 + t * t * y2]);
        }
        x = x2; y = y2;
        break;
      }
      case 'Z': x = sx; y = sy; break;
      default: i++; // an unknown token: skip it rather than loop
    }
  }
  return pts;
}

/** The bounding box of a charge's ink (its outline pass excluded). */
export function primsBox(prims: Prim[]): Box {
  const b: Box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const p of prims) {
    switch (p.k) {
      case 'path':
        for (const [x, y] of pathPoints(p.d)) grow(b, x, y);
        break;
      case 'line':
        for (const [x, y] of pathPoints(p.d)) grow(b, x, y, p.w / 2);
        break;
      case 'circle':
        grow(b, p.cx, p.cy, p.r);
        break;
      case 'ring':
        grow(b, p.cx, p.cy, p.r + p.w / 2);
        break;
      case 'ellipse': {
        const a = ((p.rot ?? 0) * Math.PI) / 180;
        const hw = Math.sqrt((p.rx * Math.cos(a)) ** 2 + (p.ry * Math.sin(a)) ** 2);
        const hh = Math.sqrt((p.rx * Math.sin(a)) ** 2 + (p.ry * Math.cos(a)) ** 2);
        grow(b, p.cx - hw, p.cy - hh);
        grow(b, p.cx + hw, p.cy + hh);
        break;
      }
      case 'detail':
        break;
    }
  }
  return b;
}
