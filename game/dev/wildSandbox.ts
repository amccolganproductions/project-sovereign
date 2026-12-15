/**
 * THE WILD SANDBOX — `buildWildScene` on synthetic places, with the game's
 * own outdoor atmosphere, house grade and cascaded sun shadows, so the look
 * can be shot and judged before the server and the interior tier are wired.
 * Dev only (game/dev/wild-sandbox.html); driven by game/tools/wild_sandbox.py.
 *
 * URL: ?place=cliffs|forest|hills&date=1066-07-15&time=12:00&snow=0
 *      &quality=high&gfx=high&pose=wide&info=1
 */
import { ArcRotateCamera, Scene, Vector3 } from '@babylonjs/core';
import { createEngine } from '../src/core/EngineFactory';
import { PerfHUD } from '../src/core/PerfHUD';
import { noteClock, noteDate } from '../src/core/timeBus';
import { installAtmosphere } from '../src/render/atmosphere';
import { installSunShadows } from '../src/render/sunShadows';
import { Heightfield } from '../src/world/Heightfield';
import { BUILT_FLOOR, type BuiltGround, buildWildScene, type WildScene } from '../src/world/wild';
import type { WildLayout, XZ } from '../src/world/wild/layout';
import { PLACES, type Pose, type SynthPlace } from './wildSynth';

/** The server's own spike payloads (game/test/out/wild-sandbox/spike, staged by the orchestrator). */
const REAL = ['lighthouse', 'hunters_cabin', 'shepherds_hut', 'ferry_crossing', 'fishing_shack', 'swamp_witchs_hut', 'smugglers_cove', 'shipwreck', 'fishing_shack_slip'];

async function loadReal(key: string): Promise<SynthPlace & { origin?: [number, number]; cell?: number }> {
  const base = '/test/out/wild-sandbox/spike';
  const j = (await (await fetch(`${base}/${key}.json`)).json()) as {
    terrain: { side: number; cell: number; origin: [number, number] };
    wild_layout: WildLayout;
  };
  const buf = await (await fetch(`${base}/${key}_heightmap.bin`)).arrayBuffer();
  return {
    key,
    label: `${j.wild_layout.kind} (${j.wild_layout.biome}, server)`,
    heights: new Float32Array(buf),
    side: j.terrain.side,
    layout: j.wild_layout,
    poses: {},
    origin: j.terrain.origin,
    cell: j.terrain.cell,
  };
}

