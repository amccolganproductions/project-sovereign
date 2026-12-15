import { rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './kit';
import { groupBase, rectAlong, vary, wind } from './kit';
import type { MasonryLook } from './masonry';
import { layRing, layTumble } from './masonry';

/**
 * THE SHEEPFOLD ("Sheepfold"): a round DRY-STONE fold, 8-10 m across, its
 * wall built of small coursed field stone without mortar, battered, coped
 * along its head with stones set on edge; a gate gap with two stout posts
 * and a hurdle gate swung half open; the turf inside trodden. A solid to the
 * walk but for its gate.
 */
export function laySheepfold(kit: SetPieceKit, x: number, z: number, yaw: number, look: MasonryLook, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 59 + 3);
  const R = 4.2 + r() * 0.8;
  const t = 0.62;
  const H = 1.15 + r() * 0.2;
  // the gate faces the prop's front
  const aG = Math.atan2(-Math.sin(yaw), Math.cos(yaw)) + Math.PI / 2;
  const gHalf = 0.75 / R;
  const dry: MasonryLook = { ...look, turf: null, cope: true, dry: true };
  // a stretch tumbled where the sheep pushed through, mended with a hurdle
  const aT = aG + Math.PI * (0.7 + r() * 0.6);
  const top = (a: number) => {
    const d = Math.abs(Math.atan2(Math.sin(a - aT), Math.cos(a - aT)));
    const low = d < 0.22 ? 0.45 + d * 2.5 : H;
    return Math.min(H, low) + (r() - 0.5) * 0.02;
  };
  const w = layRing(kit, x, z, R, t, top, dry, groundAt, seed, { gaps: [{ a0: aG - gHalf, a1: aG + gHalf, top: Infinity }], batter: 0.06 });
  const P = (a: number, rad: number): [number, number] => [x + Math.cos(a) * rad, z + Math.sin(a) * rad];
  // the tumble outside the broken stretch
  {
    const [tx, tz] = P(aT, R + 0.8);
    layTumble(kit, tx, tz, 1.4, 28, dry, groundAt, seed + 5, [Math.cos(aT), Math.sin(aT)]);
  }
  // the gate posts and the hurdle gate, half open
  const post: RGB = [0.36, 0.31, 0.25];
  const ends: V3[] = [];
  for (const sd of [-1, 1]) {
    const a = aG + sd * (gHalf + 0.05);
    const [px, pz] = P(a, R - t / 2);
    const g = groundAt(px, pz);
    kit.pole([px, g - 0.3, pz], [px, g + H + 0.2, pz], 0.2, vary(post, r()));
    ends.push([px, g, pz]);
  }
  {
    const [hx, hz] = [ends[0][0], ends[0][2]];
    const swing = aG + Math.PI / 2 + 0.9; // swung outward
    const dx = Math.cos(swing);
    const dz = Math.sin(swing);
    const gl = 1.45;
    const g = ends[0][1];
    for (const y of [0.25, 0.6, 0.95]) kit.beam([hx, g + y, hz], [hx + dx * gl, groundAt(hx + dx * gl, hz + dz * gl) + y, hz + dz * gl], 0.07, 0.05, [0, 1, 0], vary([0.45, 0.38, 0.29], r()));
    for (const f of [0.05, 0.5, 0.95]) kit.beam([hx + dx * gl * f, g + 0.1, hz + dz * gl * f], [hx + dx * gl * f, g + 1.05, hz + dz * gl * f], 0.06, 0.05, [dx, 0, dz], vary([0.42, 0.35, 0.27], r()));
    kit.beam([hx, g + 0.25, hz], [hx + dx * gl, g + 0.95, hz + dz * gl], 0.06, 0.05, [0, 1, 0], vary([0.42, 0.35, 0.27], r()));
  }
  // a hurdle across the broken stretch
  {
    const a0 = aT - 0.2;
    const a1 = aT + 0.2;
    const [ax, az] = P(a0, R - t / 2);
    const [bx, bz] = P(a1, R - t / 2);
    const ga = groundAt(ax, az);
    const gb = groundAt(bx, bz);
    for (const y of [0.3, 0.65, 0.95]) kit.beam([ax, ga + y, az], [bx, gb + y, bz], 0.06, 0.04, [0, 1, 0], vary([0.47, 0.4, 0.3], r()));
    kit.pole([ax, ga - 0.2, az], [ax, ga + 1.05, az], 0.07, post);
    kit.pole([bx, gb - 0.2, bz], [bx, gb + 1.05, bz], 0.07, post);
  }
  const out = [...w.obstacles];
  // the broken stretch is still a barrier (the hurdle)
  const [mx, mz] = P(aT, R - t / 2);
  out.push(rectAlong(mx, mz, -Math.sin(aT), Math.cos(aT), 0.2 * R, t / 2));
  return out;
}

/**
 * A HIDE TENT ("Tent"): an A-frame of poles, a ridge pole, hides stitched
 * over it and pegged out, sagging a little between the frames; one end
 * laced shut, the other's flap thrown back; guy ropes to pegs. The hides are
 * one mesh for every tent in the place.
 */
