import {
  Color3,
  DynamicTexture,
  Engine,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import { rawImageProcessing } from './palette';

/**
 * THE ATMOSPHERE QUAD LAYER — where "cinematic" actually gets delivered.
 *
 * This is the glow that bloom cannot give us. The reason bloom is cut is
 * recorded in palette.ts and is worth the one-line summary: the extraction
 * pass is `step(threshold, luma)`, a hard binary cut, and in this palette the
 * warm light SOURCES are darker than the pale non-sources — the hearth is luma
 * 0.591, a calm mood aura is 0.893, a whitewashed wall is 0.931. No threshold
 * blooms the fire while excluding every soul and every wall.
 *
 * So the glow is PLACED rather than thresholded, which is better anyway: it
 * goes exactly where a fire is, it is the colour that fire is, and it costs
 * a draw call for a whole building.
 *
 * MOTES face the camera. Smoke rising off a hearth and dust turning in a
 * window shaft are volumes, and a camera-facing quad is the cheapest honest
 * stand-in for one. Thin instances do not billboard themselves, so their
 * matrices carry the camera's own rotation, recomposed per frame.
 *
 * The firelight POOLS that lay flat on the floor here moved to the flame
 * field (render/flames.ts), which draws each fire's flame, halo and pool as
 * one source keyed by its fitting — so a snuffed candle loses all three
 * together, and each pool flickers on its own flame's seed rather than every
 * pool in the building on one global phase.
 *
 * `blink.ts`'s recipe throughout: buffers allocated once and grown by
 * doubling, never shrunk; unused slots parked at the origin with zero scale;
 * `alwaysSelectAsActiveMesh` and `doNotSyncBoundingInfo` because these move
 * every frame and their bounds are meaningless; ALPHA_ADD with depth WRITE
 * off and `alphaIndex = 0`; and one shared 64² texture with mips OFF, which
 * keeps the whole layer out of the VRAM-churn class that eats mipmapped
 * floor textures.
 */

export interface FireAnchor {
  x: number;
  y: number;
  z: number;
  /** Blob scale — a hearth is ~0.6, a candle ~0.1. */
  s: number;
  /** Candle/sconce rather than hearth/brazier: no smoke. */
  warm: boolean;
}

export interface WindowShaft {
  /** Sill centre. */
  x: number;
  y: number;
  z: number;
  /** Inward normal (into the room). */
  nx: number;
  nz: number;
  /** Opening width. */
  w: number;
}

/** Flour in the air over a mill's stones (world/machines MillDust): a cloud this wide at this height. */
export interface DustCloud {
  x: number;
  y: number;
  z: number;
  r: number;
}

/** A soft radial blob: white at the centre, nothing at the rim. */
function blobTexture(scene: Scene): DynamicTexture {
  const name = 'tex:atmosblob';
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const size = 64;
  const tex = new DynamicTexture(name, { width: size, height: size }, scene, false);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(size, size);
  const c = (size - 1) / 2;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const d = Math.hypot(x - c, y - c) / c;
      // Squared falloff, not linear: a linear ramp reads as a flat disc with
      // a soft edge, and what is wanted is a core with a long tail.
      const a = Math.max(0, 1 - d);
      const v = a * a * a;
      const i = (y * size + x) * 4;
      img.data[i] = 255;
      img.data[i + 1] = 255;
      img.data[i + 2] = 255;
      img.data[i + 3] = Math.round(Math.min(1, v) * 255);
    }
  }
  g.putImageData(img, 0, 0);
  tex.update();
  tex.hasAlpha = true;
  return tex;
}

function additiveMat(scene: Scene, name: string): StandardMaterial {
  const m = new StandardMaterial(name, scene);
  m.disableLighting = true;
  m.diffuseColor = Color3.Black();
  m.specularColor = Color3.Black();
  m.emissiveColor = Color3.White();
  const tex = blobTexture(scene);
  m.emissiveTexture = tex;
  m.opacityTexture = tex;
  m.alphaMode = Engine.ALPHA_ADD;
  m.disableDepthWrite = true;
  m.backFaceCulling = false;
  // An additive sum tuned against a budget must not also run through a tone
  // curve — the same opt-out the halos and the lit windows take.
  m.imageProcessingConfiguration = rawImageProcessing();
  return m;
}

/** Grow-only pair of thin-instance buffers (matrices + per-instance colour). */
class Bucket {
  mats: Float32Array;
  cols: Float32Array;
  n = 0;

  constructor(
    readonly mesh: Mesh,
    cap: number,
  ) {
    this.mats = new Float32Array(cap * 16);
    this.cols = new Float32Array(cap * 4);
    this.mesh.thinInstanceSetBuffer('matrix', this.mats, 16);
    this.mesh.thinInstanceSetBuffer('color', this.cols, 4);
    this.mesh.setEnabled(false);
  }

