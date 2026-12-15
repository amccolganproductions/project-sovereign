import '@babylonjs/loaders/glTF';
import type { AssetContainer, Mesh, Scene, Skeleton } from '@babylonjs/core';
import { LoadAssetContainerAsync, Quaternion, TransformNode, Vector3, VertexBuffer } from '@babylonjs/core';
import {
  makePackedMaterial, makePartMaterial, repaintPacked,
  type BodyPalette, type MannequinPlugin, type PackedPart, type PartExtras, type StyleKey,
} from './style';
import { liveDelta, POSES, resolvePose, turnInPlace, type PoseName, type Table } from './staticPose';
import { addLayer, ClipPose, type Layer, type Mood, type Timeline } from './clip';
import { CLOTH_JOINTS, ClothRig, type ClothExtras } from './cloth';

/** One soul as render_all.mjs's manifest describes it. */
export interface Soul {
  cid: string;
  category: string;
  name: string;
  age: number;
  gender: string;
  glb: string;
  dressed: boolean;
  station: string;
  figure: Record<string, unknown>;
  outfit_sentence: string | null;
  built: unknown[];
  not_built_yet: string[];
}

/** What a Figure needs of its soul: the dev viewer passes a whole Soul, the
 *  game (render/people/person.ts) only the id, the file's key and the sheet. */
export interface FigureSource {
  cid: string;
  glb: string;
  figure?: Record<string, unknown>;
}

export interface Manifest {
  generated: string;
  bake: string;
  souls: Soul[];
  poses: Record<string, Table> & { _doc?: string };
  /** Multi-garment proof GLBs (proof_<garment>_<cid>.glb). */
  proofs?: Array<{ file: string; garment: string; cid: string; category: string }>;
  problems: string[];
}

/** What the contract promises per primitive; anything else is a finding. */
export interface ContractCheck {
  file: string;
  primitives: number;
  problems: string[];
}

const containers = new Map<string, Promise<AssetContainer>>();

/**
 * Bone matrices in UNIFORMS, and no leftover texture.
 *
 * Setting the flag is not enough. `Skeleton.clone()` — which
 * AssetContainer.instantiateModelsToScene calls for every figure — ends with
 * `prepare(true)` while the flag is still at its default `true`, so each
 * clone has ALREADY allocated its (bones+1)*4 x 1 bone texture by the time
 * the caller can turn the flag off; the glTF load does the same for the
 * container's own skeleton. Flipping the flag afterwards stops the shader
 * using it (no BONETEXTURE define) but leaves the texture allocated: measured
 * here as 52 dead 88x1 textures in a 44-figure crowd. So: flag off, then
 * dispose what the clone already made.
 */
export function uniformBones(sk: Skeleton): void {
  sk.useTextureToStoreBoneMatrices = false;
  const priv = sk as unknown as { _transformMatrixTexture: { dispose(): void } | null };
  if (priv._transformMatrixTexture) {
    priv._transformMatrixTexture.dispose();
    priv._transformMatrixTexture = null;
  }
}

/** Load each GLB once; every figure of that soul is instantiated from it. */
export function loadSoul(scene: Scene, soul: Soul): Promise<AssetContainer> {
  let p = containers.get(soul.glb);
  if (!p) {
    p = LoadAssetContainerAsync(`/mq/${soul.glb}`, scene, { pluginExtension: '.glb' }).then((c) => {
      for (const sk of c.skeletons) uniformBones(sk);
      return c;
    });
    containers.set(soul.glb, p);
  }
  return p;
}

/** Check a loaded GLB against CONTRACT.md: the five attributes, <= 4
 *  influences, COLOR_0 present, extras present. Reported, never "fixed" in
 *  the bake's files. */
