import { Color3 } from '@babylonjs/core';
import type { Material, Mesh, Scene } from '@babylonjs/core';
import { IconBuilder } from '../../mapMarkers';

/**
 * THE COUNTY'S BRIDGES — built for the camera that rides across them. The
 * atlas's bridges (atlas/bridges.ts) are map icons, one instanced box
 * stretched to each crossing; at a rider's distance they read as slabs. The
 * county builds each of its few bridges as its own geometry (all merged into
 * ONE mesh, one draw, vertex colours), to the crossing's own measure:
 *
 *  - STONE (the King's Road): a humped causeway on one to four elliptical
 *    arches springing from the water, piers with pointed cutwaters up- and
 *    downstream, a darker voussoir ring round each arch, parapets with end
 *    posts, the deck paved in the road's own stone;
 *  - TIMBER (the local roads): a plank deck on stringers, carried on trestle
 *    bents (two posts, a cap beam, a brace) across the water, rails each
 *    side on posts.
 *
 * THE DECK PROFILE is the one truth both the mesh and the land's `heightAt`
 * read (regionBake.ts makes it, `deckAt` reads it): the deck's height at
 * PROFILE_N + 1 points along the whole length, abutment ramp to abutment
 * ramp — humped over the water, easing down at each end to meet the road.
 * Riders, labels and the hover ring all stand on what is drawn here.
 */

export const PROFILE_N = 32;

export interface BridgeShape {
  x: number;
  z: number;
  /** Turn about Y: local +Z runs along the road (atlas/bridges.ts's). */
  yaw: number;
  /** The whole length (ramps included), and the deck's width. */
  length: number;
  width: number;
  stone: boolean;
  /** Deck height at PROFILE_N + 1 points from -length/2 to +length/2. */
  profile: number[];
  /** The land's height at the same points (the abutments' footing). */
  ground: number[];
  /** The water surface under the bridge, and the water's length along the road. */
  water: number;
  waterLen: number;
}

/** The deck's height `along` the road from the bridge's centre (clamped). */
export function deckAt(b: BridgeShape, along: number): number {
  const u = Math.min(PROFILE_N, Math.max(0, (along / b.length + 0.5) * PROFILE_N));
  const i = Math.min(PROFILE_N - 1, Math.floor(u));
  const f = u - i;
  return b.profile[i] + (b.profile[i + 1] - b.profile[i]) * f;
}

function groundAt(b: BridgeShape, along: number): number {
  const u = Math.min(PROFILE_N, Math.max(0, (along / b.length + 0.5) * PROFILE_N));
  const i = Math.min(PROFILE_N - 1, Math.floor(u));
  const f = u - i;
  return b.ground[i] + (b.ground[i + 1] - b.ground[i]) * f;
}

/** Build the deck profile for a crossing: a hump of `rise` over the water,
 *  easing down over the ramps to the road at each end. `ground(along)` is the
 *  land's composite height along the bridge's line. */
export function deckProfile(
  ground: (along: number) => number,
  length: number,
  waterLen: number,
  rise: number,
  camber: number,
): { profile: number[]; ground: number[]; crown: number } {
  const half = length / 2;
  const wh = waterLen / 2 + 0.15;
  const gs: number[] = [];
  for (let i = 0; i <= PROFILE_N; i++) gs.push(ground(-half + (length * i) / PROFILE_N));
  // the crown stands `rise` over the higher bank and over the water's line
  const bankA = ground(-wh);
  const bankB = ground(wh);
  const crown = Math.max(bankA, bankB, ground(0)) + rise;
  const profile: number[] = [];
  for (let i = 0; i <= PROFILE_N; i++) {
    const a = -half + (length * i) / PROFILE_N;
    const g = gs[i] + 0.04;
    let y: number;
    if (Math.abs(a) <= wh) {
      y = crown - camber * (a / wh) * (a / wh);
    } else {
      const t = Math.min(1, (Math.abs(a) - wh) / Math.max(0.01, half - wh));
      const e = t * t * (3 - 2 * t);
      y = crown - camber + (g - (crown - camber)) * e;
    }
    profile.push(Math.max(y, g));
  }
  return { profile, ground: gs, crown };
}

