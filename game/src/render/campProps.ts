import {
  Color3,
  DirectionalLight,
  DynamicTexture,
  Scene,
  StandardMaterial,
  Texture,
  Vector3,
} from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import { tinctureHex } from './heraldryCanvas';
import { HOUSE_AMBIENT } from './palette';
import { selfHealMips } from './textureHeal';
import type { ArmsSpec } from '../ui/heraldry/index';

/**
 * THE ROADSIDE CAMP'S OWN FURNITURE — the shapes a box cannot make.
 *
 * Every interior prop is a stack of boxes, cylinders and cones (see
 * tiers/interiorProps.ts), and for a table or a chest that is the right
 * vocabulary. A tent is not a box. The first camp tent was two canted slabs
 * over a stick, and from the fire it read as a pair of doors leaning on each
 * other ("The tent could also do with some graphical work"). Canvas SAGS
 * between its poles, it is muddy where it meets the ground, it is dark
 * inside, and it is held up by lines you can see. So these props are
 * built as geometry — sagging panels in a grid, wound per face — and merged
 * into the same one-mesh-per-prop thin-instanced source as every other
 * prop, so a camp still costs one draw call per KIND of thing in it.
 *
 * Everything here is in the prop's own frame: metres, y up, +Z is the way
 * the prop faces (a tent's door, the pavilion's door — toward the fire,
 * since ensure_camp turns them to the camp's centre).
 *
 * A piece marked `deco` (guy lines, pegs, the pennant) is decoration, not
 * bulk: it is left out of the nav footprint, the seat heights and the
 * cutaway's height test, exactly like a part flagged `d` in interiorProps.
 */
export interface PropGeo {
  positions: number[];
  /** rgba per vertex — vertex colour is how every prop in the game is dyed. */
  colors: number[];
  /** In metres; the camp materials tile once a metre. */
  uvs: number[];
  indices: number[];
  /** Authored normals, where the shading is part of the look (a tree's crown
   *  shades as one soft mass: render/settlementProps.ts). Absent: derived
   *  from the triangles, as every other built piece's are. */
  normals?: number[];
  deco?: boolean;
}

type V3 = [number, number, number];

const hex = (h: string): V3 => {
  const c = Color3.FromHexString(h);
  return [c.r, c.g, c.b];
};
const mix = (a: V3, b: V3, t: number): V3 => [
  a[0] + (b[0] - a[0]) * t,
  a[1] + (b[1] - a[1]) * t,
  a[2] + (b[2] - a[2]) * t,
];
const scale = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
const smooth = (e0: number, e1: number, x: number): number => {
  const t = Math.max(0, Math.min(1, (x - e0) / (e1 - e0)));
  return t * t * (3 - 2 * t);
};

// Undyed canvas, and what the road does to its hem.
const CANVAS = hex('#D4C4A0');
const CANVAS_MUD = hex('#6A5A42');
/** The inside of a tent. Near black: no light but what the door lets in,
 *  and the camp's lights have no shadows to keep it out — a lighter inside
 *  lit up through the pavilion's door like a lantern. */
const INSIDE = hex('#1A1511');
const PAV_RED = hex('#8E2C25');
const PAV_CREAM = hex('#E2D3AE');
const VAL_GOLD = hex('#C49A2A');
const VAL_BLUE = hex('#2E4668');

function pavilionPalette(arms?: ArmsSpec | null): { primary: V3; secondary: V3; accent: V3; valanceB: V3 } {
  if (!arms?.field?.t?.length) {
    return { primary: PAV_RED, secondary: PAV_CREAM, accent: VAL_GOLD, valanceB: VAL_BLUE };
  }
  const t1 = arms.field.t[0] ?? 'gules';
  const t2 = arms.field.t[1] ?? arms.ordinary?.t ?? arms.charge?.t ?? (t1 === 'or' || t1 === 'argent' ? 'gules' : 'argent');
  const tAcc = arms.charge?.t ?? arms.ordinary?.t ?? (t1 === 'or' || t2 === 'or' ? 'argent' : 'or');
  const primary = hex(tinctureHex(t1));
  const secondary = hex(tinctureHex(t2));
  const accent = hex(tinctureHex(tAcc));
  return { primary, secondary, accent, valanceB: primary };
}

/**
 * Accumulates one piece of geometry. Triangles are wound by an OUTWARD hint
 * rather than by hand: `tri` checks the face normal Babylon's ComputeNormals
 * will derive — (a-b)×(c-b) — against the hint and flips the winding when
 * they disagree, so a panel is never accidentally inside-out (which, with
 * back-face culling on, is a panel that is simply not there).
 */