export function checkContract(container: AssetContainer, file: string): ContractCheck {
  const problems: string[] = [];
  const meshes = container.meshes.filter((m) => m.getTotalVertices() > 0) as Mesh[];
  for (const m of meshes) {
    const kinds = m.getVerticesDataKinds();
    for (const k of [VertexBuffer.PositionKind, VertexBuffer.NormalKind, VertexBuffer.MatricesIndicesKind,
      VertexBuffer.MatricesWeightsKind, VertexBuffer.ColorKind]) {
      if (!kinds.includes(k)) problems.push(`${m.name}: missing ${k}`);
    }
    if (kinds.includes(VertexBuffer.MatricesIndicesExtraKind)) problems.push(`${m.name}: more than 4 influences`);
    const extra = kinds.filter((k) => ![VertexBuffer.PositionKind, VertexBuffer.NormalKind,
      VertexBuffer.MatricesIndicesKind, VertexBuffer.MatricesWeightsKind, VertexBuffer.ColorKind].includes(k));
    if (extra.length) problems.push(`${m.name}: extra attributes ${extra.join(',')}`);
    const ex = (m.material?.metadata as { gltf?: { extras?: PartExtras } } | null)?.gltf?.extras;
    if (!ex) problems.push(`${m.name}: no extras on its material`);
    const w = m.getVerticesData(VertexBuffer.MatricesWeightsKind);
    if (w) {
      let bad = 0;
      for (let i = 0; i < w.length; i += 4) {
        const s = w[i] + w[i + 1] + w[i + 2] + w[i + 3];
        if (Math.abs(s - 1) > 0.01) bad++;
      }
      if (bad) problems.push(`${m.name}: ${bad} vertices whose weights do not sum to 1`);
    }
  }
  if (container.skeletons.length !== 1) problems.push(`${container.skeletons.length} skeletons`);
  // 21 body joints, then (a dressed figure) the cloth helper joints: the four
  // skirt helpers, and the cloak's after them if a cloak is worn (mqCloth.ts)
  const names = (container.skeletons[0]?.bones ?? []).map((b) => b.name);
  const extraJ = names.slice(BODY_JOINTS);
  const helpersOk = extraJ.length === 0
    || ((extraJ.length === 4 || extraJ.length === 5) && extraJ.every((n, k) => n === CLOTH_JOINTS[k]));
  if (names.length < BODY_JOINTS || !helpersOk) {
    problems.push(`${names.length} joints (contract: 21, or 25 / 26 with the cloth helpers): ${extraJ.join(',')}`);
  }
  return { file, primitives: meshes.length, problems };
}

/** The body's own joints; anything after them in a skin is a cloth helper. */
export const BODY_JOINTS = 21;

/** A PACKED figure's file-level extras (gamemap/GAME_INTERFACE.md): `packed: 1` and the parts' paints. */
export function packedParts(container: AssetContainer): PackedPart[] | null {
  for (const n of [...container.meshes, ...container.transformNodes]) {
    const ex = (n.metadata as { gltf?: { extras?: { packed?: number; parts?: PackedPart[] } } } | null)?.gltf?.extras;
    if (ex?.packed === 1 && Array.isArray(ex.parts)) return ex.parts;
  }
  return null;
}

export type LodLevel = 0 | 1 | 2;
export interface LodSlice { readonly start: number; readonly count: number; }
export type LodTable = readonly [LodSlice, LodSlice, LodSlice];
const containerLod = new WeakMap<AssetContainer, LodTable>(), livePacked = new WeakMap<AssetContainer, Set<Figure>>();

