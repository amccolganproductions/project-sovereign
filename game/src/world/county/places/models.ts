import { Color3 } from '@babylonjs/core';
import type { BiomeKind, Family } from './landmarkKinds';
import { FOUND, Kit, PC, geoOf, mix } from './kit';
import type { Geo, P2 } from './kit';

/**
 * THE MODELS — every landmark family, the inn, the mine, the toll houses and
 * the wilderness cairns, each authored once at TOKEN size in its own frame
 * (y up, its face toward -Z), the world map's icon of the same thing grown a
 * little and given its yard (mapMarkers.ts buildInn / buildMine / buildToll
 * are the composition each of these grows from).
 *
 * Sizes are tabletop tokens, never to scale (a mounted rider stands ~1.6, a
 * tree 1.5-2.3): a landmark 2-4 across, a cairn ~2 tall.
 *
 * A model may also draw into `glow` (fires, a lighthouse's lamp, a witch's
 * cauldron): those parts are batched into the self-lit mesh, brighter by
 * night. Moving parts (a windmill's sails, a watermill's wheel) are their
 * own thin-instanced sources (sailsGeo, wheelGeo) at the hubs named below.
 */

export interface ModelDef {
  body: Geo;
  glow: Geo | null;
}

type Author = (k: Kit, g: Kit) => void;

// --- shared pieces -----------------------------------------------------------

function woodpile(k: Kit, x: number, z: number, yaw = 0, n = 3): void {
  for (let i = 0; i < n; i++) k.log(x, 0.08 + (i % 2) * 0.12, z + (i - (n - 1) / 2) * 0.16 * (i % 2 ? 0.5 : 1), 0.7, 0.07, 5, PC.timber, yaw, PC.ochre);
}

function crates(k: Kit, x: number, z: number, n = 3): void {
  for (let i = 0; i < n; i++) k.box(x + (i % 2) * 0.28, (i > 1 ? 0.24 : 0) + FOUND * 0.1, z + (i % 2 ? 0.1 : 0) - i * 0.05, 0.25, 0.24, 0.25, i === 2 ? PC.wood : PC.timber, i * 0.4);
}

function barrels(k: Kit, x: number, z: number, n = 2): void {
  for (let i = 0; i < n; i++) k.lathe(x + i * 0.24, z + (i % 2) * 0.12, [[0.09, 0], [0.11, 0.13], [0.09, 0.26]], 6, PC.wood);
}

function hull(k: Kit, cx: number, cz: number, L: number, B: number, yaw: number, roll = 0, broken = false): void {
  // a clinker hull: a hexagonal plan, deeper amidships, bow toward local +Z
  const top = 0.32 * L;
  const bot = -0.12 * L;
  const plan: P2[] = [
    [0, L],
    [B, L * 0.35],
    [B, -L * 0.55],
    [B * 0.6, -L],
    [-B * 0.6, -L],
    [-B, -L * 0.55],
    [-B, L * 0.35],
  ];
  const cs = Math.cos(yaw);
  const sn = Math.sin(yaw);
  const at = (lx: number, y: number, lz: number): [number, number, number] => {
    // a roll (a wreck on its side) about the keel
    const ry = y * Math.cos(roll) + lx * Math.sin(roll);
    const rx = lx * Math.cos(roll) - y * Math.sin(roll);
    return [cx + rx * cs + lz * sn, ry, cz - rx * sn + lz * cs];
  };
  const n = plan.length;
  for (let i = 0; i < n; i++) {
    if (broken && (i === 2 || i === 1)) continue; // stove in: no starboard planks
    const [ax, az] = plan[i];
    const [bx, bz] = plan[(i + 1) % n];
    const nx = bz - az;
    const nz = -(bx - ax);
    const o = at(0, 0, 0);
    const pa = at(nx, 0, nz);
    k.quad(at(ax, bot, az), at(bx, bot, bz), at(bx, top, bz), at(ax, top, az), i === 0 || i === n - 1 ? PC.hullDark : PC.hull, [pa[0] - o[0], pa[1] - o[1], pa[2] - o[2]]);
  }
  if (!broken) {
    for (let i = 1; i < n - 1; i++) {
      k.tri(at(plan[0][0], top - 0.03, plan[0][1]), at(plan[i][0], top - 0.03, plan[i][1]), at(plan[i + 1][0], top - 0.03, plan[i + 1][1]), PC.timber, [0, 1, 0]);
    }
  } else {
    // the ribs, standing bare where the planks are gone
    for (let i = 0; i < 5; i++) {
      const z = -L * 0.6 + i * L * 0.32;
      const p = at(B, bot, z);
      const q = at(B * 1.05, top + 0.12, z);
      k.box((p[0] + q[0]) / 2, Math.min(p[1], q[1]), (p[2] + q[2]) / 2, 0.06, Math.abs(q[1] - p[1]) + 0.05, 0.06, PC.hullDark, yaw);
    }
  }
}

/** A cog at its moorings (harbours): hull, castles fore and aft, one mast,
 *  a square sail with a red band. Bow toward +Z, waterline at y = 0. */
export function cogModel(k: Kit): void {
  hull(k, 0, 0, 1.25, 0.5, 0);
  k.box(0, 0.4, -0.9, 0.75, 0.3, 0.55, PC.hull);
  k.box(0, 0.4, 0.62, 0.6, 0.22, 0.4, PC.hull);
  k.box(0, 0.38, 0.05, 0.08, 2.0, 0.08, PC.wood);
  k.box(0, 2.2, 0.08, 1.3, 0.07, 0.07, PC.wood);
  k.box(0, 1.15, 0.1, 1.2, 1.05, 0.04, PC.sail);
  k.box(0, 1.6, 0.12, 1.21, 0.2, 0.04, PC.red);
}

/** A rowing boat drawn up or afloat, bow toward +Z. */
function boat(k: Kit, x: number, z: number, yaw: number, s = 0.45): void {
  hull(k, x, z, s * 1.6, s * 0.55, yaw);
}

// --- the cabins ---------------------------------------------------------------

const hunter: Author = (k, g) => {
  k.home(0, 0.1, 1.5, 1.05, 0.8, 0.6, PC.wood, PC.moss, 0, PC.woodDark);
  k.box(-0.55, 0.8, 0.3, 0.22, 0.75, 0.22, PC.stoneDark); // chimney
  k.box(0, 0, -0.43, 0.32, 0.55, 0.04, PC.ink);
  // the drying rack with its hides
  k.box(1.05, FOUND * 0.3, -0.45, 0.06, 1.0, 0.06, PC.woodDark);
  k.box(1.75, FOUND * 0.3, -0.45, 0.06, 1.0, 0.06, PC.woodDark);
  k.box(1.4, 0.7, -0.45, 0.8, 0.05, 0.05, PC.woodDark);
  k.box(1.25, 0.25, -0.45, 0.24, 0.45, 0.02, PC.ochre);
  k.box(1.57, 0.32, -0.45, 0.22, 0.38, 0.02, PC.earth);
  woodpile(k, -0.25, -0.9, 0, 3);
  k.tree(-1.6, 0.6, 2.0, PC.leafDark);
  k.tree(1.6, 0.9, 1.8, PC.leaf);
  g.box(-0.55, 1.6, 0.3, 0.12, 0.05, 0.12, PC.ember);
};

const shepherd: Author = (k) => {
  k.lathe(0, 0, [[0.55, FOUND * 0.3], [0.55, 0.6], [0.6, 0.6], [0.0, 1.3]], 9, (i) => (i < 1 ? PC.stoneLight : PC.thatch));
  k.box(0, 0, -0.55, 0.28, 0.45, 0.06, PC.ink);
  // the fold: a ring of dry-stone wall with a gap
  const ring: P2[] = [];
  for (let i = 0; i <= 10; i++) {
    const a = -0.4 + (i / 10) * Math.PI * 1.7;
    ring.push([1.05 + Math.cos(a) * 0.95, 0.55 + Math.sin(a) * 0.95]);
  }
  k.run(ring, 0.16, 0.3, PC.stone, PC.stoneLight);
  k.sheep(0.9, 0.5, 0.4);
  k.sheep(1.3, 0.85, 2.2);
  k.sheep(1.25, 0.2, 1.1);
  k.sheep(-0.9, -0.6, 2.6);
};