class Geo {
  readonly positions: number[] = [];
  readonly colors: number[] = [];
  readonly uvs: number[] = [];
  readonly indices: number[] = [];

  vert(p: V3, c: V3, u: number, v: number): number {
    this.positions.push(p[0], p[1], p[2]);
    this.colors.push(c[0], c[1], c[2], 1);
    this.uvs.push(u, v);
    return this.positions.length / 3 - 1;
  }

  tri(a: number, b: number, c: number, out: V3): void {
    const P = this.positions;
    const abx = P[a * 3] - P[b * 3];
    const aby = P[a * 3 + 1] - P[b * 3 + 1];
    const abz = P[a * 3 + 2] - P[b * 3 + 2];
    const cbx = P[c * 3] - P[b * 3];
    const cby = P[c * 3 + 1] - P[b * 3 + 1];
    const cbz = P[c * 3 + 2] - P[b * 3 + 2];
    const nx = aby * cbz - abz * cby;
    const ny = abz * cbx - abx * cbz;
    const nz = abx * cby - aby * cbx;
    if (nx * out[0] + ny * out[1] + nz * out[2] >= 0) this.indices.push(a, b, c);
    else this.indices.push(a, c, b);
  }

  /**
   * A (ns+1) x (nt+1) sheet. `inner` adds the sheet's back as its own dark
   * skin a centimetre inside, wound the other way: canvas has an inside, and
   * through a tent's open door that inside is what you see.
   */
  sheet(
    ss: number[],
    ts: number[],
    pos: (s: number, t: number) => V3,
    col: (s: number, t: number, j: number) => V3,
    uv: (s: number, t: number) => [number, number],
    out: (s: number, t: number) => V3,
    inner?: V3,
  ): void {
    const skins: { off: number; col: ((s: number, t: number, j: number) => V3); sign: number }[] = [
      { off: 0, col, sign: 1 },
    ];
    if (inner) skins.push({ off: -0.012, col: () => inner, sign: -1 });
    for (const skin of skins) {
      const idx: number[][] = [];
      for (let i = 0; i < ss.length; i++) {
        const row: number[] = [];
        for (let j = 0; j < ts.length; j++) {
          const s = ss[i];
          const t = ts[j];
          let p = pos(s, t);
          if (skin.off !== 0) {
            const o = out(s, t);
            const l = Math.hypot(o[0], o[1], o[2]) || 1;
            p = [p[0] + (o[0] / l) * skin.off, p[1] + (o[1] / l) * skin.off, p[2] + (o[2] / l) * skin.off];
          }
          const [u, v] = uv(s, t);
          row.push(this.vert(p, skin.col(s, t, j), u, v));
        }
        idx.push(row);
      }
      for (let i = 0; i + 1 < ss.length; i++) {
        for (let j = 0; j + 1 < ts.length; j++) {
          const o = scale(out((ss[i] + ss[i + 1]) / 2, (ts[j] + ts[j + 1]) / 2), skin.sign);
          const a = idx[i][j];
          const b = idx[i + 1][j];
          const c = idx[i + 1][j + 1];
          const d = idx[i][j + 1];
          this.tri(a, b, c, o);
          this.tri(a, c, d, o);
        }
      }
    }
  }

  done(deco = false): PropGeo {
    return {
      positions: this.positions,
      colors: this.colors,
      uvs: this.uvs,
      indices: this.indices,
      deco,
    };
  }
}

const lin = (n: number): number[] => Array.from({ length: n + 1 }, (_, i) => i / n);

/** Canvas colour down a panel: seams as faint alternate strips, mud at the hem. */
const canvasAt = (base: V3, s: number, j: number): V3 => {
  const strip = j % 2 === 0 ? 1.03 : 0.97;
  const hem = smooth(0.8, 1.0, s);
  return mix(scale(base, strip), CANVAS_MUD, hem * 0.75);
};

// ---------------------------------------------------------------------------
// The ridge tent
// ---------------------------------------------------------------------------

/** Ridge tent dimensions — exported so the parts (poles, lines) agree. */
export const RIDGE = { W: 2.1, L: 2.5, H: 1.72, sag: 0.075 } as const;

/**
 * An A-frame ridge tent: two roof panels sagging between ridge and pegs,
 * a closed back, the front's left half hanging as a flap and its right half
 * open on a dark inside (the flap that closed it is rolled and tied, a part
 * in the spec). The poles, the rolled flap, the guy lines and the pegs are
 * ordinary parts; this is the canvas.
 */
