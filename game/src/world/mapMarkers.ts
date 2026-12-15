import {
  Color3,
  Matrix,
  Mesh,
  MeshBuilder,
  PointerEventTypes,
  Quaternion,
  TransformNode,
  Vector3,
  VertexData,
} from '@babylonjs/core';
import type { AbstractMesh, Scene } from '@babylonjs/core';
import type { AdvancedDynamicTexture } from '@babylonjs/gui';
import { PALETTE, flatMat } from '../render/palette';
import { fmtLSD } from '../core/money';
import { makeWorldLabel } from './labels';
import type { OverworldPayload, WorldLocation, WorldToll } from '../net/BackendAPI';
import type { Heightfield } from './Heightfield';

/**
 * THE PLACES ON THE MAP, AS THINGS YOU CAN READ.
 *
 * They used to be one shape — a cylinder with a cone on it — in three
 * colours, and with no key a player had no way to know the gold arrows were
 * towns and the grey ones castles ("I don't know what they mean currently").
 * Each kind is now a small low-poly model of itself: a keep with its tower, a
 * walled city round a spire, a town of roofs round a church, a village of two
 * cottages, an inn with its sign out, a mine's timbered adit in its spoil-hill.
 *
 * ONE THIN-INSTANCED SOURCE PER KIND, and the colours are baked into the
 * source's vertex colours rather than carried per instance. That is a budget,
 * not a style: WebGPU allows 8 vertex buffers per pipeline, and a thin
 * instance already spends four on its matrix. These carry position, normal,
 * colour and the matrix (7) — no UVs, no per-instance buffers.
 *
 * Rank reads as size, from the same rule the backend names places by (a rich
 * county's seat is a CASTLE and its market a CITY, `poi_generator`
 * "Charters for the great cities"): a castle stands a quarter again as large
 * as a keep, and a city is its own, bigger model.
 *
 * Hover and click are resolved in SCREEN space, not by ray-casting the
 * icons: a village is a dozen pixels across at the home zoom, and a ray that
 * has to land on its thatch is a hover nobody can hit. The nearest marker
 * within a small radius of the pointer (or within the icon itself when it is
 * drawn large) wins, and left-click, right-click and the hover all ask the
 * same question, so what is named is what is clicked.
 *
 * TOLL HOUSES (the Atlas epic) are markers too, from the payload's `tolls`:
 * a little gatehouse with its barrier, a red pennant on a mountain pass
 * gate and a plain one on a bridge or a King's Road march. Their hover adds
 * the rate ("… — 2d a head"). A kind may have more than one MODEL (the
 * toll's two), each its own thin-instanced source.
 *
 * COMPOSITE ICONS. Towns are founded on rivers and roads, so a road's
 * crossing of a river, or a toll house, often lands inside a town's, a
 * city's, a village's or a castle's own marker — and a free-standing bridge
 * or toll icon there would fight it for the same pixels. Inside a marker's
 * FOOTPRINT (markerFootprint) the marker instead gains an ADD-ON: a bridge
 * piece (a small arch over a strip of water, turned along the road) and/or a
 * toll piece (a barrier and its pennant), attached on the side where the
 * river or the toll house lies and scaled with the marker as the zoom scales
 * it, so the whole reads as one icon ("a town and a bridge all in one").
 * The add-ons are three thin-instanced sources of their own (the bridge
 * piece, the pass toll piece, the plain toll piece) whose instances follow
 * their host — no marker kind is multiplied into variants. The land says
 * where its river crossings are (`crossings`; the classic land draws none).
 * A host carrying a toll names it on hover: "… — toll bridge, 2d a head".
 */

export type MarkerKind = 'fort' | 'city' | 'town' | 'village' | 'inn' | 'mine' | 'toll';

/** Key order, and what each kind is called in it. */
export const MARKER_KINDS: readonly { kind: MarkerKind; label: string }[] = [
  { kind: 'fort', label: 'Castle or keep' },
  { kind: 'city', label: 'City' },
  { kind: 'town', label: 'Town' },
  { kind: 'village', label: 'Village' },
  { kind: 'inn', label: 'Wayside inn' },
  { kind: 'mine', label: 'Mine' },
  { kind: 'toll', label: 'Toll house' },
];

/** A fortification is a Castle by its stored kind (a new world's blob.kind);
 *  an old world's has none and "Castle" in its name decides. */
function isCastle(loc: WorldLocation): boolean {
  return loc.kind ? loc.kind === 'Castle' : loc.name.includes('Castle');
}

/** Location type (and kind, for the great-county ranks) to marker kind. */
export function markerKindOf(loc: WorldLocation): MarkerKind | null {
  switch (loc.type) {
    case 'Fortification':
      return 'fort';
    case 'Settlement':
      // A new world's settlement stores its kind ('City' | 'Town', the
      // backend's blob.kind): read first. An old world's has none and the
      // backend's own old rule decides (generate_rulers.settlement_type): a
      // Settlement with "City" in its name is a city, any other a town.
      return (loc.kind ? loc.kind === 'City' : loc.name.includes('City')) ? 'city' : 'town';
    case 'Village':
      return 'village';
    case "Traveler's Inn":
      return 'inn';
    case 'Mine':
      return 'mine';
    default:
      return null;
  }
}

/** One placed marker. */
export interface MapMarker {
  loc: WorldLocation;
  kind: MarkerKind;
  x: number;
  z: number;
  /** Terrain height under the marker. */
  ground: number;
  /** Rank scale (a castle over a keep); the zoom factor multiplies it. */
  rank: number;
  /** The instance's own turn about Y. */
  yaw: number;
  /** Footprint radius and height in world units at the current zoom. */
  radius: number;
  height: number;
  /** The model's radius and height at scale 1. */
  modelR: number;
  modelH: number;
  /** A toll house's own entry in the payload (its rate), when it is one. */
  toll?: WorldToll;
  /** A toll house inside this marker's footprint, carried as its add-on. */
  tollAddon?: WorldToll;
  /** A river crossing inside this marker's footprint (a bridge add-on). */
  bridgeAddon?: boolean;
}

/** A road's crossing of a river that the land draws a bridge for (the atlas,
 *  world/atlas/bridges.ts). `yaw` turns a model's +Z along the road. */
export interface RiverCrossing {
  x: number;
  z: number;
  yaw: number;
}

/** Overall size of every icon at the home view (camera radius HOME_R). */
const ICON_SCALE = 1.5;
/**
 * Map symbols, not models of the world: they grow a little as the camera
 * pulls back and shrink a little as it comes in, so a village is still a
 * village from the whole-realm survey and a town does not swallow its county
 * up close. The square root keeps some sense of distance; the clamp keeps
 * both ends sane. Matrices are rewritten only when the factor moves.
 */
const HOME_R = 340;
const ZOOM_MIN = 0.72;
const ZOOM_MAX = 1.7;
const zoomFactor = (radius: number): number =>
  Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.sqrt(Math.max(radius, 1) / HOME_R)));