const alpine: Author = (k) => {
  k.box(0, FOUND, 0, 1.5, 0.45 - FOUND, 1.15, PC.stoneLight);
  k.box(0, 0.45, 0, 1.5, 0.5, 1.15, PC.timber);
  k.gable(0, 0.95, 0, 1.5, 1.15, 0.9, PC.snow, PC.timber, Math.PI / 2, 0.22);
  k.box(0, 0.62, -0.58, 0.9, 0.06, 0.12, PC.woodDark); // the balcony
  k.box(0, 0, -0.58, 0.3, 0.42, 0.04, PC.ink);
  woodpile(k, 0.95, 0.2, Math.PI / 2, 4);
  k.rock(-1.25, 0.3, 0.45, 0.5, PC.rock, 0.4);
  k.rock(1.1, -0.85, 0.3, 0.3, PC.rockDark, 1.4);
  for (const [x, z] of [[-1.0, 1.0], [1.3, 1.0]] as const) {
    k.box(x, FOUND * 0.3, z, 0.1, 0.4, 0.1, PC.woodDark);
    k.lathe(x, z, [[0.45, 0.3], [0.3, 0.9], [0.18, 1.35], [0, 1.9]], 6, PC.leafDark);
  }
};

const fishing: Author = (k) => {
  for (const sx of [-0.55, 0.55]) for (const sz of [-0.4, 0.4]) k.box(sx, FOUND, sz, 0.08, 0.45 - FOUND, 0.08, PC.woodDark);
  k.box(0, 0.45, 0, 1.4, 0.06, 1.0, PC.timber);
  k.box(0, 0.45, 0, 1.2, 0.55, 0.85, PC.wood);
  k.gable(0, 1.0, 0, 1.2, 0.85, 0.5, PC.thatchOld, PC.wood);
  // the net rack
  for (const x of [1.0, 1.8]) k.box(x, FOUND * 0.3, -0.4, 0.06, 0.95, 0.06, PC.woodDark);
  k.box(1.4, 0.88, -0.4, 0.86, 0.04, 0.04, PC.woodDark);
  k.box(1.4, 0.5, -0.41, 0.74, 0.38, 0.015, PC.earthDark);
  boat(k, -1.2, -0.7, 0.4);
};

const witch: Author = (k, g) => {
  for (const [sx, sz, h] of [[-0.45, -0.35, 0.55], [0.5, -0.3, 0.45], [-0.4, 0.4, 0.6], [0.45, 0.42, 0.5]] as const) k.box(sx, FOUND, sz, 0.09, h - FOUND, 0.09, PC.woodDark);
  k.box(0, 0.5, 0, 1.05, 0.55, 0.85, PC.earthDark, 0.12);
  // a sagging, crooked roof: a pyramid with its apex pushed off true
  const ap: [number, number, number] = [0.18, 1.75, 0.1];
  const c: [number, number, number][] = [[-0.68, 1.0, -0.55], [0.7, 1.05, -0.6], [0.65, 0.95, 0.55], [-0.62, 1.0, 0.5]];
  for (let i = 0; i < 4; i++) {
    const a = c[i];
    const b = c[(i + 1) % 4];
    k.tri(a, b, ap, PC.moss, [(a[0] + b[0]) / 2, 0.5, (a[2] + b[2]) / 2]);
  }
  k.box(0.1, 0.5, -0.44, 0.26, 0.4, 0.03, PC.ink);
  // the cauldron on its fire, glowing green
  k.lathe(-1.0, -0.5, [[0.16, 0.05], [0.25, 0.18], [0.2, 0.35]], 7, PC.ink);
  g.lathe(-1.0, -0.5, [[0.19, 0.34], [0.0, 0.36]], 7, PC.witch);
  g.cone(-1.0, 0.36, -0.5, 0.12, 0.22, 5, PC.witch);
  // a dead tree
  k.box(1.1, FOUND * 0.3, 0.6, 0.12, 1.9, 0.12, PC.woodDark, 0.3);
  k.slab([1.1, 0.6], [1.55, 0.35], 0.06, 1.1, 0.06, PC.woodDark);
  k.slab([1.1, 0.6], [0.8, 0.95], 0.06, 1.35, 0.06, PC.woodDark);
  // reeds
  for (let i = 0; i < 7; i++) k.box(-1.3 + i * 0.12, FOUND * 0.2, 0.75 + (i % 3) * 0.08, 0.03, 0.5 + (i % 3) * 0.15, 0.03, PC.leafDark);
};

const hut: Author = (k) => {
  k.home(0, 0, 1.3, 1.0, 0.75, 0.6, PC.plasterWarm, PC.thatch, 0, PC.timber);
  k.box(0, 0, -0.51, 0.28, 0.5, 0.04, PC.ink);
  woodpile(k, 0.95, 0.1, Math.PI / 2, 3);
};

// --- the camps -----------------------------------------------------------------

const logging: Author = (k, g) => {
  k.tent(-0.7, 0.4, 1.0, 0.8, 0.65, PC.canvas, 0.2, PC.canvasDark);
  k.tent(0.5, 0.75, 0.9, 0.75, 0.6, PC.canvasDark, -0.4, PC.canvas);
  // the log stack
  for (let r = 0; r < 3; r++) for (let i = 0; i < 4 - r; i++) k.log(0.9, 0.1 + r * 0.17, -0.55 + (i - (3 - r) / 2) * 0.19, 1.6, 0.09, 6, PC.timber, 0.1, PC.ochre);
  // stumps, a saw-horse
  for (const [x, z] of [[-1.3, -0.6], [-0.9, -1.1], [1.6, 0.6], [-1.6, 0.9]] as const) k.lathe(x, z, [[0.12, FOUND * 0.2], [0.12, 0.12]], 6, PC.timber, 1, 1, 0, true);
  k.box(-0.2, 0.3, -0.7, 0.8, 0.07, 0.07, PC.woodDark, 0.2);
  k.fire(-0.25, 0.0, g);
  k.tree(-1.8, -0.2, 2.1, PC.leafDark);
  k.tree(1.9, -0.4, 2.0, PC.leaf);
};

const nomad: Author = (k, g) => {
  const tents: [number, number, number, Color3][] = [[-0.8, 0.3, 0.55, PC.felt], [0.6, 0.55, 0.5, PC.canvas], [0.0, -0.75, 0.45, PC.ochre]];
  for (const [x, z, r, c] of tents) {
    k.lathe(x, z, [[r, FOUND * 0.2], [r, 0.42], [r * 0.3, 0.82], [0, 0.88]], 9, (i) => (i === 1 ? mix(c, PC.ink, 0.25) : c));
    k.lathe(x, z, [[r * 1.01, 0.3], [r * 1.01, 0.38]], 9, PC.red, 1, 1, 0, false);
  }
  k.fire(0.1, 0.0, g);
  // a cart, its shafts down
  k.box(1.35, 0.3, -0.55, 0.6, 0.18, 0.4, PC.wood, 0.5);
  k.log(1.35, 0.2, -0.55, 0.5, 0.2, 7, PC.woodDark, 0.5 + Math.PI / 2);
  k.slab([1.1, -0.9], [0.75, -1.25], 0.05, 0.15, 0.05, PC.wood);
  k.sheep(-1.3, -0.8, 1.0);
  k.sheep(-1.6, -0.4, 2.4);
};

