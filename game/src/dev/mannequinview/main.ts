import type { AbstractEngine, Mesh } from '@babylonjs/core';
import {
  ArcRotateCamera,
  Camera,
  Color3,
  Engine,
  Matrix,
  EngineInstrumentation,
  GlowLayer,
  MeshBuilder,
  Scene,
  SceneInstrumentation,
  StandardMaterial,
  TransformNode,
  Vector3,
  Viewport,
  WebGPUEngine,
} from '@babylonjs/core';
import { Blobs, BENCH, buildHall, EXTENT, TABLE } from './mqHall';
import { checkContract, Figure, loadSoul, type ContractCheck, type Manifest, type Soul } from '../../render/people/figure';
import { GhostCast } from './mqGhosts';
import { POSES, type PoseName } from '../../render/people/staticPose';
import { loadLayers, loadMood, loadTimeline, setClipBase, type Layer, type Mood, type Timeline } from '../../render/people/clip';
// the runner (render_all.mjs) serves its clips at /mq/anim/, not the game's /people/anim/
setClipBase('/mq/anim/');
import type { BodyPalette, PartExtras, StyleKey } from '../../render/people/style';
import { CLOTH } from '../../render/people/cloth';

/**
 * Mannequin look-dev — the VIEW lane of the mannequin spike.
 *
 * Loads the BAKE lane's rigged GLBs (served by spikes/mannequin/view/
 * render_all.mjs at /mq/), poses them from ONE bone table per pose, shades
 * them in one of three styles and stands them in a hall lit by the game's own
 * interior light. Nothing here ships.
 *
 *   /mannequinview.html?shot=hall&style=A        the game camera (default)
 *   shot=lineup|hall|close|glide_strip|crowd|poses
 *   shot=clip        a CONTACT SHEET of a clip (the animation spike, ANIM.md):
 *                    seq=<clip>[:secs][,<clip>...]  cat=<soul category>
 *                    n=<frames> gap=<m between frames> props=1 (keep the furniture)
 *                    over=<additive clip>@<s>[,...]   beats laid over the run
 *                    mood=<name> | moods=calm,sad,angry (the sheet split between them)
 *   shot=compare     CARRIAGE side by side: rows=<seq>|<seq>|<seq> (up to three),
 *                    one row each at the same PHASES of its own run;
 *                    cat=<soul> or cats=a|b|c (a soul per row), labels=a|b|c,
 *                    face=side|tq, n=, gap=
 *                    box=w,h,d,dz a plain box by each figure (a bed, a hearth);
 *                    lift=<m> the height the figure's root rests on (a bed's top)
 *   shot=board       P3.5 evidence: rows=cat~seq~face[~box[~lift]]|... (up to three
 *                    held clips, one figure each), cols=label~mood~over~t|... (what
 *                    is laid over it in each column, frozen at t); title=, gap=
 *   shot=court       the PLAYER'S EYE: souls each in a clip of their own under
 *                    the game camera: who=cat:clip:t:x:z:fx:fz[:mood[:over[:label[:box[:lift]]]]]|...
 *   shot=clipplay    figures PLAYING a run of clips: seq=..., cats=lady,lord,
 *                    travel=1 (walk along the floor), follow=1, repeat=1,
 *                    anim=1 to watch it run; __mq.setT(t) steps it for a film
 *   cloth=0                the cloth helper joints left rigid with the legs (the motion
 *                          before them); clothset=key:value,... its numbers (mqCloth.ts)
 *   style=A|B|C|ghost      ghost = TODAY's figures, for the A/B
 *   engine=webgpu          the real WebGPU engine (falls back loudly)
 *   t=<s>                  the frozen instant (breathing, the glide's bob)
 *   anim=1                 let the clock run
 *   free=1                 orbit by hand
 *   rig=default            the CameraRig's DEFAULT pitch (1.02/0.32, 3..24)
 *                          instead of the room preset InteriorTier builds
 *   crowd=<n>              figures in the crowd shot (default 44)
 *   pose=<name>            shot=poses: which pose row
 *   hold=k:cup|sword[:L|R] a plain thing in figure k's hand, laid in the bake's grip (extras `hands`)
 *   camat=k:<joint>        with cam=: the camera's target is figure k's joint (+ cam's tx,ty,tz)
 */

const qs = new URLSearchParams(location.search);
const num = (k: string, d: number): number => {
  const v = parseFloat(qs.get(k) ?? '');
  return Number.isFinite(v) ? v : d;
};
const SHOT = qs.get('shot') ?? 'hall';
// Look-dev: ?clothset=level:0.5,press:0.3 — the cloth rule's own numbers (mqCloth.ts CLOTH).
for (const part of (qs.get('clothset') ?? '').split(',')) {
  const [k, v] = part.split(':');
  if (k in CLOTH && Number.isFinite(parseFloat(v))) (CLOTH as Record<string, number>)[k] = parseFloat(v);
}
const STYLE_Q = qs.get('style') ?? 'A';
const GHOST = STYLE_Q === 'ghost';
const STYLE: StyleKey = (['A', 'B', 'C', 'D', 'E', 'F'].includes(STYLE_Q) ? STYLE_Q : 'A') as StyleKey;
const CLIP_SHOT = SHOT === 'clip' || SHOT === 'clipplay' || SHOT === 'compare' || SHOT === 'court';
const T0 = num('t', CLIP_SHOT ? 0 : 2.0);
const ANIM = qs.get('anim') === '1' || SHOT === 'crowd';
/** Look-dev: ?tweak=forearm.L:y:20,upperarm.R:z:-5 — extra degrees on every figure. */
const TWEAK = (() => {
  const raw = qs.get('tweak');
  if (!raw) return null;
  const out: Record<string, Array<['x' | 'y' | 'z', number]>> = {};
  for (const part of raw.split(',')) {
    const [j, a, d] = part.split(':');
    if (!j || !['x', 'y', 'z'].includes(a) || !Number.isFinite(parseFloat(d))) continue;
    (out[j] ??= []).push([a as 'x' | 'y' | 'z', parseFloat(d)]);
  }
  return out;
})();

/** Look-dev: ?pal=habit:10c040,hose:ff00ff — re-dye garments of a PACKED figure in place (host.ts's path). */
const PAL = (() => {
  const raw = qs.get('pal');
  if (!raw) return null;
  const out: BodyPalette = {};
  for (const part of raw.split(',')) {
    const i = part.lastIndexOf(':');
    if (i <= 0) continue;
    const hex = part.slice(i + 1);
    out[part.slice(0, i)] = { hex: hex.startsWith('#') ? hex : `#${hex}` };
  }
  return out;
})();

const STYLE_NAME: Record<string, string> = {
  A: "A · Artist's mannequin",
  B: 'B · Painted miniature',
  C: 'C · Spectral',
  D: 'D · Carved and painted wood',
  E: 'E · Flat colour, lit by the room',
  F: 'F · Flat colour only',
  ghost: "Today's ghost figures",
};

/** Where a held thing lies in a hand joint's frame (the bake's extras `hands.grip`, garments/mitten.py). */
interface HandGrip { at: number[]; axis: number[]; palm: number[]; r: number }

interface MqApi {
  ready: boolean;
  error: string | null;
  info: () => unknown;
  perf: (n: number) => Promise<unknown>;
  /** Set the clock (seconds) and resolve once that instant is on screen. */
  setT: (t: number) => Promise<void>;
  scene?: Scene;
  figures?: Figure[];
}
const api: MqApi = { ready: false, error: null, info: () => ({}), perf: async () => ({}), setT: async () => {} };
(window as unknown as { __mq: MqApi }).__mq = api;
const fail = (e: unknown) => {
  api.error = String((e as Error)?.stack ?? e);
  console.error('[mq] FAILED', e);
};
addEventListener('error', (ev) => fail(ev.error ?? ev.message));
addEventListener('unhandledrejection', (ev) => fail(ev.reason));

