import type { Mesh, Scene } from '@babylonjs/core';
import { BoundingInfo, Vector3 } from '@babylonjs/core';
import { type BeastSpec, buildHerd } from '../../../render/settlementLife';
import { settlementKit } from '../../../render/settlementKit';
import { rngOf } from '../layout';

/**
 * THE FLOCK (bug inbox 10-30: a shepherd's hut with an empty fold, no sheep
 * on the field). The open country's places that keep sheep show them: the
 * shepherd's hurdle fold (its pen from the server's `landmark.pens`), a
 * grazing pasture's dry-stone fold ("Sheepfold"), and the drovers' flock
 * about a nomad camp. The beasts are the TOWNS' own (render/settlementLife's
 * herd: the same sheep, posed on the CPU in one mesh, heads down to graze,
 * ambling a few metres between clear spots) — no new sheep is modelled.
 *
 * A penned sheep keeps inside its pen; a grazing one stays out on the turf
 * the caller calls clear (off the trees, the rocks, the water, the buildings
 * and the camp's pieces). Grazers go in after dark (`setNight`), as a fold is
 * for the nights; the penned stay where they stand.
 *
 * Dressing, not the game's record: no AssetPoint, no obstacle to the walk —
 * as the towns' animals are.
 */

/** A rectangular pen: its centre, its long axis (unit), its half sizes. */
export interface FlockPen {
  x: number;
  z: number;
  ux: number;
  uz: number;
  hw: number;
  hl: number;
  /** How many sheep stand in it. */
  n: number;
}

/** Open grazing: `n` sheep somewhere between r0 and r1 metres of (x, z). */
export interface FlockRange {
  x: number;
  z: number;
  r0: number;
  r1: number;
  n: number;
}

export interface WildFlock {
  mesh: Mesh;
  step(t: number): void;
  setNight(night: boolean): void;
  dispose(): void;
}

const TAU = Math.PI * 2;
/** How far a grazing sheep ambles from where it was set down. */
const WANDER = 3.2;

export function buildFlock(
  scene: Scene,
  pens: FlockPen[],
  ranges: FlockRange[],
  groundAt: (x: number, z: number) => number,
  clear: (x: number, z: number, r: number) => boolean,
  seed: number,
): WildFlock | null {
  const r = rngOf(seed * 131 + 17);
  const specs: BeastSpec[] = [];
  let k = 0;
  for (const p of pens) {
    const nx = -p.uz;
    const nz = p.ux;
    for (let i = 0; i < p.n; i++) {
      const u = (r() * 2 - 1) * Math.max(0.2, p.hw - 0.6);
      const v = (r() * 2 - 1) * Math.max(0.2, p.hl - 0.6);
      specs.push({
        kind: 'sheep', x: p.x + p.ux * u + nx * v, z: p.z + p.uz * u + nz * v,
        heading: r() * TAU, wander: 0, seed: seed + ++k * 7.31,
        pen: { x: p.x, z: p.z, ux: p.ux, uz: p.uz, nx, nz, hw: Math.max(0.5, p.hw - 0.3), hl: Math.max(0.5, p.hl - 0.3) },
      });
    }
  }
  for (const g of ranges) {
    // a flock keeps together: its members about one or two clear spots in the
    // range, not strewn evenly over it
    const clumps: [number, number][] = [];
    const want = g.n > 4 ? 2 : 1;
    for (let tries = 0; tries < 40 && clumps.length < want; tries++) {
      const a = r() * TAU;
      const d = g.r0 + (g.r1 - g.r0) * Math.sqrt(r());
      const x = g.x + Math.cos(a) * d;
      const z = g.z + Math.sin(a) * d;
      if (clear(x, z, 2.0) && clumps.every(([cx, cz]) => Math.hypot(cx - x, cz - z) > 8)) clumps.push([x, z]);
    }
    if (!clumps.length) continue;
    let placed = 0;
    for (let tries = 0; tries < g.n * 14 && placed < g.n; tries++) {
      const [cx, cz] = clumps[placed % clumps.length];
      const a = r() * TAU;
      const d = 1.2 + 4.5 * Math.sqrt(r());
      const x = cx + Math.cos(a) * d;
      const z = cz + Math.sin(a) * d;
      if (!clear(x, z, 0.7)) continue;
      specs.push({ kind: 'sheep', x, z, heading: r() * TAU, wander: WANDER, seed: seed + ++k * 7.31 });
      placed++;
    }
  }
  if (!specs.length) return null;
  const herd = buildHerd(scene, specs, {
    surfaceAt: groundAt,
    clear: (x, z, rr) => clear(x, z, rr),
    extent: [1, 1],
  });
  if (!herd) return null;
  // (buildHerd bounds a town's frame from 0; the wild's runs either side of it)
  let x0 = Infinity;
  let x1 = -Infinity;
  let z0 = Infinity;
  let z1 = -Infinity;
  let y0 = Infinity;
  let y1 = -Infinity;
  for (const s of specs) {
    const m = (s.pen ? Math.max(s.pen.hw, s.pen.hl) : WANDER) + 1.5;
    x0 = Math.min(x0, s.x - m);
    x1 = Math.max(x1, s.x + m);
    z0 = Math.min(z0, s.z - m);
    z1 = Math.max(z1, s.z + m);
    const y = groundAt(s.x, s.z);
    y0 = Math.min(y0, y);
    y1 = Math.max(y1, y);
  }
  herd.mesh.setBoundingInfo(new BoundingInfo(new Vector3(x0, y0 - 2, z0), new Vector3(x1, y1 + 3, z1)));
  herd.mesh.doNotSyncBoundingInfo = true;
  herd.mesh.material = settlementKit(scene).detailMat;
  herd.mesh.receiveShadows = true;
  herd.mesh.name = 'wild:flock';
  return {
    mesh: herd.mesh,
    step: (t) => herd.step(t),
    setNight: (night) => herd.setOut((b) => !!b.pen || !night),
    dispose: () => herd.mesh.dispose(),
  };
}