/** Append [lod0|lod1|lod2] to shared Geometry IBO once and re-clamp live Figure clones synchronously. */
export function attachContainerLod(container: AssetContainer, lod1: Uint16Array | Uint32Array, lod2: Uint16Array | Uint32Array): LodTable | null {
  const had = containerLod.get(container); if (had) return had;
  const mesh = container.meshes.find((m) => m.getTotalVertices() > 0) as Mesh | undefined;
  const geom = mesh?.geometry, lod0 = geom?.getIndices();
  if (!mesh || !geom || !lod0?.length || mesh.getScene().isDisposed) return null;
  const n0 = lod0.length, n1 = lod1.length, n2 = lod2.length;
  const combined = mesh.getTotalVertices() <= 65535 ? new Uint16Array(n0 + n1 + n2) : new Uint32Array(n0 + n1 + n2);
  combined.set(lod0, 0); combined.set(lod1, n0); combined.set(lod2, n0 + n1);
  const table: LodTable = [{ start: 0, count: n0 }, { start: n0, count: n1 }, n2 > 0 ? { start: n0 + n1, count: n2 } : { start: n0, count: n1 }];
  containerLod.set(container, table);
  geom.setIndices(combined, null, false, true);
  const sub = mesh.subMeshes?.[0];
  if (sub) { sub.indexStart = 0; sub.indexCount = n0; sub.setBoundingInfo(mesh.getBoundingInfo()); }
  livePacked.get(container)?.forEach((f) => f.bindLodTable(table));
  return table;
}

/** The bake's file-level extras `cloth` (what it measured on this figure's cloth at rest). */
function clothExtras(container: AssetContainer): ClothExtras | null {
  for (const n of [...container.meshes, ...container.transformNodes]) {
    const c = (n.metadata as { gltf?: { extras?: { cloth?: ClothExtras } } } | null)?.gltf?.extras?.cloth;
    if (c) return c;
  }
  return null;
}

export interface Part {
  mesh: Mesh;
  extras: PartExtras;
  plug: MannequinPlugin;
  garment: boolean;
}

let serial = 0;

/**
 * One figure in the scene: a placement node over a clone of the soul's GLB,
 * its own skeleton (bone matrices in UNIFORMS, never a per-soul texture) and
 * its own materials (the fade and the dye are per figure).
 */
export class Figure {
  readonly node: TransformNode;
  readonly joints = new Map<string, TransformNode>();
  readonly parts: Part[] = [];
  readonly skeleton: Skeleton;
  /** Rest-pose height of the hips joint (the bake's feet are on y = 0). */
  readonly hipY: number;
  pose: PoseName = 'stand';
  /** Look-dev: extra per-joint degrees on top of the pose (?tweak=). */
  tweak: Record<string, Array<['x' | 'y' | 'z', number]>> | null = null;
  fade = 0;
  phase: number;
  /** Where the pose's contact put the figure (placement-node local y). */
  private groundY = 0;

  // -- the animation spike: clips instead of a pose table (mqClip.ts) --------
  /** A run of clips driving the joints; null = the static pose tables. */
  timeline: Timeline | null = null;
  /** The clock time at which the run starts. */
  clipStart = 0;
  /** Move the figure along the floor by the clips' own root motion. */
  clipTravel = false;
  /** Breathing on top of a clip (chest, mid spine, clavicles): 0 off .. 1 as the static poses. */
  clipBreath = 1;
  /** Additive clips laid over the run (a shrug, a nod), each from its own start time. */
  layers: Layer[] = [];
  /** A mood on the idle: posture offset, tempo, breath, tremble (null = calm). */
  mood: Mood | null = null;
  private addPose: ClipPose | null = null;
  /** Thigh + shin + the ankle's rest height: what a clip's pelvis track is multiplied by. */
  readonly leg: number;
  /** The midpoint of the two hip sockets, in the hips joint's own frame. */
  private readonly socketLocal: Vector3;
  private readonly hipsRest: Vector3;
  private clipPose: ClipPose | null = null;
  private hipsMoved = false;
  private baseX = 0;
  private baseZ = 0;
  /** The cloth helper joints (skirts, a cloak), placed from the pose every tick; null on a figure without them. */
  readonly cloth: ClothRig | null;
  /** The floor this figure stands on (world y), once settle() has been told. */
  private floorWorld = -Infinity;
  /** One primitive, one palette material (the game's packed file). */
  packed = false;
  /** How much of `mood` is laid on, 0..1 (the game cross-fades a change of mood). */
  moodWeight = 1;
  private lodTable: LodTable | null = null;
  private lodLevel: LodLevel = 0;
  private lodContainer: AssetContainer | null = null;