type V3 = [number, number, number];

/** IconBuilder in a bridge's frame: local (x across, y up absolute, z along). */
class Frame {
  private readonly cs: number;
  private readonly sn: number;
  constructor(
    readonly b: IconBuilder,
    private readonly ox: number,
    private readonly oz: number,
    yaw: number,
  ) {
    this.cs = Math.cos(yaw);
    this.sn = Math.sin(yaw);
  }
  p(lx: number, y: number, lz: number): V3 {
    return [this.ox + lx * this.cs + lz * this.sn, y, this.oz - lx * this.sn + lz * this.cs];
  }
  d(lx: number, y: number, lz: number): V3 {
    return [lx * this.cs + lz * this.sn, y, -lx * this.sn + lz * this.cs];
  }
  quad(a: V3, b: V3, c: V3, e: V3, col: Color3, hint: V3): void {
    this.b.quad(a, b, c, e, col, hint);
  }
  tri(a: V3, b: V3, c: V3, col: Color3, hint: V3): void {
    this.b.tri(a, b, c, col, hint);
  }
  /** A box in the frame: centre (x, z), y0..y1, size w (across) by d (along). */
  box(x: number, y0: number, z: number, w: number, h: number, dd: number, col: Color3, top?: Color3): void {
    const hw = w / 2;
    const hd = dd / 2;
    const y1 = y0 + h;
    const P = (a: number, y: number, c: number) => this.p(x + a, y, z + c);
    this.quad(P(-hw, y0, -hd), P(hw, y0, -hd), P(hw, y1, -hd), P(-hw, y1, -hd), col, this.d(0, 0, -1));
    this.quad(P(-hw, y0, hd), P(hw, y0, hd), P(hw, y1, hd), P(-hw, y1, hd), col, this.d(0, 0, 1));
    this.quad(P(-hw, y0, -hd), P(-hw, y0, hd), P(-hw, y1, hd), P(-hw, y1, -hd), col, this.d(-1, 0, 0));
    this.quad(P(hw, y0, -hd), P(hw, y0, hd), P(hw, y1, hd), P(hw, y1, -hd), col, this.d(1, 0, 0));
    this.quad(P(-hw, y1, -hd), P(hw, y1, -hd), P(hw, y1, hd), P(-hw, y1, hd), top ?? col, [0, 1, 0]);
  }
}

const STONE = {
  face: new Color3(0.6, 0.57, 0.5),
  faceB: new Color3(0.56, 0.53, 0.47),
  top: new Color3(0.7, 0.67, 0.6),
  ring: new Color3(0.48, 0.45, 0.4),
  soffit: new Color3(0.3, 0.28, 0.25),
  paving: new Color3(0.6, 0.56, 0.47),
  cut: new Color3(0.53, 0.5, 0.44),
};
const WOOD = {
  plankA: new Color3(0.55, 0.42, 0.28),
  plankB: new Color3(0.48, 0.36, 0.24),
  plankC: new Color3(0.6, 0.47, 0.31),
  beam: new Color3(0.36, 0.26, 0.17),
  post: new Color3(0.4, 0.3, 0.2),
  rail: new Color3(0.5, 0.38, 0.25),
};

const hash = (i: number, k: number) => {
  let h = Math.imul(i | 0, 374761393) ^ Math.imul(k | 0, 668265263);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
};

