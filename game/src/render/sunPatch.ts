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
import type { AtmosState } from './atmosphere';
import { rawImageProcessing } from './palette';

/**
 * THE PATCH OF SUN ON A COURTYARD FLOOR.
 *
 * A courtyard has no roof, and the epic's first answer to that was a downward
 * SpotLight carrying the outdoor dress. It was not enough, and the report was
 * precise about why:
 *
 *   "is the courtyard actually illuminated by the sun? It doesn't look much
 *    brighter than the bakehouse and the brewhouse right next to it. It should
 *    read LIGHTER WHERE THE SUN IS HITTING THE GROUND."
 *
 * Which is the whole thing. A uniform lift over the whole yard is not
 * sunlight — sunlight has an EDGE, and at any hour but noon most of a
 * quadrangle's court is in the shadow of its own ranges. Lifting the average
 * brightness of the yard cannot produce that, because the information the eye
 * is looking for is the boundary, not the level.
 *
 * So the shadow is computed rather than lit. The ranges around a court are a
 * wall of known height H; the sun stands at altitude A and travels along a
 * known horizontal bearing; the shadow it throws into the yard reaches
 * `H / tan(A)` from the upwind wall. Inset the court's own rectangle by that
 * on the two sides the light comes from, and what is left is the ground the
 * sun can actually see. One additive quad, laid on that rectangle.
 *
 * It moves through the day for free: at eight in the morning the lit ground is
 * a wedge against the west range, at noon it is most of the yard, by five it
 * has crossed to the east and by dusk it has closed to nothing.
 *
 * NOT a shadow map. A quadrangle's ranges would need a second generator with
 * its own caster list, and the interior tier deliberately has no sun for the
 * reason recorded in InteriorTier: the cutaway drops whichever walls face the
 * camera, so anything that depends on walls to occlude would swing its shadows
 * every time the player orbited. This depends on the wall's HEIGHT, which the
 * cutaway does not change.
 *
 * ...UNTIL THERE IS ONE THAT DOES NOT SWING. A keep standing in its real
 * bailey casts the settlement tier's shadow map from its own exterior, which
 * the cutaway never touches (render/outdoors.ts, keepShell.ts), and its courts
 * at grade then take the real sun through it. This patch is exactly the
 * hand-made stand-in for that, so those courts get none (`setRealShadow`);
 * it stays the fallback wherever there is no map.
 *
 * One draw for every courtyard in the building. `blink.ts`'s thin-instance
 * recipe line for line: buffers allocated once, unused slots parked at the
 * origin with zero scale, mips off (so it is immune to the VRAM-churn class
 * that eats mipmapped floor textures).
 */

/** One open-air room the sun can reach. Axis-aligned; castle courts are. */
export interface OpenAirRoom {
  /** Plan bounds of the open ground. */
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
  /** Floor height of the court itself. */
  y: number;
  /** How high the ranges around it stand above that floor. */
  wallH: number;
}

export interface SunPatches {
  refresh(state: AtmosState): void;
  /**
   * The courts a REAL sun now lights through a real shadow map (the keep in
   * its real bailey on medium/high graphics — render/outdoors.ts): they get
   * no patch, or the sun would be laid on them twice. Every other court keeps
   * its patch, which stays the fallback wherever there is no map (low
   * graphics, shadows off, the stand-in grounds). Null: patch them all.
   */
  setRealShadow(covers: ((room: OpenAirRoom) => boolean) | null): void;
  dispose(): void;
}

/**
 * A soft-edged white rectangle. The feather matters: a hard-edged additive
 * rectangle on a floor reads as a decal, and the thing being drawn is the
 * penumbra of a wall three storeys up, which is genuinely soft.
 *
 * 64², mips OFF — deliberate, and the reason is in floor-black-mips: a
 * long-lived GPU texture with a mip chain and no CPU backing store can have
 * its upper mips zeroed by VRAM churn. Nothing here has upper mips.
 */
function patchTexture(scene: Scene): DynamicTexture {
  const name = 'tex:sunpatch';
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const size = 64;
  const tex = new DynamicTexture(
    name,
    { width: size, height: size },
    scene,
    false, // no mips
  );
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(size, size);
  const FEATHER = 0.16; // fraction of the half-width the edge fades over
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // Distance to the nearest edge, 0 at the border and 1 at the centre.
      const u = Math.min(x, size - 1 - x) / ((size - 1) / 2);
      const v = Math.min(y, size - 1 - y) / ((size - 1) / 2);
      const d = Math.min(u, v);
      const t = Math.min(1, d / FEATHER);
      const a = t * t * (3 - 2 * t); // smoothstep
      const i = (y * size + x) * 4;
      img.data[i] = 255;
      img.data[i + 1] = 255;
      img.data[i + 2] = 255;
      img.data[i + 3] = Math.round(a * 255);
    }
  }
  g.putImageData(img, 0, 0);
  tex.update();
  tex.hasAlpha = true;
  return tex;
}

class Patches implements SunPatches {
  private readonly mesh: Mesh;
  private readonly mat: StandardMaterial;
  private readonly buf: Float32Array;
  private readonly cols: Float32Array;
  private real: ((room: OpenAirRoom) => boolean) | null = null;
  private last: AtmosState | null = null;