  constructor(
    readonly scene: Scene,
    readonly soul: FigureSource,
    container: AssetContainer,
    readonly style: StyleKey,
    private readonly tables: Record<string, Table>,
    tag?: string,
    /** Look-dev only: laid over every GARMENT primitive's extras (the
     *  fabric swatch shot). The real path never passes it. */
    garmentOverride?: Partial<PartExtras>,
    /** A packed figure's re-dye (the payload's `body.palette`): this figure's own, never the asset's. */
    palette?: BodyPalette | null,
  ) {
    const id = tag ?? `f${serial++}`;
    this.node = new TransformNode(`fig:${id}`, scene);
    const inst = container.instantiateModelsToScene((n) => `${id}:${n}`, false, { doNotInstantiate: true });
    for (const r of inst.rootNodes) r.parent = this.node;
    if (inst.skeletons.length !== 1) throw new Error(`${soul.glb}: ${inst.skeletons.length} skeletons`);
    this.skeleton = inst.skeletons[0];
    // THE LAW: bone matrices ride uniforms. The glTF loader leaves this true,
    // which gives every soul its own bone texture — and the game asserts the
    // texture count does not grow with the crowd. See uniformBones for why
    // the flag alone is not enough.
    uniformBones(this.skeleton);
    for (const r of inst.rootNodes) {
      for (const t of (r as TransformNode).getChildTransformNodes(false)) {
        const j = t.name.slice(id.length + 1);
        this.joints.set(j, t);
      }
    }
    this.hipY = this.joints.get('hips')?.position.y ?? 0.9;
    this.cloth = ClothRig.make(this.joints, this.skeleton, clothExtras(container));
    // What a clip needs from THIS body: its leg length and where the hip
    // sockets sit on the hips joint. Read off the rest pose (the root is at
    // the origin, unrotated; every rest LOCAL rotation is in the pose tables).
    const jp = (j: string): Vector3 => this.joints.get(j)?.position ?? Vector3.Zero();
    // (the game has no pose tables: the file's own nodes stand in the rest pose)
    const rq = (j: string): Quaternion => {
      const q = tables.rest?.[j];
      if (q) return new Quaternion(q[0], q[1], q[2], q[3]);
      return this.joints.get(j)?.rotationQuaternion?.clone() ?? Quaternion.Identity();
    };
    this.hipsRest = jp('hips').clone();
    let leg = 0;
    for (const s of ['L', 'R']) {
      const p = jp(`foot.${s}`).clone();
      for (const j of [`shin.${s}`, `thigh.${s}`, 'hips']) {
        p.rotateByQuaternionToRef(rq(j), p);
        p.addInPlace(jp(j));
      }
      leg += (jp(`shin.${s}`).length() + jp(`foot.${s}`).length() + p.y) / 2;
    }
    this.leg = leg;
    this.socketLocal = jp('thigh.L').add(jp('thigh.R')).scaleInPlace(0.5);
    // Rest height of the neck joint (the bake's bind pose, feet on y = 0):
    // the spectral body keeps its head nearly solid above it.
    this.node.computeWorldMatrix(true);
    const neckY = this.joints.get('neck')?.getAbsolutePosition().y ?? this.hipY * 1.6;
    this.phase = (hash(id + soul.cid) % 1000) / 1000 * Math.PI * 2;
    const meshes = inst.rootNodes.flatMap((r) => r.getChildMeshes(false)).filter((m) => m.getTotalVertices() > 0) as Mesh[];
    const packed = packedParts(container);
    if (packed && meshes.length === 1) {
      // THE PACKED FIGURE: one primitive, one material, the parts' paints in a palette
      const mesh = meshes[0];
      const { mat, plug } = makePackedMaterial(scene, `mq:${id}:person`, style, packed,
        soul.figure?.complexion as string | undefined, palette);
      plug.fade[2] = (hash(soul.cid) % 97) * 0.37;
      plug.fade[3] = neckY;
      mesh.material = mat;
      mesh.useVertexColors = true;
      mesh.hasVertexAlpha = false;
      mesh.isPickable = false;
      mesh.alphaIndex = 1;
      this.parts.push({ mesh, extras: { part: 'packed' }, plug, garment: false });
      this.packed = true; this.lodContainer = container;
      let live = livePacked.get(container); if (!live) livePacked.set(container, (live = new Set()));
      live.add(this);
      const table = containerLod.get(container); if (table) this.bindLodTable(table);
    }
    for (const mesh of this.packed ? [] : meshes) {
      const src = mesh.material;
      let extras = ((src?.metadata as { gltf?: { extras?: PartExtras } } | null)?.gltf?.extras) ?? { part: 'body' };
      if (garmentOverride && extras.garment) extras = { ...extras, ...garmentOverride };
      const { mat, plug, garment } = makePartMaterial(scene, `mq:${id}:${mesh.name}`, style, extras,
        soul.figure?.complexion as string | undefined);
      plug.fade[2] = (hash(soul.cid) % 97) * 0.37;
      plug.fade[3] = neckY;
      mesh.material = mat;
      // COLOR_0 is data. Keep the attribute (the shader reads it) but never
      // let its alpha push the mesh into the blended queue.
      mesh.useVertexColors = true;
      mesh.hasVertexAlpha = false;
      mesh.isPickable = false;
      mesh.alphaIndex = 1;
      this.parts.push({ mesh, extras, plug, garment });
    }
  }