/** A castle over a keep. */
const CASTLE_RANK = 1.28;
/** How far from the pointer (CSS px) a small marker still answers. */
const PICK_SLOP_PX = 11;
/** Hover pick throttle, ms (the settlement tier's street hover uses 60). */
const HOVER_THROTTLE_MS = 50;
/** How far the model's walls run below the ground, so a slope never shows
 *  daylight under a house. */
const FOUND = -1.4;

// --- the palette of the models ------------------------------------------
const C = {
  stone: PALETTE.stone,
  stoneLight: Color3.FromHexString('#B9AF98'),
  stoneDark: PALETTE.stoneDark,
  plaster: PALETTE.plaster,
  roof: Color3.FromHexString('#A14B36'),
  slate: Color3.FromHexString('#56606E'),
  thatch: Color3.FromHexString('#C09A55'),
  timber: PALETTE.woodLight,
  wood: PALETTE.wood,
  moss: Color3.FromHexString('#5E7448'),
  gold: PALETTE.goldBright,
  ember: PALETTE.ember,
  ink: PALETTE.ink,
  spoil: Color3.FromHexString('#7D7466'),
  /** The mountain pass's warning red — the classic map's pass road. */
  warn: Color3.FromHexString('#B0483A'),
  pennant: Color3.FromHexString('#D8C9A0'),
  water: Color3.FromHexString('#3C7D8A'),
};

type V3 = [number, number, number];

/**
 * A tiny flat-shaded geometry writer: every triangle gets its own three
 * vertices and its face normal, so the models read as faceted low-poly
 * rather than as soft blobs. Winding is chosen per triangle against an
 * outward hint, by Babylon's own rule (VertexData.ComputeNormals: the front
 * normal of (p1, p2, p3) is cross(p1 - p2, p3 - p2)).
 */
export class IconBuilder {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];
  maxY = 0;
  maxR = 0;

  tri(a: V3, b: V3, c: V3, color: Color3, hint: V3): void {
    const u: V3 = [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
    const v: V3 = [c[0] - b[0], c[1] - b[1], c[2] - b[2]];
    let n: V3 = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    let p1 = a;
    let p3 = c;
    if (n[0] * hint[0] + n[1] * hint[1] + n[2] * hint[2] < 0) {
      p1 = c;
      p3 = a;
      n = [-n[0], -n[1], -n[2]];
    }
    const len = Math.hypot(n[0], n[1], n[2]) || 1;
    const base = this.pos.length / 3;
    for (const p of [p1, b, p3]) {
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0] / len, n[1] / len, n[2] / len);
      this.col.push(color.r, color.g, color.b, 1);
      this.maxY = Math.max(this.maxY, p[1]);
      this.maxR = Math.max(this.maxR, Math.hypot(p[0], p[2]));
    }
    this.idx.push(base, base + 1, base + 2);
  }

  quad(a: V3, b: V3, c: V3, d: V3, color: Color3, hint: V3): void {
    this.tri(a, b, c, color, hint);
    this.tri(a, c, d, color, hint);
  }

  /** An axis box on the ground plan, turned `yaw` about its own centre. No bottom. */
  box(cx: number, y0: number, cz: number, w: number, h: number, d: number, color: Color3, yaw = 0, top?: Color3): void {
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const at = (lx: number, y: number, lz: number): V3 => [cx + lx * cs + lz * sn, y, cz - lx * sn + lz * cs];
    const dir = (lx: number, ly: number, lz: number): V3 => [lx * cs + lz * sn, ly, -lx * sn + lz * cs];
    const hw = w / 2;
    const hd = d / 2;
    const y1 = y0 + h;
    this.quad(at(-hw, y0, -hd), at(hw, y0, -hd), at(hw, y1, -hd), at(-hw, y1, -hd), color, dir(0, 0, -1));
    this.quad(at(-hw, y0, hd), at(hw, y0, hd), at(hw, y1, hd), at(-hw, y1, hd), color, dir(0, 0, 1));
    this.quad(at(-hw, y0, -hd), at(-hw, y0, hd), at(-hw, y1, hd), at(-hw, y1, -hd), color, dir(-1, 0, 0));
    this.quad(at(hw, y0, -hd), at(hw, y0, hd), at(hw, y1, hd), at(hw, y1, -hd), color, dir(1, 0, 0));
    this.quad(at(-hw, y1, -hd), at(hw, y1, -hd), at(hw, y1, hd), at(-hw, y1, hd), top ?? color, [0, 1, 0]);
  }

  /** A pitched roof over a w x d plan: ridge along the local X axis. */
  gable(cx: number, y0: number, cz: number, w: number, d: number, rise: number, roof: Color3, wall: Color3, yaw = 0, eave = 0.18): void {
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const at = (lx: number, y: number, lz: number): V3 => [cx + lx * cs + lz * sn, y, cz - lx * sn + lz * cs];
    const dir = (lx: number, ly: number, lz: number): V3 => [lx * cs + lz * sn, ly, -lx * sn + lz * cs];
    const hw = w / 2 + eave;
    const hd = d / 2 + eave;
    const y1 = y0 + rise;
    const drop = eave * (rise / (d / 2)); // the eave runs on down the pitch
    // Two slopes.
    this.quad(at(-hw, y0 - drop, -hd), at(hw, y0 - drop, -hd), at(hw, y1, 0), at(-hw, y1, 0), roof, dir(0, d / 2, -rise));
    this.quad(at(-hw, y0 - drop, hd), at(hw, y0 - drop, hd), at(hw, y1, 0), at(-hw, y1, 0), roof, dir(0, d / 2, rise));
    // Gable ends, in the wall's colour, flush with the walls.
    const gw = w / 2;
    const gd = d / 2;
    this.tri(at(-gw, y0, -gd), at(-gw, y0, gd), at(-gw, y1, 0), wall, dir(-1, 0, 0));
    this.tri(at(gw, y0, -gd), at(gw, y0, gd), at(gw, y1, 0), wall, dir(1, 0, 0));
    // The roof's underside is never seen from a map camera; not drawn.
  }

  /** A four-sided pyramid (a spire, a tower's cap). */
  pyramid(cx: number, y0: number, cz: number, w: number, d: number, h: number, color: Color3, yaw = 0): void {
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const at = (lx: number, y: number, lz: number): V3 => [cx + lx * cs + lz * sn, y, cz - lx * sn + lz * cs];
    const apex: V3 = [cx, y0 + h, cz];
    const c: V3[] = [at(-w / 2, y0, -d / 2), at(w / 2, y0, -d / 2), at(w / 2, y0, d / 2), at(-w / 2, y0, d / 2)];
    for (let i = 0; i < 4; i++) {
      const a = c[i];
      const b = c[(i + 1) % 4];
      const mx = (a[0] + b[0]) / 2 - cx;
      const mz = (a[2] + b[2]) / 2 - cz;
      this.tri(a, b, apex, color, [mx, h * 0.3, mz]);
    }
  }

  /** An n-sided upright prism (a round tower), with its top. */
  cylinder(cx: number, y0: number, cz: number, r: number, h: number, n: number, color: Color3, top?: Color3): void {
    const y1 = y0 + h;
    for (let i = 0; i < n; i++) {
      const a0 = (i / n) * Math.PI * 2;
      const a1 = ((i + 1) / n) * Math.PI * 2;
      const p0: V3 = [cx + Math.cos(a0) * r, y0, cz + Math.sin(a0) * r];
      const p1: V3 = [cx + Math.cos(a1) * r, y0, cz + Math.sin(a1) * r];
      const am = (a0 + a1) / 2;
      this.quad(p0, p1, [p1[0], y1, p1[2]], [p0[0], y1, p0[2]], color, [Math.cos(am), 0, Math.sin(am)]);
      this.tri([cx, y1, cz], [p0[0], y1, p0[2]], [p1[0], y1, p1[2]], top ?? color, [0, 1, 0]);
    }
  }

  /** An n-sided cone (a tower roof, a spoil heap, a rick). */
  cone(cx: number, y0: number, cz: number, r: number, h: number, n: number, color: Color3): void {
    const apex: V3 = [cx, y0 + h, cz];
    for (let i = 0; i < n; i++) {
      const a0 = (i / n) * Math.PI * 2;
      const a1 = ((i + 1) / n) * Math.PI * 2;
      const am = (a0 + a1) / 2;
      this.tri(
        [cx + Math.cos(a0) * r, y0, cz + Math.sin(a0) * r],
        [cx + Math.cos(a1) * r, y0, cz + Math.sin(a1) * r],
        apex,
        color,
        [Math.cos(am), r / Math.max(h, 0.01), Math.sin(am)],
      );
    }
  }

  /** A house: walls from below ground, a pitched roof on top. Ridge along local X. */
  house(cx: number, cz: number, w: number, d: number, h: number, rise: number, wall: Color3, roof: Color3, yaw = 0): void {
    this.box(cx, FOUND, cz, w, h - FOUND, d, wall, yaw);
    this.gable(cx, h, cz, w, d, rise, roof, wall, yaw);
  }

  toMesh(name: string, scene: Scene): Mesh {
    const mesh = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.colors = this.col;
    vd.indices = this.idx;
    vd.applyToMesh(mesh);
    return mesh;
  }
}