  private grow(want: number): void {
    const cap = Math.max(want, (this.mats.length / 16) * 2, 32);
    this.mats = new Float32Array(cap * 16);
    this.cols = new Float32Array(cap * 4);
    this.mesh.thinInstanceSetBuffer('matrix', this.mats, 16);
    this.mesh.thinInstanceSetBuffer('color', this.cols, 4);
  }

  reset(want: number): void {
    if (want * 16 > this.mats.length) this.grow(want);
    this.mats.fill(0);
    this.n = 0;
  }

  push(m: Matrix, r: number, g: number, b: number, a: number): void {
    if ((this.n + 1) * 16 > this.mats.length) return; // reset() sized it; drop the tail
    m.copyToArray(this.mats as unknown as number[], this.n * 16);
    const c = this.n * 4;
    this.cols[c] = r;
    this.cols[c + 1] = g;
    this.cols[c + 2] = b;
    this.cols[c + 3] = a;
    this.n++;
  }

  commit(): void {
    if (this.n === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceCount = this.n;
    this.mesh.thinInstanceBufferUpdated('matrix');
    this.mesh.thinInstanceBufferUpdated('color');
  }

  dispose(): void {
    this.mesh.dispose();
  }
}

export class AtmosQuads {
  private readonly motes: Bucket;
  private fires: FireAnchor[] = [];
  private shafts: WindowShaft[] = [];
  private dust: DustCloud[] = [];
  /** How hard the stones are grinding now (0 = no flour in the air): read every frame. */
  private dustStrength: () => number = () => 0;
  private t = 0;
  private readonly tick: () => void;
  /** Scratch — this runs every frame and must not allocate. */
  private readonly v = new Vector3();
  private readonly sc = new Vector3();
  private readonly m = new Matrix();

  constructor(private readonly scene: Scene) {
    const mote = MeshBuilder.CreatePlane('atmos:motes', { size: 1 }, scene);
    mote.isPickable = false;
    mote.alphaIndex = 0;
    mote.alwaysSelectAsActiveMesh = true;
    mote.doNotSyncBoundingInfo = true;
    mote.material = additiveMat(scene, 'mat:atmos:motes');
    this.motes = new Bucket(mote, 96);
    this.tick = () => this.step();
    scene.onBeforeRenderObservable.add(this.tick);
  }

  /**
   * Re-aim at a storey. Called from the level switch: the fires and windows
   * of the floor you are NOT looking at contribute nothing but overdraw.
   */
  setLevel(fires: FireAnchor[], shafts: WindowShaft[]): void {
    this.fires = fires;
    this.shafts = shafts;
    // (The storey's floor height went with the pools, to the flame field,
    // where it is still HANDED IN — each source's `floorY` is the tier's own
    // floor — rather than recovered as `floor(y / LEVEL_HEIGHT) *
    // LEVEL_HEIGHT`, which would put a second copy of the storey height in a
    // second file to part company in silence the first time either moved.)
  }

  /**
   * A MILL'S FLOUR (the mill slice): the clouds over the stones and the
   * spouts on the storey on show, and how hard they grind — a pale haze and
   * motes turning slowly up through it, gone the moment the stones stand.
   * Lit by the room, not the sun: the stones grind by lantern as well.
   */
  setDust(clouds: DustCloud[], strength: () => number): void {
    this.dust = clouds;
    this.dustStrength = strength;
  }

  /**
   * How much daylight there is, read from the atmosphere every frame rather
   * than pushed in.
   *
   * Pushed, it was set from the level switch — the only place that knew both
   * the storey and the hour — and so it froze at whatever the light was doing
   * when the player last changed floors. Motes in a sunbeam kept turning at
   * midnight. Two floats a frame is cheaper than the class of bug where a
   * value is correct on the frame it is written and stale for the next hour.
   */
  private get daylight(): number {
    const at = atmosphereOf(this.scene);
    return at ? Math.max(0, 1 - at.state.night) : 1;
  }

  /** Set false below grade: a cellar has no windows for dust to turn in. */
  lit = true;