  get lod(): LodLevel { return this.lodLevel; }
  get hasLod(): boolean { return this.lodTable !== null; }
  bindLodTable(table: LodTable): void { this.lodTable = table; this.applyLodSlice(); }
  setLod(level: LodLevel): void { this.lodLevel = level; if (this.lodTable) this.applyLodSlice(); }
  syncLodBounds(): void {
    const m = this.packed ? this.parts[0]?.mesh : undefined;
    const sub = m && !m.isDisposed() ? m.subMeshes?.[0] : undefined;
    if (sub) sub.setBoundingInfo(m!.getBoundingInfo());
  }
  private applyLodSlice(): void {
    const m = this.packed && this.lodTable ? this.parts[0]?.mesh : undefined;
    const sub = m && !m.isDisposed() ? m.subMeshes?.[0] : undefined;
    if (!sub) return;
    const sl = this.lodTable![this.lodLevel];
    sub.indexStart = sl.start; sub.indexCount = sl.count; sub.setBoundingInfo(m!.getBoundingInfo());
  }

  /** Re-dye a packed figure in place (style.ts repaintPacked); false on any other figure. */
  repaint(palette: BodyPalette | null, keepUnnamed = false): boolean {
    return this.packed ? repaintPacked(this.parts[0].plug, palette, keepUnnamed) : false;
  }

  setFade(v: number): void {
    this.fade = v;
    for (const p of this.parts) p.plug.fade[0] = v;
  }

  place(x: number, z: number, faceX: number, faceZ: number): void {
    this.node.position.x = x;
    this.node.position.z = z;
    // Local +Z is the figure's front (the loader's handedness root keeps it so).
    this.node.rotation.y = Math.atan2(faceX, faceZ);
  }