// --- the models -------------------------------------------------------------
// Model units are world units at rank 1. The map camera looks NORTH (+Z) by
// default, so each model's face — its door, its gate, its sign — is on -Z.

function buildFort(b: IconBuilder): void {
  // The keep, battlemented, with its door to the south.
  b.box(0, FOUND, 0, 2.9, 3.5 - FOUND, 2.9, C.stone, 0, C.stoneLight);
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) b.box(sx * 1.17, 3.5, sz * 1.17, 0.56, 0.6, 0.56, C.stoneLight);
  }
  for (const [mx, mz] of [[0, -1.17], [0, 1.17], [-1.17, 0], [1.17, 0]] as const) {
    b.box(mx, 3.5, mz, 0.5, 0.45, 0.5, C.stoneLight);
  }
  b.box(0, 0, -1.47, 0.8, 1.3, 0.1, C.ink);
  // The great tower, round, at the back-right corner, capped and flagged.
  b.cylinder(1.45, FOUND, 1.35, 0.95, 5.6 - FOUND, 8, C.stoneLight);
  b.cone(1.45, 5.6, 1.35, 1.2, 2.3, 8, C.slate);
  b.box(1.45, 7.6, 1.35, 0.1, 1.5, 0.1, C.wood);
  b.box(1.85, 8.5, 1.35, 0.75, 0.48, 0.07, C.gold);
  // A lesser tower at the front-left, and the curtain wall between.
  b.cylinder(-1.75, FOUND, -1.55, 0.68, 2.9 - FOUND, 8, C.stoneLight);
  b.cone(-1.75, 2.9, -1.55, 0.88, 1.3, 8, C.slate);
  b.box(-1.95, FOUND, 0.2, 0.35, 1.7 - FOUND, 2.9, C.stone);
}

function buildCity(b: IconBuilder): void {
  // The wall: an octagon of curtain with a gatehouse to the south.
  const R = 4.3;
  const n = 8;
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 + Math.PI / n;
    const cx = Math.cos(a) * R * Math.cos(Math.PI / n);
    const cz = Math.sin(a) * R * Math.cos(Math.PI / n);
    const len = 2 * R * Math.sin(Math.PI / n) + 0.3;
    b.box(cx, FOUND, cz, len, 1.25 - FOUND, 0.4, C.stone, Math.PI / 2 - a, C.stoneLight);
  }
  for (let i = 0; i < n; i += 2) {
    const a = (i / n) * Math.PI * 2;
    b.cylinder(Math.cos(a) * R, FOUND, Math.sin(a) * R, 0.5, 1.9 - FOUND, 6, C.stoneLight);
    b.cone(Math.cos(a) * R, 1.9, Math.sin(a) * R, 0.62, 0.8, 6, C.roof);
  }
  b.box(0, FOUND, -R, 1.4, 2.3 - FOUND, 1.0, C.stoneLight);
  b.pyramid(0, 2.3, -R, 1.5, 1.1, 0.9, C.roof);
  // The minster: nave, and a tower with the tall spire the city is known by.
  b.house(0.7, 0.9, 1.9, 3.6, 2.6, 1.2, C.plaster, C.roof, Math.PI / 2);
  b.box(0.7, FOUND, -1.35, 1.3, 4.7 - FOUND, 1.3, C.stoneLight);
  b.pyramid(0.7, 4.7, -1.35, 1.4, 1.4, 4.4, C.slate);
  b.box(0.7, 9.0, -1.35, 0.14, 0.5, 0.14, C.gold);
  // Houses packed round it.
  const houses: [number, number, number, number, number, number][] = [
    // x, z, w, d, h, yaw
    [-2.2, -1.6, 1.7, 1.3, 1.9, 0.2],
    [-1.4, 0.9, 1.5, 1.3, 2.2, -0.3],
    [-2.6, 2.3, 1.4, 1.2, 1.6, 0.5],
    [-0.5, 2.9, 1.6, 1.3, 1.8, 0.1],
    [2.5, 2.3, 1.5, 1.3, 1.7, -0.4],
    [2.7, -0.2, 1.4, 1.3, 2.0, 1.4],
    [2.2, -2.4, 1.6, 1.2, 1.7, 0.6],
    [-0.9, -2.9, 1.5, 1.2, 1.6, -0.1],
    [-3.1, 0.2, 1.2, 1.2, 1.5, 1.2],
  ];
  for (const [x, z, w, d, h, yaw] of houses) b.house(x, z, w, d, h, 0.9, C.plaster, C.roof, yaw);
}

