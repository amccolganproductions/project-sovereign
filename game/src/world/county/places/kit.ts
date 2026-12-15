import { Color3, Mesh, VertexData } from '@babylonjs/core';
import type { Material, Scene } from '@babylonjs/core';
import { PALETTE } from '../../../render/palette';
import { IconBuilder } from '../../mapMarkers';

/**
 * THE PLACES' MODELLING KIT — the world map's icon builder (mapMarkers.ts
 * IconBuilder: flat-shaded triangles, a face normal each, colours baked into
 * the vertices) with the few more shapes the county's closer look needs: a
 * lathe (drums, cones, mounds, domes, barrels), a slab between two points
 * (walls, fences, lanes), a log, a ridge tent, a flat plate, a pennant.
 *
 * The places are drawn the way the world map draws its icons — the same kind
 * of building, more detailed — so a county castle reads as the map's fort
 * grown up and not as some other object. And they are drawn CHEAP: every
 * model is authored once in its own frame (face, door, gate toward -Z, the
 * map camera's default view) and copied into a merged batch at its place
 * (Batch.add: turn, scale, translate), so a county's every house, wall,
 * landmark and cairn is a handful of draws. Position + normal + colour: three
 * vertex buffers, far inside WebGPU's eight.
 */

export type V3 = [number, number, number];
export type P2 = [number, number];

/** How far walls run below the ground, so a slope never shows daylight
 *  under a place (in model units; the models are drawn at token size). */
export const FOUND = -0.9;

/** The places' palette. The world map's (mapMarkers C) plus the county's own. */
export const PC = {
  stone: PALETTE.stone,
  stoneLight: Color3.FromHexString('#B9AF98'),
  stoneWhite: Color3.FromHexString('#D9D2C0'),
  stoneDark: PALETTE.stoneDark,
  plaster: PALETTE.plaster,
  plasterWarm: Color3.FromHexString('#E6CFA4'),
  limewash: Color3.FromHexString('#EEE8D6'),
  ochre: Color3.FromHexString('#D9B77E'),
  rose: Color3.FromHexString('#DDB9A3'),
  timber: PALETTE.woodLight,
  wood: PALETTE.wood,
  woodDark: PALETTE.woodDark,
  tile: Color3.FromHexString('#A14B36'),
  tileDark: Color3.FromHexString('#8A3F2E'),
  tileOld: Color3.FromHexString('#9A5A44'),
  slate: Color3.FromHexString('#56606E'),
  slateDark: Color3.FromHexString('#464E5A'),
  thatch: Color3.FromHexString('#C09A55'),
  thatchOld: Color3.FromHexString('#A5874F'),
  shingle: Color3.FromHexString('#7A6450'),
  moss: Color3.FromHexString('#5E7448'),
  leaf: Color3.FromHexString('#4F6E3A'),
  leafDark: Color3.FromHexString('#3C5A2E'),
  grass: Color3.FromHexString('#6F8B4B'),
  earth: Color3.FromHexString('#8C7558'),
  earthDark: Color3.FromHexString('#5E4B36'),
  gravel: Color3.FromHexString('#A99F89'),
  setts: Color3.FromHexString('#9E9482'),
  canvas: Color3.FromHexString('#DCCFAE'),
  canvasDark: Color3.FromHexString('#B9A986'),
  felt: Color3.FromHexString('#8E6A4E'),
  ink: PALETTE.ink,
  gold: PALETTE.goldBright,
  ember: PALETTE.ember,
  water: Color3.FromHexString('#3C7D8A'),
  waterDark: Color3.FromHexString('#2E5F6B'),
  rock: Color3.FromHexString('#8E897D'),
  rockDark: Color3.FromHexString('#6A665D'),
  rockLight: Color3.FromHexString('#A7A194'),
  salt: Color3.FromHexString('#F1EDE3'),
  peat: Color3.FromHexString('#4A3828'),
  sheep: Color3.FromHexString('#ECE7DA'),
  red: Color3.FromHexString('#A33A2E'),
  warn: Color3.FromHexString('#B0483A'),
  pennant: Color3.FromHexString('#D8C9A0'),
  snow: Color3.FromHexString('#EEF1F3'),
  bone: Color3.FromHexString('#E4DCC6'),
  hull: Color3.FromHexString('#5C4430'),
  hullDark: Color3.FromHexString('#3E2D20'),
  sail: Color3.FromHexString('#E6DCC2'),
  smoke: Color3.FromHexString('#B5B0A6'),
  rust: Color3.FromHexString('#8A4A2A'),
  witch: Color3.FromHexString('#7BC46A'),
};