const pearl: Author = (k, g) => {
  // a lean-to of poles and sailcloth
  for (const [x, z] of [[-0.7, -0.3], [0.5, -0.3]] as const) k.box(x, FOUND * 0.3, z, 0.06, 0.95, 0.06, PC.woodDark);
  const a: [number, number, number] = [-0.75, 0.9, -0.3];
  const b: [number, number, number] = [0.55, 0.9, -0.3];
  k.quad(a, b, [0.55, 0.05, 0.55], [-0.75, 0.05, 0.55], PC.sail, [0, 1, -1]);
  // drying rack, baskets, a boat drawn up
  k.box(1.25, FOUND * 0.3, 0.4, 0.05, 0.75, 0.05, PC.woodDark);
  k.box(1.85, FOUND * 0.3, 0.4, 0.05, 0.75, 0.05, PC.woodDark);
  k.box(1.55, 0.7, 0.4, 0.7, 0.04, 0.04, PC.woodDark);
  for (let i = 0; i < 3; i++) k.box(1.35 + i * 0.2, 0.42, 0.4, 0.08, 0.28, 0.02, PC.leafDark);
  for (const [x, z] of [[-0.2, -0.85], [0.1, -0.95]] as const) k.lathe(x, z, [[0.1, 0], [0.13, 0.18], [0.12, 0.2]], 7, PC.ochre);
  boat(k, -1.3, 0.6, 2.2);
  k.fire(0.9, -0.7, g, 0.18);
};

const scavenger: Author = (k, g) => {
  k.tent(0, 0.2, 1.1, 0.9, 0.7, PC.canvasDark, 0.3, PC.earth);
  k.box(-0.2, 0.15, -0.17, 0.4, 0.35, 0.02, PC.rust, 0.3); // a patch
  // the heap of finds
  k.lathe(1.0, -0.2, [[0.55, FOUND * 0.2], [0.42, 0.25], [0, 0.55]], 6, PC.earthDark);
  crates(k, 0.8, -0.85, 3);
  barrels(k, 1.35, 0.55, 2);
  k.box(1.2, 0.35, 0.0, 0.7, 0.05, 0.12, PC.rust, 0.7);
  k.log(-0.9, 0.12, -0.7, 0.5, 0.12, 6, PC.wood, 1.2);
  k.fire(-0.35, -0.8, g, 0.18);
};

const bandit: Author = (k, g) => {
  k.rock(-1.2, 0.5, 0.7, 0.9, PC.rockDark, 0.3);
  k.rock(1.25, 0.65, 0.6, 0.75, PC.rock, 1.2);
  k.rock(0.1, 1.2, 0.8, 1.1, PC.rockDark, 2.0, 1.2, 0.7);
  k.tent(-0.45, 0.2, 0.95, 0.8, 0.6, PC.earthDark, 0.5, PC.ink);
  k.tent(0.6, 0.1, 0.85, 0.7, 0.55, PC.felt, -0.3, PC.ink);
  // a stake fence across the open side
  for (let i = 0; i < 9; i++) {
    const x = -1.0 + i * 0.25;
    k.box(x, FOUND * 0.3, -0.85 + Math.sin(i) * 0.05, 0.07, 0.6 - FOUND * 0.3 + (i % 2) * 0.1, 0.07, PC.woodDark, 0.2);
  }
  k.pennant(0.05, 0.75, 0, 1.6, 0.35, PC.red, 0.4, PC.woodDark);
  k.fire(0.05, -0.35, g, 0.18);
};

// --- the farms -------------------------------------------------------------------

const farmstead: Author = (k) => {
  k.home(-0.45, 0.25, 1.7, 0.95, 0.75, 0.7, PC.plasterWarm, PC.thatch, 0, PC.timber);
  k.box(-0.45, 0, -0.24, 0.26, 0.5, 0.04, PC.ink);
  // the barn, bigger-roofed, and its yard
  k.home(0.95, 0.55, 1.1, 1.6, 0.85, 0.75, PC.wood, PC.thatchOld, Math.PI / 2);
  k.box(0.38, 0, 0.55, 0.04, 0.6, 0.5, PC.ink);
  k.fence([[-1.4, -0.4], [-1.4, -1.1], [1.4, -1.1], [1.4, -0.35]], 0.38, PC.timber);
  k.lathe(-1.1, 1.2, [[0.35, FOUND * 0.2], [0.35, 0.35], [0, 0.85]], 7, PC.thatch); // the rick
  k.lathe(0.15, -0.65, [[0.15, FOUND * 0.2], [0.15, 0.22]], 7, PC.stone); // the well
  k.sheep(0.6, -0.8, 1.6);
  k.tree(-1.75, 0.4, 1.8, PC.leaf);
};

const pasture: Author = (k) => {
  const w = 1.9;
  const d = 1.4;
  k.rect(0, 0, w * 2 - 0.1, d * 2 - 0.1, 0.03, mix(PC.grass, PC.leaf, 0.3));
  k.fence([[-w, -d], [w, -d], [w, d], [-w, d], [-w, -d]], 0.4, PC.timber, 0.6);
  // a field shelter in the corner, open to the south
  k.box(-w + 0.55, FOUND * 0.3, d - 0.38, 0.9, 0.55 - FOUND * 0.3, 0.06, PC.wood);
  k.tent(-w + 0.55, d - 0.45, 1.0, 0.7, 0.35, PC.thatchOld, 0, PC.wood, 0.55);
  const flock: [number, number, number][] = [[-0.6, -0.4, 0.4], [0.2, 0.3, 2.0], [0.9, -0.5, 1.1], [1.2, 0.6, 3.0], [-0.1, -0.9, 0.2], [0.5, 1.0, 1.7]];
  for (const [x, z, yaw] of flock) k.sheep(x, z, yaw, 1.2);
};

// --- the mills -------------------------------------------------------------------

/** The windmill's sails turn about this hub (model units), facing -Z. */
export const SAIL_HUB = { x: 0, y: 2.62, z: -0.62 };
/** The watermill's wheel turns about this axle (along local X). */
export const WHEEL_HUB = { x: 1.2, y: 0.32, z: 0 };

const windmill: Author = (k) => {
  k.frustum(0, FOUND, 0, 0.66, 0.46, 2.5 - FOUND, 9, PC.limewash);
  k.lathe(0, 0, [[0.52, 2.45], [0.5, 2.72], [0.25, 2.98], [0, 3.05]], 9, PC.wood);
  k.box(0, 2.62, -0.48, 0.14, 0.14, 0.3, PC.woodDark); // the windshaft
  k.box(0, 0, -0.64, 0.32, 0.55, 0.06, PC.ink);
  k.box(0.0, 1.2, -0.56, 0.18, 0.22, 0.04, PC.ink);
  // the miller's store and his sacks
  k.home(1.05, 0.45, 0.85, 0.7, 0.55, 0.45, PC.plasterWarm, PC.thatch, Math.PI / 2, PC.timber);
  for (let i = 0; i < 3; i++) k.lathe(-0.75 + i * 0.2, -0.55, [[0.08, 0], [0.1, 0.12], [0.06, 0.22]], 6, PC.canvas);
};

/** The four sails in the hub's own frame: blades radiating in the XY plane
 *  (a vertical plane facing -Z), turned by the roll. */
export function sailsGeo(): Geo {
  const k = new Kit();
  const L = 1.75;
  for (let i = 0; i < 4; i++) {
    const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
    const ux = Math.cos(a);
    const uy = Math.sin(a);
    const vx = -uy;
    const vy = ux;
    const P = (r: number, s: number, z: number): [number, number, number] => [ux * r + vx * s, uy * r + vy * s, z];
    // the stock
    k.quad(P(0, -0.04, -0.02), P(L, -0.04, -0.02), P(L, 0.04, -0.02), P(0, 0.04, -0.02), PC.woodDark, [0, 0, -1]);
    k.quad(P(0, -0.04, -0.02), P(L, -0.04, -0.02), P(L, 0.04, -0.02), P(0, 0.04, -0.02), PC.woodDark, [0, 0, 1]);
    // the sailcloth on its lattice, to one side of the stock
    k.quad(P(0.38, 0.05, -0.01), P(L, 0.05, -0.01), P(L, 0.42, -0.01), P(0.38, 0.36, -0.01), PC.sail, [0, 0, -1]);
    k.quad(P(0.38, 0.05, -0.01), P(L, 0.05, -0.01), P(L, 0.42, -0.01), P(0.38, 0.36, -0.01), PC.canvasDark, [0, 0, 1]);
  }
  k.lathe(0, 0, [[0.1, -0.08], [0.1, 0.08]], 6, PC.woodDark);
  return geoOf(k);
}