function buildTown(b: IconBuilder): void {
  // A church with a squat red-capped tower — a town has no spire.
  b.house(0.3, 0.6, 1.6, 2.8, 2.1, 1.0, C.plaster, C.roof, Math.PI / 2);
  b.box(0.3, FOUND, -1.1, 1.15, 3.3 - FOUND, 1.15, C.stoneLight);
  b.pyramid(0.3, 3.3, -1.1, 1.3, 1.3, 1.3, C.roof);
  const houses: [number, number, number, number, number, number][] = [
    [-1.8, -1.2, 1.6, 1.3, 1.8, 0.15],
    [-1.9, 1.1, 1.5, 1.3, 1.6, -0.35],
    [2.0, 1.3, 1.5, 1.3, 1.7, 0.4],
    [2.1, -1.1, 1.6, 1.3, 1.9, -0.2],
    [0.2, 2.9, 1.4, 1.2, 1.5, 0.1],
  ];
  for (const [x, z, w, d, h, yaw] of houses) b.house(x, z, w, d, h, 0.85, C.plaster, C.roof, yaw);
}

function buildVillage(b: IconBuilder): void {
  // Two cottages under steep thatch, and a rick.
  b.house(-0.8, -0.3, 1.9, 1.4, 1.2, 1.25, C.timber, C.thatch, 0.25);
  b.house(1.05, 0.75, 1.5, 1.2, 1.0, 1.05, C.timber, C.thatch, -0.5);
  b.cone(0.9, FOUND, -1.1, 0.55, 1.2 - FOUND + 0.4, 6, C.thatch);
}

function buildInn(b: IconBuilder): void {
  // A long two-storey house under a mossy roof, a chimney, and its sign out.
  b.house(0, 0.2, 3.2, 1.9, 2.3, 1.1, C.plaster, C.moss);
  b.box(-1.1, 2.3, 0.6, 0.45, 1.6, 0.45, C.stoneDark);
  b.box(0.4, 0, -0.77, 0.6, 1.0, 0.1, C.ink);
  // Signpost at the front corner: post, arm, a gilt board.
  b.box(1.9, FOUND, -1.25, 0.16, 2.9 - FOUND, 0.16, C.wood);
  b.box(1.55, 2.75, -1.25, 0.8, 0.13, 0.13, C.wood);
  b.box(1.35, 1.95, -1.25, 0.7, 0.7, 0.1, C.gold);
}

function buildMine(b: IconBuilder): void {
  // A rocky spoil-hill with a timbered adit cut into its south face, and a
  // heap of won ore glinting at the mouth.
  b.cone(0, FOUND, 0.3, 2.1, 2.3 - FOUND, 7, C.spoil);
  b.cone(1.35, FOUND, 1.2, 1.2, 1.2 - FOUND, 6, C.stoneDark);
  b.box(0, 0, -1.25, 0.72, 1.0, 0.3, C.ink);
  for (const sx of [-1, 1]) b.box(sx * 0.48, FOUND, -1.32, 0.22, 1.25 - FOUND, 0.22, C.wood);
  b.box(0, 1.2, -1.32, 1.25, 0.24, 0.26, C.wood);
  b.cone(-1.0, FOUND, -1.45, 0.5, 0.45 - FOUND, 6, C.gold);
}

/** A toll house: a squat gate tower with its barrier across the road, and a
 *  pennant — warning red on a pass gate, plain on a bridge or a march. */
function buildToll(b: IconBuilder, pennant: Color3, roof: Color3): void {
  b.box(0, FOUND, 0.2, 1.5, 2.3 - FOUND, 1.4, C.stone, 0, C.stoneLight);
  b.pyramid(0, 2.3, 0.2, 1.75, 1.65, 1.1, roof);
  b.box(0, 0, -0.52, 0.5, 0.9, 0.1, C.ink);
  // The barrier: a post, and the bar across the road beside the tower.
  b.box(1.0, FOUND, -0.3, 0.2, 1.15 - FOUND, 0.2, C.wood);
  b.box(1.95, 0.95, -0.3, 1.9, 0.16, 0.16, C.timber);
  b.box(2.85, FOUND, -0.3, 0.14, 0.95 - FOUND, 0.14, C.wood);
  // The pennant on its pole, above the roof.
  b.box(0, 3.3, 0.2, 0.09, 1.3, 0.09, C.wood);
  b.tri([0.05, 4.55, 0.2], [0.05, 3.95, 0.2], [0.95, 4.3, 0.2], pennant, [0, 0, -1]);
  b.tri([0.05, 4.55, 0.2], [0.05, 3.95, 0.2], [0.95, 4.3, 0.2], pennant, [0, 0, 1]);
}

/** The bridge add-on: a humped stone arch along +Z over a short strip of
 *  water running across it (local X). */
function buildBridgePiece(b: IconBuilder): void {
  b.quad([-1.8, 0.06, -0.6], [1.8, 0.06, -0.6], [1.8, 0.06, 0.6], [-1.8, 0.06, 0.6], C.water, [0, 1, 0]);
  const w = 0.55;
  const bot = -0.4;
  const prof: [number, number][] = [
    [-1.3, 0.08],
    [-0.45, 0.62],
    [0.45, 0.62],
    [1.3, 0.08],
  ];
  for (let i = 0; i < prof.length - 1; i++) {
    const [z0, y0] = prof[i];
    const [z1, y1] = prof[i + 1];
    b.quad([-w, y0, z0], [w, y0, z0], [w, y1, z1], [-w, y1, z1], C.stoneLight, [0, 1, (y0 - y1) / (z1 - z0)]);
    for (const sx of [-1, 1]) {
      b.quad([sx * w, bot, z0], [sx * w, bot, z1], [sx * w, y1, z1], [sx * w, y0, z0], C.stone, [sx, 0, 0]);
      // a low parapet along each edge
      b.quad([sx * w, y0, z0], [sx * w, y1, z1], [sx * w, y1 + 0.16, z1], [sx * w, y0 + 0.16, z0], C.stoneLight, [sx, 0, 0]);
    }
  }
  // the dark mouth of the arch on each side
  for (const sx of [-1, 1]) {
    b.tri([sx * (w + 0.01), 0.02, -0.42], [sx * (w + 0.01), 0.02, 0.42], [sx * (w + 0.01), 0.42, 0], C.ink, [sx, 0, 0]);
  }
}

/** The toll add-on: a barrier post and its striped bar, and a big pennant
 *  on a tall pole — big enough to read beside the host it hangs on. */