const canvas = document.getElementById('c') as HTMLCanvasElement;
const tag = document.getElementById('tag') as HTMLDivElement;

async function makeEngine(): Promise<AbstractEngine> {
  if (qs.get('engine') !== 'webgpu') {
    return new Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true, antialias: true });
  }
  if (!(await WebGPUEngine.IsSupportedAsync)) throw new Error('WebGPU requested but not supported here');
  const gpu = new WebGPUEngine(canvas, { antialias: true, adaptToDeviceRatio: false, stencil: true });
  await gpu.initAsync(
    { jsPath: '/vendor/glslang/glslang.js', wasmPath: '/vendor/glslang/glslang.wasm' },
    { jsPath: '/vendor/twgsl/twgsl.js', wasmPath: '/vendor/twgsl/twgsl.wasm' },
  );
  return gpu;
}

/** The CameraRig's pitch for a radius (core/CameraRig.ts betaFor). */
function betaFor(radius: number, minR: number, maxR: number, close: number, far: number): number {
  const s = Math.min(1, Math.max(0, (radius - minR) / Math.max(1e-3, maxR - minR)));
  const ease = s * s * (3 - 2 * s);
  return close + (far - close) * ease;
}

/**
 * The game's interior camera at radius 12. InteriorTier builds the room rig
 * with betaClose 1.24 / betaFar 0.5, minRadius 2.6, maxRadius
 * max(20, extent*2.8) — that is the camera a player in a room actually has;
 * CameraRig's own defaults (1.02 / 0.32, 3..24) are the empty-scene fallback.
 * `?rig=default` renders with those instead.
 */
function gameCamera(scene: Scene, target: Vector3): { cam: ArcRotateCamera; note: string } {
  const r = 12;
  const useDefault = qs.get('rig') === 'default';
  const beta = useDefault
    ? betaFor(r, 3, 24, 1.02, 0.32)
    : betaFor(r, 2.6, Math.max(20, EXTENT * 2.8), 1.24, 0.5);
  const cam = new ArcRotateCamera('rig', -Math.PI / 2, beta, r, target, scene);
  cam.minZ = 0.6;
  cam.maxZ = Math.max(120, EXTENT * 6);
  const note = useDefault
    ? `CameraRig default pitch: beta ${beta.toFixed(3)} at r=12 (betaClose 1.02, betaFar 0.32, radius 3..24)`
    : `InteriorTier room rig: beta ${beta.toFixed(3)} at r=12 (betaClose 1.24, betaFar 0.5, radius 2.6..${Math.max(20, EXTENT * 2.8).toFixed(1)})`;
  return { cam, note };
}