export function layTent(kit: SetPieceKit, hides: ShapeGroup, x: number, z: number, yaw: number, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 83 + 11);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const L = 2.8 + r() * 0.6;
  const Hh = 1.7 + r() * 0.25;
  const W = 1.35 + r() * 0.2;
  let g = Infinity;
  for (const u of [-L / 2, L / 2]) for (const v of [-W, W]) g = Math.min(g, groundAt(x + A[0] * u + S[0] * v, z + A[2] * u + S[2] * v));
  g -= 0.03;
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, g + y, z + A[2] * u + S[2] * v];
  const pole: RGB = [0.38, 0.32, 0.24];
  // the frames: crossed pairs at each end, poking past the ridge
  for (const u of [-L / 2, L / 2]) {
    for (const sd of [-1, 1]) kit.pole(P(u, sd * W, -0.05), P(u, -sd * 0.18, Hh + 0.32), 0.07, vary(pole, r()));
  }
  kit.pole(P(-L / 2 - 0.25, 0, Hh), P(L / 2 + 0.25, 0, Hh), 0.07, vary(pole, r()));
  // the hides over it: a grid each side, sagging between the frames, hide tones in patches
  const NU = 10;
  const NV = 6;
  const hide: RGB[] = [[0.47, 0.37, 0.26], [0.41, 0.32, 0.22], [0.53, 0.43, 0.31], [0.36, 0.28, 0.2]];
  const seam: RGB = [0.24, 0.18, 0.13];
  for (const sd of [-1, 1]) {
    const pts: V3[] = [];
    const cols: RGB[] = [];
    for (let j = 0; j <= NV; j++) {
      const v = j / NV;
      for (let i = 0; i <= NU; i++) {
        const u = i / NU;
        const uu = -L / 2 - 0.08 + (L + 0.16) * u;
        const sag = Math.sin(u * Math.PI) * 0.09 * Math.sin(v * Math.PI);
        const vv = sd * (0.02 + (W + 0.06) * v);
        const yy = Hh + 0.04 - (Hh + 0.04) * v + 0.02;
        pts.push(P(uu, vv - sd * sag * 0.6, yy - sag));
        const patch = Math.floor(u * 3) + Math.floor(v * 2) * 3;
        const c = i % 4 === 0 || j === 3 ? seam : hide[(patch + seed) % hide.length];
        const k = 0.9 + r() * 0.2;
        cols.push([c[0] * k, c[1] * k, c[2] * k]);
      }
    }
    const tris: [number, number, number][] = [];
    for (let j = 0; j < NV; j++) {
      for (let i = 0; i < NU; i++) {
        const a = j * (NU + 1) + i;
        tris.push([a, a + 1, a + NU + 2], [a, a + NU + 2, a + NU + 1]);
      }
    }
    sheet(hides, pts, cols, tris, [S[0] * sd, 0.8, S[2] * sd]);
  }
  // the laced end: a triangle of hide; the open end's flaps thrown back
  {
    const u = -L / 2 - 0.06;
    const pts = [P(u, -W, 0.02), P(u, W, 0.02), P(u, 0, Hh + 0.04)];
    sheet(hides, pts, pts.map(() => vary(hide[1], r(), 0.1)), [[0, 1, 2]], [-A[0], 0, -A[2]]);
    // the lacing
    kit.beam(P(u - 0.02, 0, 0.1), P(u - 0.02, 0, Hh - 0.1), 0.03, 0.02, [-A[0], 0, -A[2]], seam);
  }
  for (const sd of [-1, 1]) {
    const u = L / 2 + 0.05;
    // a flap folded back against the side
    const pts = [P(u, sd * 0.05, Hh), P(u, sd * W * 0.95, 0.1), P(u - 0.75, sd * (W * 0.8 + 0.08), 0.3)];
    sheet(hides, pts, pts.map(() => vary(hide[2], r(), 0.1)), [[0, 1, 2]], [A[0], 0.2, A[2]]);
  }
  // the dark inside, seen through the open end
  kit.box(P(L / 2 - 0.9, 0, 0.4), A, [0, 1, 0], 0.05, 0.75, W * 0.7, [0.1, 0.08, 0.06]);
  // guy ropes and pegs off the ridge ends, pegs along the skirts
  for (const u of [-L / 2 - 0.25, L / 2 + 0.25]) {
    const sgn = Math.sign(u);
    const peg = P(u + sgn * 1.2, 0, 0);
    peg[1] = groundAt(peg[0], peg[2]);
    kit.beam(P(u, 0, Hh), [peg[0], peg[1] + 0.12, peg[2]], 0.015, 0.015, [0, 1, 0], [0.55, 0.5, 0.4]);
    kit.pole([peg[0], peg[1] - 0.1, peg[2]], [peg[0], peg[1] + 0.15, peg[2]], 0.04, pole);
  }
  for (const sd of [-1, 1]) {
    for (let i = 0; i < 4; i++) {
      const p = P(-L / 2 + (i + 0.5) * (L / 4), sd * (W + 0.15), 0);
      p[1] = groundAt(p[0], p[2]);
      kit.pole([p[0], p[1] - 0.08, p[2]], [p[0], p[1] + 0.12, p[2]], 0.04, pole);
    }
  }
  return [rectAlong(x, z, A[0], A[2], L / 2 + 0.2, W + 0.1)];
}

/** A sheet of points and triangles both ways round (its own vertices each side, so each lights true). */
function sheet(g: ShapeGroup, pts: V3[], cols: RGB[], tris: [number, number, number][], out: V3): void {
  for (const sgn of [1, -1]) {
    const b0 = groupBase(g);
    pts.forEach((p, i) => {
      g.pos.push(p[0], p[1], p[2]);
      g.col.push(cols[i][0], cols[i][1], cols[i][2], 1);
    });
    const o: V3 = [out[0] * sgn, out[1] * sgn, out[2] * sgn];
    for (const [a, b, c] of tris) wind(g.pos, g.idx, b0 + a, b0 + b, b0 + c, o);
  }
}