function stoneBridge(f: Frame, b: BridgeShape, id: number): void {
  const L = b.length;
  const half = L / 2;
  const W = b.width;
  const hw = W / 2;
  const PT = 0.13; // parapet thickness
  const PH = 0.2; // parapet height over the deck
  const N = 48;
  // the arches: spans across the water, piers between them
  const wl = b.waterLen + 0.5;
  const n = Math.max(1, Math.min(4, Math.round(wl / 1.55)));
  const pw = 0.3;
  const sp = (wl - (n - 1) * pw) / n;
  const spring = b.water - 0.08;
  const arches: [number, number][] = [];
  for (let k = 0; k < n; k++) {
    const a0 = -wl / 2 + k * (sp + pw);
    arches.push([a0, a0 + sp]);
  }
  /** The bottom of the solid at `a`: the intrados under an arch, else the footing. */
  const bottom = (a: number): { y: number; arch: boolean } => {
    for (const [a0, a1] of arches) {
      if (a > a0 && a < a1) {
        const u = (2 * (a - a0)) / (a1 - a0) - 1;
        const crown = deckAt(b, (a0 + a1) / 2) - 0.2;
        const rise = Math.max(0.12, crown - spring);
        return { y: spring + rise * Math.sqrt(Math.max(0, 1 - u * u)), arch: true };
      }
    }
    return { y: Math.min(groundAt(b, a), b.water) - 0.35, arch: false };
  };
  // sample the length finely, with every arch's ends as exact breaks
  const cuts = new Set<number>();
  for (let i = 0; i <= N; i++) cuts.add(-half + (L * i) / N);
  for (const [a0, a1] of arches) {
    cuts.add(a0);
    cuts.add(a1);
    for (let i = 1; i < 10; i++) cuts.add(a0 + ((a1 - a0) * i) / 10);
  }
  const as = [...cuts].filter((a) => a >= -half && a <= half).sort((x, y) => x - y);
  for (let i = 1; i < as.length; i++) {
    const a0 = as[i - 1];
    const a1 = as[i];
    const m = (a0 + a1) / 2;
    const y0 = deckAt(b, a0);
    const y1 = deckAt(b, a1);
    const bt = bottom(m);
    const b0 = bt.arch ? bottom(a0 + 1e-4).y : bt.y;
    const b1 = bt.arch ? bottom(a1 - 1e-4).y : bt.y;
    const course = hash(id * 131 + i, 7) < 0.5 ? STONE.face : STONE.faceB;
    for (const side of [-1, 1]) {
      const x = side * hw;
      const out = f.d(side, 0, 0);
      // the spandrel wall and the parapet's outer face, in one
      if (bt.arch) {
        // the voussoir ring: a band just over the intrados
        const r = 0.13;
        f.quad(f.p(x, b0, a0), f.p(x, b1, a1), f.p(x, b1 + r, a1), f.p(x, b0 + r, a0), STONE.ring, out);
        f.quad(f.p(x, b0 + r, a0), f.p(x, b1 + r, a1), f.p(x, y1 + PH, a1), f.p(x, y0 + PH, a0), course, out);
      } else {
        f.quad(f.p(x, b0, a0), f.p(x, b1, a1), f.p(x, y1 + PH, a1), f.p(x, y0 + PH, a0), course, out);
      }
      // a string course at the deck's line, standing proud of the wall
      const xs = x + side * 0.035;
      f.quad(f.p(xs, y0 - 0.06, a0), f.p(xs, y1 - 0.06, a1), f.p(xs, y1 + 0.005, a1), f.p(xs, y0 + 0.005, a0), STONE.top, out);
      f.quad(f.p(x, y0 + 0.005, a0), f.p(xs, y0 + 0.005, a0), f.p(xs, y1 + 0.005, a1), f.p(x, y1 + 0.005, a1), STONE.top, [0, 1, 0]);
      f.quad(f.p(x, y0 - 0.06, a0), f.p(xs, y0 - 0.06, a0), f.p(xs, y1 - 0.06, a1), f.p(x, y1 - 0.06, a1), STONE.ring, [0, -1, 0]);
      // the parapet's inner face and its coping
      const xi = side * (hw - PT);
      f.quad(f.p(xi, y0, a0), f.p(xi, y1, a1), f.p(xi, y1 + PH, a1), f.p(xi, y0 + PH, a0), STONE.faceB, f.d(-side, 0, 0));
      f.quad(f.p(xi, y0 + PH, a0), f.p(x, y0 + PH, a0), f.p(x, y1 + PH, a1), f.p(xi, y1 + PH, a1), STONE.top, [0, 1, 0]);
    }
    // the paved deck
    const pave = STONE.paving.scale(0.97 + 0.05 * hash(id * 17 + Math.floor((m + half) / 0.7), 3));
    f.quad(f.p(-hw + PT, y0, a0), f.p(hw - PT, y0, a0), f.p(hw - PT, y1, a1), f.p(-hw + PT, y1, a1), pave, [0, 1, 0]);
    // the arch's soffit (seen from the bank below)
    if (bt.arch) f.quad(f.p(-hw, b0, a0), f.p(hw, b0, a0), f.p(hw, b1, a1), f.p(-hw, b1, a1), STONE.soffit, [0, -1, 0]);
  }
  // the ends: close the solid where it meets the road
  for (const e of [-1, 1]) {
    const a = e * half;
    const y = deckAt(b, a);
    const g = groundAt(b, a) - 0.35;
    f.quad(f.p(-hw, g, a), f.p(hw, g, a), f.p(hw, y, a), f.p(-hw, y, a), STONE.faceB, f.d(0, 0, e));
    // end posts on the parapets
    for (const side of [-1, 1]) f.box(side * (hw - PT / 2), y, a - e * 0.1, PT + 0.06, PH + 0.1, 0.2, STONE.face, STONE.top);
  }
  // cutwaters on every pier, up- and downstream, and a pilaster over each
  for (let k = 1; k < n; k++) {
    const a = (arches[k - 1][1] + arches[k][0]) / 2;
    const top = spring + Math.max(0.12, deckAt(b, a) - 0.2 - spring) * 0.55;
    const base = b.water - 0.4;
    for (const side of [-1, 1]) {
      const x = side * hw;
      const tip = side * (hw + 0.26);
      const l: V3 = f.p(x, 0, a - pw / 2);
      const r: V3 = f.p(x, 0, a + pw / 2);
      const t: V3 = f.p(tip, 0, a);
      const at = (p: V3, y: number): V3 => [p[0], y, p[2]];
      f.quad(at(l, base), at(t, base), at(t, top), at(l, top), STONE.cut, f.d(side, 0, -1));
      f.quad(at(t, base), at(r, base), at(r, top), at(t, top), STONE.cut, f.d(side, 0, 1));
      // a sloped cap
      const cap: V3 = f.p(x, top + 0.18, a);
      f.tri(at(l, top), at(t, top), cap, STONE.top, f.d(side, 1, -1));
      f.tri(at(t, top), at(r, top), cap, STONE.top, f.d(side, 1, 1));
    }
  }
}