  /** Apply the pose at time t (live motion included) — rotations only. */
  applyPose(t: number, live = true): number {
    const ld = live ? liveDelta(this.pose, t, this.phase) : { delta: null, bob: 0 };
    let extra = ld.delta;
    if (this.tweak) {
      extra = { ...(extra ?? {}) };
      for (const [j, d] of Object.entries(this.tweak)) extra[j] = [...(extra[j] ?? []), ...d];
    }
    if (this.hipsMoved) {
      // a clip moved the hips joint; a static pose stands on the rest offset
      this.joints.get('hips')?.position.copyFrom(this.hipsRest);
      this.hipsMoved = false;
    }
    const q = resolvePose(this.tables, this.pose, extra);
    for (const [j, rot] of q) {
      const n = this.joints.get(j);
      if (!n) continue;
      if (!n.rotationQuaternion) n.rotationQuaternion = rot.clone();
      else n.rotationQuaternion.copyFrom(rot);
    }
    return ld.bob;
  }

  /**
   * Stand the figure on what this pose touches: its lowest skinned vertex on
   * the floor (y = floorY), or — seated — the underside of the thighs and
   * seat on the bench top. CPU-skinned once, off the real bone matrices.
   */
  settle(t: number, floorY: number, seatY: number | null): void {
    this.floorWorld = floorY;
    if (this.timeline) {
      // A clip carries its own height: the pelvis track is measured from the
      // floor under the figure's root, so the root simply stands on the floor.
      this.groundY = floorY;
      this.node.position.y = floorY;
      return;
    }
    this.applyPose(t, false);
    // the cloth hangs free while the figure is being stood on the floor
    this.cloth?.update(-Infinity);
    this.node.position.y = 0;
    this.node.computeWorldMatrix(true);
    for (const n of this.joints.values()) n.computeWorldMatrix(true);
    this.skeleton.prepare(true);
    const def = POSES[this.pose];
    let minY = Infinity;
    for (const p of this.parts) {
      p.mesh.computeWorldMatrix(true);
      const pos = p.mesh.getPositionData(true, false);
      if (!pos) continue;
      const rest = p.mesh.getVerticesData(VertexBuffer.PositionKind);
      const wm = p.mesh.getWorldMatrix();
      const v = new Vector3();
      // hanging cloth does not carry the figure: what the helper joints hold
      // (a hem, a cloak) hangs to the floor by rule and is left out
      const ji = this.cloth && p.garment ? p.mesh.getVerticesData(VertexBuffer.MatricesIndicesKind) : null;
      const jw = ji ? p.mesh.getVerticesData(VertexBuffer.MatricesWeightsKind) : null;
      for (let i = 0; i < pos.length; i += 3) {
        if (ji && jw) {
          const k = (i / 3) * 4;
          if ((ji[k] >= BODY_JOINTS && jw[k] > 0.01) || (ji[k + 1] >= BODY_JOINTS && jw[k + 1] > 0.01)
            || (ji[k + 2] >= BODY_JOINTS && jw[k + 2] > 0.01) || (ji[k + 3] >= BODY_JOINTS && jw[k + 3] > 0.01)) continue;
        }
        if (def.contact === 'seat') {
          // The seat is what lies under the pelvis: body vertices that stood
          // between a hand-span below the hips joint and the joint itself.
          if (p.garment || !rest) continue;
          const ry = rest[i + 1];
          if (ry < this.hipY - 0.2 || ry > this.hipY + 0.02) continue;
        }
        Vector3.TransformCoordinatesFromFloatsToRef(pos[i], pos[i + 1], pos[i + 2], wm, v);
        if (v.y < minY) minY = v.y;
      }
    }
    const target = def.contact === 'seat' && seatY !== null ? seatY : floorY;
    this.groundY = Number.isFinite(minY) ? target - minY + def.hover : target;
    this.node.position.y = this.groundY;
  }

  /** Per-frame: pose with its live motion, and the glide's bob. */
  tick(t: number): void {
    if (this.timeline) {
      this.applyClip(t);
    } else {
      const bob = this.applyPose(t, true);
      this.node.position.y = this.groundY + bob;
    }
    // the cloth helper joints, from the pose the body now holds (the floor in the skeleton's own space)
    this.cloth?.update(this.floorWorld - this.node.position.y);
  }