function buildTollPiece(b: IconBuilder, pennant: Color3): void {
  b.box(0, FOUND, 0, 0.32, 1.9 - FOUND, 0.32, C.wood);
  for (let i = 0; i < 4; i++) b.box(0.55 + i * 0.7, 1.55, 0, 0.7, 0.24, 0.24, i % 2 ? pennant : C.timber);
  b.box(3.0, FOUND, 0, 0.2, 1.55 - FOUND, 0.2, C.wood);
  b.box(-0.55, FOUND, 0.15, 0.14, 4.2 - FOUND, 0.14, C.wood);
  b.tri([-0.48, 4.2, 0.15], [-0.48, 3.2, 0.15], [1.25, 3.75, 0.15], pennant, [0, 0, -1]);
  b.tri([-0.48, 4.2, 0.15], [-0.48, 3.2, 0.15], [1.25, 3.75, 0.15], pennant, [0, 0, 1]);
}

const ADDONS: Record<string, (b: IconBuilder) => void> = {
  'addon:bridge': buildBridgePiece,
  'addon:toll:pass': (b) => buildTollPiece(b, C.warn),
  'addon:toll:plain': (b) => buildTollPiece(b, C.pennant),
};

/** Every model, by its key: a kind's own name, or `kind:variant`. */
const MODELS: Record<string, (b: IconBuilder) => void> = {
  fort: buildFort,
  city: buildCity,
  town: buildTown,
  village: buildVillage,
  inn: buildInn,
  mine: buildMine,
  'toll:pass': (b) => buildToll(b, C.warn, C.warn),
  'toll:plain': (b) => buildToll(b, C.pennant, C.slate),
};

/** A toll house as the place the map names and a click or a journey aims
 *  at (the house is a real, enterable place in the world graph). */
function tollLocation(t: WorldToll): WorldLocation {
  return { id: t.id, name: t.name, type: 'Toll House', x: t.x, y: t.y, elevation: null, polygon: null };
}

// --- the realm seats' marks (the political modes' capitals) -----------------
// A crown (kingdom mode) or a ducal coronet (duchy mode) hangs over the seat's
// own marker, in model units at the marker's scale, with a soft gold ring on
// the ground round it in the home seat ring's language (OverworldTier
// addHomeMarker). All gold, the cap a darker gold: a crimson cap read from
// above as one more red roof among the towns (look bench, 10-31).
const CROWN_CAP = Color3.FromHexString('#9A7424');
const CROWN_GOLD = Color3.FromHexString('#E8C95C');
const CROWN_GOLD_DARK = Color3.FromHexString('#B8902E');
/** How large a crown is against its marker's scale, and how high it hangs
 *  over the marker's top (model units at that scale). */
const SEAT_ICON_SCALE = 2.3;
const SEAT_ICON_GAP = 2.2;
/** The ground ring's diameter against the marker's radius. */
const SEAT_RING_D = 2.9;

function buildCrown(b: IconBuilder): void {
  // A royal crown: a gold band round a crimson cap, five points with a jewel
  // on each, and a gold cross-and-orb on top.
  b.cylinder(0, 0, 0, 1.25, 0.62, 12, CROWN_GOLD, CROWN_CAP);
  b.cone(0, 0.62, 0, 1.12, 0.62, 12, CROWN_CAP);
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 + Math.PI / 2;
    const x = Math.cos(a) * 1.08;
    const z = Math.sin(a) * 1.08;
    b.pyramid(x, 0.62, z, 0.5, 0.5, 0.9, CROWN_GOLD, -a);
    b.box(x, 1.42, z, 0.2, 0.2, 0.2, CROWN_GOLD_DARK);
  }
  b.box(0, 1.15, 0, 0.36, 0.36, 0.36, CROWN_GOLD);
  b.box(0, 1.5, 0, 0.12, 0.62, 0.12, CROWN_GOLD);
  b.box(0, 1.73, 0, 0.42, 0.12, 0.12, CROWN_GOLD);
}

function buildCoronet(b: IconBuilder): void {
  // A duke's coronet: a lower band, a crimson cap, and four broad gold
  // leaves, no points, no cross.
  b.cylinder(0, 0, 0, 1.2, 0.5, 12, CROWN_GOLD, CROWN_CAP);
  b.cone(0, 0.5, 0, 1.08, 0.4, 12, CROWN_CAP);
  for (let i = 0; i < 4; i++) {
    const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
    b.pyramid(Math.cos(a) * 1.05, 0.5, Math.sin(a) * 1.05, 0.7, 0.42, 0.48, CROWN_GOLD, -a);
  }
  b.box(0, 0.86, 0, 0.26, 0.26, 0.26, CROWN_GOLD_DARK);
}

/** A seat the map marks now (MapMarkers.setSeats). */
interface SeatShown {
  m: MapMarker;
  style: 'crown' | 'coronet';
  realms: string[];
}

/** The hover's words for a marker. */
function hoverText(m: MapMarker, seat?: SeatShown): string {
  const name = m.loc.name.toUpperCase();
  if (seat) return `${name} — SEAT OF ${seat.realms.join(' & ').toUpperCase()}`;
  if (m.toll) return `${name} — ${fmtLSD(m.toll.per_head)} a head`;
  if (m.tollAddon) {
    const what = m.tollAddon.kind === 'bridge' ? 'toll bridge' : 'toll';
    return `${name} — ${what}, ${fmtLSD(m.tollAddon.per_head)} a head`;
  }
  return name;
}

/** The kinds a marker stands for as a whole place, which take add-ons. */
const HOST_KINDS: ReadonlySet<MarkerKind> = new Set<MarkerKind>(['fort', 'city', 'town', 'village']);
/** A footprint is the model's radius at the home view, and this much more. */
const FOOTPRINT_SLACK = 1.1;

const modelRadii = new Map<string, number>();
/** A model's radius at scale 1 (built once to measure). */
function modelRadius(key: string): number {
  let r = modelRadii.get(key);
  if (r === undefined) {
    const b = new IconBuilder();
    (MODELS[key] ?? ADDONS[key])(b);
    r = b.maxR;
    modelRadii.set(key, r);
  }
  return r;
}

/**
 * The world-space radius a place's marker covers at the home view (camera
 * radius HOME_R, zoom factor 1): a river crossing or a toll house inside it
 * joins the marker as an add-on instead of standing beside it (see the
 * header). 0 for a kind that takes none (an inn, a mine, a toll house).
 */
export function markerFootprint(loc: WorldLocation): number {
  const kind = markerKindOf(loc);
  if (!kind || !HOST_KINDS.has(kind)) return 0;
  const rank = kind === 'fort' && isCastle(loc) ? CASTLE_RANK : 1;
  return modelRadius(kind) * ICON_SCALE * rank * FOOTPRINT_SLACK;
}

/** One add-on instance: where on its host it stands, in model units. */
interface Addon {
  host: MapMarker;
  /** Unit direction from the host's centre, and the distance along it. */
  dirX: number;
  dirZ: number;
  off: number;
  /** The add-on's own turn, and a further step along it. */
  yaw: number;
  along: number;
}

/** A small stable hash of a location id: each place keeps its own turn. */
function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = ((h ^ s.charCodeAt(i)) * 16777619) >>> 0;
  return h / 4294967296;
}