const watermill: Author = (k) => {
  k.box(0, FOUND, 0, 1.6, 0.55 - FOUND, 1.15, PC.stoneLight);
  k.box(0, 0.55, 0, 1.6, 0.55, 1.15, PC.plasterWarm);
  k.gable(0, 1.1, 0, 1.6, 1.15, 0.72, PC.tile, PC.plasterWarm, 0, 0.14);
  k.box(-0.3, 0, -0.59, 0.3, 0.55, 0.04, PC.ink);
  // the race under the wheel, and the wheel's housing posts
  k.rect(WHEEL_HUB.x, 0, 0.45, 2.6, 0.04, PC.water);
  k.box(WHEEL_HUB.x + 0.24, FOUND * 0.3, -0.5, 0.06, 0.95, 0.06, PC.woodDark);
  k.box(WHEEL_HUB.x + 0.24, FOUND * 0.3, 0.5, 0.06, 0.95, 0.06, PC.woodDark);
  for (let i = 0; i < 3; i++) k.lathe(-0.6 + i * 0.22, 0.85, [[0.08, 0], [0.1, 0.12], [0.06, 0.22]], 6, PC.canvas);
};

/** The undershot wheel in its axle's frame: the axle along X, paddles
 *  radiating in the YZ plane, turned by a rotation about X. */
export function wheelGeo(): Geo {
  const k = new Kit();
  const R = 0.62;
  const W = 0.22;
  const n = 10;
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    const a1 = ((i + 1) / n) * Math.PI * 2;
    const P = (r: number, ang: number, x: number): [number, number, number] => [x, Math.sin(ang) * r, Math.cos(ang) * r];
    // the rims, both sides
    for (const x of [-W, W]) {
      k.quad(P(R * 0.86, a, x), P(R * 0.86, a1, x), P(R, a1, x), P(R, a, x), PC.wood, [Math.sign(x), 0, 0]);
    }
    // the paddle
    k.quad(P(R * 0.62, a, -W), P(R * 1.08, a, -W), P(R * 1.08, a, W), P(R * 0.62, a, W), PC.timber, [0, Math.cos(a), -Math.sin(a)]);
    k.quad(P(R * 0.62, a, -W), P(R * 1.08, a, -W), P(R * 1.08, a, W), P(R * 0.62, a, W), PC.timber, [0, -Math.cos(a), Math.sin(a)]);
    // a spoke
    if (i % 2 === 0) {
      k.quad(P(0, a, W * 0.9), P(R * 0.88, a, W * 0.9), P(R * 0.88, a + 0.12, W * 0.9), P(0, a + 0.12, W * 0.9), PC.woodDark, [1, 0, 0]);
      k.quad(P(0, a, -W * 0.9), P(R * 0.88, a, -W * 0.9), P(R * 0.88, a + 0.12, -W * 0.9), P(0, a + 0.12, -W * 0.9), PC.woodDark, [-1, 0, 0]);
    }
  }
  k.log(0, 0, 0, W * 2.6, 0.07, 6, PC.woodDark);
  return geoOf(k);
}

const kiln: Author = (k, g) => {
  for (const [x, z, r] of [[-0.45, 0.1, 0.75], [0.75, 0.55, 0.55]] as const) {
    k.lathe(x, z, [[r, FOUND * 0.2], [r * 0.92, 0.25], [r * 0.6, 0.52], [0, 0.68]], 9, PC.earthDark);
    g.box(x + r * 0.3, 0.05, z - r * 0.82, 0.14, 0.1, 0.06, PC.ember, 0.3);
  }
  // the smoke, rising and leaning off with the wind
  const puffs: [number, number, number, number][] = [[-0.45, 0.75, 0.1, 0.22], [-0.38, 1.15, 0.12, 0.28], [-0.25, 1.6, 0.16, 0.32], [-0.05, 2.05, 0.22, 0.34], [0.2, 2.45, 0.3, 0.3]];
  for (const [x, y, z, r] of puffs) k.lathe(x, z, [[r * 0.4, y - r * 0.5], [r, y], [r * 0.4, y + r * 0.55]], 6, PC.smoke);
  woodpile(k, -0.3, -1.0, 0.1, 4);
  woodpile(k, 0.6, -0.75, -0.3, 3);
  k.tent(1.35, -0.3, 0.75, 0.6, 0.5, PC.thatchOld, Math.PI / 2, PC.wood);
  k.tree(-1.6, 0.8, 2.0, PC.leafDark);
};

// --- the towers ----------------------------------------------------------------------

const ranger: Author = (k) => {
  for (const sx of [-0.42, 0.42]) for (const sz of [-0.42, 0.42]) k.box(sx * 0.9, FOUND * 0.3, sz * 0.9, 0.09, 2.5 - FOUND * 0.3, 0.09, PC.wood);
  // cross-bracing (two X's)
  k.slab([-0.38, -0.38], [0.38, -0.38], 0.05, 0.7, 0.06, PC.woodDark);
  k.slab([-0.38, 0.38], [0.38, 0.38], 0.05, 1.5, 0.06, PC.woodDark);
  k.box(0, 2.45, 0, 1.15, 0.08, 1.15, PC.timber);
  k.box(0, 2.53, -0.55, 1.15, 0.32, 0.05, PC.wood);
  k.box(0, 2.53, 0.55, 1.15, 0.32, 0.05, PC.wood);
  for (const sx of [-0.52, 0.52]) for (const sz of [-0.52, 0.52]) k.box(sx, 2.53, sz, 0.06, 0.75, 0.06, PC.woodDark);
  k.pyramid(0, 3.25, 0, 1.4, 1.4, 0.75, PC.shingle, Math.PI / 4);
  k.slab([0.3, -0.45], [0.55, -1.1], 0.12, 0.0, 0.06, PC.timber); // the ladder's foot
  k.box(0.42, 0, -0.75, 0.2, 2.4, 0.04, PC.timber, -0.35);
  k.home(-1.1, 0.4, 0.95, 0.75, 0.55, 0.45, PC.wood, PC.moss, Math.PI / 2);
  k.pennant(0, 0, 4.0, 0.7, 0.35, PC.leaf, 0.3, PC.woodDark);
};

const watchtower: Author = (k) => {
  const R = 0.72;
  k.frustum(0, FOUND, 0, R * 1.05, R, 1.6 - FOUND, 10, PC.stone, PC.stoneDark);
  // the broken top: jagged merlons of different heights round the rim
  const tops = [2.7, 2.35, 1.9, 2.1, 2.9, 3.05, 2.5, 1.8, 2.2, 2.6];
  for (let i = 0; i < tops.length; i++) {
    const a = (i / tops.length) * Math.PI * 2;
    k.box(Math.cos(a) * R * 0.86, 1.6, Math.sin(a) * R * 0.86, 0.44, tops[i] - 1.6, 0.3, i % 3 === 0 ? PC.stoneDark : PC.stone, -a + Math.PI / 2);
  }
  k.box(0, 0, -R, 0.34, 0.65, 0.06, PC.ink);
  k.box(0.2, 1.9, -R * 0.95, 0.12, 0.28, 0.05, PC.ink);
  // ivy, and the fallen stones
  k.box(-0.45, 0.4, -0.5, 0.35, 1.3, 0.05, PC.leafDark, 0.6);
  k.box(0.55, 1.2, -0.42, 0.25, 0.9, 0.05, PC.leaf, -0.7);
  for (const [x, z, s] of [[1.1, -0.4, 0.25], [1.35, 0.1, 0.18], [-1.0, -0.8, 0.22], [0.8, 0.9, 0.2]] as const) k.box(x, FOUND * 0.2, z, s * 1.4, s - FOUND * 0.2, s, PC.stone, x * 2);
  k.bush(-1.1, 0, 0.6, 0.45, 0.6, PC.leaf);
};