  /**
   * Drive the figure from a run of clips (null: back to the static pose).
   * `travel` walks the figure along the floor from where it stands now.
   */
  play(timeline: Timeline | null, start = 0, travel = false): void {
    this.timeline = timeline;
    this.clipStart = start;
    this.clipTravel = travel;
    this.baseX = this.node.position.x;
    this.baseZ = this.node.position.z;
    this.clipPose = timeline ? new ClipPose(timeline.joints.length) : null;
  }

  /**
   * One instant of the clip run: every joint's local rotation straight from
   * the file, the hips joint placed so the hip sockets sit where the pelvis
   * track says (in THIS body's leg lengths), breathing laid over the chest
   * and shoulders — the head is left to the clip, which nods and turns it.
   */
  private applyClip(t: number): void {
    const tl = this.timeline!;
    const pose = this.clipPose!;
    const mood = this.mood;
    // a mood sets the idle's tempo: the run's own clock runs faster or slower
    const local = (t - this.clipStart) * (mood?.rate ?? 1);
    tl.sample(local, pose);
    this.drive(pose, tl.joints, t, tl.armsFree(local));
    this.node.position.y = this.groundY;
    if (this.clipTravel) {
      // root motion, in leg lengths: z along the figure's front, x to its left
      const [tx, tz] = tl.travel(local);
      const ry = this.node.rotation.y;
      const fx = Math.sin(ry);
      const fz = Math.cos(ry);
      this.node.position.x = this.baseX + (fx * tz - fz * tx) * this.leg;
      this.node.position.z = this.baseZ + (fz * tz + fx * tx) * this.leg;
    }
  }

  /**
   * Pose the joints from ONE sampled instant of a clip (`names` its joint
   * order): the mood's posture and the beats laid over it, breathing and
   * tremble on top, every joint's local rotation written, the hips joint placed
   * so the hip sockets sit where the pelvis track says in THIS body's leg
   * lengths. The dev viewer's timeline and the game's clip player
   * (render/people/person.ts) both pose through here. `pose` is consumed.
   */
  drive(pose: ClipPose, names: string[], t: number, armsFree: number): void {
    const mood = this.mood;
    const mw = this.moodWeight;
    // carriage and mood stack: the clip IS the carriage, the mood is laid over
    // it; where the clip holds the hands, the mood's arm posture stays off
    if (mood?.posture || this.layers.length) {
      const add = (this.addPose ??= new ClipPose(pose.rot.length));
      if (mood?.posture && mw > 0) addLayer(pose, mood.posture, 0, mw, add, armsFree);
      // a beat's arm part takes the same share (a shrug over clasped hands is shoulders only);
      // its PLACED hands go where the beat puts them whatever the clip underneath holds
      for (const L of this.layers) addLayer(pose, L.clip, t - L.start, L.weight, add, armsFree);
    }
    const amp = this.clipBreath * (1 + ((mood?.breath ?? 1) - 1) * mw);
    const breath = amp > 0 ? liveDelta('stand', t * (1 + ((mood?.breathRate ?? 1) - 1) * mw), this.phase).delta : null;
    // tremble: a fast, small shake of the head and the hands (degrees)
    // (bug 20261120-215542) 30% of the clips' tremble at half the rate - the
    // cut 842faf82 made for the wisps, which the figures never received.
    const tr = (mood?.tremble ?? 0) * mw * 21;
    const trArm = 1.4 * tr * armsFree;
    const shake: Record<string, Array<['x' | 'y' | 'z', number]>> | null = tr > 0 ? {
      head: [['y', tr * Math.sin(t * 30.5 + this.phase)], ['x', 0.6 * tr * Math.sin(t * 23.5 + 1.3)]],
      'forearm.L': [['x', trArm * Math.sin(t * 26.5 + 0.7)]],
      'forearm.R': [['x', trArm * Math.sin(t * 29 + 2.1)]],
    } : null;
    let hipsQ: Quaternion | null = null;
    for (let k = 0; k < names.length; k++) {
      const j = names[k];
      const n = this.joints.get(j);
      if (!n) continue;
      const q = pose.rot[k];
      if (breath && j !== 'head') {
        const d = breath[j];
        if (d) turnInPlace(q, d.map(([a, v]) => [a, v * amp] as ['x' | 'y' | 'z', number]));
      }
      turnInPlace(q, shake?.[j]);
      turnInPlace(q, this.tweak?.[j]);
      if (!n.rotationQuaternion) n.rotationQuaternion = q.clone();
      else n.rotationQuaternion.copyFrom(q);
      if (j === 'hips') hipsQ = q;
    }
    const hips = this.joints.get('hips');
    if (hips && hipsQ) {
      // sockets = pelvis * leg  =>  hips = pelvis * leg - R_hips * socketLocal
      const off = new Vector3();
      this.socketLocal.rotateByQuaternionToRef(hipsQ, off);
      hips.position.set(pose.pelvis.x * this.leg - off.x, pose.pelvis.y * this.leg - off.y, pose.pelvis.z * this.leg - off.z);
      this.hipsMoved = true;
    }
  }