export function mix(a: Color3, b: Color3, t: number): Color3 {
  return new Color3(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t);
}

/** A small stable hash of a string to 0..1. */
export function hashStr(s: string, salt = 0): number {
  let h = (2166136261 ^ salt) >>> 0;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  h = Math.imul(h ^ (h >>> 15), 2246822507) >>> 0;
  return (h >>> 0) / 4294967296;
}

/** A hash of a point to 0..1 (deterministic placements). */
export function hashXY(x: number, z: number, salt = 0): number {
  let h = Math.imul(Math.round(x * 97) | 0, 374761393) ^ Math.imul(Math.round(z * 89) | 0, 668265263) ^ Math.imul(salt | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

/** The icon builder, with the county's extra shapes. Coordinates are the
 *  model's own (y up, face toward -Z). */
export class Kit extends IconBuilder {
  /** A turned point about (cx, cz). */
  private static turn(cx: number, cz: number, yaw: number) {
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    return {
      at: (lx: number, y: number, lz: number): V3 => [cx + lx * cs + lz * sn, y, cz - lx * sn + lz * cs],
      dir: (lx: number, ly: number, lz: number): V3 => [lx * cs + lz * sn, ly, -lx * sn + lz * cs],
    };
  }

  /**
   * A lathe: a profile of [radius, y] pairs turned n ways about (cx, cz),
   * optionally squashed to an ellipse (sx, sz) and turned `yaw`. A radius of
   * 0 closes the shape to a point (a cone's apex, a dome's crown); a last
   * ring with r > 0 is capped flat.
   */
  lathe(cx: number, cz: number, profile: P2[], n: number, color: Color3 | ((i: number) => Color3), sx = 1, sz = 1, yaw = 0, cap = true): void {
    const { at, dir } = Kit.turn(cx, cz, yaw);
    const col = (i: number) => (typeof color === 'function' ? color(i) : color);
    for (let k = 0; k < profile.length - 1; k++) {
      const [r0, y0] = profile[k];
      const [r1, y1] = profile[k + 1];
      const c = col(k);
      for (let i = 0; i < n; i++) {
        const a0 = (i / n) * Math.PI * 2;
        const a1 = ((i + 1) / n) * Math.PI * 2;
        const am = (a0 + a1) / 2;
        const p00 = at(Math.cos(a0) * r0 * sx, y0, Math.sin(a0) * r0 * sz);
        const p01 = at(Math.cos(a1) * r0 * sx, y0, Math.sin(a1) * r0 * sz);
        const p10 = at(Math.cos(a0) * r1 * sx, y1, Math.sin(a0) * r1 * sz);
        const p11 = at(Math.cos(a1) * r1 * sx, y1, Math.sin(a1) * r1 * sz);
        const slope = (r0 - r1) / Math.max(1e-3, Math.abs(y1 - y0));
        const hint = dir(Math.cos(am) / sx, y1 >= y0 ? slope : -slope, Math.sin(am) / sz);
        if (r1 <= 1e-4) this.tri(p00, p01, p10, c, hint);
        else if (r0 <= 1e-4) this.tri(p00, p10, p11, c, hint);
        else this.quad(p00, p01, p11, p10, c, hint);
      }
    }
    const [rl, yl] = profile[profile.length - 1];
    if (cap && rl > 1e-4) {
      const c = col(profile.length - 1);
      for (let i = 0; i < n; i++) {
        const a0 = (i / n) * Math.PI * 2;
        const a1 = ((i + 1) / n) * Math.PI * 2;
        this.tri(at(0, yl, 0), at(Math.cos(a0) * rl * sx, yl, Math.sin(a0) * rl * sz), at(Math.cos(a1) * rl * sx, yl, Math.sin(a1) * rl * sz), c, [0, 1, 0]);
      }
    }
  }

  /** A tapered drum (r0 at the foot, r1 at the top), capped. */
  frustum(cx: number, y0: number, cz: number, r0: number, r1: number, h: number, n: number, color: Color3, top?: Color3): void {
    this.lathe(cx, cz, [[r0, y0], [r1, y0 + h]], n, (i) => (i === 0 ? color : top ?? color));
  }

  /** A box standing between two ground points (a wall run, a fence rail, a
   *  lane): `w` thick, from y0 up h. No bottom. */
  slab(a: P2, b: P2, w: number, y0: number, h: number, color: Color3, top?: Color3): void {
    const dx = b[0] - a[0];
    const dz = b[1] - a[1];
    const len = Math.hypot(dx, dz);
    if (len < 1e-4) return;
    const yaw = Math.atan2(-dz, dx); // local X along a->b (IconBuilder's turn)
    this.box((a[0] + b[0]) / 2, y0, (a[1] + b[1]) / 2, len, h, w, color, yaw, top);
  }

  /** A log (or a barrel on its side, a bundle): a horizontal n-gon prism along local X. */
  log(cx: number, cy: number, cz: number, len: number, r: number, n: number, color: Color3, yaw = 0, ends?: Color3): void {
    const { at, dir } = Kit.turn(cx, cz, yaw);
    const hl = len / 2;
    for (let i = 0; i < n; i++) {
      const a0 = (i / n) * Math.PI * 2;
      const a1 = ((i + 1) / n) * Math.PI * 2;
      const am = (a0 + a1) / 2;
      const y0 = cy + Math.sin(a0) * r;
      const z0 = Math.cos(a0) * r;
      const y1 = cy + Math.sin(a1) * r;
      const z1 = Math.cos(a1) * r;
      this.quad(at(-hl, y0, z0), at(hl, y0, z0), at(hl, y1, z1), at(-hl, y1, z1), color, dir(0, Math.sin(am), Math.cos(am)));
      for (const sx of [-1, 1]) {
        this.tri(at(sx * hl, cy, 0), at(sx * hl, y0, z0), at(sx * hl, y1, z1), ends ?? color, dir(sx, 0, 0));
      }
    }
  }

  /** A ridge tent (or a lean-to roof with no walls): ridge along local X. */
  tent(cx: number, cz: number, w: number, d: number, h: number, color: Color3, yaw = 0, end?: Color3, y0 = 0): void {
    const { at, dir } = Kit.turn(cx, cz, yaw);
    const hw = w / 2;
    const hd = d / 2;
    this.quad(at(-hw, y0, -hd), at(hw, y0, -hd), at(hw, y0 + h, 0), at(-hw, y0 + h, 0), color, dir(0, hd, -h));
    this.quad(at(-hw, y0, hd), at(hw, y0, hd), at(hw, y0 + h, 0), at(-hw, y0 + h, 0), color, dir(0, hd, h));
    this.tri(at(-hw, y0, -hd), at(-hw, y0, hd), at(-hw, y0 + h, 0), end ?? color, dir(-1, 0, 0));
    this.tri(at(hw, y0, -hd), at(hw, y0, hd), at(hw, y0 + h, 0), end ?? color, dir(1, 0, 0));
  }

  /** A flat plate on a convex outline (fan from the first point), facing up. */
  plate(pts: P2[], y: number, color: Color3): void {
    for (let i = 1; i < pts.length - 1; i++) {
      this.tri([pts[0][0], y, pts[0][1]], [pts[i][0], y, pts[i][1]], [pts[i + 1][0], y, pts[i + 1][1]], color, [0, 1, 0]);
    }
  }

  /** A flat rectangle (w along local X, d along Z) at height y, turned. */
  rect(cx: number, cz: number, w: number, d: number, y: number, color: Color3, yaw = 0): void {
    const { at } = Kit.turn(cx, cz, yaw);
    this.quad(at(-w / 2, y, -d / 2), at(w / 2, y, -d / 2), at(w / 2, y, d / 2), at(-w / 2, y, d / 2), color, [0, 1, 0]);
  }

  /** A pole with a swallow-tailed pennant flying toward +X (turned `yaw`). */
  pennant(cx: number, cz: number, y0: number, h: number, size: number, color: Color3, yaw = 0, pole: Color3 = PC.wood): void {
    this.box(cx, y0, cz, 0.07 * Math.max(1, size), h, 0.07 * Math.max(1, size), pole);
    const { at } = Kit.turn(cx, cz, yaw);
    const top = y0 + h;
    const a = at(0.02, top, 0);
    const b = at(0.02, top - size * 0.55, 0);
    const c = at(size * 1.15, top - size * 0.28, 0);
    const n1 = at(0, 0, -1);
    const n2 = at(0, 0, 1);
    this.tri(a, b, c, color, [n1[0] - cx, 0, n1[2] - cz]);
    this.tri(a, b, c, color, [n2[0] - cx, 0, n2[2] - cz]);
  }

  /** A gabled house on the ground: walls from below grade to `h`, a roof
   *  rising `rise` over it, ridge along local X. With `frame`, dark timber
   *  posts at the corners and a rail at mid-height (timber-and-plaster). */
  home(cx: number, cz: number, w: number, d: number, h: number, rise: number, wall: Color3, roof: Color3, yaw = 0, frame?: Color3, eave = 0.12): void {
    this.box(cx, FOUND, cz, w, h - FOUND, d, wall, yaw);
    this.gable(cx, h, cz, w, d, rise, roof, wall, yaw, eave);
    if (frame) {
      const { at } = Kit.turn(cx, cz, yaw);
      const t = Math.min(0.09, w * 0.06);
      for (const sx of [-1, 1]) {
        for (const sz of [-1, 1]) {
          const p = at(sx * (w / 2 - t / 2 + 0.012), 0, sz * (d / 2 - t / 2 + 0.012));
          this.box(p[0], 0, p[2], t, h, t, frame, yaw);
        }
      }
      // the rail round the long faces, a little proud of the plaster
      for (const sz of [-1, 1]) {
        const p = at(0, 0, sz * (d / 2 + 0.012));
        this.box(p[0], h * 0.5, p[2], w, t * 0.8, 0.03, frame, yaw);
      }
    }
  }

  /** A low dry-stone or hedge run along a polyline. */
  run(pts: P2[], w: number, h: number, color: Color3, top?: Color3, y0 = FOUND * 0.4): void {
    for (let i = 1; i < pts.length; i++) this.slab(pts[i - 1], pts[i], w, y0, h - y0, color, top);
  }

  /** A post-and-rail fence along a polyline. */
  fence(pts: P2[], h: number, color: Color3, step = 0.55): void {
    for (let i = 1; i < pts.length; i++) {
      const [ax, az] = pts[i - 1];
      const [bx, bz] = pts[i];
      const len = Math.hypot(bx - ax, bz - az);
      const n = Math.max(1, Math.round(len / step));
      for (let k = 0; k <= n; k++) {
        if (k === 0 && i > 1) continue;
        const t = k / n;
        this.box(ax + (bx - ax) * t, FOUND * 0.3, az + (bz - az) * t, 0.06, h - FOUND * 0.3, 0.06, color);
      }
      this.slab([ax, az], [bx, bz], 0.035, h * 0.55, 0.05, color);
      this.slab([ax, az], [bx, bz], 0.035, h * 0.9, 0.05, color);
    }
  }

  /** A sheep, facing local -Z turned `yaw`: body, head, dark legs. */
  sheep(cx: number, cz: number, yaw: number, s = 1): void {
    const { at } = Kit.turn(cx, cz, yaw);
    this.box(cx, 0.13 * s, cz, 0.24 * s, 0.2 * s, 0.38 * s, PC.sheep, yaw);
    const h = at(0, 0, -0.24 * s);
    this.box(h[0], 0.2 * s, h[2], 0.12 * s, 0.13 * s, 0.13 * s, PC.ink, yaw);
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const l = at(sx * 0.08 * s, 0, sz * 0.12 * s);
        this.box(l[0], 0, l[2], 0.05 * s, 0.14 * s, 0.05 * s, PC.ink, yaw);
      }
    }
  }

  /** A low-poly round bush or a tree's crown (a squashed diamond lathe). */
  bush(cx: number, y0: number, cz: number, r: number, h: number, color: Color3, n = 6): void {
    this.lathe(cx, cz, [[r * 0.35, y0], [r, y0 + h * 0.45], [r * 0.55, y0 + h * 0.85], [0, y0 + h]], n, color);
  }

  /** A small broadleaf tree: trunk and two-tier crown. */
  tree(cx: number, cz: number, h: number, color: Color3 = PC.leaf): void {
    this.box(cx, FOUND * 0.3, cz, 0.12, h * 0.45 - FOUND * 0.3, 0.12, PC.woodDark);
    this.bush(cx, h * 0.3, cz, h * 0.32, h * 0.72, color, 7);
  }

  /** A campfire: a ring of stones and a little flame cone (`glow` takes the
   *  flame, so it can be drawn lit). */
  fire(cx: number, cz: number, glow: Kit | null, r = 0.22): void {
    for (let i = 0; i < 6; i++) {
      const a = (i / 6) * Math.PI * 2;
      this.box(cx + Math.cos(a) * r, -0.02, cz + Math.sin(a) * r, 0.1, 0.08, 0.1, PC.rockDark, a);
    }
    (glow ?? this).cone(cx, 0, cz, r * 0.6, r * 1.5, 5, PC.ember);
  }

  /** A rock: an irregular low lathe (n 5-7), squashed. */
  rock(cx: number, cz: number, r: number, h: number, color: Color3, yaw = 0, sx = 1, sz = 0.8): void {
    this.lathe(cx, cz, [[r, FOUND * 0.3], [r * 0.95, h * 0.45], [r * 0.5, h * 0.9], [0, h]], 5, color, sx, sz, yaw);
  }
}