export function ridgeTentCanvas(): PropGeo {
  const { W, L, H, sag } = RIDGE;
  const g = new Geo();
  const hw = W / 2;
  const foot = 0.03;
  const ss = [0, 0.18, 0.4, 0.62, 0.8, 0.9, 1];
  const ts = lin(8);
  for (const side of [1, -1]) {
    // Outward normal of this roof plane: away from the ridge, and up.
    const n: V3 = [side * H, hw, 0];
    const nl = Math.hypot(n[0], n[1]);
    const nn: V3 = [n[0] / nl, n[1] / nl, 0];
    const slope = Math.hypot(hw, H - foot);
    g.sheet(
      ss,
      ts,
      (s, t) => {
        const z = -L / 2 + t * L;
        // Sags most mid-slope and mid-length; none along the ridge, the
        // pegged hem, or where it is sewn to the end walls.
        const d = sag * Math.sin(Math.PI * s) * Math.pow(Math.sin(Math.PI * t), 0.7);
        return [side * hw * s - nn[0] * d, H + (foot - H) * s - nn[1] * d, z];
      },
      (s, _t, j) => canvasAt(CANVAS, s, j),
      (s, t) => [t * L, s * slope],
      () => nn,
      INSIDE,
    );
  }
  // The back wall: a triangle, bellied in a touch.
  const endWall = (z: number, x0: number, x1: number, out: V3, belly: number) => {
    g.sheet(
      [0, 0.35, 0.7, 0.86, 1],
      lin(4),
      (s, u) => {
        const x = x0 + (x1 - x0) * u;
        const d = belly * Math.sin(Math.PI * s) * Math.sin(Math.PI * u);
        // Row s runs from the apex (s=0) to the hem; scaling x by s keeps
        // the triangle inside the roof's slope.
        return [x * s, H + (foot - H) * s, z - out[2] * d];
      },
      (s, _u, j) => canvasAt(scale(CANVAS, 0.96), s, j),
      (s, u) => [x0 + (x1 - x0) * u * s + 2, s * H],
      () => out,
      INSIDE,
    );
  };
  endWall(-L / 2, -hw, hw, [0, 0, -1], 0.05);
  // The front: only the LEFT half is canvas — the door flap, hanging closed.
  endWall(L / 2, -hw, 0, [0, 0, 1], 0.03);
  return g.done();
}

// ---------------------------------------------------------------------------
// The lord's pavilion
// ---------------------------------------------------------------------------

/** Pavilion dimensions — exported so the parts (pole, lines) agree. */
export const PAVILION = {
  N: 14,
  R: 1.95,
  Rbase: 2.05,
  eave: 1.55,
  apex: 3.45,
  over: 0.14,
} as const;

/** The angle of wedge k's centre, measured from +Z (the door) toward +X. */
const wedgeAngle = (k: number): number => (k * 2 * Math.PI) / PAVILION.N;
const onCircle = (r: number, phi: number, y: number): V3 => [r * Math.sin(phi), y, r * Math.cos(phi)];

/**
 * A round pavilion in the lord's stripes: a single-pole cone of madder and
 * cream over straight walls, a dagged valance round the eave in gold and
 * blue, and the door wedge open toward the fire. The pole, the pennant, the
 * door rolls and the lines are separate (parts, and pavilionPennant()).
 */