const lighthouse: Author = (k, g) => {
  const H = 4.2;
  // the tower in bands, white and red
  const bands: [number, number, Color3][] = [[FOUND, 1.0, PC.limewash], [1.0, 1.55, PC.red], [1.55, 2.7, PC.limewash], [2.7, 3.25, PC.red], [3.25, H, PC.limewash]];
  const rAt = (y: number) => 0.7 - (Math.max(0, y) / H) * 0.26;
  for (const [y0, y1, c] of bands) k.frustum(0, y0, 0, rAt(y0), rAt(y1), y1 - y0, 10, c);
  k.lathe(0, 0, [[0.62, H], [0.62, H + 0.08]], 10, PC.ink); // the gallery
  k.box(0, 0, -0.68, 0.3, 0.6, 0.06, PC.ink);
  k.box(0, 2.0, -0.55, 0.12, 0.25, 0.05, PC.ink);
  g.lathe(0, 0, [[0.36, H + 0.08], [0.36, H + 0.55]], 8, PC.gold, 1, 1, 0, false);
  k.lathe(0, 0, [[0.45, H + 0.55], [0.0, H + 0.95]], 8, PC.ink);
  k.box(0, H + 0.95, 0, 0.05, 0.25, 0.05, PC.ink);
  // the keeper's cottage
  k.home(1.15, 0.35, 1.0, 0.75, 0.6, 0.45, PC.limewash, PC.slate, Math.PI / 2);
  k.rock(-1.1, 0.4, 0.5, 0.45, PC.rock, 0.2);
  k.rock(-0.9, -0.7, 0.35, 0.3, PC.rockDark, 1.1);
};

// --- the old places -----------------------------------------------------------------

const ruins: Author = (k) => {
  const walls: [P2, P2, number][] = [
    [[-1.4, -0.9], [-0.2, -0.9], 0.9],
    [[0.5, -0.9], [1.4, -0.9], 0.45],
    [[1.4, -0.9], [1.4, 0.4], 0.7],
    [[-1.4, -0.9], [-1.4, 1.0], 1.2],
    [[-1.4, 1.0], [0.3, 1.0], 0.55],
  ];
  for (const [a, b, h] of walls) k.slab(a, b, 0.22, FOUND * 0.3, h - FOUND * 0.3, PC.stone, PC.stoneDark);
  // the standing arch
  k.box(-0.15, FOUND * 0.3, 0.1, 0.24, 1.55 - FOUND * 0.3, 0.24, PC.stoneLight);
  k.box(0.55, FOUND * 0.3, 0.1, 0.24, 1.55 - FOUND * 0.3, 0.24, PC.stoneLight);
  k.box(0.2, 1.55, 0.1, 0.95, 0.24, 0.26, PC.stoneLight);
  for (const [x, z, s] of [[0.9, -0.3, 0.2], [-0.8, 0.3, 0.24], [1.0, 0.75, 0.18]] as const) k.box(x, FOUND * 0.2, z, s * 1.3, s - FOUND * 0.2, s, PC.stone, x);
  // the trees grown up through it
  k.tree(-0.6, 0.35, 2.1, PC.leaf);
  k.tree(0.95, 0.2, 1.7, PC.leafDark);
  k.bush(-1.1, 0, -0.45, 0.4, 0.5, PC.leaf);
  k.bush(1.0, 0, -0.5, 0.35, 0.45, PC.leafDark);
};

const battlefield: Author = (k) => {
  const stones: [number, number, number, number][] = [[-1.0, 0.5, 1.2, 0.2], [-0.3, 0.9, 1.5, -0.1], [0.5, 0.8, 1.1, 0.3], [1.1, 0.3, 1.3, -0.25]];
  for (const [x, z, h, yaw] of stones) k.box(x, FOUND * 0.3, z, 0.32, h - FOUND * 0.3, 0.2, PC.rockLight, yaw, PC.rock);
  for (const [x, z, r] of [[-1.2, -0.6, 0.38], [0.2, -0.3, 0.45], [1.3, -0.8, 0.32]] as const) k.lathe(x, z, [[r, FOUND * 0.2], [r * 0.7, r * 0.6], [0, r * 1.1]], 6, PC.stone);
  // a rusted blade and a broken spear in the grass
  k.slab([-0.6, -0.9], [-0.1, -1.0], 0.04, 0.02, 0.03, PC.rust);
  k.box(0.85, FOUND * 0.2, -0.15, 0.04, 0.9, 0.04, PC.wood, 0.4);
};

const barrow: Author = (k) => {
  k.lathe(0, 0.2, [[1.0, FOUND * 0.3], [0.95, 0.25], [0.7, 0.55], [0.0, 0.7]], 10, mix(PC.grass, PC.leaf, 0.4), 1.4, 1.0, 0.1);
  // the stone door at its east end, facing the camera
  k.box(-0.3, FOUND * 0.3, -0.75, 0.18, 0.62 - FOUND * 0.3, 0.18, PC.rockLight);
  k.box(0.3, FOUND * 0.3, -0.75, 0.18, 0.62 - FOUND * 0.3, 0.18, PC.rockLight);
  k.box(0, 0.62, -0.75, 0.85, 0.16, 0.26, PC.rockLight);
  k.box(0, 0, -0.73, 0.42, 0.55, 0.05, PC.ink);
  k.box(1.3, FOUND * 0.3, -0.6, 0.2, 1.0, 0.16, PC.rock, 0.3);
};

const cave: Author = (k) => {
  k.rock(0, 0.35, 1.25, 1.35, PC.rock, 0.1, 1.15, 0.8);
  k.rock(-1.1, 0.5, 0.75, 0.9, PC.rockDark, 1.0);
  k.rock(1.05, 0.6, 0.7, 0.8, PC.rockLight, 2.0);
  // the dark mouth
  k.tri([-0.45, 0, -0.62], [0.45, 0, -0.62], [0, 0.85, -0.55], PC.ink, [0, 0.1, -1]);
  k.quad([-0.45, 0, -0.62], [0.45, 0, -0.62], [0.32, 0.5, -0.6], [-0.32, 0.5, -0.6], PC.ink, [0, 0, -1]);
  for (const [x, z, s] of [[-0.8, -0.9, 0.2], [0.9, -0.85, 0.15], [0.3, -1.1, 0.12]] as const) k.rock(x, z, s, s * 0.8, PC.rockDark, x);
  k.bush(-1.5, 0, -0.3, 0.35, 0.5, PC.leafDark);
};

const cove: Author = (k) => {
  // a rock arch over the water's edge
  k.rock(-0.95, 0.4, 0.75, 1.5, PC.rock, 0.3, 1, 1);
  k.rock(0.95, 0.4, 0.7, 1.4, PC.rockDark, 1.4, 1, 1);
  k.box(0, 1.15, 0.4, 2.0, 0.42, 0.75, PC.rock, 0.05, PC.grass);
  k.rect(0, 0.6, 1.2, 1.4, 0.02, PC.waterDark);
  boat(k, 0.1, -0.4, 0.3);
  crates(k, -1.2, -0.75, 3);
  barrels(k, 1.0, -0.8, 3);
};

const quarry: Author = (k) => {
  // the cut face in three terraces, pale and fresh
  const steps: [number, number, number][] = [[0.95, 1.45, 0.2], [0.55, 1.05, 0.65], [0.15, 0.6, 1.05]];
  for (const [z, h, y] of steps) k.box(0, FOUND * 0.2, z, 3.0 - y * 0.6, h - FOUND * 0.2, 0.42, PC.rockLight, 0, mix(PC.rockLight, PC.salt, 0.4));
  k.rect(0, -0.45, 2.8, 1.0, 0.03, PC.gravel);
  // blocks, a crane, a cart
  for (const [x, z, s] of [[-0.9, -0.5, 0.3], [-0.55, -0.6, 0.26], [-0.72, -0.48, 0.24]] as const) k.box(x, FOUND * 0.1 + (s === 0.24 ? 0.28 : 0), z, s * 1.2, s, s, PC.stoneWhite, 0.2);
  k.box(0.8, FOUND * 0.3, -0.45, 0.08, 1.8, 0.08, PC.woodDark);
  k.slab([0.8, -0.45], [0.2, -0.9], 0.06, 1.65, 0.06, PC.woodDark);
  k.box(0.2, 1.0, -0.9, 0.02, 0.65, 0.02, PC.ink);
  k.box(1.25, 0.2, -1.0, 0.55, 0.22, 0.38, PC.wood, 0.3);
  k.log(1.25, 0.14, -1.0, 0.5, 0.14, 7, PC.woodDark, 0.3 + Math.PI / 2);
};