/** Deliberately small: the models' faces stay toward the default camera. */
const YAW_JITTER = 0.45;

export class MapMarkers {
  readonly list: MapMarker[] = [];
  /** One source, its instances and their matrices per MODEL key. */
  private readonly sources = new Map<string, Mesh>();
  private readonly byModel = new Map<string, MapMarker[]>();
  private readonly matrices = new Map<string, Float32Array>();
  /** The add-ons' sources and instances (see the header). */
  private readonly addons = new Map<string, { src: Mesh; items: Addon[]; mats: Float32Array }>();
  private readonly hf: Heightfield;
  /** How many river crossings and toll houses joined a marker. */
  readonly merged = { bridges: 0, tolls: 0, freeTolls: 0 };
  private readonly scene: Scene;
  /** The overall icon scale now on screen (ICON_SCALE x the zoom factor). */
  private scale = ICON_SCALE;
  /** The hover re-seats its ring and label when the icons change size. */
  private onRescale: (() => void) | null = null;
  /** The realm seats marked now, by holding id, and the marks' sources
   *  (built on the first setSeats; thin-instanced, a handful at most). */
  private readonly seats = new Map<string, SeatShown>();
  private seatMeshes: { crown: Mesh; coronet: Mesh; ring: Mesh } | null = null;

  constructor(
    scene: Scene,
    world: OverworldPayload,
    hf: Heightfield,
    gui: AdvancedDynamicTexture,
    crossings: readonly RiverCrossing[] = [],
  ) {
    this.scene = scene;
    this.hf = hf;
    // Places by model key, each with its kind (and a toll house its entry).
    const byModel = new Map<string, { kind: MarkerKind; loc: WorldLocation; toll?: WorldToll }[]>();
    const add = (key: string, kind: MarkerKind, loc: WorldLocation, toll?: WorldToll) => {
      if (!Number.isFinite(loc.x) || !Number.isFinite(loc.y)) return;
      const bucket = byModel.get(key) ?? [];
      bucket.push({ kind, loc, toll });
      byModel.set(key, bucket);
    };
    for (const loc of world.locations) {
      const kind = markerKindOf(loc);
      if (kind) add(kind, kind, loc);
    }
    // The hosts' footprints, for the composite icons.
    const hosts = world.locations
      .map((loc) => ({ loc, r: markerFootprint(loc) }))
      .filter((h) => h.r > 0 && Number.isFinite(h.loc.x) && Number.isFinite(h.loc.y));
    const hostAt = (x: number, z: number) => {
      let best: WorldLocation | null = null;
      let bestD = Infinity;
      for (const h of hosts) {
        const d = Math.hypot(h.loc.x - x, h.loc.y - z);
        if (d < h.r && d / h.r < bestD) {
          bestD = d / h.r;
          best = h.loc;
        }
      }
      return best;
    };
    const tollOf = new Map<string, WorldToll>();
    for (const t of world.tolls ?? []) {
      const host = hostAt(t.x, t.y);
      if (host && !tollOf.has(host.id)) {
        tollOf.set(host.id, t);
        this.merged.tolls++;
      } else {
        add(t.kind === 'pass' ? 'toll:pass' : 'toll:plain', 'toll', tollLocation(t), t);
        this.merged.freeTolls++;
      }
    }
    const bridgeOf = new Map<string, RiverCrossing>();
    for (const c of crossings) {
      const host = hostAt(c.x, c.z);
      if (!host) continue;
      this.merged.bridges++;
      const had = bridgeOf.get(host.id);
      // One piece a host: the crossing nearest its centre.
      if (!had || Math.hypot(c.x - host.x, c.z - host.y) < Math.hypot(had.x - host.x, had.z - host.y)) bridgeOf.set(host.id, c);
    }

    // One material for every marker: white, so the vertex colours ARE the
    // colours, with a little self-light so a castle can still be found on a
    // moonlit map (the travellers carry a stronger glow for the same reason).
    const mat = flatMat(scene, 'mat:mapMarker', Color3.White());
    mat.emissiveColor = new Color3(0.1, 0.1, 0.1);

    for (const key of Object.keys(MODELS)) {
      const locs = byModel.get(key);
      if (!locs || locs.length === 0) continue;
      const b = new IconBuilder();
      MODELS[key](b);
      const src = b.toMesh(`markers:${key}`, scene);
      src.material = mat;
      // Picking is screen-space (see the header); a ray over 400 instanced
      // models on every mouse move would buy nothing but cost.
      src.isPickable = false;
      const placed: MapMarker[] = locs.map(({ kind, loc, toll }) => ({
        loc,
        kind,
        toll,
        tollAddon: tollOf.get(loc.id),
        bridgeAddon: bridgeOf.has(loc.id),
        x: loc.x,
        z: loc.y,
        ground: hf.sample(loc.x, loc.y),
        rank: kind === 'fort' && isCastle(loc) ? CASTLE_RANK : 1,
        yaw: (hash01(loc.id) - 0.5) * 2 * YAW_JITTER,
        radius: 0,
        height: 0,
        modelR: b.maxR,
        modelH: b.maxY,
      }));
      this.list.push(...placed);
      this.byModel.set(key, placed);
      // Dynamic, not static: the zoom rewrites it in place (a static buffer
      // ignores thinInstanceBufferUpdated).
      const mats = new Float32Array(placed.length * 16);
      this.matrices.set(key, mats);
      src.thinInstanceSetBuffer('matrix', mats, 16, false);
      src.freezeWorldMatrix();
      this.sources.set(key, src);
    }

    // The add-ons, placed on their hosts in model units.
    const items: Record<string, Addon[]> = { 'addon:bridge': [], 'addon:toll:pass': [], 'addon:toll:plain': [] };
    for (const m of this.list) {
      const c = bridgeOf.get(m.loc.id);
      const t = m.tollAddon;
      let bridge: Addon | null = null;
      if (c) {
        let dx = c.x - m.x;
        let dz = c.z - m.z;
        let dl = Math.hypot(dx, dz);
        if (dl < 0.5) {
          // across the middle: out to the side of the road
          dx = Math.cos(c.yaw);
          dz = -Math.sin(c.yaw);
          dl = 1;
        }
        bridge = { host: m, dirX: dx / dl, dirZ: dz / dl, off: m.modelR * 0.95, yaw: c.yaw, along: 0 };
        items['addon:bridge'].push(bridge);
      }
      if (t) {
        const key = t.kind === 'pass' ? 'addon:toll:pass' : 'addon:toll:plain';
        if (bridge && t.kind === 'bridge') {
          // at the far end of the bridge, on its road
          const fx = Math.sin(bridge.yaw);
          const fz = Math.cos(bridge.yaw);
          const away = fx * bridge.dirX + fz * bridge.dirZ >= 0 ? 1 : -1;
          items[key].push({ ...bridge, along: 1.9 * away });
        } else {
          let dx = t.x - m.x;
          let dz = t.y - m.z;
          let dl = Math.hypot(dx, dz);
          if (dl < 0.5) {
            dx = 1;
            dz = -0.4;
            dl = Math.hypot(dx, dz);
          }
          items[key].push({ host: m, dirX: dx / dl, dirZ: dz / dl, off: m.modelR * 1.0, yaw: Math.atan2(dx, dz) + Math.PI / 2, along: 0 });
        }
      }
    }
    for (const [key, list] of Object.entries(items)) {
      if (list.length === 0) continue;
      const b = new IconBuilder();
      ADDONS[key](b);
      const src = b.toMesh(`markers:${key}`, scene);
      src.material = mat;
      src.isPickable = false;
      const mats = new Float32Array(list.length * 16);
      src.thinInstanceSetBuffer('matrix', mats, 16, false);
      src.freezeWorldMatrix();
      this.addons.set(key, { src, items: list, mats });
    }
    this.applyZoom(ICON_SCALE);

    const onFrame = scene.onBeforeRenderObservable.add(() => {
      const cam = scene.activeCamera as { radius?: number } | null;
      if (typeof cam?.radius !== 'number') return;
      const want = ICON_SCALE * zoomFactor(cam.radius);
      if (Math.abs(want / this.scale - 1) > 0.035) this.applyZoom(want);
    });
    scene.onDisposeObservable.add(() => scene.onBeforeRenderObservable.remove(onFrame));

    this.wireHover(gui);
  }