export function pavilionCanvas(arms?: ArmsSpec | null): PropGeo {
  const { N, R, Rbase, eave, apex, over } = PAVILION;
  const pal = pavilionPalette(arms);
  const g = new Geo();
  const half = Math.PI / N;
  const Rr = R + over;
  for (let k = 0; k < N; k++) {
    const phi0 = wedgeAngle(k) - half;
    const stripe = k % 2 === 0 ? pal.secondary : pal.primary;
    // Roof wedge: apex (s=0) to eave (s=1); the cloth between two ribs dips.
    g.sheet(
      [0, 0.34, 0.68, 1],
      [0, 0.5, 1],
      (s, u) => {
        const phi = phi0 + u * 2 * half;
        const dip = 0.07 * Math.sin(Math.PI * u) * Math.sin(Math.PI * Math.min(1, s * 1.1));
        const r = s * Rr - dip * 0.6;
        const y = apex + (eave + 0.02 - apex) * s - dip;
        return onCircle(r, phi, y);
      },
      (s, u) => mix(scale(stripe, 1 - 0.06 * Math.sin(Math.PI * u)), scale(stripe, 1.05), 1 - s),
      (s, u) => [u * Rr * 2 * half, s * 2.2],
      (_s, u) => {
        const phi = phi0 + u * 2 * half;
        return [Math.sin(phi) * 0.75, 0.66, Math.cos(phi) * 0.75];
      },
      INSIDE,
    );
    // Wall wedge — not the door's.
    if (k !== 0) {
      g.sheet(
        [0, 0.4, 0.78, 0.9, 1],
        [0, 0.5, 1],
        (s, u) => {
          const phi = phi0 + u * 2 * half;
          const billow = 0.035 * Math.sin(Math.PI * u) * Math.sin(Math.PI * s);
          return onCircle(R + (Rbase - R) * s + billow, phi, eave + (0.03 - eave) * s);
        },
        (s) => mix(stripe, CANVAS_MUD, smooth(0.78, 1, s) * 0.7),
        (s, u) => [u * R * 2 * half, s * eave],
        (_s, u) => {
          const phi = phi0 + u * 2 * half;
          return [Math.sin(phi), 0, Math.cos(phi)];
        },
        INSIDE,
      );
    }
    // The valance: two dagged scallops a wedge, hanging over the eave.
    for (let h = 0; h < 2; h++) {
      const a0 = phi0 + h * half;
      const colour = (k * 2 + h) % 2 === 0 ? pal.accent : pal.valanceB;
      g.sheet(
        [0, 1],
        lin(4),
        (s, u) => {
          const phi = a0 + u * half;
          const drop = 0.1 + 0.16 * Math.sin(Math.PI * u);
          return onCircle(Rr + 0.012, phi, eave + 0.04 - s * drop);
        },
        () => colour,
        (s, u) => [u * Rr * half, s * 0.3],
        (_s, u) => {
          const phi = a0 + u * half;
          return [Math.sin(phi), 0, Math.cos(phi)];
        },
        scale(colour, 0.35),
      );
    }
  }
  return g.done();
}

/** The pennant: a swallow-tailed streamer off the pole top, lifting in a
 *  breeze that is always the same breeze. Decoration. */
export function pavilionPennant(arms?: ArmsSpec | null): PropGeo {
  const { apex } = PAVILION;
  const g = new Geo();
  const top = apex + 0.33;
  const len = 1.15;
  const hoist = 0.32;
  const pal = arms?.field?.t?.length ? pavilionPalette(arms) : null;
  const flyCol = pal ? pal.primary : hex('#9A2A22');
  const hoistCol = pal ? pal.accent : hex('#C9A227');
  g.sheet(
    [0, 1],
    lin(6),
    (s, t) => {
      const x = 0.05 + t * len;
      // Tapers to a fork: the lower edge rises to meet the tail's notch.
      const h = hoist * (1 - 0.7 * t);
      const y = top - s * h - t * 0.12 + 0.05 * Math.sin(t * 3);
      const z = 0.07 * Math.sin(t * 5.5) * t;
      return [x, y, z];
    },
    (_s, t) => (t < 0.14 ? hoistCol : flyCol),
    (s, t) => [t, s],
    () => [0, 0, 1],
    scale(flyCol, 0.8),
  );
  return g.done(true);
}

// ---------------------------------------------------------------------------
// Materials: canvas and wood, one of each per scene
// ---------------------------------------------------------------------------

type Rnd = () => number;