/** One authored model: its triangles in its own frame. */
export interface Geo {
  pos: number[];
  nrm: number[];
  col: number[];
  idx: number[];
  /** Its reach from the origin on the ground plan, and its height. */
  maxR: number;
  maxY: number;
}

export function geoOf(b: IconBuilder): Geo {
  return { pos: b.pos, nrm: b.nrm, col: b.col, idx: b.idx, maxR: b.maxR, maxY: b.maxY };
}

const geoCache = new Map<string, Geo>();
/** A model by key, authored once per session. */
export function modelGeo(key: string, author: (k: Kit) => void): Geo {
  let g = geoCache.get(key);
  if (!g) {
    const k = new Kit();
    author(k);
    g = geoOf(k);
    geoCache.set(key, g);
  }
  return g;
}

/**
 * A merged batch: models copied in at their places (turned, scaled,
 * translated). One mesh, one draw, whatever it holds.
 */
export class Batch {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];

  get vertices(): number {
    return this.pos.length / 3;
  }

  /** Copy `g` in at (x, y, z), turned `yaw`, scaled `s` (and `sy` up). A
   *  `tint` multiplies its colours. */
  add(g: Geo, x: number, y: number, z: number, yaw = 0, s = 1, sy = s, tint?: Color3): void {
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const base = this.pos.length / 3;
    const nonUniform = Math.abs(sy - s) > 1e-6;
    const p = g.pos;
    const n = g.nrm;
    const c = g.col;
    for (let i = 0; i < p.length; i += 3) {
      const lx = p[i] * s;
      const lz = p[i + 2] * s;
      this.pos.push(x + lx * cs + lz * sn, y + p[i + 1] * sy, z - lx * sn + lz * cs);
      let nx = n[i];
      let ny = n[i + 1];
      let nz = n[i + 2];
      if (nonUniform) {
        // the inverse transpose of the scale: a stretched roof's normal tilts
        nx /= s;
        ny /= sy;
        nz /= s;
        const l = Math.hypot(nx, ny, nz) || 1;
        nx /= l;
        ny /= l;
        nz /= l;
      }
      this.nrm.push(nx * cs + nz * sn, ny, -nx * sn + nz * cs);
    }
    if (tint) {
      for (let i = 0; i < c.length; i += 4) this.col.push(c[i] * tint.r, c[i + 1] * tint.g, c[i + 2] * tint.b, 1);
    } else {
      for (let i = 0; i < c.length; i++) this.col.push(c[i]);
    }
    for (const k of g.idx) this.idx.push(base + k);
  }

  toMesh(name: string, scene: Scene, mat: Material): Mesh | null {
    if (this.idx.length === 0) return null;
    const mesh = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.colors = this.col;
    vd.indices = this.vertices > 65000 ? new Uint32Array(this.idx) : this.idx;
    vd.applyToMesh(mesh);
    mesh.material = mat;
    mesh.isPickable = false;
    mesh.freezeWorldMatrix();
    return mesh;
  }
}