/** Poses from a real layout: the establishing view, the approach on foot, and one per kind of place. */
function derivePoses(L: WildLayout, g: (x: number, z: number) => number): Record<string, Pose> {
  const lm = L.landmark;
  const C: XZ = lm ? (lm.centre ?? [lm.massing[0].x, lm.massing[0].z]) : L.center;
  const D: XZ = lm?.door_dir ?? [0, -1];
  const rot = (v: XZ, deg: number): XZ => {
    const a = (deg * Math.PI) / 180;
    return [v[0] * Math.cos(a) - v[1] * Math.sin(a), v[0] * Math.sin(a) + v[1] * Math.cos(a)];
  };
  const tall = lm ? Math.max(...lm.massing.map((m) => m.h_total ?? m.h + 2)) : 4;
  const out: Record<string, Pose> = {};
  const w = rot(D, 38);
  out.wide = { from: [C[0] + w[0] * 105, C[1] + w[1] * 105, 42], to: [C[0], C[1], tall * 0.4] };
  const door = lm?.door ?? C;
  out.approach = { from: [door[0] + D[0] * 34, door[1] + D[1] * 34, 1.7], to: [C[0], C[1], tall * 0.45], fov: 0.95 };
  const s = rot(D, 125);
  out.side = { from: [C[0] + s[0] * 40, C[1] + s[1] * 40, 1.7], to: [C[0], C[1], Math.min(4, tall * 0.4)] };
  if (L.sea_level !== null && L.water_bearing !== null && L.water_bearing !== undefined) {
    const b = (L.water_bearing * Math.PI) / 180;
    const sea: XZ = [Math.sin(b), -Math.cos(b)];
    out.sea = { from: [C[0] + sea[0] * 240, C[1] + sea[1] * 240, L.sea_level + 16], fromAbs: true, to: [C[0], C[1], 8] };
    if (L.cliff && L.cliff.length > 1) {
      // the cliff point nearest the landmark, a step inland, looking along the face and down
      let bi = 0;
      let bd = Infinity;
      L.cliff.forEach((p, i) => {
        const d = Math.hypot(p[0] - C[0], p[1] - C[1]);
        if (d < bd) {
          bd = d;
          bi = i;
        }
      });
      const p = L.cliff[bi];
      const q = L.cliff[Math.min(L.cliff.length - 1, bi + 30)];
      out.edge = { from: [p[0] - sea[0] * 2, p[1] - sea[1] * 2, 1.8], to: [q[0] + sea[0] * 25, q[1] + sea[1] * 25, L.sea_level + 2], toAbs: true };
      // the hero shots: from offshore along the coast (tower, cliff face, surf),
      // and from the clifftop looking along the edge to the tower
      const t0 = L.cliff[Math.max(0, bi - 8)];
      const t1 = L.cliff[Math.min(L.cliff.length - 1, bi + 8)];
      const tl = Math.hypot(t1[0] - t0[0], t1[1] - t0[1]) || 1;
      const T: XZ = [(t1[0] - t0[0]) / tl, (t1[1] - t0[1]) / tl];
      out.hero = { from: [C[0] + sea[0] * 150 + T[0] * 130, C[1] + sea[1] * 150 + T[1] * 130, L.sea_level + 30], fromAbs: true, to: [p[0] + sea[0] * 10, p[1] + sea[1] * 10, -12], toAbs: true, fov: 0.85 };
      out.clifftop = { from: [p[0] - sea[0] * 5 - T[0] * 70, p[1] - sea[1] * 5 - T[1] * 70, 1.8], to: [C[0] + sea[0] * 6, C[1] + sea[1] * 6, 6], fov: 0.95 };
      out.foot = { from: [p[0] + sea[0] * 70 + (q[0] - p[0]) * 0.3, p[1] + sea[1] * 70 + (q[1] - p[1]) * 0.3, L.sea_level + 3], fromAbs: true, to: [p[0], p[1], L.sea_level + 25], toAbs: true };
    }
  }
  const leafy = L.stands.filter((st) => st.species === 'oak' || st.species === 'lime' || st.species === 'birch');
  const deep = leafy.map((st) => ({ st, d: Math.hypot(st.x - C[0], st.z - C[1]) })).filter((e) => e.d > 40).sort((a, b) => a.d - b.d)[0];
  if (deep) out.wood = { from: [deep.st.x, deep.st.z, 1.7], to: [C[0], C[1], 3] };
  // the highest ground within 160 m, looking back over the place
  let hx = C[0];
  let hz = C[1];
  let hy = -Infinity;
  for (let a = 0; a < 24; a++) {
    for (let r = 60; r <= 160; r += 25) {
      const x = C[0] + Math.cos((a / 24) * Math.PI * 2) * r;
      const z = C[1] + Math.sin((a / 24) * Math.PI * 2) * r;
      const y = g(x, z);
      if (y > hy) {
        hy = y;
        hx = x;
        hz = z;
      }
    }
  }
  out.overlook = { from: [hx, hz, 2.2], to: [C[0], C[1], 2] };
  // S1b: the water works and the cave, close to (the walk's own ground answers a deck's height)
  for (const m of lm?.massing ?? []) {
    const t = ((m.yaw ?? lm!.yaw) * Math.PI) / 180;
    const O: XZ = [Math.sin(t), -Math.cos(t)];
    const X: XZ = [Math.cos(t), Math.sin(t)];
    if (m.shape === 'jetty' || m.shape === 'slip') {
      const foot: XZ = [m.x - O[0] * (m.d / 2 + 1.5), m.z - O[1] * (m.d / 2 + 1.5)];
      out.walkout = { from: [foot[0], foot[1], 1.7], to: [m.x + O[0] * m.d, m.z + O[1] * m.d, 0.6], fov: 0.95 };
      const side: XZ = [m.x + X[0] * 15 + O[0] * 2, m.z + X[1] * 15 + O[1] * 2];
      out.works = { from: [side[0], side[1], 4], to: [m.x, m.z, 0.3], fov: 0.85 };
    }
    if (m.shape === 'raft') {
      const end: XZ = [m.x - O[0] * (m.d / 2 + 2.0), m.z - O[1] * (m.d / 2 + 2.0)];
      out.raft = { from: [end[0], end[1], 1.7], to: [m.x + O[0] * 30, m.z + O[1] * 30, 2.5], fov: 1.0 };
    }
    if (m.shape === 'box' && (m.stilts_h ?? 0) > 0) {
      const p: XZ = [m.x + O[0] * 9 + X[0] * 7, m.z + O[1] * 9 + X[1] * 7];
      out.stilts = { from: [p[0], p[1], 1.7], to: [m.x, m.z, 1.6], fov: 0.95 };
    }
    if (m.shape === 'cave_mouth') {
      out.cave = { from: [m.x + O[0] * 16 + X[0] * 3, m.z + O[1] * 16 + X[1] * 3, 1.7], to: [m.x, m.z, 2.2], fov: 0.95 };
      out.cavewide = { from: [m.x + O[0] * 45 + X[0] * 20, m.z + O[1] * 45 + X[1] * 20, 14], to: [m.x, m.z, 6], fov: 0.9 };
    }
  }
  return out;
}