  private step(): void {
    // REAL time, like the hearth light it guts alongside. Physics does not
    // hold its breath while the world clock is frozen — the user's call, and
    // a fire that freezes when you stop walking is worse than no fire.
    this.t += this.scene.getEngine().getDeltaTime() / 1000;
    const t = this.t;

    this.motes.reset(this.fires.length * 5 + this.shafts.length * 10 + this.dust.length * 18);

    for (const f of this.fires) {
      // The smoke breathes with the fire under it, on the hearth light's
      // three coprime rates. (The POOL that used to ride here on the same
      // phase — "if the pool guttered on its own noise you would see the
      // floor brighten while the flame dimmed" — is the flame field's now,
      // on its own flame's seed: render/flames.ts flameGut.)
      const gut =
        1 + 0.13 * Math.sin(t * 7.1) + 0.07 * Math.sin(t * 11.3) + 0.05 * Math.sin(t * 2.3);

      // Smoke: hearths and braziers only. A candle does not smoke enough to
      // draw, and forty candles that did would be a fog bank.
      if (f.warm) continue;
      const cam = this.scene.activeCamera;
      const rot = cam ? cam.absoluteRotation : Quaternion.Identity();
      for (let i = 0; i < 4; i++) {
        // Coprime rates per puff so the column never pulses as one thing.
        const phase = (t * 0.28 + i * 0.25) % 1;
        const rise = phase * 2.0;
        const size = f.s * (1.6 + phase * 3.4);
        const a = 0.14 * (1 - phase) * (1 - phase) * gut;
        if (a <= 0.004) continue;
        Matrix.ComposeToRef(
          this.sc.copyFromFloats(size, size, size),
          rot,
          this.v.copyFromFloats(
            f.x + Math.sin(t * 0.9 + i * 2.1) * (0.1 + phase * 0.45),
            f.y + 0.5 + rise,
            f.z + Math.cos(t * 0.7 + i * 1.7) * (0.1 + phase * 0.45),
          ),
          this.m,
        );
        // Smoke lit from below by its own fire: hot and orange at the mouth,
        // grey by the time it reaches the roof it does not have.
        const k = 1 - phase;
        this.motes.push(this.m, 0.55 + 0.4 * k, 0.5 + 0.22 * k, 0.46 + 0.02 * k, a);
      }
    }

    // Dust in the window light. Only where there IS window light: these are
    // motes catching a sunbeam, so they belong to the day and vanish with it.
    const day = this.lit ? this.daylight : 0;
    if (day > 0.05) {
      const cam = this.scene.activeCamera;
      const rot = cam ? cam.absoluteRotation : Quaternion.Identity();
      for (let w = 0; w < this.shafts.length; w++) {
        const s = this.shafts[w];
        for (let i = 0; i < 10; i++) {
          // Three coprime sines per axis, seeded off the mote's index so no
          // two share a path — the house rule for anything that must not
          // read as a pattern.
          const k = w * 13 + i * 7;
          const drift = t * 0.11 + k;
          const across = Math.sin(drift * 1.3 + k) * s.w * 0.55;
          const up = 0.35 + (Math.sin(drift * 0.9 + k * 1.7) * 0.5 + 0.5) * 1.5;
          const into = 0.25 + (Math.sin(drift * 0.7 + k * 2.3) * 0.5 + 0.5) * 1.7;
          const size = 0.02 + ((k * 37) % 11) / 11 * 0.03;
          Matrix.ComposeToRef(
            this.sc.copyFromFloats(size, size, size),
            rot,
            this.v.copyFromFloats(
              s.x + s.nx * into - s.nz * across,
              s.y + up,
              s.z + s.nz * into + s.nx * across,
            ),
            this.m,
          );
          // Additive is safe at this size and this is exactly where the line
          // is: the rectangle trap in wisps.ts needs a LARGE additive quad
          // over a BRIGHT surface. These are a few pixels across, dim, and
          // sit over a shaded interior.
          this.motes.push(this.m, 1, 0.96, 0.86, 0.3 * day);
        }
      }
    }

    // Flour over the stones while they grind (setDust).
    const grind = this.dust.length ? Math.max(0, Math.min(1, this.dustStrength())) : 0;
    if (grind > 0.02) {
      const cam = this.scene.activeCamera;
      const rot = cam ? cam.absoluteRotation : Quaternion.Identity();
      for (let d = 0; d < this.dust.length; d++) {
        const c = this.dust[d];
        // the haze: two broad soft quads hanging over the tun
        for (let i = 0; i < 2; i++) {
          const k = d * 7 + i * 3;
          const size = c.r * (1.7 + 0.25 * Math.sin(t * 0.4 + k));
          Matrix.ComposeToRef(
            this.sc.copyFromFloats(size, size, size),
            rot,
            this.v.copyFromFloats(c.x + Math.sin(t * 0.21 + k) * 0.12, c.y + 0.35 + i * 0.45, c.z + Math.cos(t * 0.17 + k) * 0.12),
            this.m,
          );
          this.motes.push(this.m, 0.95, 0.92, 0.84, 0.13 * grind);
        }
        // the motes: rising slowly, turning, thinning as they climb
        for (let i = 0; i < 16; i++) {
          const k = d * 31 + i * 7;
          const phase = (t * (0.07 + ((k * 13) % 7) * 0.01) + i / 16) % 1;
          const a = k * 2.399 + t * 0.35;
          const rr = c.r * (0.35 + 0.65 * (((k * 17) % 11) / 11));
          const size = 0.05 + ((k * 37) % 9) / 9 * 0.05;
          Matrix.ComposeToRef(
            this.sc.copyFromFloats(size, size, size),
            rot,
            this.v.copyFromFloats(c.x + Math.cos(a) * rr, c.y + phase * 1.6, c.z + Math.sin(a) * rr),
            this.m,
          );
          this.motes.push(this.m, 1, 0.97, 0.9, 0.6 * grind * (1 - phase) * (this.lit ? 1 : 0.6));
        }
      }
    }

    this.motes.commit();
  }

  dispose(): void {
    this.scene.onBeforeRenderObservable.removeCallback(this.tick);
    this.motes.dispose();
  }
}
