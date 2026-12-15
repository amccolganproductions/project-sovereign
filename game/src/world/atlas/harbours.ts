import { Color3, Matrix, Mesh, Quaternion, Vector3 } from '@babylonjs/core';
import type { Material, Scene } from '@babylonjs/core';
import type { OverworldPayload } from '../../net/BackendAPI';
import { PALETTE } from '../../render/palette';
import type { Heightfield } from '../Heightfield';
import { IconBuilder, markerFootprint } from '../mapMarkers';
import type { Coast } from './coast';
import { sampleField } from './fields';

/**
 * HARBOURS — a timber jetty off a stone quay, and a cog moored along it, at
 * every town on the sea.
 *
 * Which towns: a Settlement whose payload says `coastal` (the backend's
 * blob.has_sea). A payload from before that flag existed has no `coastal`
 * at all, and there a Settlement within COAST_REACH of the shore stands in.
 * Settlements only — a village's jetty belongs to the county map.
 *
 * Where: the nearest point just off the shore, from the coast's signed
 * distance field, OUTSIDE the town marker's own footprint (so the quay is
 * seen beside the town, not under its walls); the jetty runs straight out
 * to sea from there (down the field's gradient) and the cog lies along it,
 * afloat at y = 0.
 */

/** A Settlement this close to the sea (map units) is a harbour town when the
 *  payload does not say. */
const COAST_REACH = 25;
/** How far from the town the shore is searched for. */
const SEARCH = 32;
/** The models are drawn this much larger than life-in-model-units, to sit
 *  beside the place markers (which the zoom draws at ~1-2.5x) and read. */
const HARBOUR_SCALE = 1.7;

export interface Harbour {
  /** The jetty's root, on the shore. */
  x: number;
  z: number;
  /** Turn about Y: the jetty's +Z runs out to sea. */
  yaw: number;
  /** Ground height at the root. */
  ground: number;
  /** Where the cog lies, and its turn. */
  cogX: number;
  cogZ: number;
  cogYaw: number;
  name: string;
}

export function findHarbours(world: OverworldPayload, coast: Coast, ground: Heightfield): Harbour[] {
  const g = coast.grid;
  const shore = (x: number, z: number) => sampleField(coast.shore, g, x, z);
  const hasFlag = world.locations.some((l) => l.coastal !== undefined);
  const out: Harbour[] = [];
  for (const l of world.locations) {
    if (l.type !== 'Settlement') continue;
    const onSea = hasFlag ? l.coastal === true : shore(l.x, l.y) < COAST_REACH;
    if (!onSea) continue;
    // The nearest texel just off the shore, clear of the town's marker.
    const clear = markerFootprint(l) * 0.95;
    let best = Infinity;
    let sx = 0;
    let sz = 0;
    const c0 = Math.max(1, Math.floor(l.x - SEARCH));
    const c1 = Math.min(g.W - 2, Math.ceil(l.x + SEARCH));
    const r0 = Math.max(1, Math.floor(l.y - SEARCH));
    const r1 = Math.min(g.H - 2, Math.ceil(l.y + SEARCH));
    for (let r = r0; r <= r1; r++) {
      for (let c = c0; c <= c1; c++) {
        const v = coast.shore[r * g.W + c];
        if (v > -0.6 || v < -1.6) continue;
        const d = Math.hypot(c - l.x, r - l.y);
        if (d < clear) continue;
        if (d < best) {
          best = d;
          sx = c;
          sz = r;
        }
      }
    }
    if (!Number.isFinite(best)) continue;
    // Seaward is down the field's gradient.
    const gx = shore(sx + 1, sz) - shore(sx - 1, sz);
    const gz = shore(sx, sz + 1) - shore(sx, sz - 1);
    const gl = Math.hypot(gx, gz) || 1;
    const ox = -gx / gl;
    const oz = -gz / gl;
    // The root: back up onto the beach.
    let rx = sx;
    let rz = sz;
    for (let k = 0; k < 12 && shore(rx, rz) < 0.3; k++) {
      rx -= ox * 0.25;
      rz -= oz * 0.25;
    }
    // The cog alongside the jetty's end, pushed out until it floats clear.
    let along = 2.7 * HARBOUR_SCALE;
    const side = 1.25 * HARBOUR_SCALE;
    let cx = rx + ox * along + oz * side;
    let cz = rz + oz * along - ox * side;
    for (let k = 0; k < 10 && shore(cx, cz) > -1.2; k++) {
      along += 0.5 * HARBOUR_SCALE;
      cx = rx + ox * along + oz * side;
      cz = rz + oz * along - ox * side;
    }
    const yaw = Math.atan2(ox, oz);
    out.push({ x: rx, z: rz, yaw, ground: ground.sample(rx, rz), cogX: cx, cogZ: cz, cogYaw: yaw, name: l.name });
  }
  return out;
}

