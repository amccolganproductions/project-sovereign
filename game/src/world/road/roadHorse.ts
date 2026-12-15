import { Color3, Mesh, StandardMaterial, VertexBuffer, VertexData } from '@babylonjs/core';
import type { Scene, TransformNode } from '@babylonjs/core';
import { tinctureHex } from '../../render/heraldryCanvas';
import { DYES, HORSE, HORSE_CLOTH_TOP, Shaper, horseGeo, horseSurface } from '../../render/settlementLifeProps';
import type { Geo, RGB } from '../../render/settlementLifeProps';
import type { ArmsSpec } from '../../ui/heraldry/index';

/**
 * The column's horses (Ride & Talk): THE settlement tier's own horse
 * (settlementLifeProps.horseGeo, the one tethered at an inn's rail), tacked —
 * its saddle-cloth, and a saddle, bridle bands and girth added here (the
 * settlement's output is not touched) — one merged mesh for every mount in
 * the column: ONE draw, ONE material, position + normal + colour only (three
 * vertex buffers, well under the WebGPU limit of eight), posed on the CPU the
 * way settlementLife's herd is (its beasts are one dynamic mesh as well).
 *
 * THE CONTRACT with RoadTier (the rider seat and the hooves):
 *  - the rider's seat is the saddle: HORSE_SEAT_Y above the hoof soles, which
 *    RoadTier states to the wisp as `surfaceY = ground + HORSE_SEAT_Y`;
 *  - the horse's origin stands on the land under the rider (`groundAt`), and
 *    every hoof stands on the land under THAT hoof — a leg is stretched or
 *    shortened about its hip to reach it — so a horse on a slope has all four
 *    soles on the ground, and the saddle (the rider) is where it was stated;
 *  - the horse faces the way its rider's root faces (`root.rotation.y`, the
 *    wisp kit's convention: yaw 0 faces +Z) and carries the rider on the
 *    root's x/z: the saddle's middle is baked onto the horse's origin.
 *
 * THE GAIT. The horse's legs are not a separate part in horseGeo (part 0 is
 * body), but they follow its barrel in a fixed order, HORSE.legVerts each
 * (settlementLifeProps.HORSE says how they are laid out, and every number
 * of the horse's frame used here is read from there) — verified by position
 * at build, and a horse whose legs cannot be told apart simply does not walk
 * its legs (it still slides). The phase of the
 * stride advances with the DISTANCE the rider's root has travelled (so the
 * hooves never skate whatever the slide's speed), the swing fades in and out
 * with the smoothed speed (a halted column stands dead still and costs
 * nothing: no vertex is written while nothing changes), the legs go in the
 * walk's lateral sequence, a planted leg stays on the ground (it lengthens by
 * 1/cos of its swing), and a swinging leg is picked up. The head nods and
 * the tail swings a little, about horseGeo's own pivots.
 */

/** The saddle's seat: how far it stands on the saddle-cloth's top. */
const SEAT_RISE = 0.06;
/** The saddle's seat top above the hoof soles — where the rider's sit bones go. */
export const HORSE_SEAT_Y = HORSE_CLOTH_TOP + SEAT_RISE;

// --- horseGeo's frame (settlementLifeProps.HORSE): forward +x, up +y, soles at y 0 ---
const HIP_Y = HORSE.hipY; // the leg tops
const LEG_X = HORSE.legX; // hind, fore
const LEG_Z = HORSE.legZ;
const BODY_VERTS = HORSE.bodyVerts;
const LEG_VERTS = HORSE.legVerts;
/** The middle of the saddle along the back: the rider's x. */
const SADDLE_X = HORSE.saddleX;

// --- the gait ---
/** Distance covered per full stride cycle (every foot once), world units. */
const STRIDE = 1.56;
/** Peak leg swing about the hip, radians (forward and back). */
const SWING = 0.4;
/** How high a swinging hoof is picked up. */
const LIFT = 0.1;
/** Leg phase offsets, indexed hind-near, hind-far, fore-near, fore-far: the walk's lateral sequence. */
const LEG_PHASE = [0, 0.5, 0.25, 0.75] as const;
/** Ground speed (units/s) below which the horse stands, and above which it walks in full. */
const GAIT_FROM = 0.25;
const GAIT_FULL = 1.1;
const TAU = Math.PI * 2;

