/**
 * The Blink's streak — the smear of light a soul leaves when a world minute
 * moves them.
 *
 * World time advances in whole minutes, so an NPC's move is a discrete jump,
 * not a glide. A jump alone is a pop: at fifteen souls in a hall the eye
 * cannot tell who went where. So the body cuts, and a streak is painted along
 * the route it took — a snap with a glide drawn through it.
 *
 * ONE DRAW CALL for every trail of every wisp in the room. The quads are thin
 * instances of a single plane, their matrices written into a pre-allocated
 * Float32Array each frame. The rejected alternative — cloning the figure mesh
 * for afterimages — would mean dozens of extra transparent draws AND a
 * ShaderMaterial.clone()/dispose per wisp per tick, which is per-minute GC
 * churn on a machine whose own comment in wisps.ts reads "Deliberately
 * cheap … no particle systems — Gemma owns the machine."
 *
 * The material is the halo recipe verbatim: one shared radial-gradient sprite
 * as both emissive and opacity, additive, depth-write off, unlit, unpickable.
 */
import { Constants } from '@babylonjs/core/Engines/constants';
import { DynamicTexture } from '@babylonjs/core/Materials/Textures/dynamicTexture';
import { StandardMaterial } from '@babylonjs/core/Materials/standardMaterial';
import { Color3 } from '@babylonjs/core/Maths/math.color';
import { Matrix, Quaternion, Vector3 } from '@babylonjs/core/Maths/math.vector';
import { CreatePlane } from '@babylonjs/core/Meshes/Builders/planeBuilder';
import type { Mesh } from '@babylonjs/core/Meshes/mesh';
import type { Scene } from '@babylonjs/core/scene';
import { rawImageProcessing } from './palette';

/** Quads per trail. Enough to read as a ribbon, not as a fence. */
export const TRAIL_N: number = 14;
/** Fraction of the ribbon lit at once — this is what makes the streak TRAVEL. */
const TRAIL_LEAD = 0.5;
const TRAIL_HEAD_W = 0.95;
const TRAIL_TAIL_W = 0.26;
/**
 * Height as a fraction of width. Deliberately SHORTER than wide: at 1.6 the
 * quads stacked into a vertical plume and the whole thing read as steam
 * rising rather than a body smearing sideways.
 */
const TRAIL_ASPECT = 0.7;
/** Overall brightness. The first pass washed out against a lit stone floor. */
const TRAIL_GAIN = 1.7;
/** Lift off the floor, so the smear rides at body height. */
const TRAIL_LIFT = 0.25;
/** Beyond this many trails at once, the room degrades to plain cuts. */
export const MAX_CONCURRENT = 24;

export interface BlinkTrail {
  /** Route the body took, world space, first point = where it stood. */
  path: Vector3[];
  /** 0..1 through the blink. */
  progress: number;
  /** The soul's own mood colour, so you can read WHO moved. */
  colour: Color3;
}

export class BlinkTrails {
  private readonly scene: Scene;
  private quad: Mesh | null = null;
  private matrices: Float32Array | null = null;
  private colours: Float32Array | null = null;
  private capacity = 0;
  private tex: DynamicTexture | null = null;

  constructor(scene: Scene) {
    this.scene = scene;
  }