async function main(): Promise<void> {
  const engine = await makeEngine();
  const isGPU = (engine as { isWebGPU?: boolean }).isWebGPU === true;
  const scene = new Scene(engine);
  api.scene = scene;
  const instr = new SceneInstrumentation(scene);
  instr.captureFrameTime = true;
  instr.captureRenderTime = true;

  const manifest: Manifest = await (await fetch('/mq/manifest.json', { cache: 'no-store' })).json();
  const tables = manifest.poses as Manifest['poses'];
  const souls = manifest.souls;
  const byCat = (cat: string): Soul | null => souls.find((s) => s.category === cat) ?? null;

  // A provisional camera, so the hall's fire lights have a target to follow.
  let cam = new ArcRotateCamera('boot', -Math.PI / 2, 1.0, 12, new Vector3(0, 1.1, 0.9), scene);
  const hall = buildHall(scene, () => cam.target);
  const blobs = new Blobs(scene);

  const figures: Figure[] = [];
  api.figures = figures;
  /** The clock every figure is ticked with (frozen at ?t= unless anim=1). */
  let t = T0;
  const clock = (): number => t;
  api.setT = async (v: number) => {
    t = v;
    await frames(2);
  };
  const ghosts = GHOST ? new GhostCast(scene) : null;
  const used: Soul[] = [];
  const contract: ContractCheck[] = [];
  const checked = new Set<string>();
  let caption = '';
  let extra: Record<string, unknown> = {};

  /** Each figure's grips: where a held thing lies in its hand joints' frames (the bake's extras `hands`). */
  const grips = new Map<Figure, Record<string, HandGrip>>();
  const handGrips = (container: { transformNodes: TransformNode[]; meshes: { metadata: unknown }[] }): Record<string, HandGrip> => {
    for (const n of [...container.transformNodes, ...container.meshes]) {
      const g = (n.metadata as { gltf?: { extras?: { hands?: { grip?: Record<string, HandGrip> } } } } | null)?.gltf?.extras?.hands?.grip;
      if (g) return g;
    }
    // a file baked before the mitten: the same place on the fingered hand, by the neutral's numbers
    return {
      L: { at: [0.027, 0.112, -0.01], axis: [0, 0, 1], palm: [1, 0, 0], r: 0.014 },
      R: { at: [-0.027, 0.112, -0.01], axis: [0, 0, 1], palm: [-1, 0, 0], r: 0.014 },
    };
  };

  /** One mannequin: load, instantiate, pose, place, settle, shadow. */
  const spawn = async (
    soul: Soul, pose: PoseName, x: number, z: number, fx: number, fz: number,
    opts: { fade?: number; t?: number; blob?: boolean; tag?: string; override?: Partial<PartExtras>;
      timeline?: Timeline; travel?: boolean; layers?: Layer[]; mood?: Mood | null;
      /** The height of what the figure's root stands (or lies) on: a bed's top. Default the floor. */
      floor?: number } = {},
  ): Promise<Figure> => {
    const container = await loadSoul(scene, soul);
    if (!checked.has(soul.glb)) {
      checked.add(soul.glb);
      contract.push(checkContract(container, soul.glb));
    }
    const f = new Figure(scene, soul, container, STYLE, tables, opts.tag, opts.override);
    grips.set(f, handGrips(container));
    // ?pal=: the game's re-dye path, applied IN PLACE after the figure is built (a packed file only)
    if (PAL) f.repaint(PAL);
    f.pose = pose;
    f.tweak = TWEAK;
    // cloth=0: the helper joints left rigid with the legs (the motion before them), for an A/B on one bake
    if (qs.get('cloth') === '0' && f.cloth) f.cloth.enabled = false;
    f.setFade(opts.fade ?? POSES[pose].fade);
    f.place(x, z, fx, fz);
    if (opts.timeline) f.play(opts.timeline, 0, opts.travel === true);
    if (opts.layers) f.layers = opts.layers;
    if (opts.mood) f.mood = opts.mood;
    f.settle(opts.t ?? T0, opts.floor ?? 0, hall.seatY);
    f.tick(opts.t ?? T0);
    figures.push(f);
    if (!used.includes(soul)) used.push(soul);
    if (opts.blob !== false && !opts.floor && POSES[pose].contact !== 'seat') {
      const h = soul.figure.height_cm as number | undefined;
      const s = Math.max(0.55, Math.min(1.2, (h ?? 165) / 170));
      const hover = POSES[pose].hover > 0;
      blobs.add(x, z, (hover ? 0.95 : 0.78) * s, (hover ? 0.8 : 0.62) * s, Math.atan2(fx, fz), hover ? 0.32 : 0.55);
    }
    return f;
  };

  // -------------------------------------------------------------------------
  // the hall composition: who stands where, doing what (shared with the A/B)
  // -------------------------------------------------------------------------
  interface Role { role: string; cat: string[]; pose: PoseName; ghost: 'stand' | 'seat' | 'kneel' | 'bow'; x: number; z: number; f: [number, number]; seat?: boolean }
  const HEAD_X = TABLE.x - TABLE.len / 2 - 0.5;
  const ROLES: Role[] = [
    { role: 'the lord, standing at the head of the table', cat: ['lord'], pose: 'stand', ghost: 'stand', x: HEAD_X, z: TABLE.z, f: [-1, -0.6] },
    { role: 'the knight, kneeling before the lord', cat: ['martial'], pose: 'kneel', ghost: 'kneel', x: HEAD_X - 1.1, z: TABLE.z - 0.65, f: [1, 0.55] },
    { role: 'the steward, bowing', cat: ['officer'], pose: 'bow', ghost: 'bow', x: HEAD_X - 2.25, z: TABLE.z + 0.05, f: [1, -0.2] },
    { role: 'the lady, seated on the bench', cat: ['lady'], pose: 'sit', ghost: 'seat', x: BENCH.x, z: BENCH.seats[0], f: [-1, -0.45], seat: true },
    { role: 'a guest seated beside her', cat: ['neutral'], pose: 'sit', ghost: 'seat', x: BENCH.x, z: BENCH.seats[1], f: [-1, -0.6], seat: true },
    { role: 'the priest, talking with his hands', cat: ['clergy'], pose: 'gesture', ghost: 'stand', x: BENCH.x - 1.4, z: 1.75, f: [1, -0.05] },
    { role: 'the thin man, gliding across the floor', cat: ['thin_man'], pose: 'glide', ghost: 'stand', x: -0.7, z: -1.2, f: [1, -0.15] },
    { role: 'the commoner woman', cat: ['commoner_woman'], pose: 'stand', ghost: 'stand', x: -3.3, z: 0.5, f: [0.5, -1] },
    { role: 'the child beside her', cat: ['child'], pose: 'stand', ghost: 'stand', x: -2.7, z: 0.15, f: [0.3, -1] },
  ];

  const cast = async (): Promise<string[]> => {
    const lines: string[] = [];
    for (const r of ROLES) {
      const soul = r.cat.map(byCat).find((s) => s) ?? null;
      if (!soul) {
        lines.push(`(no soul for ${r.role})`);
        continue;
      }
      if (ghosts) {
        ghosts.add(soul, r.ghost, r.x, r.z, r.f[0], r.f[1], r.seat ? hall.seatY : 0);
        if (!used.includes(soul)) used.push(soul);
        if (!r.seat) blobs.add(r.x, r.z, 0.7, 0.55, 0, 0.4);
      } else {
        await spawn(soul, r.pose, r.x, r.z, r.f[0], r.f[1]);
      }
      lines.push(`${soul.name} — ${r.role}`);
    }
    return lines;
  };

  const target = new Vector3(0.2, 1.1, 1.25);
  /** Work that needs the final camera (labels over figures). */
  const afterReady: Array<() => void> = [];
  const project = (p: Vector3): Vector3 => {
    const c = scene.activeCamera!;
    const w = engine.getRenderWidth();
    const h = engine.getRenderHeight();
    return Vector3.Project(p, Matrix.Identity(), c.getViewMatrix().multiply(c.getProjectionMatrix()),
      c.viewport.toGlobal(w, h));
  };
  const cams: ArcRotateCamera[] = [];

  // -- P3.5 evidence props: a plain box (a bed, a hearth, a sill) and the stool a seat clip sits on --
  const propMat = new StandardMaterial('mq:prop', scene);
  propMat.diffuseColor = new Color3(0.36, 0.25, 0.15);
  propMat.specularColor = Color3.Black();
  propMat.emissiveColor = new Color3(0.2, 0.14, 0.085);
  let propN = 0;
  /**
   * `w,h,d,dz[,dx]`: a box w wide (the figure's left-right), d deep (its
   * front-back), its top h over the floor, its middle dz in front of the
   * figure's root (and dx to its left). Returns nothing; it is only looked at.
   */
  const boxAt = (spec: string | null | undefined, f: Figure, mask?: number): void => {
    const v = (spec ?? '').split(',').map(parseFloat);
    if (v.length < 4 || !v.slice(0, 4).every(Number.isFinite) || v[1] <= 0) return;
    const [w, h, d, dz] = v;
    const dx = Number.isFinite(v[4]) ? v[4] : 0;
    const ry = f.node.rotation.y;
    const box = MeshBuilder.CreateBox(`mq:box:${propN++}`, { width: w, height: h, depth: d }, scene);
    // the figure's front is local +Z, its left local +X (which is world -X when it faces +Z here: see place())
    box.position.set(f.node.position.x + Math.sin(ry) * dz - Math.cos(ry) * dx, h / 2, f.node.position.z + Math.cos(ry) * dz + Math.sin(ry) * dx);
    box.rotation.y = ry;
    box.material = propMat;
    box.isPickable = false;
    if (mask !== undefined) box.layerMask = mask;
  };
  const stoolUnder = (f: Figure, tSeat: number, tNow: number, mask?: number): void => {
    const s = f.seatUnder(tSeat);
    f.tick(tNow);
    const h = Math.max(0.05, s.y);
    const stool = MeshBuilder.CreateBox(`mq:stool:${propN++}`, { width: 0.42, height: h, depth: 0.42 }, scene);
    stool.position.set(s.x, h / 2, s.z);
    stool.rotation.y = f.node.rotation.y;
    stool.material = propMat;
    stool.isPickable = false;
    if (mask !== undefined) stool.layerMask = mask;
  };
  const FACES: Record<string, [number, number]> = { side: [1, 0], tq: [0.72, -0.7], front: [0, -1], back: [0, 1], tqb: [0.72, 0.7], left: [-1, 0] };

  if (SHOT === 'hall') {
    const lines = await cast();
    const g = gameCamera(scene, target);
    cams.push(g.cam);
    caption = `${STYLE_NAME[STYLE_Q] ?? STYLE_Q} — the game's interior camera (${g.note}). ${lines.join('; ')}.`;
    extra = { camera: g.note, roles: lines };
  } else if (SHOT === 'lineup') {
    const row = souls;
    const gap = 0.92;
    const x0 = -((row.length - 1) * gap) / 2;
    for (let i = 0; i < row.length; i++) {
      await spawn(row[i], 'stand', x0 + i * gap, 0.0, -0.42, -1);
    }
    const c = new ArcRotateCamera('lineup', -Math.PI / 2 - 0.3, Math.PI / 2 - 0.1, 6.9, new Vector3(-0.35, 0.92, 0.0), scene);
    c.fov = 0.8;
    cams.push(c);
    caption = `${STYLE_NAME[STYLE_Q]} — every soul standing, arms relaxed, 3/4 front near eye level: ${row.map((s) => s.name).join(', ')}.`;
  } else if (SHOT === 'close') {
    const pick = ['lord', 'lady', 'clergy'].map(byCat).filter((s): s is Soul => !!s);
    const spots: Array<[PoseName, number, number, number, number]> = [
      ['stand', -0.75, 0.35, 0.35, -1],
      ['stand', 0.25, 0.75, -0.1, -1],
      ['gesture', 1.15, 0.25, -0.75, -1],
    ];
    for (let i = 0; i < pick.length; i++) {
      const [p, x, z, fx, fz] = spots[i];
      await spawn(pick[i], p, x, z, fx, fz);
    }
    const c = new ArcRotateCamera('close', -Math.PI / 2 + 0.55, 1.33, 4.3, new Vector3(0.2, 1.0, 0.45), scene);
    c.fov = 0.75;
    cams.push(c);
    caption = `${STYLE_NAME[STYLE_Q]} — three souls at medium distance, oblique, for the cloth: ${pick.map((s) => s.name).join(', ')}.`;
  } else if (SHOT === 'portrait') {
    // Heads and shoulders, as close as a parley brings the camera: where the
    // face, the hair and a collar are judged. ?who=lord,lady,... picks the row.
    const want = (qs.get('who') ?? 'lord,lady,clergy,commoner_woman').split(',');
    const pick = want.map(byCat).filter((s): s is Soul => !!s);
    const gap = 0.62;
    for (let i = 0; i < pick.length; i++) {
      await spawn(pick[i], 'stand', (i - (pick.length - 1) / 2) * gap, 0.3, (i - (pick.length - 1) / 2) * -0.18, -1);
    }
    const c = new ArcRotateCamera('portrait', -Math.PI / 2 + num('yaw', 0.12), 1.5, num('r', 2.35), new Vector3(0, num('y', 1.42), 0.3), scene);
    c.fov = 0.5;
    c.minZ = 0.2;
    cams.push(c);
    caption = `${STYLE_NAME[STYLE_Q]} — heads and shoulders: ${pick.map((s) => s.name).join(', ')}.`;
  } else if (SHOT === 'glide_strip') {
    const soul = byCat('thin_man') ?? souls[0];
    const rows: Array<{ fade: number; mask: number; label: string }> = [
      { fade: 1.0, mask: 0x10000000, label: 'legs faded (fade 1.0): gone from the knee down' },
      { fade: 0.45, mask: 0x20000000, label: 'less faded (fade 0.45): only the feet and ankles go' },
    ];
    const rowBlobs = [blobs, new Blobs(scene)];
    for (let r = 0; r < rows.length; r++) {
      for (let k = 0; k < 4; k++) {
        const t = T0 + k * 0.4;
        const x = -2.25 + k * 1.5;
        const f = await spawn(soul, 'glide', x, 0.0, 1, -0.28, { fade: rows[r].fade, t, blob: false, tag: `g${r}${k}` });
        f.setLayerMask(rows[r].mask);
        (f as unknown as { fixedT: number }).fixedT = t;
        rowBlobs[r].add(x, 0, 0.95, 0.8, 0, 0.3);
      }
      rowBlobs[r].setMask(rows[r].mask);
      if (r > 0) rowBlobs[r].commit();
    }
    for (let r = 0; r < rows.length; r++) {
      const c = new ArcRotateCamera(`strip${r}`, -Math.PI / 2 - 0.18, 1.42, 4.6, new Vector3(0, 0.92, 0), scene);
      c.fov = 0.5;
      c.viewport = new Viewport(0, r === 0 ? 0.5 : 0, 1, 0.5);
      c.layerMask = 0x0FFFFFFF | rows[r].mask;
      cams.push(c);
    }
    labels([
      { text: `${soul.name} — 4 frames of the glide, 0.4 s apart · ${rows[0].label}`, x: 14, y: 12 },
      { text: rows[1].label, x: 14, y: 462 },
    ]);
    caption = `${STYLE_NAME[STYLE_Q]} — ${soul.name} in four frames of the glide (0.4 s apart); top: ${rows[0].label}; bottom: ${rows[1].label}.`;
  } else if (SHOT === 'layers') {
    // Extra: several garment primitives on one body (the bake's mantle proofs,
    // a cloak over the kirtle or cote) — the same code path, nothing named.
    const want = ['lady', 'lord', 'commoner_woman', 'martial'];
    const picks = want
      .map((cat) => manifest.proofs?.find((p) => p.category === cat && p.garment === 'mantle'))
      .filter((p): p is NonNullable<typeof p> => !!p);
    const spots: Array<[PoseName, number, number, number, number]> = [
      ['stand', -1.5, 0.3, 0.45, -1],
      ['gesture', -0.45, 0.65, 0.1, -1],
      ['stand', 0.55, 0.3, -0.3, -1],
      ['stand', 1.6, 0.6, -0.6, -1],
    ];
    for (let i = 0; i < picks.length; i++) {
      const base = souls.find((s0) => s0.cid === picks[i].cid)!;
      const [p, x, z, fx, fz] = spots[i];
      await spawn({ ...base, glb: picks[i].file }, p, x, z, fx, fz);
    }
    const c = new ArcRotateCamera('layers', -Math.PI / 2 + 0.35, 1.36, 5.6, new Vector3(0.05, 1.0, 0.45), scene);
    c.fov = 0.75;
    cams.push(c);
    caption = `${STYLE_NAME[STYLE_Q]} — (extra) the bake's multi-garment proofs: a mantle over each soul's body garment — ${picks.map((p) => `${souls.find((s0) => s0.cid === p.cid)?.name} (${p.file})`).join(', ')}.`;
  } else if (SHOT === 'fabrics') {
    // Look-dev: the fabric responses the bake has not dressed anyone in yet
    // (velvet, fur, mail...), shown by overriding ONE soul's garment extras.
    const soul = byCat('officer') ?? souls[0];
    const swatches: Array<{ label: string; o: Partial<PartExtras> }> = [
      { label: 'wool', o: { fabric: 'wool' } },
      { label: 'linen', o: { fabric: 'linen', hex: '#e6dfcf', dye2_hex: undefined } },
      { label: 'silk', o: { fabric: 'silk' } },
      { label: 'velvet', o: { fabric: 'velvet', hex: '#6a1f2b' } },
      { label: 'fur', o: { fabric: 'fur', hex: '#d8cfbf' } },
      { label: 'mail', o: { fabric: 'mail' } },
    ];
    const gap = 0.95;
    for (let i = 0; i < swatches.length; i++) {
      await spawn(soul, 'stand', (i - (swatches.length - 1) / 2) * gap, 0, -0.25, -1, { override: swatches[i].o });
    }
    const c = new ArcRotateCamera('fabrics', -Math.PI / 2 - 0.15, Math.PI / 2 - 0.12, 4.9, new Vector3(0, 0.95, 0), scene);
    c.fov = 0.8;
    cams.push(c);
    const at = swatches.map((_, i) => new Vector3((i - (swatches.length - 1) / 2) * gap, 1.95, 0));
    afterReady.push(() => labels(swatches.map((sw, i) => {
      const p = project(at[i]);
      return { text: sw.label, x: p.x - 14, y: p.y };
    })));
    caption = `${STYLE_NAME[STYLE_Q]} — (extra, look-dev) fabric responses on one body (${soul.name}), garment extras overridden: ${swatches.map((x) => x.label).join(', ')}.`;
  } else if (SHOT === 'poses') {
    // Look-dev: one body in every pose, side and front.
    const soul = byCat(qs.get('cat') ?? 'lord') ?? souls[0];
    const names = (qs.get('poses') ?? 'stand,glide,sit,kneel,bow,gesture').split(',') as PoseName[];
    for (let i = 0; i < names.length; i++) {
      const side = qs.get('side') === '1';
      await spawn(soul, names[i], (i - (names.length - 1) / 2) * 1.05, 0, side ? 1 : 0, side ? 0 : -1, { fade: num('fade', names[i] === 'glide' ? 1 : 0) });
    }
    const c = new ArcRotateCamera('poses', -Math.PI / 2 + num('yaw', 0), Math.PI / 2 - num('pitch', 0.08), num('r', 6.2), new Vector3(num('tx', 0), num('ty', 0.85), 0), scene);
    c.fov = 0.8;
    cams.push(c);
    caption = `poses: ${names.join(', ')} (${soul.name})`;
  } else if (SHOT === 'clip') {
    // CONTACT SHEET: one soul, n instants of a clip (or a run of clips)
    // evenly spaced, in two rows -- from the side, and three-quarter front.
    // Orthographic, so every cell is the same view. In place: no root motion.
    const soul = byCat(qs.get('cat') ?? 'lady') ?? souls[0];
    const spec = qs.get('seq') ?? qs.get('clip') ?? 'Walk_Loop';
    const tl = await loadTimeline(spec, num('fade', 0.25));
    const n = Math.max(2, Math.round(num('n', 8)));
    const gap = num('gap', 1.0);
    const single = tl.segments.length === 1 && tl.segments[0].loop;
    const layers = await loadLayers(qs.get('over'));
    // moods=a,b,c splits the sheet between the moods (the same instants of each)
    const moodNames = (qs.get('moods') ?? qs.get('mood') ?? '').split(',').filter(Boolean);
    const moods: Mood[] = [];
    for (const m of moodNames) moods.push(await loadMood(m));
    const per = moods.length > 1 ? Math.max(1, Math.floor(n / moods.length)) : n;
    const moodAt = (k: number): Mood | null => (moods.length ? moods[Math.min(moods.length - 1, Math.floor(k / per))] : null);
    const times = Array.from({ length: n }, (_, k) => {
      if (moods.length > 1) return ((k % per) * tl.total) / per;
      return single && !layers.length ? (k * tl.total) / n : (k * tl.total) / (n - 1);
    });
    if (qs.get('props') !== '1') hall.props.showLevel(1);
    const rows: Array<{ face: [number, number]; mask: number; label: string }> = [
      { face: [1, 0], mask: 0x10000000, label: 'from the side' },
      { face: [0.72, -0.7], mask: 0x20000000, label: 'three-quarter front' },
    ];
    const rowBlobs = [blobs, new Blobs(scene)];
    const seatClip = tl.segments.some((s) => s.clip.name.startsWith('Sitting') || s.clip.name.includes('_Sit_'));
    let seatT = 0;
    if (seatClip) {
      // the instant the pelvis is lowest: where the seat has to be
      const probe = await spawn(soul, 'stand', 0, -30, 1, 0, { blob: false, tag: 'seatprobe', timeline: tl });
      let lowY = Infinity;
      for (let k = 0; k <= 80; k++) {
        const tt = (k * tl.total) / 80;
        probe.tick(tt);
        const y = probe.joints.get('hips')!.position.y;
        if (y < lowY - 1e-4) {
          lowY = y;
          seatT = tt;
        }
      }
      figures.splice(figures.indexOf(probe), 1);
      probe.dispose();
    }
    const stoolMat = new StandardMaterial('mq:stool', scene);
    stoolMat.diffuseColor = new Color3(0.36, 0.25, 0.15);
    stoolMat.specularColor = Color3.Black();
    stoolMat.emissiveColor = new Color3(0.2, 0.14, 0.085);
    const x0 = -((n - 1) * gap) / 2;
    const z0 = num('rowz', -1.2);
    for (let r = 0; r < rows.length; r++) {
      for (let k = 0; k < n; k++) {
        const x = x0 + k * gap;
        const f = await spawn(soul, 'stand', x, z0, rows[r].face[0], rows[r].face[1],
          { blob: false, tag: `c${r}_${k}`, t: times[k], timeline: tl, layers, mood: moodAt(k), floor: num('lift', 0) });
        f.setLayerMask(rows[r].mask);
        // box=w,h,d,dz: a bed under a lying figure (with lift=h), a hearth before a warming one
        boxAt(qs.get('box'), f, rows[r].mask);
        (f as unknown as { fixedT: number }).fixedT = times[k];
        rowBlobs[r].add(x, z0, 0.7, 0.55, 0, 0.4);
        if (seatClip) {
          const s = f.seatUnder(seatT);
          f.tick(times[k]);
          const h = Math.max(0.05, s.y);
          const stool = MeshBuilder.CreateBox(`mq:stool:${r}_${k}`, { width: 0.42, height: h, depth: 0.42 }, scene);
          stool.position.set(s.x, h / 2, s.z);
          stool.rotation.y = Math.atan2(rows[r].face[0], rows[r].face[1]);
          stool.material = stoolMat;
          stool.layerMask = rows[r].mask;
          stool.isPickable = false;
        }
      }
      rowBlobs[r].setMask(rows[r].mask);
      if (r > 0) rowBlobs[r].commit();
    }
    const halfW = (n * gap) / 2 + 0.05;
    const halfH = halfW / ((engine.getRenderWidth() / engine.getRenderHeight()) * rows.length);
    for (let r = 0; r < rows.length; r++) {
      const c = new ArcRotateCamera(`sheet${r}`, -Math.PI / 2, num('beta', 1.47), 14, new Vector3(0, halfH - num('floor', 0.16), z0), scene);
      c.mode = Camera.ORTHOGRAPHIC_CAMERA;
      c.orthoLeft = -halfW;
      c.orthoRight = halfW;
      c.orthoBottom = -halfH;
      c.orthoTop = halfH;
      c.viewport = new Viewport(0, r === 0 ? 0.5 : 0, 1, 0.5);
      c.layerMask = 0x0FFFFFFF | rows[r].mask;
      cams.push(c);
    }
    const W = innerWidth;
    const H = innerHeight;
    const cell = W / (2 * halfW);
    const head = `${spec}${layers.length ? ` + ${qs.get('over')}` : ''}${moods.length === 1 ? ` (mood ${moods[0].name})` : ''} on ${soul.name} (${soul.category})  ·  ${tl.total.toFixed(2)} s`;
    labels([
      { text: `${head}  ·  ${rows[0].label}`, x: 14, y: 8 },
      { text: `${head}  ·  ${rows[1].label}`, x: 14, y: H / 2 + 8 },
      ...rows.flatMap((_, r) => times.map((tt, k) => ({
        text: `${moods.length > 1 ? `${moodAt(k)?.name} · ` : ''}${tt.toFixed(2)} s`,
        x: (x0 + k * gap + halfW) * cell - (moods.length > 1 ? 48 : 22), y: (r + 1) * (H / 2) - 26,
      }))),
    ]);
    caption = `${STYLE_NAME[STYLE_Q]} — contact sheet: ${spec} on ${soul.name}, ${n} instants over ${tl.total.toFixed(2)} s; top ${rows[0].label}, bottom ${rows[1].label}.`;
    extra = { clip: spec, times, leg: figures[0]?.leg };
  } else if (SHOT === 'compare') {
    // CARRIAGE SIDE BY SIDE: up to three runs, one row each, every column the
    // same PHASE of its row's own loop (so a slower walk is still compared
    // stride for stride). Orthographic, in place.
    const specs = (qs.get('rows') ?? '').split('|').filter(Boolean).slice(0, 3);
    if (specs.length === 0) throw new Error('shot=compare needs rows=<seq>|<seq>');
    const catQ = (qs.get('cats') ?? qs.get('cat') ?? 'officer').split('|');
    const names = (qs.get('labels') ?? '').split('|');
    const n = Math.max(2, Math.round(num('n', 8)));
    const gap = num('gap', 1.35);
    const tq = qs.get('face') === 'tq';
    const face: [number, number] = tq ? [0.72, -0.7] : [1, 0];
    if (qs.get('props') !== '1') hall.props.showLevel(1);
    const x0 = -((n - 1) * gap) / 2;
    const z0 = num('rowz', -1.2);
    const R = specs.length;
    const halfW = (n * gap) / 2 + 0.05;
    const halfH = halfW / ((engine.getRenderWidth() / engine.getRenderHeight()) * R);
    const rowText: Array<{ text: string; x: number; y: number }> = [];
    const W = innerWidth;
    const H = innerHeight;
    const cell = W / (2 * halfW);
    for (let r = 0; r < R; r++) {
      const mask = 0x10000000 << r;
      const soul = byCat(catQ[Math.min(r, catQ.length - 1)]) ?? souls[0];
      const tl = await loadTimeline(specs[r], num('fade', 0.25));
      const rb = r === 0 ? blobs : new Blobs(scene);
      for (let k = 0; k < n; k++) {
        const tt = (k * tl.total) / n;
        const f = await spawn(soul, 'stand', x0 + k * gap, z0, face[0], face[1], { blob: false, tag: `m${r}_${k}`, t: tt, timeline: tl });
        f.setLayerMask(mask);
        (f as unknown as { fixedT: number }).fixedT = tt;
        rb.add(x0 + k * gap, z0, 0.7, 0.55, 0, 0.4);
        rowText.push({ text: `${Math.round((100 * k) / n)} %`, x: (x0 + k * gap + halfW) * cell - 16, y: (r + 1) * (H / R) - 24 });
      }
      rb.setMask(mask);
      if (r > 0) rb.commit();
      const c = new ArcRotateCamera(`cmp${r}`, -Math.PI / 2, num('beta', 1.47), 14, new Vector3(0, halfH - num('floor', 0.14), z0), scene);
      c.mode = Camera.ORTHOGRAPHIC_CAMERA;
      c.orthoLeft = -halfW;
      c.orthoRight = halfW;
      c.orthoBottom = -halfH;
      c.orthoTop = halfH;
      c.viewport = new Viewport(0, (R - 1 - r) / R, 1, 1 / R);
      c.layerMask = 0x0FFFFFFF | mask;
      cams.push(c);
      const tv = tl.segments[0].clip.travel;
      const per = tl.total;
      const speed = tv ? `  ·  ${((tv[1] * (figures[figures.length - 1]?.leg ?? 0)) / per).toFixed(2)} m/s on this body` : '';
      rowText.push({ text: `${names[r] || specs[r]}  ·  ${specs[r]} on ${soul.name} (${soul.category})  ·  ${per.toFixed(2)} s a loop${speed}  ·  ${tq ? 'three-quarter front' : 'from the side'}`, x: 14, y: r * (H / R) + 8 });
    }
    labels(rowText);
    caption = `${STYLE_NAME[STYLE_Q]} — carriage compared: ${specs.join(' | ')}, ${n} equal phases of each loop.`;
    extra = { rows: specs };
  } else if (SHOT === 'board') {
    // P3.5 EVIDENCE BOARD: up to three rows, each ONE figure in ONE held clip
    // (standing, seated, kneeling, lying); every column lays a mood and / or
    // additive clips over it and freezes at one instant.
    //   rows = cat~seq~face[~box[~lift]] | ...   (face: side, tq, front, back, tqb)
    //   cols = label~mood~over~t | ...           (over: Add_Laugh@0,Add_Nod@1.2)
    const rowsQ = (qs.get('rows') ?? '').split('|').filter(Boolean).slice(0, 3).map((r) => r.split('~'));
    const colsQ = (qs.get('cols') ?? '').split('|').filter(Boolean).map((c) => c.split('~'));
    if (!rowsQ.length || !colsQ.length) throw new Error('shot=board needs rows= and cols=');
    const n = colsQ.length;
    const gap = num('gap', 1.0);
    if (qs.get('props') !== '1') hall.props.showLevel(1);
    const x0 = -((n - 1) * gap) / 2;
    const z0 = num('rowz', -1.2);
    const R = rowsQ.length;
    const halfW = (n * gap) / 2 + 0.05;
    const halfH = halfW / ((engine.getRenderWidth() / engine.getRenderHeight()) * R);
    const text: Array<{ text: string; x: number; y: number }> = [];
    const W = innerWidth;
    const H = innerHeight;
    const cell = W / (2 * halfW);
    const cols: Array<{ label: string; mood: Mood | null; layers: Layer[]; t: number }> = [];
    for (const c of colsQ) {
      cols.push({ label: c[0] ?? '', mood: c[1] ? await loadMood(c[1]) : null, layers: await loadLayers(c[2] ?? null), t: parseFloat(c[3] ?? '0') || 0 });
    }
    for (let r = 0; r < R; r++) {
      const [cat, seq, faceQ, boxQ, liftQ] = rowsQ[r];
      const mask = 0x10000000 << r;
      const soul = byCat(cat) ?? souls[0];
      const tl = await loadTimeline(seq, num('fade', 0.25));
      const face = FACES[faceQ ?? 'tq'] ?? FACES.tq;
      const lift = parseFloat(liftQ ?? '0') || 0;
      const seat = tl.segments.some((s) => s.clip.name.startsWith('Sitting') || s.clip.name.includes('_Sit_'));
      const rb = r === 0 ? blobs : new Blobs(scene);
      for (let k = 0; k < n; k++) {
        const c = cols[k];
        const x = x0 + k * gap;
        const f = await spawn(soul, 'stand', x, z0, face[0], face[1],
          { blob: false, tag: `b${r}_${k}`, t: c.t, timeline: tl, layers: c.layers, mood: c.mood, floor: lift });
        f.setLayerMask(mask);
        (f as unknown as { fixedT: number }).fixedT = c.t;
        if (!lift) rb.add(x, z0, 0.7, 0.55, 0, 0.4);
        if (seat) {
          // the stool stands where the CALM figure sits (no layer, no mood): a slump does not move the furniture
          const keep = { layers: f.layers, mood: f.mood };
          f.layers = [];
          f.mood = null;
          stoolUnder(f, 0, 0, mask);
          f.layers = keep.layers;
          f.mood = keep.mood;
          f.tick(c.t);
        }
        boxAt(boxQ, f, mask);
        text.push({ text: c.label, x: (x0 + k * gap + halfW) * cell - Math.min(60, c.label.length * 3.6), y: (r + 1) * (H / R) - 24 });
      }
      rb.setMask(mask);
      if (r > 0) rb.commit();
      const c = new ArcRotateCamera(`board${r}`, -Math.PI / 2, num('beta', 1.47), 14, new Vector3(0, halfH - num('floor', 0.14), z0), scene);
      c.mode = Camera.ORTHOGRAPHIC_CAMERA;
      c.orthoLeft = -halfW;
      c.orthoRight = halfW;
      c.orthoBottom = -halfH;
      c.orthoTop = halfH;
      c.viewport = new Viewport(0, (R - 1 - r) / R, 1, 1 / R);
      c.layerMask = 0x0FFFFFFF | mask;
      cams.push(c);
      text.push({ text: `${qs.get('title') ? `${qs.get('title')}  ·  ` : ''}over ${seq} on ${soul.name} (${soul.category})`, x: 14, y: r * (H / R) + 8 });
    }
    labels(text);
    caption = `${STYLE_NAME[STYLE_Q]} — board: ${colsQ.map((c) => c[0]).join(', ')} over ${rowsQ.map((r) => r[1]).join(' | ')}.`;
    extra = { rows: rowsQ.map((r) => r.join('~')), cols: colsQ.map((c) => c.join('~')) };
  } else if (SHOT === 'court') {
    // THE PLAYER'S EYE: souls each in a clip of their own, under the game's
    // interior camera -- does carriage alone tell them apart at that distance?
    //   who = cat:clip:t:x:z:fx:fz[:mood[:over[:label[:box[:lift]]]]] | ...
    const entries = (qs.get('who') ?? '').split('|').filter(Boolean);
    if (qs.get('props') !== '1') hall.props.showLevel(1);
    const tags: Array<{ text: string; at: Vector3 }> = [];
    for (let k = 0; k < entries.length; k++) {
      const [cat, clipName, tq, xq, zq, fxq, fzq, moodQ, overQ, labelQ, boxQ, liftQ] = entries[k].split(':');
      const soul = byCat(cat) ?? souls[0];
      const tl = await loadTimeline(clipName, 0.25);
      const mood = moodQ ? await loadMood(moodQ) : null;
      const tt = parseFloat(tq ?? '0') || 0;
      const x = parseFloat(xq ?? '0') || 0;
      const z = parseFloat(zq ?? '0') || 0;
      const f = await spawn(soul, 'stand', x, z, parseFloat(fxq ?? '1') || 0, parseFloat(fzq ?? '0') || 0,
        { tag: `w${k}`, t: tt, timeline: tl, mood, layers: await loadLayers(overQ ?? null), floor: parseFloat(liftQ ?? '0') || 0 });
      (f as unknown as { fixedT: number }).fixedT = tt;
      boxAt(boxQ, f);
      if (clipName.includes('_Sit_')) {
        // a stool where the clip sits
        const s = f.seatUnder(tt);
        f.tick(tt);
        const h = Math.max(0.05, s.y);
        const stool = MeshBuilder.CreateBox(`mq:stool:w${k}`, { width: 0.42, height: h, depth: 0.42 }, scene);
        stool.position.set(s.x, h / 2, s.z);
        stool.rotation.y = f.node.rotation.y;
        const sm = new StandardMaterial(`mq:stool:w${k}`, scene);
        sm.diffuseColor = new Color3(0.36, 0.25, 0.15);
        sm.specularColor = Color3.Black();
        sm.emissiveColor = new Color3(0.2, 0.14, 0.085);
        stool.material = sm;
        stool.isPickable = false;
      }
      if (labelQ === undefined) tags.push({ text: `${tl.segments[0].clip.carriage?.profile ?? clipName}${moodQ ? ` (${moodQ})` : ''}`, at: new Vector3(x, 0, z) });
      else if (labelQ) tags.push({ text: labelQ, at: new Vector3(x, 0, z) });
    }
    const g = gameCamera(scene, new Vector3(num('tx', 0.2), num('ty', 1.1), num('tz', 1.25)));
    if (qs.get('r')) g.cam.radius = num('r', 12);
    cams.push(g.cam);
    if (qs.get('label') !== '0') {
      afterReady.push(() => labels(tags.map((tg) => {
        const p = project(tg.at);
        return { text: tg.text, x: p.x - 34, y: p.y + 6 };
      })));
    }
    caption = `${STYLE_NAME[STYLE_Q]} — the game's interior camera (${g.note}); each soul in its own carriage clip.`;
    extra = { camera: g.note, who: entries };
  } else if (SHOT === 'clipplay') {
    // PLAYBACK: figures running a clip (or a run of clips), side by side,
    // optionally walking along the floor by the clip's own root motion.
    const cats = (qs.get('cats') ?? 'lady,lord').split(',');
    const pick = cats.map(byCat).filter((s): s is Soul => !!s);
    const spec = qs.get('seq') ?? qs.get('clip') ?? 'Walk_Loop';
    const tl = await loadTimeline(spec, num('fade', 0.25));
    const travel = qs.get('travel') === '1';
    const layers = await loadLayers(qs.get('over'));
    const mood = await loadMood(qs.get('mood'));
    if (qs.get('props') !== '1') hall.props.showLevel(1);
    const lane = num('lane', 1.3);
    const startX = num('x0', travel ? -2.4 : 0);
    for (let i = 0; i < pick.length; i++) {
      const z = num('rowz', -1.0) + (i - (pick.length - 1) / 2) * lane;
      await spawn(pick[i], 'stand', startX, z, 1, 0, { blob: false, tag: `p${i}`, timeline: tl, travel, layers, mood });
    }
    const c = new ArcRotateCamera('play', -Math.PI / 2 + num('yaw', 0.6), num('beta', 1.4), num('r', 5.4), new Vector3(startX, 0.85, num('rowz', -1.0)), scene);
    c.fov = 0.6;
    cams.push(c);
    const follow = qs.get('follow') === '1';
    const repeat = qs.get('repeat') === '1';
    scene.onBeforeRenderObservable.add(() => {
      if (repeat) for (const f of figures) f.clipStart = Math.floor(clock() / tl.total) * tl.total;
      if (follow && figures.length) {
        let mx = 0;
        for (const f of figures) mx += f.node.position.x / figures.length;
        c.target.x = mx;
      }
    });
    caption = `${STYLE_NAME[STYLE_Q]} — playing ${spec} on ${pick.map((s) => s.name).join(', ')}${travel ? ', walking by the root motion of the clip' : ', in place'}.`;
    extra = { clip: spec, total: tl.total, legs: figures.map((f) => f.leg) };
  } else if (SHOT === 'crowd') {
    const n = Math.round(num('crowd', 44));
    const pool = souls.filter((s) => s.category !== 'neutral');
    const cols = 9;
    let i = 0;
    for (let gz = 0; i < n; gz++) {
      for (let gx = 0; gx < cols && i < n; gx++) {
        const x = -5.0 + gx * 1.05 + (gz % 2) * 0.4;
        const z = -3.6 + gz * 1.25;
        // keep the table and bench clear
        if (Math.abs(x - TABLE.x) < TABLE.len / 2 + 0.45 && Math.abs(z - TABLE.z) < 0.95) continue;
        if (Math.abs(x - BENCH.x) < 0.55 && Math.abs(z - BENCH.z) < 1.05) continue;
        if (z > 3.6) break;
        const soul = pool[i % pool.length];
        if (ghosts) {
          ghosts.add(soul, 'stand', x, z, 0.2, -1, 0);
          if (!used.includes(soul)) used.push(soul);
        } else {
          await spawn(soul, i % 11 === 5 ? 'glide' : 'stand', x, z, 0.2, -1);
        }
        i++;
      }
      if (gz > 12) break;
    }
    const g = gameCamera(scene, target);
    cams.push(g.cam);
    caption = `${STYLE_NAME[STYLE_Q]} — perf crowd of ${i} figures cycling ${pool.length} souls.`;
  } else {
    throw new Error(`unknown shot ${SHOT}`);
  }

  // Look-dev: ?hold=k:cup|sword[:L|R],... a plain thing in figure k's hand (spawn order), laid in
  // the grip the bake names: does the carved hand close round it? Nothing here ships.
  for (const part of (qs.get('hold') ?? '').split(',').filter(Boolean)) {
    const [kq, what, sideQ] = part.split(':');
    const f = figures[parseInt(kq, 10)];
    const side = sideQ === 'L' ? 'L' : 'R';
    const joint = f?.joints.get(`hand.${side}`);
    const g = f ? grips.get(f)?.[side] : undefined;
    if (!f || !joint || !g) continue;
    const root = new TransformNode(`mq:hold:${kq}`, scene);
    root.parent = joint;
    const mk = (m: Mesh, z: number): void => {
      m.parent = root;
      m.position.z = z;
      m.material = propMat;
      m.isPickable = false;
    };
    if (what === 'sword') {
      // the hilt lies in the channel, along the bake's axis: the blade out past the index finger
      root.position.set(g.at[0], g.at[1], g.at[2]);
      const hilt = MeshBuilder.CreateCylinder(`mq:hilt:${kq}`, { diameter: g.r * 1.9, height: 0.12, tessellation: 10 }, scene);
      hilt.rotation.x = Math.PI / 2;
      mk(hilt, 0);
      mk(MeshBuilder.CreateBox(`mq:guard:${kq}`, { width: 0.022, height: 0.16, depth: 0.016 }, scene), 0.066);
      mk(MeshBuilder.CreateBox(`mq:blade:${kq}`, { width: 0.008, height: 0.045, depth: 0.74 }, scene), 0.066 + 0.37);
      mk(MeshBuilder.CreateSphere(`mq:pommel:${kq}`, { diameter: 0.036, segments: 8 }, scene), -0.072);
    } else {
      // a beaker: wider than the channel, so it stands off the palm by the difference
      const R = 0.026;
      const off = Math.max(0, R - g.r);
      root.position.set(g.at[0] + g.palm[0] * off, g.at[1], g.at[2]);
      const cup = MeshBuilder.CreateCylinder(`mq:cup:${kq}`, { diameterTop: R * 2.15, diameterBottom: R * 1.75, height: 0.095, tessellation: 14 }, scene);
      cup.rotation.x = Math.PI / 2;
      mk(cup, 0.012);
    }
  }

  // Look-dev: ?cam=alpha,beta,radius,tx,ty,tz overrides the first camera.
  const camQ = (qs.get('cam') ?? '').split(',').map(parseFloat);
  if (camQ.length === 6 && camQ.every(Number.isFinite)) {
    const c0 = cams[0];
    // target first: ArcRotateCamera.setTarget re-derives alpha/beta/radius
    c0.target = new Vector3(camQ[3], camQ[4], camQ[5]);
    c0.alpha = camQ[0];
    c0.beta = camQ[1];
    c0.radius = camQ[2];
    // ?camat=k:joint  the target is figure k's joint (a hand, wherever the clip has put it); tx,ty,tz then offset it
    const [atK, atJ] = (qs.get('camat') ?? '').split(':');
    const jn = figures[parseInt(atK, 10)]?.joints.get(atJ ?? '');
    if (jn) {
      jn.computeWorldMatrix(true);
      c0.target = jn.getAbsolutePosition().add(new Vector3(camQ[3], camQ[4], camQ[5]));
      c0.alpha = camQ[0];
      c0.beta = camQ[1];
      c0.radius = camQ[2];
    }
  }

  blobs.commit();
  cam.dispose();
  cam = cams[0];
  if (cams.length === 1) scene.activeCamera = cams[0];
  else scene.activeCameras = cams;
  for (const c of cams) {
    c.minZ = Math.min(c.minZ, 0.1);
    if (qs.get('free') === '1') c.attachControl(canvas, true);
  }

  // Style C: a gentle glow, drawn from each figure's OWN material (so the
  // dissolve and the dithered body are respected — a HighlightLayer would
  // outline the whole rest silhouette, dissolved legs and all).
  if (!GHOST && STYLE === 'C') {
    const glow = new GlowLayer('mqGlow', scene, { mainTextureRatio: 0.5, blurKernelSize: 48 });
    glow.intensity = 0.45;
    for (const f of figures) {
      for (const p of f.parts) {
        glow.addIncludedOnlyMesh(p.mesh);
        glow.referenceMeshToUseItsOwnMaterial(p.mesh);
      }
    }
  }

  for (const f of figures) f.refreshBounds();

  scene.onBeforeRenderObservable.add(() => {
    if (ANIM) t += engine.getDeltaTime() / 1000;
    for (const f of figures) f.tick((f as unknown as { fixedT?: number }).fixedT ?? t);
    ghosts?.tick(t);
    hall.update();
  });

  const cpuMs: number[] = [];
  engine.runRenderLoop(() => {
    const a = performance.now();
    scene.render();
    cpuMs.push(performance.now() - a);
    if (cpuMs.length > 2000) cpuMs.splice(0, 1000);
  });
  addEventListener('resize', () => engine.resize());

  tag.textContent = SHOT === 'glide_strip' ? '' : `${STYLE_NAME[STYLE_Q] ?? STYLE_Q}`;

  const meshReport = () => {
    const figMeshes = (ghosts ? ghosts.ghosts.map((g) => g.mesh) : figures.flatMap((f) => f.parts.map((p) => p.mesh))) as Mesh[];
    const sets = new Map<string, { buffers: string[]; attributes: string[]; count: number }>();
    for (const m of figMeshes) {
      const buffers = Object.keys(m.geometry?.getVertexBuffers() ?? {}).sort();
      const attributes = [...(m.subMeshes?.[0]?.effect?.getAttributesNames() ?? [])].sort();
      const key = `${buffers.join(',')}|${attributes.join(',')}`;
      const e = sets.get(key) ?? { buffers, attributes, count: 0 };
      e.count++;
      sets.set(key, e);
    }
    return [...sets.values()];
  };

  api.info = () => ({
    shot: SHOT,
    style: STYLE_Q,
    engine: isGPU ? 'webgpu' : 'webgl2',
    engineName: (engine as { name?: string }).name ?? null,
    souls: used.map((s) => s.cid),
    caption,
    extra: {
      ...extra,
      contract,
      problems: manifest.problems,
      figures: figures.length + (ghosts?.ghosts.length ?? 0),
      skeletonsUseTexture: scene.skeletons.map((s) => s.useTextureToStoreBoneMatrices),
      vertexBuffers: meshReport(),
      lights: scene.lights.map((l) => l.name),
    },
  });

  api.perf = async (n: number) => {
    const eInstr = new EngineInstrumentation(engine);
    eInstr.captureGPUFrameTime = true;
    // settle a few frames, then sample
    await frames(30);
    const intervals: number[] = [];
    const frameT: number[] = [];
    const renderT: number[] = [];
    const draws: number[] = [];
    const gpu: number[] = [];
    const startCpu = cpuMs.length;
    let last = performance.now();
    await new Promise<void>((res) => {
      let k = 0;
      const obs = scene.onAfterRenderObservable.add(() => {
        const now = performance.now();
        intervals.push(now - last);
        last = now;
        frameT.push(instr.frameTimeCounter.current);
        renderT.push(instr.renderTimeCounter.current);
        draws.push(instr.drawCallsCounter.current);
        const g = eInstr.gpuFrameTimeCounter.current;
        if (g > 0) gpu.push(g / 1e6);
        if (++k >= n) {
          scene.onAfterRenderObservable.remove(obs);
          res();
        }
      });
    });
    const cpu = cpuMs.slice(startCpu);
    const stat = (a: number[]) => {
      if (a.length === 0) return null;
      const s = [...a].sort((p, q) => p - q);
      return { mean: a.reduce((p, q) => p + q, 0) / a.length, p50: s[Math.floor(s.length * 0.5)], p95: s[Math.floor(s.length * 0.95)] };
    };
    const skinned = scene.meshes.filter((m) => !!m.skeleton);
    return {
      engine: isGPU ? 'webgpu' : 'webgl2',
      style: STYLE_Q,
      figures: figures.length + (ghosts?.ghosts.length ?? 0),
      drawCalls: Math.round(draws.reduce((p, q) => p + q, 0) / Math.max(1, draws.length)),
      activeMeshes: scene.getActiveMeshes().length,
      totalVertices: scene.getTotalVertices(),
      figureVertices: (ghosts ? ghosts.ghosts.map((g) => g.mesh) : figures.flatMap((f) => f.parts.map((p) => p.mesh)))
        .reduce((p, m) => p + m.getTotalVertices(), 0),
      triangles: Math.round(scene.getActiveIndices() / 3),
      textures: scene.textures.length,
      textureNames: scene.textures.map((x) => x.name),
      textureInfo: scene.textures.map((x) => {
        const sz = (x as { getSize?: () => { width: number; height: number } }).getSize?.();
        return `${x.getClassName()}:${x.name || '(unnamed)'}:${sz ? `${sz.width}x${sz.height}` : '?'}`;
      }),
      skeletonsWithBoneTexture: scene.skeletons.filter((k) => !!(k as unknown as { _transformMatrixTexture?: unknown })._transformMatrixTexture).length,
      meshesWithBoneTexture: scene.meshes.filter((m) => !!(m as unknown as { _transformMatrixTexture?: unknown })._transformMatrixTexture).length,
      skinnedMeshes: skinned.length,
      skeletons: scene.skeletons.length,
      skeletonsUseTexture: [...new Set(scene.skeletons.map((s) => s.useTextureToStoreBoneMatrices))],
      bonesPerSkeleton: [...new Set(scene.skeletons.map((s) => s.bones.length))],
      lights: scene.lights.length,
      materials: scene.materials.length,
      effects: new Set(scene.meshes.flatMap((m) => (m.subMeshes ?? []).map((sm) => sm.effect?.key ?? sm.effect?.name ?? ''))).size,
      vertexBuffers: meshReport(),
      frameMs: {
        cpuRenderMean: stat(cpu)?.mean ?? 0,
        cpuRender: stat(cpu),
        sceneFrameCounter: stat(frameT),
        sceneRenderCounter: stat(renderT),
        rafInterval: stat(intervals),
        gpu: stat(gpu),
      },
      samples: n,
    };
  };

  await scene.whenReadyAsync();
  await frames(4);
  for (const f of afterReady) f();
  await frames(2);
  api.ready = true;
  console.info(`[mq] ready: ${SHOT} ${STYLE_Q} on ${isGPU ? 'WebGPU' : 'WebGL2'}, ${figures.length} figures`);
}

function frames(n: number): Promise<void> {
  return new Promise((res) => {
    let k = 0;
    const step = () => (++k >= n ? res() : requestAnimationFrame(step));
    requestAnimationFrame(step);
  });
}

function labels(items: Array<{ text: string; x: number; y: number }>): void {
  for (const it of items) {
    const d = document.createElement('div');
    d.textContent = it.text;
    d.style.cssText = `position:fixed;left:${it.x}px;top:${it.y}px;font:14px/1.3 Georgia,serif;color:#EFE3C4;` +
      'text-shadow:0 1px 3px #000;pointer-events:none;';
    document.body.appendChild(d);
  }
}

main().catch(fail);