function mulberry32(seed: number): Rnd {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Soft blotches, drawn wrapped so the tile repeats without a seam. */
function blotches(g: CanvasRenderingContext2D, size: number, rnd: Rnd, n: number, amp: number): void {
  for (let i = 0; i < n; i++) {
    const x = rnd() * size;
    const y = rnd() * size;
    const r = size * (0.05 + rnd() * 0.14);
    const dark = rnd() < 0.55;
    const a = amp * (0.4 + rnd() * 0.6);
    for (const ox of [-size, 0, size]) {
      for (const oy of [-size, 0, size]) {
        const grad = g.createRadialGradient(x + ox, y + oy, 0, x + ox, y + oy, r);
        const c = dark ? '40,32,24' : '255,250,240';
        grad.addColorStop(0, `rgba(${c},${a})`);
        grad.addColorStop(1, `rgba(${c},0)`);
        g.fillStyle = grad;
        g.fillRect(x + ox - r, y + oy - r, r * 2, r * 2);
      }
    }
  }
}

/** Near-white, so the vertex colour still carries the hue: weave and weather. */
function paintCanvas(g: CanvasRenderingContext2D, size: number, rnd: Rnd): void {
  g.fillStyle = 'rgb(236,234,230)';
  g.fillRect(0, 0, size, size);
  blotches(g, size, rnd, 18, 0.05);
  for (let y = 0; y < size; y += 2) {
    g.fillStyle = `rgba(30,24,16,${0.035 + rnd() * 0.03})`;
    g.fillRect(0, y, size, 1);
  }
  for (let x = 0; x < size; x += 2) {
    g.fillStyle = `rgba(255,255,255,${0.03 + rnd() * 0.03})`;
    g.fillRect(x, 0, 1, size);
  }
}

/** Grain runs along V — a cylinder's V runs along its length, so a log's
 *  bark follows the log and a pole's follows the pole. */
function paintWood(g: CanvasRenderingContext2D, size: number, rnd: Rnd): void {
  g.fillStyle = 'rgb(232,228,222)';
  g.fillRect(0, 0, size, size);
  for (let x = 0; x < size; x++) {
    const a = 0.05 + 0.12 * Math.pow(rnd(), 2);
    g.fillStyle = `rgba(40,28,18,${a})`;
    g.fillRect(x, 0, 1, size);
  }
  // Bark fissures: long dark wandering lines.
  g.strokeStyle = 'rgba(20,14,8,0.45)';
  g.lineWidth = 2;
  for (let i = 0; i < 9; i++) {
    let x = rnd() * size;
    g.beginPath();
    g.moveTo(x, 0);
    for (let y = 0; y <= size; y += 16) {
      x += (rnd() - 0.5) * 6;
      g.lineTo(x, y);
    }
    g.stroke();
  }
  blotches(g, size, rnd, 10, 0.1);
}

function campTexture(scene: Scene, name: string, painter: (g: CanvasRenderingContext2D, size: number, rnd: Rnd) => void): DynamicTexture {
  const size = 256;
  // Mipmapped: at the camp's usual distance the weave is sub-pixel and must
  // average out, not shimmer.
  const tex = new DynamicTexture(name, size, scene, true);
  painter(tex.getContext() as CanvasRenderingContext2D, size, mulberry32(name.length * 7919 + 101));
  tex.update();
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  // VRAM pressure from the model's turns can zero a resident texture's upper
  // mips and turn the canvas black a few strides out (see textureHeal).
  selfHealMips(scene, tex);
  return tex;
}

/**
 * THE MOON, FOR THE CAMP'S OWN THINGS.
 *
 * The atmosphere carries a moon after dark (a high, cold, weak key — see
 * atmosphere.ts's night row), but no interior light follows it and the
 * grounds' sun is scaled out by nightfall. So at night the camp had one light,
 * the fire, and a tent six metres from it showed its roof to the camera and
 * its door to the flames: a black slab on a black field. This is that moon,
 * restricted by the caller to the camp's props (PropKit.setOpenSky), driven
 * off the atmosphere's own state so it rises and sets with the clock and the
 * night dress. Pale canvas catches it; the ground stays the dark it is.
 */
const MOON_KEY = 0.55;

export function campMoon(scene: Scene): DirectionalLight {
  const moon = new DirectionalLight('campMoon', new Vector3(0, -1, 0), scene);
  moon.specular = Color3.Black();
  moon.intensity = 0;
  // Babylon reads an EMPTY includedOnlyMeshes as "light everything", so the
  // moon stays dark until the props have been handed to it.
  moon.includedOnlyMeshes = [];
  moon.setEnabled(false);
  let seen = -1;
  const tick = () => {
    if (!moon.isEnabled() && moon.includedOnlyMeshes.length > 0) moon.setEnabled(true);
    const at = atmosphereOf(scene);
    if (!at || at.version === seen) return;
    seen = at.version;
    const s = at.state;
    moon.direction.copyFrom(s.sunDir);
    moon.diffuse = s.sunColor;
    // Its own strength, NOT the state's key: the camp is dressed as a room,
    // and a room's key is cut to a third (and the table's moon is 0.26 to
    // begin with) because it comes in at a window. The camp has no window.
    moon.intensity = MOON_KEY * s.night;
  };
  scene.onBeforeRenderObservable.add(tick);
  moon.onDisposeObservable.add(() => scene.onBeforeRenderObservable.removeCallback(tick));
  return moon;
}

export type CampMaterialKind = 'canvas' | 'wood';

/**
 * The camp's two materials, cached on the scene. Set up exactly as the shared
 * `mat:props` is (interiorProps.ts) — ambient not emissive, eight lights, no
 * specular — plus a near-white detail texture the vertex colour tints.
 */
export function campMaterial(scene: Scene, kind: CampMaterialKind): StandardMaterial {
  const name = `mat:camp:${kind}`;
  const hit = scene.getMaterialByName(name) as StandardMaterial | null;
  if (hit) return hit;
  const mat = new StandardMaterial(name, scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = Color3.Black();
  mat.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
  mat.maxSimultaneousLights = 8;
  mat.diffuseTexture = campTexture(scene, `tex:camp:${kind}`, kind === 'canvas' ? paintCanvas : paintWood);
  return mat;
}