  /**
   * Lay out every live trail for this frame.
   *
   * Called once per WispKit update with whatever is blinking. An empty list
   * hides the mesh entirely, so a still room costs nothing at all.
   */
  writeFrame(trails: BlinkTrail[], cameraPos: Vector3 | null): void {
    const live = trails.length > MAX_CONCURRENT
      ? trails.slice(0, MAX_CONCURRENT)
      : trails;
    if (live.length === 0) {
      if (this.quad) this.quad.setEnabled(false);
      return;
    }
    const need = live.length * TRAIL_N;
    this.ensure(need);
    const quad = this.quad;
    const mats = this.matrices;
    const cols = this.colours;
    if (!quad || !mats || !cols) return;

    let n = 0;
    const pos = new Vector3();
    const dir = new Vector3();
    const scratch = Matrix.Identity();
    for (const tr of live) {
      // One yaw per TRAIL, not per quad: the ribbon faces the camera as a
      // whole, which is both cheaper and steadier than per-quad billboarding.
      const yaw = this.faceYaw(tr, cameraPos);
      for (let i = 0; i < TRAIL_N; i++) {
        const u = TRAIL_N === 1 ? 0 : i / (TRAIL_N - 1);
        // The sweep: a quad is lit only once the head has passed it, and
        // fades out behind. Without this the whole ribbon appears at once and
        // reads as a static smudge rather than motion.
        const e = tr.progress;
        const lit = u <= e && u >= e - TRAIL_LEAD;
        if (!lit) continue;
        const along = TRAIL_LEAD <= 0 ? 1 : (u - (e - TRAIL_LEAD)) / TRAIL_LEAD;
        this.pointAt(tr.path, u, pos, dir);
        pos.y += TRAIL_LIFT;
        // sin(pi*u) keeps both ends of the path soft; `along` biases the
        // brightness to the head so the leading edge is the hot one.
        const alpha = Math.min(
          1,
          Math.sin(Math.PI * Math.max(0.02, Math.min(0.98, u)))
            * (0.25 + 0.75 * along) * TRAIL_GAIN,
        );
        const w = TRAIL_TAIL_W + (TRAIL_HEAD_W - TRAIL_TAIL_W) * along;
        Matrix.ComposeToRef(
          new Vector3(w, w * TRAIL_ASPECT, 1),
          Quaternion.FromEulerAngles(0, yaw, 0),
          pos,
          scratch,
        );
        scratch.copyToArray(mats, n * 16);
        // White-hot head, the soul's own colour behind it: at twenty wisps
        // this is the only thing that says WHO just moved.
        const hot = along * along * along;
        cols[n * 4 + 0] = Math.min(1, (tr.colour.r + (1 - tr.colour.r) * hot) * TRAIL_GAIN);
        cols[n * 4 + 1] = Math.min(1, (tr.colour.g + (1 - tr.colour.g) * hot) * TRAIL_GAIN);
        cols[n * 4 + 2] = Math.min(1, (tr.colour.b + (1 - tr.colour.b) * hot) * TRAIL_GAIN);
        cols[n * 4 + 3] = alpha;
        n++;
      }
    }
    if (n === 0) {
      quad.setEnabled(false);
      return;
    }
    // Park the unused instances at the origin with zero alpha rather than
    // reallocating buffers every frame.
    for (let i = n; i < this.capacity; i++) {
      mats[i * 16 + 0] = 0; mats[i * 16 + 5] = 0; mats[i * 16 + 10] = 0;
      cols[i * 4 + 3] = 0;
    }
    quad.setEnabled(true);
    quad.thinInstanceBufferUpdated('matrix');
    quad.thinInstanceBufferUpdated('color');
  }

  /** Position and direction at path-fraction `u`, by arc length. */
  private pointAt(path: Vector3[], u: number, out: Vector3, dir: Vector3): void {
    if (path.length === 0) {
      out.setAll(0);
      dir.set(0, 0, 1);
      return;
    }
    if (path.length === 1) {
      out.copyFrom(path[0]);
      dir.set(0, 0, 1);
      return;
    }
    let total = 0;
    for (let i = 1; i < path.length; i++) total += Vector3.Distance(path[i - 1], path[i]);
    if (total <= 1e-6) {
      out.copyFrom(path[0]);
      dir.set(0, 0, 1);
      return;
    }
    let want = total * Math.max(0, Math.min(1, u));
    for (let i = 1; i < path.length; i++) {
      const seg = Vector3.Distance(path[i - 1], path[i]);
      if (want <= seg || i === path.length - 1) {
        const k = seg <= 1e-6 ? 0 : Math.max(0, Math.min(1, want / seg));
        out.copyFrom(path[i - 1]);
        out.x += (path[i].x - path[i - 1].x) * k;
        out.y += (path[i].y - path[i - 1].y) * k;
        out.z += (path[i].z - path[i - 1].z) * k;
        dir.set(path[i].x - path[i - 1].x, 0, path[i].z - path[i - 1].z);
        return;
      }
      want -= seg;
    }
    out.copyFrom(path[path.length - 1]);
    dir.set(0, 0, 1);
  }