const STONE = PALETTE.stone;
const STONE_LIGHT = Color3.FromHexString('#B9AF98');
const TIMBER = PALETTE.woodLight;
const WOOD = PALETTE.wood;
const HULL = Color3.FromHexString('#5C4430');
const HULL_DARK = Color3.FromHexString('#3E2D20');
const SAIL = Color3.FromHexString('#E6DCC2');
const STRIPE = Color3.FromHexString('#A14B36');

/** Quay and jetty: +Z out to sea from the root at the origin, deck at
 *  y = 0.35 over the water on piles. */
function jettyModel(b: IconBuilder): void {
  b.box(0, -0.9, -0.2, 2.0, 1.25, 1.1, STONE, 0, STONE_LIGHT);
  b.box(0, 0.23, 1.85, 0.7, 0.12, 3.2, TIMBER);
  for (const z of [0.8, 1.7, 2.6, 3.4]) {
    for (const x of [-0.3, 0.3]) b.box(x, -0.8, z, 0.12, 1.15, 0.12, WOOD);
  }
  // bollards and a stack of barrels on the quay
  b.box(-0.7, 0.35, 0.1, 0.18, 0.2, 0.18, WOOD);
  b.cylinder(0.55, 0.35, -0.3, 0.2, 0.34, 6, WOOD);
  b.cylinder(0.25, 0.35, -0.45, 0.18, 0.3, 6, TIMBER);
}

/** A cog: a round-built hull with castles fore and aft, one mast and a
 *  square sail with a red band. Bow toward +Z, waterline at y = 0. */
function cogModel(b: IconBuilder): void {
  const L = 1.25;
  const B = 0.5;
  const top = 0.5;
  const bot = -0.25;
  // hull sides: a hexagonal plan, deeper amidships
  const plan: [number, number][] = [
    [0, L],
    [B, L * 0.45],
    [B, -L * 0.6],
    [B * 0.7, -L],
    [-B * 0.7, -L],
    [-B, -L * 0.6],
    [-B, L * 0.45],
  ];
  for (let i = 0; i < plan.length; i++) {
    const [ax, az] = plan[i];
    const [bx, bz] = plan[(i + 1) % plan.length];
    const nx = bz - az;
    const nz = -(bx - ax);
    b.quad([ax, bot, az], [bx, bot, bz], [bx, top, bz], [ax, top, az], i === 0 || i === plan.length - 1 ? HULL_DARK : HULL, [nx, 0, nz]);
  }
  // deck
  for (let i = 1; i < plan.length - 1; i++) {
    b.tri([plan[0][0], top - 0.05, plan[0][1]], [plan[i][0], top - 0.05, plan[i][1]], [plan[i + 1][0], top - 0.05, plan[i + 1][1]], TIMBER, [0, 1, 0]);
  }
  // castles
  b.box(0, top, -L * 0.72, B * 1.5, 0.32, 0.55, HULL);
  b.box(0, top, L * 0.5, B * 1.2, 0.24, 0.4, HULL);
  // mast, yard, sail
  b.box(0, top, 0.05, 0.08, 2.1, 0.08, WOOD);
  b.box(0, top + 1.85, 0.08, 1.35, 0.07, 0.07, WOOD);
  b.box(0, top + 0.75, 0.1, 1.2, 1.08, 0.04, SAIL);
  b.box(0, top + 1.18, 0.12, 1.21, 0.22, 0.04, STRIPE);
  // a pennant at the masthead
  b.tri([0, top + 2.1, 0.05], [0, top + 1.9, 0.05], [0, top + 2.0, -0.45], STRIPE, [1, 0, 0]);
  b.tri([0, top + 2.1, 0.05], [0, top + 1.9, 0.05], [0, top + 2.0, -0.45], STRIPE, [-1, 0, 0]);
}

/** The two sources: the quays with their jetties, and the cogs. */
export function buildHarbours(scene: Scene, harbours: Harbour[], mat: Material): Mesh[] {
  if (harbours.length === 0) return [];
  const make = (name: string, model: (b: IconBuilder) => void, place: (h: Harbour) => [number, number, number, number]) => {
    const ib = new IconBuilder();
    model(ib);
    const m = ib.toMesh(name, scene);
    m.material = mat;
    m.isPickable = false;
    const buf = new Float32Array(harbours.length * 16);
    const q = new Quaternion();
    const one = new Vector3(HARBOUR_SCALE, HARBOUR_SCALE, HARBOUR_SCALE);
    const t = new Vector3();
    harbours.forEach((h, i) => {
      const [x, y, z, yaw] = place(h);
      Quaternion.RotationAxisToRef(Vector3.Up(), yaw, q);
      t.set(x, y, z);
      Matrix.Compose(one, q, t).copyToArray(buf, i * 16);
    });
    m.thinInstanceSetBuffer('matrix', buf, 16, true);
    m.freezeWorldMatrix();
    return m;
  };
  return [
    make('atlas:harbours:quay', jettyModel, (h) => [h.x, Math.max(0, h.ground) * 0.5, h.z, h.yaw]),
    make('atlas:harbours:cog', cogModel, (h) => [h.cogX, 0, h.cogZ, h.cogYaw]),
  ];
}