function timberBridge(f: Frame, b: BridgeShape, id: number): void {
  const L = b.length;
  const half = L / 2;
  const W = b.width;
  const hw = W / 2;
  const T = 0.06; // plank thickness
  // planks across the deck
  const np = Math.max(6, Math.round(L / 0.2));
  for (let i = 0; i < np; i++) {
    const a0 = -half + (L * i) / np;
    const a1 = -half + (L * (i + 1)) / np - 0.015;
    const y0 = deckAt(b, a0);
    const y1 = deckAt(b, a1);
    const hk = hash(id * 97 + i, 5);
    const col = hk < 0.33 ? WOOD.plankA : hk < 0.66 ? WOOD.plankB : WOOD.plankC;
    const jw = hw + (hash(id * 97 + i, 9) - 0.5) * 0.06;
    f.quad(f.p(-jw, y0, a0), f.p(jw, y0, a0), f.p(jw, y1, a1), f.p(-jw, y1, a1), col, [0, 1, 0]);
    for (const side of [-1, 1]) {
      f.quad(f.p(side * jw, y0 - T, a0), f.p(side * jw, y1 - T, a1), f.p(side * jw, y1, a1), f.p(side * jw, y0, a0), WOOD.beam, f.d(side, 0, 0));
    }
  }
  // two stringers under the deck
  const segs = 16;
  for (let i = 0; i < segs; i++) {
    const a0 = -half + (L * i) / segs;
    const a1 = -half + (L * (i + 1)) / segs;
    const y0 = deckAt(b, a0) - T;
    const y1 = deckAt(b, a1) - T;
    for (const sx of [-hw * 0.62, hw * 0.62]) {
      for (const side of [-1, 1]) {
        const x = sx + side * 0.05;
        f.quad(f.p(x, y0 - 0.12, a0), f.p(x, y1 - 0.12, a1), f.p(x, y1, a1), f.p(x, y0, a0), WOOD.beam, f.d(side, 0, 0));
      }
      f.quad(f.p(sx - 0.05, y0 - 0.12, a0), f.p(sx + 0.05, y0 - 0.12, a0), f.p(sx + 0.05, y1 - 0.12, a1), f.p(sx - 0.05, y1 - 0.12, a1), WOOD.beam, [0, -1, 0]);
    }
  }
  // trestle bents across the water
  const wl = b.waterLen + 0.3;
  const nb = Math.max(1, Math.round(wl / 0.95));
  for (let k = 0; k <= nb; k++) {
    const a = -wl / 2 + (wl * k) / nb;
    const top = deckAt(b, a) - T - 0.12;
    const foot = Math.min(groundAt(b, a), b.water) - 0.35;
    for (const side of [-1, 1]) f.box(side * (hw - 0.1), foot, a, 0.08, top - foot, 0.08, WOOD.post);
    f.box(0, top - 0.08, a, W - 0.05, 0.08, 0.1, WOOD.beam);
    // a brace across the bent
    const yA = foot + 0.3;
    const yB = top - 0.1;
    if (yB - yA > 0.15) {
      const x0 = -(hw - 0.1);
      const x1 = hw - 0.1;
      f.quad(f.p(x0, yA, a - 0.02), f.p(x1, yB - 0.05, a - 0.02), f.p(x1, yB, a - 0.02), f.p(x0, yA + 0.05, a - 0.02), WOOD.post, f.d(0, 0, -1));
      f.quad(f.p(x0, yA, a + 0.02), f.p(x1, yB - 0.05, a + 0.02), f.p(x1, yB, a + 0.02), f.p(x0, yA + 0.05, a + 0.02), WOOD.post, f.d(0, 0, 1));
    }
  }
  // rails: posts and two rails each side
  const RH = 0.24;
  const npst = Math.max(3, Math.round(L / 0.55));
  for (const side of [-1, 1]) {
    const x = side * (hw - 0.04);
    for (let k = 0; k <= npst; k++) {
      const a = -half + 0.08 + ((L - 0.16) * k) / npst;
      f.box(x, deckAt(b, a) - 0.02, a, 0.06, RH + 0.04, 0.06, WOOD.post, WOOD.rail);
    }
    for (let i = 0; i < segs; i++) {
      const a0 = -half + 0.08 + ((L - 0.16) * i) / segs;
      const a1 = -half + 0.08 + ((L - 0.16) * (i + 1)) / segs;
      for (const ry of [RH, RH * 0.5]) {
        const y0 = deckAt(b, a0) + ry;
        const y1 = deckAt(b, a1) + ry;
        f.quad(f.p(x, y0 - 0.035, a0), f.p(x, y1 - 0.035, a1), f.p(x, y1, a1), f.p(x, y0, a0), WOOD.rail, f.d(side, 0, 0));
        f.quad(f.p(x, y0 - 0.035, a0), f.p(x, y1 - 0.035, a1), f.p(x, y1, a1), f.p(x, y0, a0), WOOD.rail.scale(0.8), f.d(-side, 0, 0));
        f.quad(f.p(x - 0.03, y0, a0), f.p(x + 0.03, y0, a0), f.p(x + 0.03, y1, a1), f.p(x - 0.03, y1, a1), WOOD.rail, [0, 1, 0]);
      }
    }
  }
}

/** Every bridge of the region in one mesh (one draw); null with none. */
export function buildCountyBridges(scene: Scene, bridges: BridgeShape[], mat: Material): Mesh | null {
  if (bridges.length === 0) return null;
  const ib = new IconBuilder();
  bridges.forEach((b, i) => {
    const f = new Frame(ib, b.x, b.z, b.yaw);
    if (b.stone) stoneBridge(f, b, i + 1);
    else timberBridge(f, b, i + 1);
  });
  const m = ib.toMesh('county:bridges', scene);
  m.material = mat;
  m.isPickable = false;
  m.freezeWorldMatrix();
  return m;
}