  private faceYaw(tr: BlinkTrail, cameraPos: Vector3 | null): number {
    const a = tr.path[0];
    const b = tr.path[tr.path.length - 1];
    if (!a || !b) return 0;
    if (cameraPos) {
      // Turn the ribbon's face toward the camera so a streak crossing the
      // view never thins to an invisible edge.
      const mx = (a.x + b.x) / 2;
      const mz = (a.z + b.z) / 2;
      return Math.atan2(cameraPos.x - mx, cameraPos.z - mz);
    }
    return Math.atan2(b.x - a.x, b.z - a.z);
  }

  private ensure(count: number): void {
    if (!this.quad) {
      const quad = CreatePlane('blink:trail', { size: 1 }, this.scene);
      quad.material = this.trailMat();
      quad.isPickable = false;
      quad.alwaysSelectAsActiveMesh = true;
      quad.doNotSyncBoundingInfo = true;
      quad.receiveShadows = false;
      this.quad = quad;
    }
    const want = Math.max(count, TRAIL_N);
    if (want <= this.capacity && this.matrices && this.colours) return;
    // Grow in whole trails, and never shrink — one allocation per room, not
    // one per tick.
    this.capacity = Math.max(want, this.capacity * 2, TRAIL_N * 4);
    this.matrices = new Float32Array(this.capacity * 16);
    this.colours = new Float32Array(this.capacity * 4);
    this.quad.thinInstanceSetBuffer('matrix', this.matrices, 16, false);
    this.quad.thinInstanceSetBuffer('color', this.colours, 4, false);
  }

  private trailMat(): StandardMaterial {
    const m = new StandardMaterial('mat:blink:trail', this.scene);
    const tex = this.trailTexture();
    m.emissiveTexture = tex;
    m.opacityTexture = tex;
    m.emissiveColor = new Color3(1, 1, 1);
    m.disableLighting = true;
    m.alphaMode = Constants.ALPHA_ADD;
    m.disableDepthWrite = true;
    m.backFaceCulling = false;
    // Additive sums src+dst; a tone curve on src changes that sum and the
    // tuned alphas above stop meaning what they mean. Render raw, like the
    // halo whose recipe this is.
    m.imageProcessingConfiguration = rawImageProcessing();
    return m;
  }

  /** One shared soft-edged sprite, the halo recipe's sibling. */
  private trailTexture(): DynamicTexture {
    if (this.tex) return this.tex;
    const size = 64;
    const tex = new DynamicTexture('blinktrail', size, this.scene, false);
    const g = tex.getContext() as CanvasRenderingContext2D;
    const grad = g.createRadialGradient(size / 2, size / 2, 1, size / 2, size / 2, size / 2);
    grad.addColorStop(0, 'rgba(255,255,255,1.0)');
    grad.addColorStop(0.4, 'rgba(255,255,255,0.35)');
    grad.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    tex.update();
    tex.hasAlpha = true;
    this.tex = tex;
    return tex;
  }

  dispose(): void {
    this.quad?.material?.dispose();
    this.quad?.dispose();
    this.tex?.dispose();
    this.quad = null;
    this.tex = null;
    this.matrices = null;
    this.colours = null;
    this.capacity = 0;
  }
}

/** Deterministic 0..1 hash of a cid, for staggering a room's blinks. */
export function blinkStagger(cid: string, spreadMs = 270, buckets = 7): number {
  let h = 2166136261;
  for (let i = 0; i < cid.length; i++) {
    h ^= cid.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % buckets) * (spreadMs / buckets);
}