const mineshaft: Author = (k) => {
  // the headframe: an A-frame of timbers over the collar, a wheel at its head
  for (const sx of [-0.45, 0.45]) {
    k.slab([sx, -0.35], [sx * 0.35, 0.0], 0.09, FOUND * 0.3, 2.3, PC.wood);
    k.slab([sx, 0.35], [sx * 0.35, 0.0], 0.09, FOUND * 0.3, 2.3, PC.wood);
  }
  k.box(0, 2.0, 0, 0.42, 0.42, 0.06, PC.woodDark);
  k.lathe(0, 0, [[0.28, 1.96], [0.28, 2.02]], 10, PC.ink, 1, 0.3);
  k.box(0, 0.02, 0, 0.6, 0.12, 0.6, PC.earthDark);
  k.rect(0, 0, 0.42, 0.42, 0.15, PC.ink);
  k.lathe(1.15, 0.45, [[0.75, FOUND * 0.2], [0.55, 0.35], [0, 0.85]], 7, PC.rockDark);
  k.home(-1.15, 0.4, 0.85, 0.7, 0.55, 0.4, PC.wood, PC.shingle, Math.PI / 2);
  k.box(0.6, 0.15, -0.75, 0.42, 0.22, 0.3, PC.rust, 0.1);
};

const monastery: Author = (k) => {
  // the church: nave, and a bell tower at its west end
  k.home(0.2, 0.75, 2.5, 1.0, 1.2, 0.75, PC.stoneWhite, PC.slate, 0);
  k.box(-1.25, FOUND, 0.75, 0.75, 2.4 - FOUND, 0.75, PC.stoneWhite);
  k.pyramid(-1.25, 2.4, 0.75, 0.85, 0.85, 0.9, PC.slate);
  k.lathe(1.45, 0.75, [[0.5, FOUND], [0.5, 1.1], [0.0, 1.55]], 8, (i) => (i === 0 ? PC.stoneWhite : PC.slate), 1, 1, 0, false);
  // the cloister: low ranges round a green court
  k.rect(0.2, -0.65, 1.7, 1.2, 0.04, mix(PC.grass, PC.leaf, 0.2));
  k.home(0.2, -1.45, 2.3, 0.5, 0.65, 0.35, PC.stoneLight, PC.tile, 0);
  k.home(-0.88, -0.65, 1.2, 0.5, 0.65, 0.35, PC.stoneLight, PC.tile, Math.PI / 2);
  k.home(1.28, -0.65, 1.2, 0.5, 0.65, 0.35, PC.stoneLight, PC.tile, Math.PI / 2);
  k.box(0.2, 0, -1.71, 0.32, 0.45, 0.04, PC.ink);
  k.lathe(0.2, -0.65, [[0.1, 0], [0.1, 0.18]], 6, PC.stone); // the well
  // the precinct wall and its garden
  k.run([[-1.9, -2.0], [2.0, -2.0]], 0.12, 0.35, PC.stone, PC.stoneLight);
  k.run([[2.0, -2.0], [2.0, 1.6], [-1.9, 1.6], [-1.9, -2.0]], 0.12, 0.35, PC.stone, PC.stoneLight);
  for (let i = 0; i < 3; i++) k.rect(1.65, 0.0 + i * 0.32 - 0.6, 0.45, 0.22, 0.04, i % 2 ? PC.leaf : PC.earth);
};

const crag: Author = (k) => {
  k.rock(0, 0, 1.15, 1.6, PC.rockDark, 0.2, 1, 1);
  k.lathe(0.1, 0.05, [[0.75, 1.2], [0.55, 2.4], [0.38, 3.4], [0.16, 4.0]], 6, (i) => (i < 1 ? PC.rock : PC.rockLight), 1, 0.85, 0.5);
  k.rock(0.9, 0.6, 0.6, 1.2, PC.rock, 1.5);
  k.rock(-0.85, 0.5, 0.5, 0.9, PC.rockDark, 2.4);
  // the nest at its top
  k.lathe(0.12, 0.05, [[0.42, 3.95], [0.5, 4.12], [0.3, 4.15]], 8, PC.woodDark, 1, 1, 0, false);
  k.lathe(0.12, 0.05, [[0.3, 4.04], [0.0, 4.06]], 8, PC.earthDark);
  for (const [x, z] of [[-0.4, -0.9], [0.5, -1.0], [0.0, -1.2]] as const) k.box(x, 0, z, 0.25, 0.05, 0.05, PC.bone, x * 3);
};

const ferry: Author = (k) => {
  // the landing stage on its piles, the raft on its rope
  k.box(0, 0.12, -0.2, 0.75, 0.08, 1.3, PC.timber);
  for (const z of [-0.6, 0.15]) for (const x of [-0.3, 0.3]) k.box(x, FOUND, z, 0.08, 0.15 - FOUND, 0.08, PC.woodDark);
  k.box(1.05, 0.04, 0.35, 1.0, 0.1, 0.75, PC.wood);
  k.box(1.05, 0.14, 0.02, 1.0, 0.18, 0.04, PC.woodDark);
  k.box(1.05, 0.14, 0.7, 1.0, 0.18, 0.04, PC.woodDark);
  k.box(-0.15, FOUND * 0.3, 0.75, 0.12, 1.0, 0.12, PC.woodDark);
  k.slab([-0.15, 0.75], [2.6, 0.75], 0.025, 0.72, 0.025, PC.ink);
  k.home(-1.15, -0.3, 0.9, 0.7, 0.55, 0.42, PC.plasterWarm, PC.thatch, Math.PI / 2, PC.timber);
  k.box(-0.5, FOUND * 0.3, -0.95, 0.06, 0.9, 0.06, PC.woodDark);
  k.box(-0.5, 0.75, -0.95, 0.3, 0.06, 0.03, PC.wood);
};

const peat: Author = (k) => {
  k.rect(0, 0, 3.4, 2.2, 0.025, PC.peat);
  for (let i = 0; i < 3; i++) k.rect(-0.9 + i * 0.95, 0.15, 0.55, 1.5, 0.035, i === 1 ? PC.waterDark : mix(PC.peat, PC.ink, 0.35));
  // the turves stacked to dry
  for (let s = 0; s < 4; s++) {
    const x = -1.2 + s * 0.8;
    for (let i = 0; i < 4; i++) k.box(x + (i % 2) * 0.12 - 0.06, (i > 1 ? 0.13 : 0) + FOUND * 0.05, -0.9 + (i % 2) * 0.06, 0.22, 0.13, 0.12, PC.peat, (i % 2) * 0.6);
  }
  k.tent(1.45, 0.9, 0.7, 0.55, 0.45, PC.thatchOld, Math.PI / 2, PC.wood);
  for (let i = 0; i < 6; i++) k.box(-1.6 + i * 0.1, FOUND * 0.2, 1.0 - (i % 2) * 0.08, 0.03, 0.45 + (i % 3) * 0.12, 0.03, PC.leafDark);
};