  constructor(scene: Scene, private readonly rooms: OpenAirRoom[]) {
    this.mesh = MeshBuilder.CreateGround('sunpatch', { width: 1, height: 1 }, scene);
    this.mat = new StandardMaterial('mat:sunpatch', scene);
    this.mat.disableLighting = true;
    this.mat.diffuseColor = Color3.Black();
    this.mat.specularColor = Color3.Black();
    this.mat.emissiveColor = Color3.White();
    const tex = patchTexture(scene);
    this.mat.emissiveTexture = tex;
    this.mat.opacityTexture = tex;
    this.mat.alphaMode = Engine.ALPHA_ADD;
    this.mat.disableDepthWrite = true;
    this.mat.backFaceCulling = false;
    // Raw: an additive sum tuned against a budget must not also be run
    // through a tone curve, or the carefully-set alpha stops meaning what it
    // meant. Same opt-out the halos and lit windows take.
    this.mat.imageProcessingConfiguration = rawImageProcessing();
    this.mesh.material = this.mat;
    this.mesh.isPickable = false;
    this.mesh.alphaIndex = 0;
    this.mesh.alwaysSelectAsActiveMesh = true;
    this.mesh.doNotSyncBoundingInfo = true;
    this.buf = new Float32Array(Math.max(1, rooms.length) * 16);
    // A colour buffer beside the matrices even though every patch is white:
    // see the note in weather.ts. A thin-instanced mesh with only a `matrix`
    // buffer can render NOTHING while reporting enabled, visible, active,
    // material-ready and with a correct instance count — an hour of bisection
    // to find, and one line to avoid. Every other layer here sets both.
    this.cols = new Float32Array(Math.max(1, rooms.length) * 4).fill(1);
    this.mesh.thinInstanceSetBuffer('matrix', this.buf, 16, false);
    this.mesh.thinInstanceSetBuffer('color', this.cols, 4, false);
    this.mesh.setEnabled(false);
  }

  setRealShadow(covers: ((room: OpenAirRoom) => boolean) | null): void {
    this.real = covers;
    if (this.last) this.refresh(this.last);
  }

  refresh(s: AtmosState): void {
    this.last = s;
    const day = Math.max(0, 1 - s.night);
    // `sunDir` is the direction the LIGHT TRAVELS, so its y is negative while
    // the sun is up and its xz is the bearing a shadow is thrown along.
    const alt = Math.asin(Math.max(-1, Math.min(1, -s.sunDir.y)));
    const hl = Math.hypot(s.sunDir.x, s.sunDir.z);
    if (day < 0.02 || alt <= 0.06 || hl < 1e-4) {
      this.mesh.setEnabled(false);
      return;
    }
    const dx = s.sunDir.x / hl;
    const dz = s.sunDir.z / hl;

    let n = 0;
    this.buf.fill(0);
    for (const r of this.rooms) {
      // The real sun is on this court, and the real shadow with it.
      if (this.real?.(r)) continue;
      // How far the upwind range throws its shadow across the yard. Capped:
      // near sunrise `1/tan` runs away, and a shadow longer than the court is
      // the same picture as a shadow exactly as long as the court.
      const reach = Math.min(r.wallH / Math.tan(alt), (r.maxX - r.minX) + (r.maxZ - r.minZ));
      const x0 = r.minX + Math.max(0, reach * dx);
      const x1 = r.maxX + Math.min(0, reach * dx);
      const z0 = r.minZ + Math.max(0, reach * dz);
      const z1 = r.maxZ + Math.min(0, reach * dz);
      const w = x1 - x0;
      const d = z1 - z0;
      // The ranges have closed over the whole yard: no sun on this ground at
      // this hour, which is a real and common state (any winter afternoon).
      if (w < 0.6 || d < 0.6) continue;
      Matrix.Compose(
        new Vector3(w, 1, d),
        Quaternion.Identity(),
        // Above the floor fan (+0.02..0.03) and below the rug lift (0.045).
        new Vector3((x0 + x1) / 2, r.y + 0.035, (z0 + z1) / 2),
      ).copyToArray(this.buf as unknown as number[], n * 16);
      n++;
    }
    if (n === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceCount = n;
    this.mesh.thinInstanceBufferUpdated('matrix');
    this.mesh.thinInstanceBufferUpdated('color');
    // The patch IS the sun, so it carries the sun's own colour and rises and
    // falls with it. Low in the sky means a longer, weaker, redder patch —
    // the intensity term is already doing that, so only the altitude ramp is
    // added here, to stop a grazing sun from laying a hot rectangle on a
    // floor it is barely touching.
    this.mat.emissiveColor = s.sunColor;
    // The lit ground of a real courtyard sits between two and three times the
    // brightness of the ground its own ranges are shading — this is the whole
    // of that difference, because the shaft under it deliberately carries the
    // SKY and not the sun. Too timid and there is no edge to see; the first
    // pass ran at 0.35 against a shaft at full solar strength, which put the
    // patch's whole contribution inside the flood it was supposed to stand out
    // from, and photographed as a uniformly pale yard.
    this.mat.alpha = Math.min(0.85, 0.78 * s.sunIntensity * day * Math.sin(alt) + 0.08);
  }

  dispose(): void {
    this.mesh.dispose();
    this.mat.dispose();
  }
}

export function installSunPatches(scene: Scene, rooms: OpenAirRoom[]): SunPatches | null {
  if (rooms.length === 0) return null;
  return new Patches(scene, rooms);
}