  /**
   * Where a seat would have to be for the clip's pose at time t: the lowest
   * point of the body under the pelvis, and the hips' place over the floor
   * (world). CPU-skinned once; the caller ticks the figure again afterwards.
   */
  seatUnder(t: number): { x: number; y: number; z: number } {
    this.tick(t);
    this.node.computeWorldMatrix(true);
    for (const n of this.joints.values()) n.computeWorldMatrix(true);
    this.skeleton.prepare(true);
    let minY = Infinity;
    const v = new Vector3();
    for (const p of this.parts) {
      if (p.garment) continue;
      p.mesh.computeWorldMatrix(true);
      const pos = p.mesh.getPositionData(true, false);
      const rest = p.mesh.getVerticesData(VertexBuffer.PositionKind);
      if (!pos || !rest) continue;
      const wm = p.mesh.getWorldMatrix();
      for (let i = 0; i < pos.length; i += 3) {
        const ry = rest[i + 1];
        if (ry < this.hipY - 0.2 || ry > this.hipY + 0.02) continue;
        Vector3.TransformCoordinatesFromFloatsToRef(pos[i], pos[i + 1], pos[i + 2], wm, v);
        if (v.y < minY) minY = v.y;
      }
    }
    const h = this.joints.get('hips')!.getAbsolutePosition();
    return { x: h.x, y: Number.isFinite(minY) ? minY : h.y - 0.1, z: h.z };
  }

  /** Bounds of the posed, placed figure (for framing and culling). */
  refreshBounds(): { min: Vector3; max: Vector3 } {
    this.skeleton.prepare(true);
    const min = new Vector3(Infinity, Infinity, Infinity);
    const max = new Vector3(-Infinity, -Infinity, -Infinity);
    this.node.computeWorldMatrix(true);
    for (const p of this.parts) {
      p.mesh.computeWorldMatrix(true);
      p.mesh.refreshBoundingInfo({ applySkeleton: true, applyMorph: false });
      const bb = p.mesh.getBoundingInfo().boundingBox;
      min.minimizeInPlace(bb.minimumWorld);
      max.maximizeInPlace(bb.maximumWorld);
    }
    this.syncLodBounds();
    return { min, max };
  }

  setLayerMask(mask: number): void {
    for (const p of this.parts) p.mesh.layerMask = mask;
  }

  /** Everything this figure made: its meshes, materials (and a packed
   *  figure's palette), its skeleton clone and any bone texture left on it. */
  dispose(): void {
    if (this.lodContainer) {
      const live = livePacked.get(this.lodContainer); live?.delete(this);
      if (live?.size === 0) livePacked.delete(this.lodContainer);
      this.lodContainer = null;
    }
    uniformBones(this.skeleton);
    this.node.dispose(false, true);
    this.skeleton.dispose();
  }
}

export function hash(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}