  /** Rewrite every instance matrix at a new overall scale. */
  private applyZoom(scale: number): void {
    this.scale = scale;
    const tmp: number[] = [];
    const s = new Vector3();
    const q = new Quaternion();
    const t = new Vector3();
    for (const [key, placed] of this.byModel) {
      const src = this.sources.get(key);
      const mats = this.matrices.get(key);
      if (!src || !mats) continue;
      placed.forEach((m, i) => {
        const k = scale * m.rank;
        s.set(k, k, k);
        Quaternion.RotationAxisToRef(Vector3.Up(), m.yaw, q);
        t.set(m.x, m.ground, m.z);
        tmp.length = 0;
        Matrix.Compose(s, q, t).copyToArray(tmp, 0);
        mats.set(tmp, i * 16);
        m.radius = m.modelR * k;
        m.height = m.modelH * k;
      });
      src.thinInstanceBufferUpdated('matrix');
      // Frustum culling reads the source's bounds, which the instances set.
      src.thinInstanceRefreshBoundingInfo(false);
    }
    // The add-ons follow their hosts: out from the centre by the host's own
    // scale, on the ground where they stand.
    for (const { src, items, mats } of this.addons.values()) {
      items.forEach((a, i) => {
        const k = scale * a.host.rank;
        const x = a.host.x + (a.dirX * a.off + Math.sin(a.yaw) * a.along) * k;
        const z = a.host.z + (a.dirZ * a.off + Math.cos(a.yaw) * a.along) * k;
        s.set(k, k, k);
        Quaternion.RotationAxisToRef(Vector3.Up(), a.yaw, q);
        t.set(x, Math.max(this.hf.sample(x, z), a.host.ground - 0.6 * k), z);
        tmp.length = 0;
        Matrix.Compose(s, q, t).copyToArray(tmp, 0);
        mats.set(tmp, i * 16);
      });
      src.thinInstanceBufferUpdated('matrix');
      src.thinInstanceRefreshBoundingInfo(false);
    }
    this.placeSeats();
    this.onRescale?.();
  }

  /**
   * Mark these realm seats (PoliticalOverlay.realmSeatMarks for the mode up
   * now; [] clears them): a crown or a coronet over each seat's marker and a
   * soft gold ring round it, and the hover names it "Seat of …". A seat whose
   * holding has no marker on this map is skipped.
   */
  setSeats(marks: readonly { holding: string; realms: string[]; style: 'crown' | 'coronet' }[]): void {
    this.seats.clear();
    const byId = new Map(this.list.map((m) => [m.loc.id, m] as const));
    for (const s of marks) {
      const m = byId.get(s.holding);
      if (m) this.seats.set(m.loc.id, { m, style: s.style, realms: s.realms });
    }
    if (this.seats.size > 0 && !this.seatMeshes) {
      const scene = this.scene;
      const mat = flatMat(scene, 'mat:markers:seat', Color3.White());
      // a little brighter than the places: a mark, not a building
      mat.emissiveColor = new Color3(0.4, 0.34, 0.2);
      const mk = (key: string, build: (b: IconBuilder) => void): Mesh => {
        const b = new IconBuilder();
        build(b);
        const mesh = b.toMesh(`markers:seat:${key}`, scene);
        mesh.material = mat;
        mesh.isPickable = false;
        return mesh;
      };
      const ring = MeshBuilder.CreateTorus('markers:seat:ring', { diameter: 1, thickness: 0.045, tessellation: 40 }, scene);
      const ringMat = flatMat(scene, 'mat:markers:seat:ring', CROWN_GOLD);
      ringMat.emissiveColor = CROWN_GOLD.scale(0.7);
      ringMat.alpha = 0.85;
      ring.material = ringMat;
      ring.isPickable = false;
      this.seatMeshes = { crown: mk('crown', buildCrown), coronet: mk('coronet', buildCoronet), ring };
    }
    this.placeSeats();
    this.onRescale?.(); // the hover's words follow the mode
  }

  /** Rewrite the seat marks' instances at the markers' current scale. */
  private placeSeats(): void {
    const sm = this.seatMeshes;
    if (!sm) return;
    const shown = [...this.seats.values()];
    const tmp: number[] = [];
    const s = new Vector3();
    const t = new Vector3();
    const q = Quaternion.Identity();
    const fill = (mesh: Mesh, list: SeatShown[], at: (x: SeatShown) => [number, number]) => {
      if (list.length === 0) {
        mesh.setEnabled(false);
        return;
      }
      const mats = new Float32Array(list.length * 16);
      list.forEach((x, i) => {
        const [y, k] = at(x);
        s.set(k, k, k);
        t.set(x.m.x, y, x.m.z);
        tmp.length = 0;
        Matrix.Compose(s, q, t).copyToArray(tmp, 0);
        mats.set(tmp, i * 16);
      });
      mesh.thinInstanceSetBuffer('matrix', mats, 16, false);
      mesh.thinInstanceRefreshBoundingInfo(false);
      mesh.setEnabled(true);
    };
    // Large where the whole realm is in view, near the marker's own size close
    // in, where a crown the size of the keep would swallow it.
    const far = Math.min(1, Math.max(0, (this.scale / ICON_SCALE - ZOOM_MIN) / (ZOOM_MAX - ZOOM_MIN)));
    const iconScale = 1.15 + (SEAT_ICON_SCALE - 1.15) * far;
    const icon = (x: SeatShown): [number, number] => {
      const k = this.scale * x.m.rank;
      return [x.m.ground + x.m.height + SEAT_ICON_GAP * k, k * iconScale];
    };
    fill(sm.crown, shown.filter((x) => x.style === 'crown'), icon);
    fill(sm.coronet, shown.filter((x) => x.style === 'coronet'), icon);
    fill(sm.ring, shown, (x) => [x.m.ground + 0.45, Math.max(x.m.radius * SEAT_RING_D, 7)]);
  }