declare global {
  interface Window {
    __wild?: {
      ready: boolean;
      error: string | null;
      poses: string[];
      pose(name: string): boolean;
      stats(): Record<string, unknown>;
      wild: WildScene | null;
    };
  }
}

/**
 * A SYNTHETIC BUILT GROUND (PLAN_WILD W1's seam, `?place=hills+built`): a cross of setts streets, a
 * flagged court, a gravel yard, a trodden patch and a footprint with its dark foot, about the centre -
 * so field U and the WILDBUILT shader can be seen before a settlement hosts wild (W2).
 */
function synthBuilt(c: XZ): BuiltGround {
  const n = 512;
  const span = 160;
  const [x0, z0] = [c[0] - span / 2, c[1] - span / 2];
  const box = (x: number, z: number, a: number, b: number, e: number, f: number) => {
    const dx = Math.max(a - x, x - b);
    const dz = Math.max(e - z, z - f);
    return Math.hypot(Math.max(dx, 0), Math.max(dz, 0)) + Math.min(Math.max(dx, dz), 0);
  };
  const foot = (x: number, z: number) => box(x - c[0], z - c[1], 20, 30, -30, -20);
  const data = new Uint8Array(n * n * 4);
  for (let w = 0; w < n; w++) {
    for (let k = 0; k < n; k++) {
      const x = x0 + ((k + 0.5) / n) * span - c[0];
      const z = z0 + ((w + 0.5) / n) * span - c[1];
      const flag = box(x, z, 20, 40, 10, 30);
      const grav = box(x, z, -40, -20, 10, 30);
      const d = Math.min(Math.min(Math.abs(x), Math.abs(z)) - 3 + (Math.max(Math.abs(x), Math.abs(z)) > 70 ? 99 : 0), flag, grav);
      const o = (w * n + k) * 4;
      const fd = foot(x + c[0], z + c[1]);
      data[o] = Math.round(Math.min(1, Math.max(0, (8 - d) / 12)) * 255);
      data[o + 1] = Math.round(Math.max(0, 1 - Math.hypot(x + 25, z + 25) / 10) * 255);
      data[o + 2] = fd > 0 ? Math.round(Math.max(0, 1 - fd / 1.5) * 255) : 0;
      data[o + 3] = fd <= 0 ? BUILT_FLOOR.roof : flag <= 0.5 ? BUILT_FLOOR.flags : grav <= 0.5 ? BUILT_FLOOR.gravel : BUILT_FLOOR.setts;
    }
  }
  return {
    field: { data, n, x0, z0, span },
    keepOut: foot,
    extent: { x0: c[0] - 80, z0: c[1] - 80, x1: c[0] + 80, z1: c[1] + 80 },
    trees: [{ sp: 'oak', x: c[0] - 10, z: c[1] + 45, h: 11 }, { sp: 'lime', x: c[0] + 10, z: c[1] + 45, h: 10 }],
    datumY: 0,
  };
}