const saltpans: Author = (k) => {
  const W = 3.6;
  const D = 2.4;
  k.rect(0, 0, W + 0.2, D + 0.2, 0.025, PC.earth);
  const nx = 4;
  const nz = 3;
  for (let i = 0; i < nx; i++) {
    for (let j = 0; j < nz; j++) {
      const x = -W / 2 + (i + 0.5) * (W / nx);
      const z = -D / 2 + (j + 0.5) * (D / nz);
      const ripe = (i + j * 2) % 3 === 0;
      k.rect(x, z, W / nx - 0.14, D / nz - 0.14, 0.04, ripe ? PC.salt : mix(PC.water, PC.salt, 0.15 + ((i * 7 + j * 3) % 4) * 0.12));
    }
  }
  for (const [x, z, r] of [[1.25, -1.6, 0.3], [0.65, -1.65, 0.24], [1.6, -1.25, 0.2]] as const) k.lathe(x, z, [[r, FOUND * 0.1], [0, r * 1.2]], 7, PC.salt);
  k.home(-1.35, -1.65, 1.0, 0.7, 0.55, 0.4, PC.stoneLight, PC.thatchOld, 0);
  k.box(-1.0, 0.95, -1.5, 0.15, 0.45, 0.15, PC.stoneDark);
};

const shipwreck: Author = (k) => {
  hull(k, 0, 0, 1.6, 0.6, 0.6, 0.55, true);
  // the fallen mast and a spar
  k.slab([0.2, 0.3], [-1.6, 1.3], 0.08, 0.05, 0.08, PC.wood);
  k.slab([-0.6, 0.9], [-0.8, 0.2], 0.05, 0.05, 0.05, PC.wood);
  k.box(-1.1, 0.02, 1.0, 0.7, 0.03, 0.45, PC.sail, 0.5);
  barrels(k, 1.2, -0.8, 2);
  k.rock(1.4, 0.6, 0.35, 0.35, PC.rockDark, 0.4);
  k.rock(-1.2, -0.6, 0.3, 0.25, PC.rock, 1.0);
};

const vineyard: Author = (k) => {
  k.home(-0.95, 0.35, 1.3, 1.0, 0.72, 0.58, PC.stoneLight, PC.tile, 0, PC.timber);
  k.box(-0.95, 0, -0.17, 0.28, 0.48, 0.04, PC.ink);
  barrels(k, -1.25, -0.55, 2);
  for (let r = 0; r < 4; r++) {
    const z = -0.75 + r * 0.52;
    const y = r * 0.14;
    k.box(0.85, FOUND * 0.15, z, 1.75, y + 0.08 - FOUND * 0.15, 0.42, PC.earth, 0, PC.grass);
    k.box(0.85, y + 0.14, z, 1.55, 0.24, 0.16, r % 2 ? PC.leaf : PC.leafDark);
    for (const sx of [0.15, 0.85, 1.55]) k.box(sx, y + 0.05, z, 0.05, 0.38, 0.05, PC.woodDark);
  }
};

// --- the places the map already knows ------------------------------------------------

const inn: Author = (k, g) => {
  // a long two-storey house under its mossy roof, the stable range beside it
  k.home(0, 0.2, 2.6, 1.3, 1.45, 0.85, PC.plasterWarm, PC.moss, 0, PC.timber);
  k.box(-0.95, 1.45, 0.6, 0.32, 0.95, 0.32, PC.stoneDark);
  k.box(0.35, 0, -0.46, 0.42, 0.7, 0.05, PC.ink);
  for (const x of [-0.75, 0.0, 0.85]) k.box(x, 0.95, -0.46, 0.22, 0.24, 0.04, PC.ink);
  g.box(-0.4, 0.3, -0.465, 0.24, 0.24, 0.03, PC.ember);
  k.home(1.85, 1.15, 0.8, 1.8, 0.75, 0.5, PC.wood, PC.thatchOld, Math.PI / 2);
  // the sign at the road, and the yard wall
  k.box(1.55, FOUND * 0.3, -1.15, 0.1, 1.9, 0.1, PC.wood);
  k.box(1.3, 1.75, -1.15, 0.6, 0.08, 0.08, PC.wood);
  k.box(1.15, 1.2, -1.15, 0.45, 0.45, 0.06, PC.gold);
  k.run([[-1.5, 1.0], [-1.5, 2.1], [1.4, 2.1]], 0.12, 0.35, PC.stone, PC.stoneLight);
  k.lathe(-0.9, 1.5, [[0.14, 0], [0.14, 0.2]], 6, PC.stone);
  barrels(k, -1.4, -0.55, 2);
};

const mine: Author = (k) => {
  // the spoil-hill with the timbered adit cut into its south face
  k.lathe(0, 0.55, [[1.55, FOUND * 0.3], [1.3, 0.6], [0.7, 1.35], [0, 1.65]], 8, PC.rockDark, 1.15, 1.0, 0.2);
  k.box(0, FOUND * 0.2, -0.85, 0.6, 0.75 - FOUND * 0.2, 0.08, PC.ink);
  for (const sx of [-1, 1]) k.box(sx * 0.36, FOUND * 0.3, -0.9, 0.12, 0.85 - FOUND * 0.3, 0.12, PC.wood);
  k.box(0, 0.82, -0.9, 0.9, 0.14, 0.16, PC.wood);
  // the rails out of it, an ore cart, the spoil
  k.slab([-0.15, -0.9], [-0.15, -2.0], 0.04, 0.02, 0.03, PC.rust);
  k.slab([0.15, -0.9], [0.15, -2.0], 0.04, 0.02, 0.03, PC.rust);
  k.box(0, 0.08, -1.55, 0.42, 0.28, 0.5, PC.rust);
  k.lathe(0, -1.55, [[0.16, 0.36], [0, 0.48]], 6, PC.gold, 1.2, 1.4);
  k.lathe(1.45, -0.9, [[0.7, FOUND * 0.2], [0.45, 0.35], [0, 0.65]], 7, PC.earthDark);
  // the headframe beside the hill
  for (const sx of [-0.3, 0.3]) k.slab([-1.3 + sx, -0.75], [-1.3 + sx * 0.3, -0.75], 0.08, FOUND * 0.3, 1.9, PC.wood);
  k.lathe(-1.3, -0.75, [[0.22, 1.72], [0.22, 1.78]], 9, PC.ink, 1, 0.25);
  k.home(-1.6, 0.6, 0.85, 0.65, 0.55, 0.4, PC.wood, PC.shingle, Math.PI / 2);
};

/** A toll house with its barrier across the road (local X is ACROSS the
 *  road; the road runs along Z): a squat gate tower, the bar, a pennant. */
function tollHouse(k: Kit, pennant: Color3, roof: Color3): void {
  k.box(-0.95, FOUND, 0, 1.15, 1.3 - FOUND, 1.05, PC.stone, 0, PC.stoneLight);
  k.pyramid(-0.95, 1.3, 0, 1.4, 1.3, 0.8, roof);
  k.box(-0.36, 0, 0, 0.05, 0.6, 0.38, PC.ink);
  // the barrier: post, striped bar across the road, its rest
  k.box(-0.25, FOUND * 0.3, -0.25, 0.14, 0.85 - FOUND * 0.3, 0.14, PC.wood);
  for (let i = 0; i < 4; i++) k.box(0.0 + i * 0.4 + 0.2, 0.72, -0.25, 0.4, 0.1, 0.1, i % 2 ? pennant : PC.limewash);
  k.box(1.75, FOUND * 0.3, -0.25, 0.1, 0.72 - FOUND * 0.3, 0.1, PC.wood);
  k.pennant(-0.95, 0, 2.05, 0.75, 0.4, pennant, 0.3, PC.woodDark);
}

const toll: Author = (k) => tollHouse(k, PC.pennant, PC.slate);

/** A pass tollgate: a stone gate across the mountain road, red-pennanted. */
const tollgate: Author = (k) => {
  for (const sx of [-1, 1]) {
    k.box(sx * 1.05, FOUND, 0, 0.75, 2.0 - FOUND, 0.9, PC.stone, 0, PC.stoneLight);
    k.pyramid(sx * 1.05, 2.0, 0, 0.9, 1.05, 0.7, PC.warn);
    k.pennant(sx * 1.05, 0, 2.7, 0.7, 0.45, PC.warn, 0.4, PC.woodDark);
  }
  k.box(0, 1.35, 0, 1.4, 0.45, 0.9, PC.stone, 0, PC.stoneLight);
  for (let i = 0; i < 4; i++) k.box(-0.52 + i * 0.35, 1.8, -0.36, 0.2, 0.2, 0.18, PC.stoneLight);
  // the bar across the road under the arch
  for (let i = 0; i < 4; i++) k.box(-0.52 + i * 0.35, 0.6, -0.5, 0.35, 0.1, 0.1, i % 2 ? PC.warn : PC.limewash);
  k.rock(-1.9, 0.4, 0.5, 0.9, PC.rockDark, 0.3);
  k.rock(1.95, 0.35, 0.55, 1.0, PC.rock, 1.3);
};

