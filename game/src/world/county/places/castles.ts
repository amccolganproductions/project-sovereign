import { Color3, TransformNode } from '@babylonjs/core';
import type { Mesh, Scene } from '@babylonjs/core';
import type { BackendAPI, CastleStyle, LayoutBuilding, SettlementLayout } from '../../../net/BackendAPI';
import { buildSettlementStructures } from '../../../render/settlementBuildings';
import { withTownCastle } from '../../wild/fromSettlement';
import { FOUND, Kit, PC, geoOf, mix } from './kit';
import type { ModelDef } from './models';

/**
 * THE CASTLES on the county map (design C; user decision 2, 10-04).
 *
 * A castle the player has been to — its plan AND its grounds layout cached
 * (`castle.miniature` on the county payload) — is drawn as ITSELF: the very
 * keep, curtain, towers and gatehouse the settlement tier stands up, built by
 * the settlement tier's own builder (render/settlementBuildings.ts, as the
 * interior tier's roof view reuses it in keepShell.ts) from the settlement
 * payload, which the backend serves from that cache, and scaled down to a
 * token ~11 map units across — a little taller than true, as every token on
 * the tabletop is. Opening a county never generates a castle: only a
 * `miniature: true` fort is fetched at all.
 *
 * Every other castle is the world map's fort icon grown up (mapMarkers.ts
 * buildFort: a battlemented keep, a great round tower capped and flagged, a
 * lesser drum and a curtain) at county detail — a walled bailey with corner
 * drums, a gatehouse, the keep and its great tower, a hall — in the stone,
 * roof and cone colours of its own `castle_style`, so the generic castle of
 * a granite upland count is grey and that of a limewashed lowland one cream.
 * The family the user loves: pale stone, round coned drums, slate roofs.
 */

const rgb = (v: unknown, fb: Color3): Color3 =>
  Array.isArray(v) && v.length >= 3 && v.every((x) => typeof x === 'number' && Number.isFinite(x))
    ? new Color3(Math.min(1, v[0]), Math.min(1, v[1]), Math.min(1, v[2]))
    : fb;

interface CastleColours {
  wall: Color3;
  top: Color3;
  dress: Color3;
  roof: Color3;
  cone: Color3;
  field: Color3;
  charge: Color3;
}

function coloursOf(style: CastleStyle | null | undefined): CastleColours {
  if (!style) {
    return { wall: PC.stoneWhite, top: PC.stoneLight, dress: PC.stoneLight, roof: PC.slate, cone: PC.slate, field: PC.gold, charge: PC.ink };
  }
  const stone = rgb(style.stone_tint, PC.stoneWhite);
  const wall = style.limewash ? rgb(style.limewash_tint, PC.limewash) : stone;
  const dress = rgb(style.dressing_tint, stone);
  return {
    // a shade up: the tints are albedo for a textured wall whose shade
    // averages below white; flat vertex colour reads darker at the same value
    wall: mix(wall, Color3.White(), 0.12),
    top: mix(dress, Color3.White(), 0.05),
    dress,
    roof: rgb(style.roof_tint, PC.slate),
    cone: rgb(style.cone_tint, PC.slate),
    field: style.banner ? rgb(style.banner.field, PC.gold) : PC.gold,
    charge: style.banner ? rgb(style.banner.charge, PC.ink) : PC.ink,
  };
}

/** Battlements along a run: merlons on its outer edge. */
function merlons(k: Kit, ax: number, az: number, bx: number, bz: number, y: number, ox: number, oz: number, c: Color3, step = 0.5): void {
  const len = Math.hypot(bx - ax, bz - az);
  const n = Math.max(1, Math.floor(len / step));
  const yaw = Math.atan2(-(bz - az), bx - ax);
  for (let i = 0; i < n; i++) {
    const t = (i + 0.5) / n;
    k.box(ax + (bx - ax) * t + ox, y, az + (bz - az) * t + oz, 0.24, 0.24, 0.16, c, yaw);
  }
}

/** The generic castle at county detail, in its style's colours. Footprint
 *  ~10.2 x 9.6, the great tower's banner at ~9. Gate toward -Z. */