/** The natural coats: a base colour and the mane/tail that goes with it. */
export interface HorseCoat {
  name: string;
  coat: RGB;
  mane: RGB;
}
export const HORSE_COATS: readonly HorseCoat[] = [
  { name: 'bay', coat: [0.4, 0.25, 0.15], mane: [0.1, 0.09, 0.08] },
  { name: 'chestnut', coat: [0.55, 0.31, 0.16], mane: [0.4, 0.21, 0.1] },
  { name: 'dark bay', coat: [0.26, 0.17, 0.12], mane: [0.07, 0.06, 0.05] },
  { name: 'grey', coat: [0.6, 0.6, 0.57], mane: [0.8, 0.78, 0.74] },
  { name: 'black', coat: [0.14, 0.12, 0.11], mane: [0.06, 0.05, 0.05] },
];

export interface HorseLook {
  coat: HorseCoat;
  /** A small per-horse lightening/darkening of the coat (no two horses quite alike). */
  tint: number;
  /** The saddle-cloth's dye. */
  cloth: RGB;
}

function hash(s: string, salt: number): number {
  let h = (2166136261 ^ salt) >>> 0;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export interface RiderHorseInput {
  id: string;
  leader: boolean;
  guard: boolean;
  /** Optional explicit coat name matching HORSE_COATS ('bay' | 'chestnut' | 'dark bay' | 'grey' | 'black'). */
  coat?: string | null;
  /** Optional explicit per-horse coat shade multiplier. */
  tint?: number | null;
  /** Optional rider/house heraldic arms to colour the saddlecloth in house tinctures. */
  arms?: ArmsSpec | null;
  /** Optional explicit `#rrggbb` saddlecloth tincture hex override. */
  clothHex?: string | null;
}

function clothRgbFromArms(arms?: ArmsSpec | null, clothHex?: string | null, secondary = false): RGB | null {
  const t = arms?.field?.t?.length
    ? (secondary ? (arms.field.t[1] ?? arms.ordinary?.t ?? arms.charge?.t ?? arms.field.t[0]) : arms.field.t[0])
    : null;
  const h = clothHex && /^#[0-9a-fA-F]{6}$/.test(clothHex) ? clothHex : t ? tinctureHex(t) : null;
  if (!h) return null;
  const c = Color3.FromHexString(h);
  return [c.r * 0.85, c.g * 0.85, c.b * 0.85];
}

function horseCoatIndex(coatName?: string | null): number {
  if (!coatName) return -1;
  const key = coatName.trim().toLowerCase().replace(/_/g, ' ').replace(/^gray$/, 'grey');
  return HORSE_COATS.findIndex((c) => c.name === key);
}

/** Resolve an explicit coat name ('bay', 'chestnut', 'dark bay', 'grey', 'black') to a HorseCoat, or null. */
export function horseCoatByName(coatName?: string | null): HorseCoat | null {
  const idx = horseCoatIndex(coatName);
  return idx >= 0 ? HORSE_COATS[idx] : null;
}

/**
 * A coat, a tint and a cloth for each rider, in column order. Explicit `coat`/`tint`
 * overrides (owned horse metadata) are honoured directly; when omitted, a rider's
 * coat comes deterministically from a hash of their id, probed forward past coats
 * already worn (the leader defaults to chestnut in the lord's madder-red cloth).
 */
export function horseLooks(riders: readonly RiderHorseInput[], leaderArms?: ArmsSpec | null): HorseLook[] {
  const taken = new Set<number>();
  const n = HORSE_COATS.length;
  return riders.map((r) => {
    const explicit = horseCoatIndex(r.coat);
    let pick = explicit >= 0 ? explicit : r.leader ? 1 : hash(r.id, 1) % n;
    if (explicit < 0 && !r.leader) {
      for (let j = 0; j < n && taken.has(pick); j++) pick = (pick + 1) % n;
    }
    taken.add(pick);
    const tint = typeof r.tint === 'number' && Number.isFinite(r.tint)
      ? Math.max(0.75, Math.min(1.25, r.tint))
      : 0.94 + 0.12 * ((hash(r.id, 7) % 1000) / 1000);
    const cloth: RGB =
      clothRgbFromArms(r.arms, r.clothHex) ??
      (r.leader ? clothRgbFromArms(leaderArms) : r.guard ? clothRgbFromArms(leaderArms, null, true) : null) ??
      (r.leader ? DYES[1] : r.guard ? [0.5, 0.46, 0.4] : DYES[hash(r.id, 3) % DYES.length]);
    return { coat: HORSE_COATS[pick], tint, cloth };
  });
}

/** Build a single HorseLook from optional owned/hired mount metadata, keeping deterministic fallback. */
export function horseLookFromMeta(
  meta: { coat?: string | null; tint?: number | null; item_id?: string | null } | null | undefined,
  opts: { id?: string; leader?: boolean; guard?: boolean; arms?: ArmsSpec | null; clothHex?: string | null } = {},
): HorseLook {
  return horseLooks([{
    id: opts.id ?? meta?.item_id ?? 'lord',
    leader: opts.leader ?? true,
    guard: opts.guard ?? false,
    coat: meta?.coat,
    tint: meta?.tint,
    arms: opts.arms,
    clothHex: opts.clothHex,
  }])[0];
}

/** Saddle, girth, bridle bands: what horseGeo does not carry. In horseGeo's frame (unshifted). */
function tackGeo(): Geo {
  const g = new Shaper();
  const leather: RGB = [0.3, 0.2, 0.12];
  const dark: RGB = [0.19, 0.13, 0.09];
  // The saddle, on the cloth (its top at the saddle's middle is HORSE_CLOTH_TOP):
  // seat first — its vertices are the first twenty, which the seat probe reads —
  // then cantle and pommel, their feet sunk through the cloth.
  const top = HORSE_SEAT_Y;
  const foot = HORSE_CLOTH_TOP - 0.05;
  const x0 = SADDLE_X - 0.17;
  const x1 = SADDLE_X + 0.17;
  g.box([x0, foot, -0.13], [x1, top, 0.13], leather);
  g.box([x0 - 0.04, foot, -0.13], [x0 + 0.03, top + 0.08, 0.13], dark);
  g.box([x1 - 0.03, foot, -0.07], [x1 + 0.04, top + 0.09, 0.07], dark);
  // The girth, either side, round the barrel just before the cloth's front edge,
  // on the body's own surface, meeting under the belly.
  const gx = HORSE.clothX[1] + 0.05;
  const ring = [0.95, 1.5, 2.1, 2.65, Math.PI].map((p) => horseSurface(gx, p, 0.018));
  for (const s of [-1, 1]) {
    for (let i = 0; i + 1 < ring.length; i++) {
      g.beam([gx, ring[i][0], s * ring[i][1]], [gx, ring[i + 1][0], s * ring[i + 1][1]], 0.04, dark);
    }
  }
  // Bridle bands round the head (a short beam a touch fatter than the head's own, along its axis).
  g.p = 1;
  const [ax, ay] = HORSE.headA;
  const [bx, by] = HORSE.headB;
  const [t0, t1] = HORSE.headT;
  const len = Math.hypot(bx - ax, by - ay);
  const dx = (bx - ax) / len;
  const dy = (by - ay) / len;
  for (const [s, hw] of [[0.16, 0.022], [0.76, 0.03]] as const) {
    const px = ax + (bx - ax) * s;
    const py = ay + (by - ay) * s;
    const thick = (t0 + (t1 - t0) * s) * 1.16;
    g.beam([px - dx * hw, py - dy * hw, 0], [px + dx * hw, py + dy * hw, 0], thick, dark);
  }
  return g.geo();
}

/** One horse's template in the saddle's frame (the saddle centre at x 0), roles per vertex. */
interface Template {
  pos: Float32Array;
  nrm: Float32Array;
  col: Float32Array;
  idx: number[];
  /** 0 body, 1 head and neck, 2 tail, 3..6 the legs (hind-near, hind-far, fore-near, fore-far). */
  role: Uint8Array;
  head: [number, number];
  tail: [number, number];
  /** Did the legs verify (see the file's note)? */
  legs: boolean;
  /** First vertex of the saddle's seat box (twenty vertices). */
  seat: number;
  /** The four hips' x and z, shifted into the saddle's frame. */
  hipX: number[];
  hipZ: number[];
  /** Each hoof's x from its hip (a hind hoof stands behind it): where its land is read. */
  footX: number[];
}

function template(look: HorseLook): Template {
  const k = look.tint;
  const c = look.coat.coat;
  const geo = horseGeo([c[0] * k, c[1] * k, c[2] * k], look.coat.mane, look.cloth);
  const tack = tackGeo();
  const nBase = geo.pos.length / 3;
  const nAll = nBase + tack.pos.length / 3;
  const pos = new Float32Array(nAll * 3);
  const nrm = new Float32Array(nAll * 3);
  const col = new Float32Array(nAll * 4);
  const role = new Uint8Array(nAll);
  const put = (src: Geo, at: number) => {
    const m = src.pos.length / 3;
    for (let i = 0; i < m; i++) {
      pos[(at + i) * 3] = src.pos[i * 3] - SADDLE_X;
      pos[(at + i) * 3 + 1] = src.pos[i * 3 + 1];
      pos[(at + i) * 3 + 2] = src.pos[i * 3 + 2];
      nrm[(at + i) * 3] = src.nrm[i * 3];
      nrm[(at + i) * 3 + 1] = src.nrm[i * 3 + 1];
      nrm[(at + i) * 3 + 2] = src.nrm[i * 3 + 2];
      for (let q = 0; q < 4; q++) col[(at + i) * 4 + q] = src.col[i * 4 + q];
      role[at + i] = src.part[i];
    }
  };
  put(geo, 0);
  put(tack, nBase);
  const idx = geo.idx.slice();
  for (const j of tack.idx) idx.push(nBase + j);

  // The legs: vertices BODY_VERTS.. in horseGeo's order (x outer, z inner), checked by position.
  const hipX: number[] = [];
  const hipZ: number[] = [];
  let legs = nBase >= BODY_VERTS + 4 * LEG_VERTS;
  for (let l = 0; l < 4; l++) {
    const hx = LEG_X[l >> 1];
    const hz = LEG_Z[l & 1];
    hipX.push(hx - SADDLE_X);
    hipZ.push(hz);
    for (let i = 0; legs && i < LEG_VERTS; i++) {
      const v = BODY_VERTS + l * LEG_VERTS + i;
      const x = pos[v * 3] + SADDLE_X;
      // (a slanted beam's top corners stand a hair above its hip: the gaskin)
      if (Math.abs(x - hx) > HORSE.legReach || Math.abs(pos[v * 3 + 2] - hz) > 0.1 || pos[v * 3 + 1] > HIP_Y + 0.03) legs = false;
    }
  }
  const footX = [0, 0, 0, 0];
  if (legs) {
    for (let l = 0; l < 4; l++) {
      let sx = 0;
      let n = 0;
      for (let i = 0; i < LEG_VERTS; i++) {
        const v = BODY_VERTS + l * LEG_VERTS + i;
        role[v] = 3 + l;
        if (pos[v * 3 + 1] < 0.01) {
          sx += pos[v * 3];
          n++;
        }
      }
      if (n) footX[l] = sx / n - hipX[l];
    }
  } else {
    console.warn('[road] horseGeo no longer lays its legs out as roadHorse expects — the column\'s horses will not walk their legs');
  }
  return {
    pos, nrm, col, idx, role,
    head: [geo.pivotHead[0] - SADDLE_X, geo.pivotHead[1]],
    tail: [geo.pivotTail[0] - SADDLE_X, geo.pivotTail[2]],
    legs,
    seat: nBase,
    hipX, hipZ, footX,
  };
}

export interface RoadHorseSpec {
  id: string;
  /** The rider's wisp root: the horse stands under its x/z and turns with its yaw. */
  root: TransformNode;
  look: HorseLook;
}

/** What a debug read says about one horse's contact (look-bench hook). */
export interface HorseProbe {
  /** Lowest vertex of each of the four legs, its height and the land's under it. */
  hooves: { x: number; z: number; y: number; ground: number }[];
  /** The saddle seat's top, world height. */
  seatY: number;
  /** 0..1: how far into its gait the horse is. */
  gait: number;
  speed: number;
}

export interface RoadHerd {
  readonly mesh: Mesh;
  /** Pose every horse for this frame (on the wall clock, like the wisp kit that moves the
   *  riders). Call AFTER the wisp kit has moved the bodies. */
  step(groundAt: (x: number, z: number) => number): void;
  probe(groundAt: (x: number, z: number) => number): HorseProbe[];
}

interface Horse {
  spec: RoadHorseSpec;
  t: Template;
  v0: number;
  n: number;
  /** Last place seen (for the speed), the smoothed speed, the stride phase 0..1. */
  lx: number;
  lz: number;
  speed: number;
  phase: number;
  k: number;
  /** What was last written: x, z, yaw, ground, gait weight, phase. */
  sig: Float64Array;
  written: boolean;
}

const smooth = (a: number, b: number, v: number): number => {
  const t = Math.min(1, Math.max(0, (v - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

export function buildRoadHerd(scene: Scene, specs: RoadHorseSpec[]): RoadHerd | null {
  if (specs.length === 0) return null;
  const horses: Horse[] = [];
  let nV = 0;
  const idx: number[] = [];
  const temps = specs.map((s) => template(s.look));
  for (let i = 0; i < specs.length; i++) {
    const t = temps[i];
    const n = t.role.length;
    for (const j of t.idx) idx.push(nV + j);
    horses.push({
      spec: specs[i], t, v0: nV, n,
      lx: specs[i].root.position.x, lz: specs[i].root.position.z,
      speed: 0, phase: 0, k: 0, sig: new Float64Array(6), written: false,
    });
    nV += n;
  }
  const pos = new Float32Array(nV * 3);
  const nrm = new Float32Array(nV * 3);
  const col = new Float32Array(nV * 4);
  for (const h of horses) {
    col.set(h.t.col, h.v0 * 4);
    pos.set(h.t.pos, h.v0 * 3);
    nrm.set(h.t.nrm, h.v0 * 3);
  }
  const mesh = new Mesh('road:horses', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = col;
  vd.indices = nV > 65535 ? new Uint32Array(idx) : new Uint16Array(idx);
  vd.applyToMesh(mesh, true);
  mesh.isPickable = false;
  // The settlement's own recipe for a vertex-coloured, texture-free thing in the light.
  const mat = new StandardMaterial('mat:road:horse', scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = Color3.Black();
  mat.ambientColor = Color3.White();
  mat.maxSimultaneousLights = 8;
  mesh.material = mat;
  // Figures never cast (sunShadows law 4), and the mounts never did: nothing is
  // registered with the shadow generator here.

  const poseHorse = (h: Horse, dt: number, groundAt: (x: number, z: number) => number): boolean => {
    const root = h.spec.root;
    const x = root.position.x;
    const z = root.position.z;
    const yaw = root.rotation.y;
    // Ground speed from the root's own travel; a jump (a re-seat) is not a stride.
    const d = Math.hypot(x - h.lx, z - h.lz);
    h.lx = x;
    h.lz = z;
    const stride = d < 2 ? d : 0;
    h.speed += ((dt > 1e-4 ? stride / dt : 0) - h.speed) * Math.min(1, dt / 0.15);
    const k = h.t.legs ? smooth(GAIT_FROM, GAIT_FULL, h.speed) : 0;
    h.phase = (h.phase + stride / STRIDE) % 1;
    h.k = k;
    const B = groundAt(x, z);
    const s = h.sig;
    if (
      h.written && Math.abs(s[0] - x) < 1e-5 && Math.abs(s[1] - z) < 1e-5 && Math.abs(s[2] - yaw) < 1e-5 &&
      Math.abs(s[3] - B) < 1e-5 && s[4] === k && (k === 0 || s[5] === h.phase)
    ) {
      return false;
    }
    s[0] = x; s[1] = z; s[2] = yaw; s[3] = B; s[4] = k; s[5] = h.phase;
    h.written = true;

    // The frame: horse +x -> (ch, shd) in (x, z) — settlementLife's own write() — with the
    // horse facing the wisp kit's yaw (yaw 0 faces +Z).
    const ch = Math.sin(yaw);
    const shd = Math.cos(yaw);
    const t = h.t;
    // The legs: the swing, the lift, and the stretch that puts each sole on the land under it.
    const lcs = [1, 1, 1, 1];
    const lsn = [0, 0, 0, 0];
    const lsc = [1, 1, 1, 1];
    for (let l = 0; l < 4; l++) {
      const ph = (h.phase + LEG_PHASE[l]) * TAU;
      const th = SWING * k * Math.cos(ph);
      const lift = LIFT * k * Math.max(0, -Math.sin(ph));
      lcs[l] = Math.cos(th);
      lsn[l] = Math.sin(th);
      // The land under the hoof where the swing has put it (the hoof stands footX
      // off its hip: the sole is the point (footX, -HIP_Y * scale) about the hip).
      const fx = t.footX[l];
      const hx = t.hipX[l] + fx * lcs[l] + HIP_Y * lsn[l];
      const hz = t.hipZ[l];
      const g = groundAt(x + hx * ch - hz * shd, z + hx * shd + hz * ch);
      const dg = Math.min(0.4, Math.max(-0.4, g - B));
      lsc[l] = Math.max(0.35, (HIP_Y + fx * lsn[l] - dg - lift) / (HIP_Y * lcs[l]));
    }
    // The head nods once a stride, the tail swings.
    const ph0 = h.phase * TAU;
    const hp = 0.055 * k * Math.sin(ph0 + 1);
    const hc = Math.cos(hp);
    const hs = Math.sin(hp);
    const tw = 0.4 * k * Math.sin(ph0 + 2);
    const tc = Math.cos(tw);
    const ts = Math.sin(tw);
    const [hx0, hy0] = t.head;
    const [tx0, tz0] = t.tail;

    for (let i = 0; i < h.n; i++) {
      let px = t.pos[i * 3];
      let py = t.pos[i * 3 + 1];
      let pz = t.pos[i * 3 + 2];
      let nx = t.nrm[i * 3];
      let ny = t.nrm[i * 3 + 1];
      let nz = t.nrm[i * 3 + 2];
      const r = t.role[i];
      if (r === 1) {
        const ax = px - hx0;
        const ay = py - hy0;
        px = hx0 + ax * hc - ay * hs;
        py = hy0 + ax * hs + ay * hc;
        const nnx = nx * hc - ny * hs;
        ny = nx * hs + ny * hc;
        nx = nnx;
      } else if (r === 2) {
        const ax = px - tx0;
        const az = pz - tz0;
        px = tx0 + ax * tc - az * ts;
        pz = tz0 + ax * ts + az * tc;
        const nnx = nx * tc - nz * ts;
        nz = nx * ts + nz * tc;
        nx = nnx;
      } else if (r >= 3) {
        const l = r - 3;
        const c = lcs[l];
        const sn = lsn[l];
        const ax = px - t.hipX[l];
        const ay = (py - HIP_Y) * lsc[l];
        px = t.hipX[l] + ax * c - ay * sn;
        py = HIP_Y + ax * sn + ay * c;
        const nnx = nx * c - ny * sn;
        ny = nx * sn + ny * c;
        nx = nnx;
      }
      const o = (h.v0 + i) * 3;
      pos[o] = x + px * ch - pz * shd;
      pos[o + 1] = B + py;
      pos[o + 2] = z + px * shd + pz * ch;
      nrm[o] = nx * ch - nz * shd;
      nrm[o + 1] = ny;
      nrm[o + 2] = nx * shd + nz * ch;
    }
    return true;
  };

  let lastT = 0;
  return {
    mesh,
    step(groundAt) {
      // The wisp kit's own clock (real time, capped), NOT the engine's frame delta: the
      // riders walk at so many units per real second, and the stride follows that.
      const now = performance.now() / 1000;
      const dt = lastT === 0 ? 0.033 : Math.min(0.1, now - lastT);
      lastT = now;
      let dirty = false;
      for (const h of horses) if (poseHorse(h, dt, groundAt)) dirty = true;
      if (!dirty) return;
      mesh.updateVerticesData(VertexBuffer.PositionKind, pos, true, false);
      mesh.updateVerticesData(VertexBuffer.NormalKind, nrm, false, false);
    },
    probe(groundAt) {
      return horses.map((h) => {
        const hooves: HorseProbe['hooves'] = [];
        for (let l = 0; l < 4; l++) {
          let y = Infinity;
          let hx = 0;
          let hz = 0;
          for (let i = 0; i < LEG_VERTS; i++) {
            const o = (h.v0 + BODY_VERTS + l * LEG_VERTS + i) * 3;
            if (pos[o + 1] < y) {
              y = pos[o + 1];
              hx = pos[o];
              hz = pos[o + 2];
            }
          }
          hooves.push({ x: hx, z: hz, y, ground: groundAt(hx, hz) });
        }
        let seatY = -Infinity;
        for (let i = 0; i < 20; i++) seatY = Math.max(seatY, pos[(h.v0 + h.t.seat + i) * 3 + 1]);
        return { hooves, seatY, gait: h.k, speed: h.speed };
      });
    },
  };
}