const q = new URLSearchParams(location.search);
const placeQ = q.get('place') ?? 'cliffs';
const withBuilt = placeQ.endsWith('+built');
const placeKey = withBuilt ? placeQ.slice(0, -'+built'.length) : placeQ;
const date = q.get('date') ?? '1066-07-15';
const time = q.get('time') ?? '12:00';
const snowQ = Number(q.get('snow') ?? '0');
const quality = (q.get('quality') === 'medium' ? 'medium' : 'high') as 'medium' | 'high';

const api: NonNullable<Window['__wild']> = {
  ready: false,
  error: null,
  poses: [],
  pose: () => false,
  stats: () => ({}),
  wild: null,
};
window.__wild = api;

async function main(): Promise<void> {
  noteDate(date);
  noteClock(time);
  const canvas = document.getElementById('renderCanvas') as HTMLCanvasElement;
  const { engine, kind } = await createEngine(canvas);
  const scene = new Scene(engine);
  const atmos = installAtmosphere(scene, { tier: 'settlement' });
  atmos.setScale(600);
  const perf = new PerfHUD(kind, document.body);
  perf.watch(scene, 'wild');

  const t0 = performance.now();
  const place = REAL.includes(placeKey) ? await loadReal(placeKey) : PLACES[placeKey]?.();
  if (!place) throw new Error(`unknown place ${placeKey}`);
  const tSynth = performance.now() - t0;
  const hf = new Heightfield(place.heights, place.side, place.side);
  const month = Number(date.split('-')[1]) || 7;

  const camera = new ArcRotateCamera('cam', -2, 1.1, 100, Vector3.Zero(), scene);
  camera.minZ = 0.3;
  camera.maxZ = 4000;
  camera.fov = 0.8;
  camera.attachControl(canvas, true);
  scene.activeCamera = camera;

  const t1 = performance.now();
  const wild = buildWildScene(scene, {
    terrain: hf,
    layout: place.layout,
    season: { month, snow: snowQ },
    quality,
    sun: atmos.sun!,
    shadows: null,
    terrainOrigin: place.origin,
    terrainCell: place.cell,
    built: withBuilt ? synthBuilt(place.layout.center) : null,
  });
  // the set-pieces, laid as the interior tier lays them (WildScene.placeSetPiece)
  for (const pr of place.props ?? []) wild.placeSetPiece(pr.name, pr.x, pr.z, pr.yaw);
  const tBuild = performance.now() - t1;
  api.wild = wild;
  if (!Object.keys(place.poses).length) place.poses = derivePoses(place.layout, (x, z) => wild.groundAt(x, z));
  const [cx, cz] = place.layout.center;
  installSunShadows(scene, atmos.sun, {
    tier: 'settlement',
    extent: 320,
    centre: { x: cx, z: cz },
    casters: wild.shadowCasters(),
    receivers: wild.groundMeshes,
  });
  scene.onBeforeRenderObservable.add(() => wild.setSky(atmos.state));

  const ground = (x: number, z: number) => wild.groundAt(x, z);
  const setPose = (p: Pose) => {
    const fy = p.fromAbs ? p.from[2] : ground(p.from[0], p.from[1]) + p.from[2];
    const ty = p.toAbs ? p.to[2] : ground(p.to[0], p.to[1]) + p.to[2];
    camera.setTarget(new Vector3(p.to[0], ty, p.to[1]));
    camera.setPosition(new Vector3(p.from[0], fy, p.from[1]));
    camera.fov = p.fov ?? 0.8;
  };
  api.poses = Object.keys(place.poses);
  api.pose = (name: string) => {
    const p = place.poses[name];
    if (!p) return false;
    setPose(p);
    return true;
  };
  api.stats = () => {
    const s = perf.sample() as unknown as Record<string, unknown>;
    let geomBytes = 0;
    for (const m of scene.meshes) {
      try {
        const nv = m.getTotalVertices();
        const g = (m as unknown as { geometry?: { getVerticesDataKinds(): string[]; getVertexBuffer(k: string): { getSize(): number } | null } }).geometry;
        if (g) for (const k of g.getVerticesDataKinds()) geomBytes += nv * (g.getVertexBuffer(k)?.getSize() ?? 0) * 4;
        geomBytes += m.getTotalIndices() * 4;
        const ti = (m as unknown as { thinInstanceCount?: number }).thinInstanceCount ?? 0;
        geomBytes += ti * 20 * 4;
      } catch {
        /* a mesh mid-dispose */
      }
    }
    // THE WALK on the water works (S1b): the interior tier's own standable test
    // (water deeper than 0.35 m refused, a slope past 1.1 refused) along each
    // deck's centre line and just off its edges
    const walk: Record<string, { on: string; off: string }> = {};
    const standable = (x: number, z: number) => {
      const h = wild.groundAt(x, z);
      const w = wild.waterAt(x, z);
      if (w && w.level - h > 0.35) return false;
      const sx = (wild.groundAt(x + 1, z) - wild.groundAt(x - 1, z)) / 2;
      const sz = (wild.groundAt(x, z + 1) - wild.groundAt(x, z - 1)) / 2;
      return Math.hypot(sx, sz) <= 1.1;
    };
    for (const m of place.layout.landmark?.massing ?? []) {
      if (m.shape !== 'jetty' && m.shape !== 'raft' && m.shape !== 'slip') continue;
      const t = ((m.yaw ?? 0) * Math.PI) / 180;
      const O = [Math.sin(t), -Math.cos(t)];
      const X = [Math.cos(t), Math.sin(t)];
      let on = '';
      let off = '';
      for (let a = -m.d / 2 + 0.3; a <= m.d / 2 - 0.3; a += 1.0) {
        on += standable(m.x + O[0] * a, m.z + O[1] * a) ? '#' : '.';
        off += standable(m.x + O[0] * a + X[0] * (m.w / 2 + 0.7), m.z + O[1] * a + X[1] * (m.w / 2 + 0.7)) ? '#' : '.';
      }
      walk[`${m.shape}@${m.x.toFixed(0)},${m.z.toFixed(0)}`] = { on, off };
    }
    return {
      ...s,
      walk,
      geometryMB: Math.round(geomBytes / (1024 * 1024)),
      synthMs: Math.round(tSynth),
      buildMs: Math.round(tBuild),
      meshes: scene.meshes.length,
      place: placeKey,
      date,
      time,
      snow: snowQ,
    };
  };
  setPose(place.poses[q.get('pose') ?? api.poses[0]]);

  engine.runRenderLoop(() => {
    scene.render();
    perf.markFrame();
  });
  window.addEventListener('resize', () => engine.resize());

  // ready once every material compiled and every texture is in
  await scene.whenReadyAsync();
  for (let i = 0; i < 10; i++) await new Promise((r) => requestAnimationFrame(r));
  api.ready = true;
  if (q.get('info') === '1') {
    const el = document.getElementById('info');
    if (el) el.textContent = `${place.label} · ${date} ${time} · snow ${snowQ} · ${kind}`;
  }
  console.info(`[sandbox] ${placeKey} ready: synth ${Math.round(tSynth)} ms, build ${Math.round(tBuild)} ms`);
}

main().catch((err: unknown) => {
  console.error('[sandbox] failed:', err);
  api.error = String((err as Error)?.stack ?? err);
});