export function genericCastleDef(style: CastleStyle | null | undefined): ModelDef {
  const c = coloursOf(style);
  const k = new Kit();
  const X = 4.3;
  const Z0 = -3.9;
  const Z1 = 4.3;
  const WH = 1.5;
  const T = 0.42;
  // the bailey's trodden floor
  k.rect(0, (Z0 + Z1) / 2, 2 * X - 0.2, Z1 - Z0 - 0.2, 0.035, mix(PC.gravel, PC.earth, 0.35));
  // the curtain, split for the gatehouse
  const runs: [number, number, number, number, number, number][] = [
    // ax, az, bx, bz, outward x, outward z
    [-X, Z0, -0.85, Z0, 0, -1],
    [0.85, Z0, X, Z0, 0, -1],
    [X, Z0, X, Z1, 1, 0],
    [X, Z1, -X, Z1, 0, 1],
    [-X, Z1, -X, Z0, -1, 0],
  ];
  for (const [ax, az, bx, bz, ox, oz] of runs) {
    k.slab([ax, az], [bx, bz], T, FOUND, WH - FOUND, c.wall, c.top);
    merlons(k, ax, az, bx, bz, WH, ox * (T / 2 - 0.08), oz * (T / 2 - 0.08), c.top);
  }
  // the corner drums under their cones
  for (const [x, z] of [[-X, Z0], [X, Z0], [X, Z1], [-X, Z1]] as const) {
    k.frustum(x, FOUND, z, 0.74, 0.68, 2.3 - FOUND, 12, c.wall, c.top);
    k.lathe(x, z, [[0.86, 2.3], [0.0, 3.65]], 12, c.cone);
  }
  // the gatehouse: two drums and the gate between, its dark arch outward
  for (const sx of [-1, 1]) {
    k.frustum(sx * 0.95, FOUND, Z0 - 0.15, 0.6, 0.55, 2.6 - FOUND, 10, c.wall, c.top);
    k.lathe(sx * 0.95, Z0 - 0.15, [[0.68, 2.6], [0.0, 3.6]], 10, c.cone);
  }
  k.box(0, FOUND, Z0 + 0.1, 1.3, 2.2 - FOUND, 1.1, c.wall, 0, c.top);
  merlons(k, -0.62, Z0 - 0.42, 0.62, Z0 - 0.42, 2.2, 0, 0, c.top, 0.42);
  k.box(0, 0, Z0 - 0.47, 0.62, 1.15, 0.06, PC.ink);
  k.box(0, 1.6, Z0 - 0.46, 0.16, 0.26, 0.05, PC.ink);
  // the keep, battlemented, door to the south
  const KX = 0.45;
  const KZ = 1.2;
  const KW = 3.0;
  const KH = 3.7;
  k.box(KX, FOUND, KZ, KW, KH - FOUND, KW, c.wall, 0, c.top);
  const h = KW / 2 - 0.1;
  merlons(k, KX - h, KZ - h, KX + h, KZ - h, KH, 0, 0, c.top);
  merlons(k, KX + h, KZ - h, KX + h, KZ + h, KH, 0, 0, c.top);
  merlons(k, KX + h, KZ + h, KX - h, KZ + h, KH, 0, 0, c.top);
  merlons(k, KX - h, KZ + h, KX - h, KZ - h, KH, 0, 0, c.top);
  k.box(KX - 0.4, 0, KZ - KW / 2 - 0.02, 0.5, 0.95, 0.05, PC.ink);
  for (const [x, y] of [[KX + 0.6, 1.5], [KX - 0.6, 2.4], [KX + 0.6, 2.6]] as const) k.box(x, y, KZ - KW / 2 - 0.02, 0.14, 0.34, 0.04, PC.ink);
  // the great tower at its back corner, capped and flagged
  const GX = KX + 1.45;
  const GZ = KZ + 1.35;
  k.frustum(GX, FOUND, GZ, 1.02, 0.95, 5.7 - FOUND, 14, c.wall, c.top);
  k.lathe(GX, GZ, [[1.18, 5.7], [0.0, 8.0]], 14, c.cone);
  k.box(GX, 7.8, GZ, 0.07, 1.25, 0.07, PC.woodDark);
  k.box(GX + 0.42, 8.55, GZ, 0.8, 0.46, 0.04, c.field);
  k.box(GX + 0.42, 8.67, GZ - 0.005, 0.8, 0.12, 0.045, c.charge);
  for (const y of [2.2, 3.6]) k.box(GX - 0.25, y, GZ - 0.97, 0.12, 0.3, 0.05, PC.ink);
  // a lesser drum at the keep's front corner
  k.frustum(KX - 1.45, FOUND, KZ - 1.4, 0.62, 0.58, 3.2 - FOUND, 10, c.wall, c.top);
  k.lathe(KX - 1.45, KZ - 1.4, [[0.74, 3.2], [0.0, 4.5]], 10, c.cone);
  // the hall along the west curtain, and a range by the east
  k.home(-2.95, 1.6, 3.4, 1.2, 1.25, 0.7, c.wall, c.roof, Math.PI / 2, undefined, 0.1);
  k.home(2.95, -1.7, 1.7, 1.05, 0.95, 0.55, c.wall, c.roof, 0, undefined, 0.1);
  k.lathe(-1.2, -1.9, [[0.16, 0], [0.16, 0.2]], 7, PC.stone); // the well
  return { body: geoOf(k), glow: null };
}

/** The generic castle's footprint radius (model units) for stacking, picking
 *  and the trees' keep-out. */
export const CASTLE_RADIUS = 5.3;
/** Its height to the banner's top. */
export const CASTLE_HEIGHT = 8.8;

// --- the miniature -----------------------------------------------------------------

/** The token's span across its curtain, map units; how much taller than true. */
const MINI_SPAN = 11;
const MINI_LIFT = 2.2;