/** The same toll house for Ride & Talk: the barrier is RAISED (a striped pole
 *  standing at the far post, the road clear) so the column passes it — the
 *  bar across the road stood 0.72 high, through a mounted rider's horse. */
const tollOpen: Author = (k) => {
  k.box(-0.95, FOUND, 0, 1.15, 1.3 - FOUND, 1.05, PC.stone, 0, PC.stoneLight);
  k.pyramid(-0.95, 1.3, 0, 1.4, 1.3, 0.8, PC.slate);
  k.box(-0.36, 0, 0, 0.05, 0.6, 0.38, PC.ink);
  // the near post, bare, and the bar stood up at the far one
  k.box(-0.25, FOUND * 0.3, -0.25, 0.14, 0.85 - FOUND * 0.3, 0.14, PC.wood);
  k.box(1.75, FOUND * 0.3, -0.25, 0.12, 0.5 - FOUND * 0.3, 0.12, PC.wood);
  for (let i = 0; i < 4; i++) k.box(1.75, 0.5 + i * 0.4, -0.25, 0.1, 0.4, 0.1, i % 2 ? PC.pennant : PC.limewash);
  k.pennant(-0.95, 0, 2.05, 0.75, 0.4, PC.pennant, 0.3, PC.woodDark);
};

/** The pass tollgate for Ride & Talk: the arch raised and the towers set
 *  wide enough for a mounted pair to ride through, the bar stood aside. */
const tollgateOpen: Author = (k) => {
  for (const sx of [-1, 1]) {
    k.box(sx * 1.85, FOUND, 0, 0.75, 2.0 - FOUND, 0.9, PC.stone, 0, PC.stoneLight);
    k.pyramid(sx * 1.85, 2.0, 0, 0.9, 1.05, 0.7, PC.warn);
    k.pennant(sx * 1.85, 0, 2.7, 0.7, 0.45, PC.warn, 0.4, PC.woodDark);
  }
  // the lintel, high over a rider's head, with its merlons
  k.box(0, 2.75, 0, 3.2, 0.45, 0.9, PC.stone, 0, PC.stoneLight);
  for (let i = 0; i < 8; i++) k.box(-1.4 + i * 0.4, 3.2, -0.36, 0.22, 0.2, 0.18, PC.stoneLight);
  // the bar, stood up at the east tower
  for (let i = 0; i < 4; i++) k.box(1.4, 0.2 + i * 0.4, -0.5, 0.1, 0.4, 0.1, i % 2 ? PC.warn : PC.limewash);
  k.rock(-2.9, 0.4, 0.5, 0.9, PC.rockDark, 0.3);
  k.rock(2.95, 0.35, 0.55, 1.0, PC.rock, 1.3);
};

/** A model key: a landmark family, the inn and the mine, and the toll
 *  models' Ride & Talk variants (barrier raised). */
export type ModelKey = Family | 'inn' | 'mine' | 'tollOpen' | 'tollgateOpen';

const AUTHORS: Record<ModelKey, Author> = {
  tollOpen, tollgateOpen,
  hunter, shepherd, alpine, fishing, witch, logging, nomad, pearl, scavenger, bandit,
  farmstead, pasture, windmill, watermill, kiln, ranger, watchtower, lighthouse, ruins,
  battlefield, barrow, cave, cove, quarry, mineshaft, monastery, crag, ferry, peat,
  saltpans, shipwreck, vineyard, toll, tollgate, hut, inn, mine,
};

const defs = new Map<string, ModelDef>();
/** A family's model (and its lit parts), authored once per session. */
export function modelDef(key: ModelKey): ModelDef {
  let d = defs.get(key);
  if (!d) {
    const k = new Kit();
    const g = new Kit();
    AUTHORS[key](k, g);
    d = { body: geoOf(k), glow: g.idx.length ? geoOf(g) : null };
    defs.set(key, d);
  }
  return d;
}

// --- the wilderness cairns ---------------------------------------------------------------

/** A wilderness point's marker: a cairn of stones, a post with the biome's
 *  pennant, and its small sign beside it (a tree, a sheaf, a peak, gorse,
 *  reeds, a wave). ~2.2 tall: readable from the county's survey height. */
export function cairnDef(b: BiomeKind): ModelDef {
  const key = `cairn:${b.kind}`;
  let d = defs.get(key);
  if (d) return d;
  const k = new Kit();
  const colour = Color3.FromHexString(b.colour);
  const big = b.glyph === 'summit';
  const s = big ? 1.25 : 1;
  // the cairn, three courses
  k.lathe(0, 0, [[0.42 * s, FOUND * 0.3], [0.4 * s, 0.18 * s]], 7, PC.rock);
  k.lathe(0, 0, [[0.32 * s, 0.18 * s], [0.28 * s, 0.36 * s]], 7, PC.rockLight, 1, 1, 0.4);
  k.lathe(0, 0, [[0.2 * s, 0.36 * s], [0.0, 0.58 * s]], 6, PC.rock, 1, 1, 0.9);
  // the post and its pennant in the biome's colour
  k.pennant(0.05, -0.05, 0.5 * s, 1.55, 0.5, colour, 0.35, PC.woodDark);
  // a band of the same colour round the cairn's middle course
  k.lathe(0, 0, [[0.33 * s, 0.2 * s], [0.31 * s, 0.28 * s]], 7, colour, 1, 1, 0, false);
  // the sign
  const gx = 0.62;
  const gz = 0.05;
  switch (b.glyph) {
    case 'tree':
      k.box(gx, FOUND * 0.3, gz, 0.08, 0.4, 0.08, PC.woodDark);
      k.lathe(gx, gz, [[0.32, 0.25], [0.2, 0.65], [0.1, 0.95], [0, 1.15]], 6, PC.leafDark);
      break;
    case 'sheaf':
      k.lathe(gx, gz, [[0.12, 0], [0.2, 0.3], [0.1, 0.45], [0.22, 0.7], [0, 0.8]], 6, PC.thatch);
      k.lathe(gx, gz, [[0.13, 0.28], [0.13, 0.34]], 6, PC.woodDark, 1, 1, 0, false);
      break;
    case 'peak':
      k.lathe(gx, gz, [[0.35, FOUND * 0.2], [0.2, 0.35], [0, 0.7]], 5, PC.earth, 1, 0.8);
      break;
    case 'summit':
      k.lathe(gx, gz, [[0.4, FOUND * 0.2], [0.24, 0.45], [0, 0.95]], 5, (i) => (i < 1 ? PC.rockDark : PC.snow), 1, 0.85);
      break;
    case 'gorse':
      k.bush(gx, 0, gz, 0.3, 0.45, PC.leafDark);
      k.bush(gx + 0.12, 0.25, gz - 0.1, 0.12, 0.25, PC.gold);
      break;
    case 'reeds':
      for (let i = 0; i < 7; i++) k.box(gx - 0.18 + i * 0.06, FOUND * 0.2, gz + ((i * 5) % 3) * 0.06 - 0.06, 0.035, 0.5 + ((i * 3) % 4) * 0.12, 0.035, i % 3 ? PC.leafDark : PC.ochre);
      break;
    case 'wave': {
      boat(k, gx + 0.05, gz + 0.1, 0.5, 0.3);
      break;
    }
    case 'cliff':
      k.box(gx, FOUND * 0.2, gz, 0.4, 0.75, 0.3, PC.rockLight, 0.3, PC.grass);
      break;
    default:
      break;
  }
  d = { body: geoOf(k), glow: null };
  defs.set(key, d);
  return d;
}