  /** The kinds actually on this map, in key order. */
  kinds(): MarkerKind[] {
    const present = new Set(this.list.map((m) => m.kind));
    if (this.merged.tolls > 0) present.add('toll');
    return MARKER_KINDS.map((k) => k.kind).filter((k) => present.has(k));
  }

  /** The thin-instanced sources and add-ons, for the sun's explicit caster
   *  list (render/sunShadows.ts: never `scene.meshes`). */
  casters(): AbstractMesh[] {
    return [...this.sources.values(), ...[...this.addons.values()].map((a) => a.src)];
  }

  /**
   * The marker under a pointer position (scene.pointerX/Y, CSS pixels on the
   * canvas), or null. The nearest marker centre within the larger of a
   * fixed slop and the icon's own drawn size wins, measured against that
   * reach so a big castle beside a small village does not steal its hover.
   */
  at(pointerX: number, pointerY: number): MapMarker | null {
    const scene = this.scene;
    const cam = scene.activeCamera;
    if (!cam || this.list.length === 0) return null;
    const engine = scene.getEngine();
    const hw = engine.getHardwareScalingLevel();
    const px = pointerX / hw;
    const py = pointerY / hw;
    const w = engine.getRenderWidth();
    const h = engine.getRenderHeight();
    const vp = cam.viewport.toGlobal(w, h);
    const transform = scene.getTransformMatrix();
    const identity = Matrix.Identity();
    const camPos = cam.globalPosition;
    // Pixels per world unit at distance 1, for a perspective camera.
    const ppu1 = h / 2 / Math.tan(cam.fov / 2);
    const slop = PICK_SLOP_PX / hw;
    const p = new Vector3();
    let best: MapMarker | null = null;
    let bestScore = Infinity;
    // Where icons overlap, the one drawn on top — the nearest the camera,
    // among those whose drawn silhouette the pointer is inside — is named.
    let top: MapMarker | null = null;
    let topDepth = Infinity;
    for (const m of this.list) {
      p.set(m.x, m.ground + m.height * 0.45, m.z);
      const s = Vector3.Project(p, identity, transform, vp);
      if (s.z <= 0 || s.z >= 1) continue;
      const dist = Vector3.Distance(camPos, p);
      const drawn = (Math.max(m.radius, m.height * 0.55) * ppu1) / Math.max(dist, 1e-3);
      const reach = Math.max(slop, drawn * 0.85);
      const d = Math.hypot(s.x - px, s.y - py);
      if (d > reach) continue;
      if (d <= drawn * 0.85 && s.z < topDepth) {
        topDepth = s.z;
        top = m;
      }
      const score = d / reach;
      if (score < bestScore) {
        bestScore = score;
        best = m;
      }
    }
    return top ?? best;
  }

  /**
   * Hover names the place: the settlement tier's street pattern (a gold ring
   * on the ground and a Cinzel name over it), throttled, silent mid-drag.
   * Place names on the map are public — nothing on this payload is masked,
   * and the right-click menu already prints the same name.
   */
  private wireHover(gui: AdvancedDynamicTexture): void {
    const scene = this.scene;
    const ring = MeshBuilder.CreateTorus('markers:hover:ring', { diameter: 1, thickness: 0.07, tessellation: 32 }, scene);
    const ringMat = flatMat(scene, 'mat:markers:hover', PALETTE.goldBright);
    ringMat.emissiveColor = PALETTE.goldBright.scale(0.7);
    ring.material = ringMat;
    ring.isPickable = false;
    ring.setEnabled(false);
    const anchor = new TransformNode('markers:hover:anchor', scene);
    // The name hangs UNDER the ring, at its edge nearest the camera: over
    // the icon is where the map's own labels live ("Your seat", "Your
    // party", a traveller's name), and the seat's castle is the marker a
    // player hovers most.
    const label = makeWorldLabel(gui, 'markers:hover:label', '', {
      fontSize: 15,
      color: '#F6F0DE',
      outlineColor: 'rgba(20, 15, 8, 0.9)',
      linkOffsetY: 13,
    });
    label.isHitTestVisible = false;
    label.isVisible = false;
    label.linkWithMesh(anchor);

    let shown: MapMarker | null = null;
    let lastAt = 0;
    const canvas = scene.getEngine().getRenderingCanvas();
    const show = (m: MapMarker | null) => {
      if (m === shown) return;
      shown = m;
      if (!m) {
        ring.setEnabled(false);
        label.isVisible = false;
        if (canvas) canvas.style.cursor = '';
        return;
      }
      const d = Math.max(m.radius * 2.3, 5);
      ring.scaling.set(d, d, d);
      ring.position.set(m.x, m.ground + 0.35, m.z);
      ring.setEnabled(true);
      const cam = scene.activeCamera?.globalPosition;
      const dx = cam ? cam.x - m.x : 0;
      const dz = cam ? cam.z - m.z : -1;
      const dl = Math.hypot(dx, dz) || 1;
      anchor.position.set(m.x + (dx / dl) * (d / 2), m.ground + 0.35, m.z + (dz / dl) * (d / 2));
      label.text = hoverText(m, this.seats.get(m.loc.id));
      label.isVisible = true;
      if (canvas) canvas.style.cursor = 'pointer';
    };
    this.onRescale = () => {
      const m = shown;
      shown = null;
      show(m);
    };
    const observer = scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERMOVE) return;
      if ((info.event as PointerEvent).buttons !== 0) return; // mid-drag: leave it
      const now = performance.now();
      if (now - lastAt < HOVER_THROTTLE_MS) return;
      lastAt = now;
      show(this.at(scene.pointerX, scene.pointerY));
    });
    scene.onDisposeObservable.add(() => {
      scene.onPointerObservable.remove(observer);
      if (canvas) canvas.style.cursor = '';
    });
  }

  /** What the look bench aims its hover shot at (scene.metadata.mapMarkers). */
  benchList(): { name: string; kind: MarkerKind; x: number; y: number; z: number; addons?: string }[] {
    return this.list.map((m) => ({
      name: m.loc.name,
      kind: m.kind,
      x: m.x,
      y: m.ground + m.height * 0.45,
      z: m.z,
      ...(m.bridgeAddon || m.tollAddon
        ? { addons: [m.bridgeAddon ? 'bridge' : '', m.tollAddon ? `toll:${m.tollAddon.kind}` : ''].filter(Boolean).join('+') }
        : {}),
    }));
  }
}