export interface Miniature {
  root: TransformNode;
  meshes: Mesh[];
  casters: Mesh[];
  /** The token's half-span (map units). */
  radius: number;
  height: number;
  dispose(): void;
}

/** The lots that ARE the castle: its keep, curtain, towers and gatehouse,
 *  and the bailey's buildings (no garden beds, no well — dressing). */
const KEEP_SHAPES = new Set(['wall', 'tower', 'gate']);

/**
 * The true castle in miniature. Fetches the settlement payload (served from
 * cache for a `miniature: true` fort — never call it for another) and builds
 * it with the settlement tier's builder, every mesh parented under one root at
 * (x, ground, z). Null when the payload holds no castle.
 */
export async function buildMiniature(
  scene: Scene,
  api: BackendAPI,
  fortId: string,
  at: { x: number; y: number; z: number },
): Promise<Miniature | null> {
  const payload = await api.settlement(fortId);
  if (scene.isDisposed) return null;
  const src = payload.layout;
  // (PLAN_ESTATES E6) an estate fort's castle is its estate's fort lots (withTownCastle folds them in; idempotent)
  if (src?.kind === 'estate') withTownCastle(payload);
  if ((src?.kind !== 'castle_grounds' && src?.kind !== 'estate') || !src.buildings?.length) return null;
  const keep = src.buildings.find((b) => b.name === 'Keep');
  if (!keep) return null;
  // The curtain's extent decides the token's scale (the keep's, with no curtain).
  const ring = src.buildings.filter((b) => KEEP_SHAPES.has(b.shape));
  const ext = (list: LayoutBuilding[]) => {
    let x0 = Infinity;
    let x1 = -Infinity;
    let z0 = Infinity;
    let z1 = -Infinity;
    for (const b of list) {
      const r = Math.max(b.w, b.l) / 2;
      x0 = Math.min(x0, b.x - r);
      x1 = Math.max(x1, b.x + r);
      z0 = Math.min(z0, b.z - r);
      z1 = Math.max(z1, b.z + r);
    }
    return { x0, x1, z0, z1 };
  };
  const e = ext(ring.length >= 3 ? ring : [keep]);
  const span = Math.max(30, e.x1 - e.x0, e.z1 - e.z0);
  const s = MINI_SPAN / span;
  const cx = (e.x0 + e.x1) / 2;
  const cz = (e.z0 + e.z1) / 2;
  // Every lot keeps its index (the builder keys each piece's shade on it);
  // the garden beds, the well and anything outside the curtain are skipped.
  const layout: SettlementLayout = { ...src, roads: [] };
  const before = new Set(scene.meshes);
  const matsBefore = new Set(scene.materials);
  const built = buildSettlementStructures({
    scene,
    layout,
    doors: payload.doors ?? {},
    groundAt: () => 0,
    settlementType: 'Fortification',
    // (E6 review: an estate's mill or hamlet is no part of its castle's token)
    skipLot: (b) => b.shape === 'garden' || b.shape === 'well' || (src.kind === 'estate' && !b.fort_lot),
  });
  built.bodySource.isPickable = false;
  built.bodySource.thinInstanceEnablePicking = false;
  const meshes = scene.meshes.filter((m) => !before.has(m)) as Mesh[];
  // The builder makes a flat material for its mill blades, spires and domes at
  // every call (flatMat: one per call, never shared): they are this castle's,
  // and go with it. (Its kit's own — walls, roofs, details — is the scene's,
  // made once and shared by every castle built after.)
  const owned = scene.materials.filter((m) => !matsBefore.has(m) && /^mat:(millBlades|spires|faithDomes)$/.test(m.name));
  const root = new TransformNode(`places:mini:${fortId}`, scene);
  root.position.set(at.x, at.y, at.z);
  root.scaling.set(s, s * MINI_LIFT, s);
  const inner = new TransformNode(`places:mini:${fortId}:inner`, scene);
  inner.parent = root;
  inner.position.set(-cx, 0, -cz);
  for (const m of meshes) {
    m.isPickable = false;
    if (!m.parent) m.parent = inner;
    m.computeWorldMatrix(true);
    if (m.hasThinInstances) m.thinInstanceRefreshBoundingInfo(false);
  }
  const live = meshes.filter((m) => m.isEnabled());
  const casters = built.casters.filter((m) => live.includes(m));
  let maxH = 0;
  for (const b of keep.massing ?? []) maxH = Math.max(maxH, (b as { h?: number }).h ?? 0);
  return {
    root,
    meshes: live,
    casters,
    radius: (MINI_SPAN / 2) * 1.05,
    height: Math.max(3, (maxH || 16) * s * MINI_LIFT + 1.5),
    dispose: () => {
      for (const m of meshes) m.dispose(false, false);
      inner.dispose();
      root.dispose();
      for (const m of owned) if (m.getBindedMeshes().length === 0) m.dispose();
    },
  };
}

