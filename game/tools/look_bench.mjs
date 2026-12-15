/**
 * look_bench.mjs — the browser half of the look bench. Started by
 * look_bench.py, which has already booted THIS checkout's backend on a world
 * copy and written the job file this script reads:
 *
 *   node game/tools/look_bench.mjs <job.json>
 *
 * It serves THIS checkout's game/ with vite and drives headless Chromium
 * through the Playwright LIBRARY, with every package taken from the MAIN
 * checkout's game/node_modules BY ABSOLUTE PATH. A worktree has no
 * node_modules and must never get one: a junction there is followed by
 * `git worktree remove`, which has emptied the real directory twice. So:
 *
 *   - vite and playwright are imported from MAIN/game/node_modules by file URL;
 *   - vite runs from an inline config (configFile: false) whose root is this
 *     checkout's game/, and a resolveId plugin re-resolves every bare import
 *     of a package.json dependency AS IF it were imported from MAIN/game, so
 *     node resolution finds MAIN/game/node_modules without a link on disk;
 *   - this checkout's own vite.config.* is still honoured: it is transpiled,
 *     its bare imports are pointed at MAIN/game/node_modules, and it is merged
 *     under the bench's overrides (port, cacheDir, fs.allow, no HMR/watch);
 *   - vite's cacheDir (pre-bundled deps) lives in the caller's scratch dir,
 *     never in <checkout>/game/node_modules/.vite.
 *
 * For each scene: optionally stand the player there (/api/dev/teleport — the
 * presence view, with the street life), goto() the tier, wait for the scene
 * to settle, set a FIXED camera pose on the tier's CameraRig, and write a PNG
 * plus a JSON of perf numbers (PerfHUD.sample() and a few more).
 *
 * A job with `stateRun` (look_bench.py --state) runs a STATE recipe instead:
 * the world is already staged (look_bench_states.py), and the recipe plays
 * the moment the way a player would — the JourneyBar's Edit route and The
 * evening, the HUD's own buttons with /api/tick held in flight, the muster
 * card fed by idle pulses THIS script sends (the client's pulse loop is off
 * under webdriver, by design; nothing here turns it on). Each shot writes a
 * PNG and a JSON: the DOM rects of the HUD pieces and panels with every
 * overlap between them, the panels' text, and the world labels on screen
 * (Babylon GUI TextBlocks, measured) with their overlaps.
 */
import fs from 'node:fs';
import path from 'node:path';
import { builtinModules, createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const jobPath = process.argv[2];
if (!jobPath) {
  console.error('usage: node look_bench.mjs <job.json>  (look_bench.py writes the job)');
  process.exit(2);
}
const job = JSON.parse(fs.readFileSync(jobPath, 'utf8'));
const MAIN_GAME = job.mainGame;
const WT_GAME = job.wtGame;
const NM = path.join(MAIN_GAME, 'node_modules');
const VITE_ENTRY = path.join(NM, 'vite', 'dist', 'node', 'index.js');
const PW_ENTRY = path.join(NM, 'playwright', 'index.mjs');
const log = (...a) => console.log('[look-bench]', ...a);

for (const [what, p] of [['vite', VITE_ENTRY], ['playwright', PW_ENTRY]]) {
  if (!fs.existsSync(p)) {
    console.error(`[look-bench] ${what} not found at ${p} — the MAIN checkout's game/node_modules ` +
      'is what this bench runs on (never npm install in a worktree)');
    process.exit(2);
  }
}
const vite = await import(pathToFileURL(VITE_ENTRY).href);
const { chromium } = await import(pathToFileURL(PW_ENTRY).href);
// --zfight: the flicker detector and the static coplanar scan (look_bench_zfight.mjs).
const { zfightConfig, zfightShot, zfightStatic, zfightReport } = await import(
  new URL('./look_bench_zfight.mjs', import.meta.url).href);
const ZF = zfightConfig(job);

// ---------------------------------------------------------------------------
// vite, serving this checkout's game/ on MAIN's node_modules
// ---------------------------------------------------------------------------

const pkgOf = (id) => (id.startsWith('@') ? id.split('/').slice(0, 2).join('/') : id.split('/')[0]);
const isInside = (p, dir) => {
  const r = path.relative(dir, p);
  return !!r && !r.startsWith('..') && !path.isAbsolute(r);
};

/** Every dependency either package.json names that MAIN/game/node_modules holds. */
function dependencyNames() {
  const names = new Set();
  for (const pj of [path.join(MAIN_GAME, 'package.json'), path.join(WT_GAME, 'package.json')]) {
    try {
      const p = JSON.parse(fs.readFileSync(pj, 'utf8'));
      for (const k of ['dependencies', 'devDependencies', 'optionalDependencies']) {
        for (const n of Object.keys(p[k] ?? {})) names.add(n);
      }
    } catch {
      /* a missing package.json simply contributes nothing */
    }
  }
  return new Set([...names].filter((n) => fs.existsSync(path.join(NM, n))));
}

/**
 * Bare imports of a dependency from OUTSIDE node_modules (this checkout's
 * src/) are re-resolved with an importer inside MAIN/game, so vite's own node
 * resolution — package exports, deep imports, the dep optimizer — runs
 * exactly as it does in the main checkout. Imports made from inside
 * node_modules already resolve and are left alone.
 */
function mainNodeModules(deps) {
  const fakeImporter = path.join(MAIN_GAME, 'package.json');
  return {
    name: 'look-bench:main-node-modules',
    enforce: 'pre',
    async resolveId(id, importer, options) {
      if (!id || id.startsWith('\0') || id.startsWith('.') || id.startsWith('/')) return null;
      if (!deps.has(pkgOf(id))) return null;
      if (importer && isInside(importer.replace(/[?#].*$/, ''), NM)) return null;
      return this.resolve(id, fakeImporter, { ...options, skipSelf: true });
    },
  };
}

/** This checkout's vite.config.*, transpiled and pointed at MAIN's node_modules. */
async function worktreeViteConfig(scratch) {
  const names = ['vite.config.ts', 'vite.config.mts', 'vite.config.js', 'vite.config.mjs'];
  const file = names.map((n) => path.join(WT_GAME, n)).find((p) => fs.existsSync(p));
  if (!file) return { file: null, config: {} };
  const src = fs.readFileSync(file, 'utf8');
  const { code } = await vite.transformWithOxc(src, file, {
    lang: /\.m?ts$/.test(file) ? 'ts' : 'js',
  });
  const req = createRequire(path.join(MAIN_GAME, 'package.json'));
  const rewritten = code.replace(
    /(\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)(['"])([^'"]+)\2/g,
    (m, pre, q, spec) => {
      if (spec.startsWith('node:') || builtinModules.includes(spec)) return m;
      if (spec.startsWith('.')) {
        return pre + q + pathToFileURL(path.resolve(path.dirname(file), spec)).href + q;
      }
      if (spec === 'vite') return pre + q + pathToFileURL(VITE_ENTRY).href + q;
      try {
        return pre + q + pathToFileURL(req.resolve(spec)).href + q;
      } catch (err) {
        throw new Error(`${path.basename(file)} imports '${spec}', which MAIN/game/node_modules ` +
          `cannot resolve: ${err.message}`);
      }
    },
  );
  const out = path.join(scratch, 'vite.config.worktree.mjs');
  fs.writeFileSync(out, `// generated by look_bench.mjs from ${file}\n${rewritten}`);
  const mod = await import(`${pathToFileURL(out).href}?t=${Date.now()}`);
  let config = mod.default ?? {};
  if (typeof config === 'function') {
    config = await config({ command: 'serve', mode: 'development', isSsrBuild: false, isPreview: false });
  }
  return { file, config };
}

async function startVite() {
  fs.mkdirSync(job.viteCacheDir, { recursive: true });
  const deps = dependencyNames();
  const { file, config: user } = await worktreeViteConfig(job.viteCacheDir);
  const bench = {
    root: WT_GAME,
    cacheDir: job.viteCacheDir,
    clearScreen: false,
    logLevel: 'warn',
    plugins: [mainNodeModules(deps)],
    server: {
      host: '127.0.0.1',
      port: job.vitePort,
      strictPort: true,
      hmr: false,
      fs: { strict: true, allow: [WT_GAME, NM, job.viteCacheDir] },
    },
  };
  const merged = vite.mergeConfig(user, bench);
  // mergeConfig skips null overrides, so these are set after the merge: no
  // file watcher (the bench serves a fixed tree, and the watcher would crawl
  // test/out) and the inline config is the whole config.
  merged.server.watch = null;
  merged.configFile = false;
  const server = await vite.createServer(merged);
  await server.listen();
  log(`vite ${vite.version} serving ${WT_GAME} on :${job.vitePort}` +
    ` (config ${file ? path.basename(file) : 'none'}; ${deps.size} packages from ${NM})`);
  return server;
}

// ---------------------------------------------------------------------------
// the page
// ---------------------------------------------------------------------------

/** Wait until no backend request has been in flight for `quietMs`. */
function networkTracker(page) {
  let inflight = 0;
  let last = Date.now();
  const isApi = (r) => r.url().startsWith(job.backendUrl);
  page.on('request', (r) => { if (isApi(r)) { inflight++; last = Date.now(); } });
  const done = (r) => { if (isApi(r)) { inflight = Math.max(0, inflight - 1); last = Date.now(); } };
  page.on('requestfinished', done);
  page.on('requestfailed', done);
  return async (quietMs = 800, timeoutMs = 20000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      if (inflight === 0 && Date.now() - last >= quietMs) return true;
      await page.waitForTimeout(100);
    }
    return false;
  };
}

async function settle(page, quiet, ms) {
  let ready = true;
  // How long after goto() resolves until the scene stands ready to draw
  // everything (every texture in), polled at 50 ms.
  const t0 = Date.now();
  let readyMs = null;
  try {
    await page.waitForFunction(() => {
      const s = window.__sovereign?.scene?.();
      return !!s && s.isReady() && s.textures.every((t) => t.isReady());
    }, undefined, { timeout: 45000, polling: 50 });
    readyMs = Date.now() - t0;
  } catch {
    ready = false;
  }
  const netQuiet = await quiet();
  await page.waitForTimeout(ms);
  return { sceneReady: ready, netQuiet, readyMs };
}

/** Fill in a pose recipe ('auto') from the live scene; numbers pass through. */
async function resolvePose(page, pose) {
  if (!pose.auto) return pose;
  return page.evaluate((pose) => {
    const scene = window.__sovereign.scene();
    const md = scene?.metadata ?? {};
    const preset = md.rig?.preset ?? {};
    // Every other field (hover, showUi, ...) rides through untouched.
    const { auto: _auto, ...rest } = pose;
    const out = { ...rest, name: pose.name, radius: pose.radius, alpha: pose.alpha, beta: pose.beta };
    // A null alpha / beta is the tier's OPENING view (the camera has not been
    // touched yet when a scene's first pose resolves): the county's and the
    // road's `wide` / `follow` poses are "what the player gets on arrival".
    const live = window.__sovereign.camera();
    if ((out.alpha === null || out.alpha === undefined) && live) out.alpha = live.alpha;
    if ((out.beta === null || out.beta === undefined) && live) out.beta = live.beta;
    let t = null;
    if (pose.auto === 'overworld-home') t = md.homeSeat ?? preset.homeTarget ?? preset.target;
    else if (pose.auto === 'rig-home') t = preset.target;
    else if (pose.auto === 'player') {
      // Where the player's wisp actually stands, at the rig's own focus
      // height — the camera the game gives you is glued to you.
      const p = window.__sovereign.player.world();
      if (p) t = { x: p.x, y: preset.target?.y ?? 1.1, z: p.z };
      // No one stands here (--no-presence, --zfight): the rig's own home.
      else t = preset.target ?? null;
    }
    else if (pose.auto.startsWith('mesh:')) {
      // 'mesh:<name>': a named mesh where it stands now (a soul's wisp core,
      // `wisp:live:<cid>:core` — the inn's performer), raised by `lift`.
      const m = scene?.getMeshByName(pose.auto.slice('mesh:'.length));
      if (m) {
        const p = m.getAbsolutePosition();
        t = { x: p.x, y: p.y + (pose.lift ?? 0), z: p.z };
        // `front` (radians off dead ahead): stand the camera before the body
        // as it faces now (its root's yaw; forward is (sin, cos)).
        if (typeof pose.front === 'number') {
          const yaw = m.parent?.rotation?.y ?? 0;
          out.alpha = Math.atan2(Math.cos(yaw), Math.sin(yaw)) + pose.front;
        }
      }
    }
    else if (pose.auto.startsWith('station:')) {
      // 'station:<regex>': a furnishing's click box by its station name (the
      // first by station id) — the inn's "Service Bar".
      const rx = new RegExp(pose.auto.slice('station:'.length), 'i');
      const hit = scene.meshes
        .filter((m) => m.isEnabled() && m.metadata?.station && rx.test(m.metadata.station.name ?? ''))
        .sort((a, b) => String(a.metadata.station.id).localeCompare(String(b.metadata.station.id)))[0];
      if (hit) {
        const q = hit.getBoundingInfo().boundingBox.centerWorld;
        t = { x: q.x, y: q.y + (pose.lift ?? 0), z: q.z };
      }
    }
    else if (pose.auto.startsWith('marker:')) {
      // 'marker:<kind>': the first map marker of that kind by name (the
      // overworld lists them on scene.metadata.mapMarkers) — a close look at
      // one city, one inn, one mine, stable across runs on one world.
      const kind = pose.auto.slice('marker:'.length);
      const pick = (md.mapMarkers ?? [])
        .filter((m) => m.kind === kind)
        .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : a.x - b.x))[0];
      if (pick) t = { x: pick.x, y: pick.y, z: pick.z };
    }
    if (!t) throw new Error(`pose recipe ${pose.auto}: nothing to aim at`);
    out.target = [t.x, t.y, t.z];
    // radius null = the rig's opening radius; `radiusFrac` scales it (the
    // county's oblique pose is 0.45 of its opening radius, whatever the
    // county's size). The numbers land in scenes.json, so a rerun is pinned.
    if (out.radius === null || out.radius === undefined) out.radius = preset.radius * (pose.radiusFrac ?? 1);
    // aimAt: stand the camera on the far side of a ground point, looking at
    // the target past it (alphaOffset swings it off that line).
    if (pose.aimAt) {
      out.alpha = Math.atan2(pose.aimAt[1] - t.z, pose.aimAt[0] - t.x) + (pose.alphaOffset ?? 0);
    }
    return out;
  }, pose);
}

/**
 * Put the camera EXACTLY on the pose and keep it there. The rig eases every
 * frame toward its goals and re-imposes pitch from zoom (CameraRig.update),
 * so the goals, the pitch override and the camera itself are all written.
 * cinematicHold is the flag other systems check before they move the camera.
 */
async function applyPose(page, pose) {
  return page.evaluate((pose) => {
    const scene = window.__sovereign.scene();
    const rig = scene?.metadata?.rig;
    if (!rig) return { ok: false, why: 'the scene has no camera rig' };
    const cam = rig.camera;
    const preset = rig.preset ?? {};
    let [x, y, z] = pose.target;
    // A rig that glues its focus to the ground re-derives y every frame.
    if (typeof preset.heightAt === 'function') y = preset.heightAt(x, z);
    else if (y === null || y === undefined) y = cam.target.y;
    rig.cinematicHold = true;
    if (typeof rig.setBetaOverride === 'function') rig.setBetaOverride(pose.beta);
    const goal = cam.target.clone();
    goal.set(x, y, z);
    if ('targetGoal' in rig && 'radiusGoal' in rig && 'alphaGoal' in rig) {
      rig.targetGoal = goal.clone();
      rig.radiusGoal = pose.radius;
      rig.alphaGoal = pose.alpha;
    } else {
      rig.moveTo(goal, pose.radius);
      rig.orbitTo(pose.alpha);
    }
    cam.target.copyFrom(goal);
    cam.radius = pose.radius;
    cam.alpha = pose.alpha;
    cam.beta = pose.beta;
    return { ok: true };
  }, pose);
}

async function readCamera(page, pose) {
  return page.evaluate((pose) => {
    const c = window.__sovereign.camera();
    if (!c) return null;
    const err = Math.max(
      Math.abs(c.radius - pose.radius),
      Math.abs(c.alpha - pose.alpha),
      Math.abs(c.beta - pose.beta),
      Math.abs(c.target[0] - pose.target[0]),
      Math.abs(c.target[2] - pose.target[2]),
    );
    return { ...c, converged: err < 1e-2, maxError: err };
  }, pose);
}

/** PerfHUD.sample() plus vertex counts and the scene's inventory. */
async function perfSample(page) {
  return page.evaluate(() => {
    const sov = window.__sovereign;
    const s = sov.scene();
    const stats = sov.stats();
    const active = s.getActiveMeshes();
    let activeVertices = 0;
    let activeVerticesDrawn = 0;
    let thinInstances = 0;
    for (let i = 0; i < active.length; i++) {
      const m = active.data[i];
      const v = m.getTotalVertices();
      const n = m.thinInstanceCount || 0;
      activeVertices += v;
      activeVerticesDrawn += n > 0 ? v * n : v;
      thinInstances += n;
    }
    const engine = s.getEngine();
    const info = typeof engine.getGlInfo === 'function' ? engine.getGlInfo() : null;
    return {
      ...stats,
      activeVertices,
      activeVerticesDrawn,
      thinInstances,
      materials: s.materials.length,
      lights: s.lights.length,
      shadowGenerators: s.lights.filter((l) => l.getShadowGenerator?.()).length,
      particleSystems: s.particleSystems.length,
      renderWidth: engine.getRenderWidth(),
      renderHeight: engine.getRenderHeight(),
      renderer: info ? `${info.vendor} | ${info.renderer}` : null,
    };
  });
}

/**
 * W0 VRAM ESTIMATE (MB): every internal texture the engine holds (scene textures
 * AND shadow maps / render targets, deduped) at width x height x layers x bytes
 * per texel x 1.33 when mipped (x6 for cubes, + MSAA renderbuffers), plus every
 * mesh geometry's vertex buffers (deduped by buffer) and index buffer
 * (2 or 4 B), plus thin-instance matrices (64 B each). It cannot see driver
 * padding, compressed-format rounding, the canvas/swapchain, or GPU-side copies.
 */
async function vramEstimate(page) {
  return page.evaluate(() => {
    const s = window.__sovereign.scene();
    const eng = s.getEngine();
    const texel = (t) => {
      // Babylon formats: 0 alpha, 1 luminance, 2 lum+alpha, 4 rgb, 5 rgba, 6 r, 7 rg
      const f = t.format;
      const ch = f === 0 || f === 1 || f === 6 ? 1 : f === 2 || f === 7 ? 2 : 4;
      const per = t.type === 1 ? 4 : t.type === 2 || t.type === 3 ? 2 : 1; // float / half-float / byte
      return t._compression ? 0.5 : ch * per;
    };
    let texB = 0;
    const seen = new Set();
    const counted = [];
    for (const t of eng._internalTexturesCache ?? []) {
      if (seen.has(t)) continue;
      seen.add(t);
      const w = t.width || 0, h = t.height || 0;
      const layers = (t.isCube ? 6 : 1) * Math.max(1, t.depth || 1);
      let b = w * h * layers * texel(t) * (t.generateMipMaps ? 1.33 : 1);
      if (t.samples > 1) b += w * h * 4 * t.samples;
      texB += b;
      counted.push({ n: t.url || t.label || '', w, h, mb: b / 1048576 });
    }
    let bufB = 0;
    const bufs = new Set();
    const geos = new Set();
    for (const m of s.meshes) {
      const g = m.geometry;
      if (g && !geos.has(g)) {
        geos.add(g);
        for (const vb of Object.values(g.getVertexBuffers() ?? {})) {
          const buf = vb.getBuffer();
          if (!buf || bufs.has(buf)) continue;
          bufs.add(buf);
          const d = vb.getData();
          bufB += d ? (d.byteLength ?? d.length * 4) : g.getTotalVertices() * vb.getSize() * 4; // CPU copy released: f32 guess
        }
        const idx = g.getIndices();
        if (idx) bufB += idx.length * (g.getTotalVertices() > 65535 ? 4 : 2);
      }
      bufB += (m.thinInstanceCount || 0) * 64;
    }
    counted.sort((a, b) => b.mb - a.mb);
    return {
      vram: Math.round((texB + bufB) / 1048576),
      vramTexMB: Math.round(texB / 1048576),
      vramBufMB: Math.round(bufB / 1048576),
      vramTop: counted.slice(0, 5).map((c) => `${c.n.slice(-40)} ${c.w}x${c.h} ${c.mb.toFixed(1)}MB`),
    };
  });
}

/**
 * Approximate frame cost: N synchronous scene.render() calls closed by a
 * 1-pixel readback (which waits for the GPU), averaged. Run AFTER the
 * screenshot — it advances the scene's animations.
 */
async function renderCost(page, n = 20) {
  return page.evaluate((n) => {
    const s = window.__sovereign.scene();
    const gl = s.getEngine()._gl;
    const px = new Uint8Array(4);
    s.render();
    if (gl) gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
    const t0 = performance.now();
    for (let i = 0; i < n; i++) s.render();
    if (gl) gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
    return Math.round(((performance.now() - t0) / n) * 100) / 100;
  }, n);
}

/**
 * The building menu keys on `pick.pickedMesh === bodySource` (the mesh named
 * 'buildings'), through an UNFILTERED scene.pick (core/interact onRightClick).
 * So: every pickable mesh by name (a decorative mesh left pickable would
 * steal clicks off a facade), and the same pick fired at the projected
 * centre of a spread of building instances. Misses onto another mesh are
 * listed by name — a roof or a trim there is a regression; the terrain or a
 * soul standing in front is just the view.
 */
async function pickCheck(page) {
  return page.evaluate(() => {
    const s = window.__sovereign.scene();
    const body = s?.getMeshByName('buildings');
    if (!body) return { ok: false, why: 'no mesh named buildings' };
    const all = s.meshes.filter((m) => m.isPickable && m.isEnabled() && m.isVisible).map((m) => m.name);
    // Souls are pickable by design (hail, talk); count them, name the rest.
    const souls = all.filter((n) => n.startsWith('wisp:')).length;
    const pickable = all.filter((n) => !n.startsWith('wisp:'));
    const mats = body.thinInstanceGetWorldMatrices();
    const cam = s.activeCamera;
    const eng = s.getEngine();
    const w = eng.getRenderWidth();
    const h = eng.getRenderHeight();
    const V3 = cam.position.constructor;
    const M = mats[0].constructor;
    const vp = cam.viewport.toGlobal(w, h);
    const tm = s.getTransformMatrix();
    const step = Math.max(1, Math.floor(mats.length / 60));
    const out = { ok: true, pickable, soulPickables: souls, instances: mats.length, tried: 0, body: 0, sameInstance: 0, other: {} };
    for (let i = 0; i < mats.length; i += step) {
      const c = mats[i].getTranslation();
      const p = V3.Project(c, M.Identity(), tm, vp);
      if (!(p.x > 2 && p.y > 2 && p.x < w - 2 && p.y < h - 2 && p.z > 0 && p.z < 1)) continue;
      out.tried++;
      const hit = s.pick(p.x, p.y);
      const name = hit?.pickedMesh?.name ?? '(nothing)';
      if (hit?.pickedMesh === body) {
        out.body++;
        if (hit.thinInstanceIndex === i) out.sameInstance++;
      } else {
        out.other[name] = (out.other[name] ?? 0) + 1;
      }
    }

    // GROUND CLICKS. "Walk here" and the ground's right-click menu key on
    // `pickedMesh.name === 'terrain'` through the same unfiltered pick, so
    // anything pickable standing on the grass would steal them. Two probes:
    // a 12 x 7 grid over the view (every hit must be the terrain, a building
    // or a soul — never dressing or anything else), and the projected foot
    // of the dressing instances in view (a trunk's, a stall's, a hurdle's):
    // those must land on the terrain or a building behind, never on the
    // dressing itself and never on nothing.
    // (the ground: the old terrain mesh, or the open country's chunks round castle grounds, PLAN_WILD W2)
    const isGround = (n) => n === 'terrain' || n.startsWith('wild:ground:');
    const allowed = (n) => isGround(n) || n === 'buildings' || n.startsWith('wisp:') || n === '(nothing)';
    const ground = { gridTried: 0, gridTerrain: 0, gridOther: {}, dressTried: 0, dressTerrain: 0, dressOther: {} };
    for (let gy = 0; gy < 7; gy++) {
      for (let gx = 0; gx < 12; gx++) {
        const px = ((gx + 0.5) / 12) * w;
        const py = ((gy + 0.5) / 7) * h;
        const hit = s.pick(px, py);
        const name = hit?.pickedMesh?.name ?? '(nothing)';
        ground.gridTried++;
        if (isGround(name)) ground.gridTerrain++;
        if (!allowed(name)) ground.gridOther[name] = (ground.gridOther[name] ?? 0) + 1;
      }
    }
    const dressing = s.meshes.filter((m) => m.name.startsWith('dress:') && m.isEnabled() && m.thinInstanceCount > 0);
    for (const m of dressing) {
      if (m.isPickable) ground.dressOther[`${m.name} (isPickable)`] = 1;
      // A crown's origin is its base, metres up in the air (a ray through it
      // can sail past the far edge of the ground); its trunk marks the foot.
      if (m.name === 'dress:crowns' || m.name === 'dress:crownShadows') continue;
      const ms = m.thinInstanceGetWorldMatrices();
      const stride = Math.max(1, Math.floor(ms.length / 12));
      for (let i = 0; i < ms.length; i += stride) {
        const c = ms[i].getTranslation();
        const p = V3.Project(c, M.Identity(), tm, vp);
        if (!(p.x > 2 && p.y > 2 && p.x < w - 2 && p.y < h - 2 && p.z > 0 && p.z < 1)) continue;
        ground.dressTried++;
        const hit = s.pick(p.x, p.y);
        const name = hit?.pickedMesh?.name ?? '(nothing)';
        if (isGround(name)) ground.dressTerrain++;
        if (!isGround(name) && name !== 'buildings' && !name.startsWith('wisp:')) {
          const key = `${name} <- ${m.name}`;
          ground.dressOther[key] = (ground.dressOther[key] ?? 0) + 1;
          (ground.missAt ??= []).length < 8 && ground.missAt.push([Math.round(c.x * 10) / 10, Math.round(c.y * 100) / 100, Math.round(c.z * 10) / 10]);
        }
      }
    }
    out.ground = ground;
    out.groundOk = Object.keys(ground.gridOther).length === 0 && Object.keys(ground.dressOther).length === 0;
    return out;
  });
}

/**
 * A pose may ask for the mouse to rest over something before the shot, so a
 * hover label is in the picture: `hover: 'marker'` takes the map marker the
 * tier lists on scene.metadata.mapMarkers ({name, kind, x, y, z}) nearest the
 * pose's target (plus an optional `hoverNear: [dx, dz]` offset), skipping any
 * whose name is in `hoverSkip`; `hoverAt: [x, y, z]` is a fixed world point.
 * A scene that lists no markers falls back to `hoverAt`, then the target.
 * Returns the screen point and what was aimed at, or null.
 */
async function resolveHover(page, pose) {
  if (!pose.hover && !pose.hoverAt) return null;
  return page.evaluate((pose) => {
    const scene = window.__sovereign.scene();
    const cam = scene?.activeCamera;
    if (!scene || !cam) return null;
    const engine = scene.getEngine();
    const w = engine.getRenderWidth();
    const h = engine.getRenderHeight();
    const V = cam.position.constructor; // Vector3, without importing Babylon here
    const project = (p) => {
      const v = V.Project(new V(p[0], p[1], p[2]), scene.getTransformMatrix().constructor.Identity(),
        scene.getTransformMatrix(), cam.viewport.toGlobal(w, h));
      return [v.x, v.y, v.z];
    };
    const onScreen = (s) => s[2] > 0 && s[2] < 1 && s[0] > 8 && s[0] < w - 8 && s[1] > 8 && s[1] < h - 8;
    // Render pixels to CSS pixels (a hardware scaling level would part them).
    const rect = engine.getRenderingCanvas().getBoundingClientRect();
    const css = (s) => [rect.left + (s[0] * rect.width) / w, rect.top + (s[1] * rect.height) / h, s[2]];
    let aim = null;
    const markers = scene.metadata?.mapMarkers;
    if (pose.hover === 'marker' && Array.isArray(markers) && markers.length > 0) {
      const t = pose.target;
      const near = [t[0] + (pose.hoverNear?.[0] ?? 0), t[2] + (pose.hoverNear?.[1] ?? 0)];
      const skip = new Set(pose.hoverSkip ?? []);
      let best = null;
      let bestD = Infinity;
      for (const m of markers) {
        if (skip.has(m.name)) continue;
        const s = project([m.x, m.y + (m.hoverLift ?? 0), m.z]);
        if (!onScreen(s)) continue;
        const d = Math.hypot(m.x - near[0], m.z - near[1]);
        if (d < bestD) { bestD = d; best = { ...m, screen: s }; }
      }
      if (best) aim = { what: `${best.kind}: ${best.name}`, world: [best.x, best.y, best.z], screen: css(best.screen) };
    }
    // An interior's own pick targets (the pick check, webgpu-pick-check.mjs's
    // clicks through the bench): 'soul' is a live soul's body (mid-torso),
    // 'door' a door proxy; the one nearest the middle of the frame.
    // 'station:<regex>': a furnishing's own click box by its station name
    // (the inn's "Service Bar"), the one nearest the middle of the frame.
    if (!aim && typeof pose.hover === 'string' && pose.hover.startsWith('station:')) {
      const rx = new RegExp(pose.hover.slice('station:'.length), 'i');
      const cands = [];
      for (const m of scene.meshes) {
        const st = m.metadata?.station;
        if (!m.isEnabled() || !st || !rx.test(st.name ?? '')) continue;
        const q = m.getBoundingInfo().boundingBox.centerWorld;
        const s = project([q.x, q.y, q.z]);
        if (onScreen(s)) cands.push({ what: `station: ${st.name} ${st.id}`, world: [q.x, q.y, q.z], s });
      }
      cands.sort((a, b) => Math.hypot(a.s[0] - w / 2, a.s[1] - h / 2) - Math.hypot(b.s[0] - w / 2, b.s[1] - h / 2));
      if (cands[0]) aim = { what: cands[0].what, world: cands[0].world, screen: css(cands[0].s) };
    }
    if (!aim && (pose.hover === 'soul' || pose.hover === 'door' || pose.hover === 'light')) {
      const cands = [];
      for (const m of scene.meshes) {
        if (!m.isEnabled()) continue;
        const md = m.metadata;
        let p = null;
        let what = '';
        if (pose.hover === 'soul' && md?.liveNpc && m.name.endsWith(':pick')) {
          const crown = md.crown?.();
          if (!crown) continue;
          const hd = crown.getAbsolutePosition();
          const rt = m.getAbsolutePosition();
          p = [(hd.x + rt.x) / 2, (hd.y + rt.y) / 2, (hd.z + rt.z) / 2];
          what = `soul: ${md.liveNpc.name}`;
        } else if (pose.hover === 'door' && md?.door) {
          const q = m.getAbsolutePosition();
          p = [q.x, q.y, q.z];
          what = `door: ${md.door.toName ?? '?'}`;
        } else if (pose.hover === 'light' && md?.station?.kind === 'light') {
          // a light fitting's own click box (a candle stand, a sconce)
          const q = m.getAbsolutePosition();
          p = [q.x, q.y, q.z];
          what = `light: ${md.station.name ?? '?'} ${md.station.id}`;
        }
        if (!p) continue;
        const s = project(p);
        if (onScreen(s)) cands.push({ what, world: p, s });
      }
      cands.sort((a, b) => Math.hypot(a.s[0] - w / 2, a.s[1] - h / 2) - Math.hypot(b.s[0] - w / 2, b.s[1] - h / 2));
      if (cands[0]) aim = { what: cands[0].what, world: cands[0].world, screen: css(cands[0].s) };
    }
    if (!aim) {
      let p = pose.hoverAt ?? pose.target;
      // `hoverOffset` [dx, dz]: a point ON THE GROUND that far from the aim, so
      // a floor right click never lands on the lord standing at the target.
      if (pose.hoverOffset) {
        const gx = p[0] + pose.hoverOffset[0];
        const gz = p[2] + pose.hoverOffset[1];
        // On a wild host the ground is a hill, not the pad (InteriorTier's
        // look-bench hook __sovereignWild): the click lands on the terrain.
        const wild = window.__sovereignWild;
        const gy = wild && typeof wild.groundAt === 'function' && wild.outdoorAt(gx, gz) ? wild.groundAt(gx, gz) : 0;
        p = [gx, gy + 0.1, gz];
      }
      const s = project(p);
      aim = { what: pose.hoverAt ? 'hoverAt' : pose.hoverOffset ? 'floor' : 'target', world: p, screen: css(s) };
    }
    return aim;
  }, pose);
}

async function teleport(where) {
  try {
    const r = await fetch(`${job.backendUrl}/api/dev/teleport/${encodeURIComponent(where)}`);
    const body = await r.json().catch(() => ({}));
    return { status: r.status, ...body };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

const consoleLines = [];
const results = { shots: [], scenes: [], errors: [], stateLogs: {}, zfight: [], zstatic: [] };

/**
 * A fresh browser context on the game: the settings it reads at boot (plus
 * any other localStorage keys a state needs), a boot route that skips the
 * worlds API entirely ('world:legacy' — the bench never asks a backend to
 * activate, list or stamp a world), and the page booted to __sovereign.ready.
 */
async function openGame(browser, { settings = job.settings, local = {}, tag = '', intro = false } = {}) {
  // --intro: the bench enters 'world:legacy', so the forge's fresh flag is keyed on 'legacy'.
  if (intro) local = { ...local, 'sovereign:fresh:legacy': '1' };
  const context = await browser.newContext({
    viewport: { width: job.width, height: job.height },
    deviceScaleFactor: 1,
  });
  await context.addInitScript(({ settings, local }) => {
    try {
      localStorage.setItem('sovereign:settings', JSON.stringify(settings));
      for (const [k, v] of Object.entries(local)) localStorage.setItem(k, v);
      sessionStorage.setItem('sovereign:boot', 'world:legacy');
    } catch {
      /* storage denied — the defaults stand */
    }
  }, { settings, local });
  if (intro) {
    // --intro: dress as a human (the chronicle refuses robots) and count the goto()s in flight.
    await context.addInitScript(() => {
      Object.defineProperty(Object.getPrototypeOf(navigator), 'webdriver', { get: () => false });
      window.__lb = { inflight: 0 };
      const iv = setInterval(() => {
        const sov = window.__sovereign;
        if (!sov?.goto || sov.goto.__lb) return;
        const orig = sov.goto;
        sov.goto = (...a) => {
          window.__lb.inflight++;
          return Promise.resolve(orig(...a)).finally(() => { window.__lb.inflight--; });
        };
        sov.goto.__lb = true;
        clearInterval(iv);
      }, 20);
    });
  }
  // Belt and braces: nothing this page does may quit or switch a backend.
  await context.route('**/api/quit', (r) => r.abort());
  await context.route('**/api/worlds/**', (r) => r.abort());

  const page = await context.newPage();
  const pre = tag ? `[${tag}] ` : '';
  page.on('console', (m) => consoleLines.push(`${pre}[${m.type()}] ${m.text()}`));
  page.on('pageerror', (e) => consoleLines.push(`${pre}[pageerror] ${e.message}`));
  const quiet = networkTracker(page);

  const qs = new URLSearchParams({ backend: job.backendUrl, gfx: job.gfx });
  if (job.engine === 'webgl2') qs.set('gl', '1');
  for (const [k, v] of new URLSearchParams(job.query ?? '')) qs.set(k, v); // --query look-dev hatches
  const url = `http://127.0.0.1:${job.vitePort}/?${qs}`;
  const t0 = Date.now();
  await page.goto(url, { timeout: 180000 });
  // The chronicle holds `ready` back until it ends: an intro boot waits for its frame instead.
  if (intro) await page.waitForSelector('.intro-frame', { timeout: 300000 });
  else await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 180000,
  });
  log(`${pre}booted in ${((Date.now() - t0) / 1000).toFixed(1)} s — ${url}`);
  let hideUi = null;
  if (!job.showUi) {
    // The 3D scene only: the HUD, banners, veil and menus are DOM over the canvas.
    // The tag is handed back so a pose with `showUi: true` can lift it for itself.
    hideUi = await page.addStyleTag({ content: '#ui, #menu { visibility: hidden !important; }' });
  }
  return { context, page, quiet, hideUi };
}

// ---------------------------------------------------------------------------
// game states (look_bench.py --state)
// ---------------------------------------------------------------------------

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const HALF_PI = Math.PI / 2;
const HOME_POSE = { name: 'home', auto: 'overworld-home', radius: 340, alpha: -HALF_PI, beta: 0.9 };
// The camp's two poses, exactly the scene bench's (look_bench.py select_scenes).
const CAMP_POSES = [
  { name: 'wide', auto: 'rig-home', radius: null, alpha: -HALF_PI, beta: 0.92 },
  { name: 'oblique', auto: 'rig-home', radius: 8.0, alpha: -HALF_PI + 0.6, beta: 1.15 },
];
const WAIT_BTN = '.hud-right .tick-button:not(.hud-minute):not(.hud-sneak)';

/** The backend, straight (the driver's own requests, never the page's). */
async function api(method, p, body) {
  const r = await fetch(`${job.backendUrl}${p}`, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await r.text();
  let data = text;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON — keep the text */
  }
  if (!r.ok) throw new Error(`${method} ${p} -> ${r.status}: ${String(text).slice(0, 400)}`);
  return data;
}

async function waitUntil(page, fn, arg, timeout = 20000) {
  try {
    await page.waitForFunction(fn, arg, { timeout, polling: 250 });
    return true;
  } catch {
    return false;
  }
}

/** THE BOOK'S ONE PAGE (crime-flow G): the parley's book tab docks the Matters page beside the
 *  talk, and the talk's asks (the old Matters drawer's tiles) are drawn on it under "With <name>",
 *  in `.pmw-asks`. The tab is hidden until a turn carries drama verbs (the bench has no turn), so
 *  the wheel's own door (dialogue().openAsks) opens it then. Resolves true once the tiles stand. */
async function openBookPage(g, cid) {
  const up = () => g.page.evaluate(() => !!document.querySelector('.pmw-asks .dlg-tile'));
  if (!(await up())) {
    const tab = await g.page.evaluate(() => {
      const b = document.querySelector('.dialogue-panel .dlg-tab-matters');
      return !!b && getComputedStyle(b).display !== 'none';
    });
    if (tab) await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tab-matters')?.click());
    else {
      await g.page.evaluate((c) => {
        const d = window.__sovereign?.dialogue?.();
        const who = c || d?.memberList?.[0]?.cid || '';
        d?.openAsks?.(who);
      }, cid ?? '');
    }
  }
  const ok = await waitUntil(g.page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
  await g.page.waitForTimeout(700);
  return ok;
}

/** THE DOSSIER'S ORDERS (crime-flow G): the talk's portrait opens the soul's dossier (G2), whose
 *  Orders section holds what the drawer's Arrest / Keys / Offers did. Resolves true once drawn. */
async function openDossierOrders(g, cid) {
  await g.page.evaluate((c) => {
    const cards = [...document.querySelectorAll('.parley-rail .pr-card')];
    const card = cards.find((x) => x.dataset.cid === c) ?? cards[0];
    card?.querySelector('.pr-ring')?.click();
  }, cid ?? '');
  const ok = await waitUntil(g.page, () => !!document.querySelector('.dossier-order-btn'), undefined, 20000);
  await g.page.waitForTimeout(600);
  return ok;
}

async function gotoTier(g, tier, id) {
  await g.page.evaluate(({ tier, id }) => window.__sovereign.goto(tier, id ? { id } : {}), { tier, id });
  return settle(g.page, g.quiet, job.settleMs);
}

async function posed(g, pose) {
  const applied = await applyPose(g.page, pose);
  if (!applied.ok) throw new Error(`pose ${pose.name}: ${applied.why}`);
  await g.page.waitForTimeout(job.poseSettleMs);
  await g.quiet(600, 10000);
}

/** Every HUD piece and panel a state cares about: its rect, its text, and
 *  each pair of them that overlaps (nested pairs are not overlaps). */
async function uiReport(page) {
  return page.evaluate((WAIT_BTN) => {
    const WATCH = {
      hud: '.hud-bar', clock: '.hud-clock', sneak: '.hud-sneak', minute: '.hud-minute', wait: WAIT_BTN,
      waitLeft: '.tick-wait-left',
      muster: '.muster-panel', chip: '.idle-mon-chip', monitor: '.idle-mon',
      journey: '.journey-bar', modes: '.map-modes', planner: '.route-dock',
      dialogue: '.dialogue-panel', feed: '.events-feed', menu: '.ctx-menu',
    };
    const shown = (el) => {
      if (!el) return false;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };
    const firstShown = (sel, root = document) => [...root.querySelectorAll(sel)].find(shown) ?? null;
    const t = (el) => (el?.innerText ?? '').replace(/\s+/g, ' ').trim();
    const els = {};
    const rects = {};
    for (const [k, sel] of Object.entries(WATCH)) {
      const el = firstShown(sel);
      if (!el) continue;
      els[k] = el;
      const r = el.getBoundingClientRect();
      rects[k] = { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
        text: t(el).slice(0, 300) };
    }
    const overlaps = [];
    const keys = Object.keys(els);
    for (let i = 0; i < keys.length; i++) {
      for (let j = i + 1; j < keys.length; j++) {
        const a = els[keys[i]];
        const b = els[keys[j]];
        if (a.contains(b) || b.contains(a)) continue;
        const ra = a.getBoundingClientRect();
        const rb = b.getBoundingClientRect();
        const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
        const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (w > 0.5 && h > 0.5) overlaps.push({ a: keys[i], b: keys[j], w: Math.round(w), h: Math.round(h) });
      }
    }
    const within = (root, sel) => (root ? [...root.querySelectorAll(sel)] : []);
    const m = els.muster;
    const muster = m ? {
      count: t(m.querySelector('.mp-count')), sub: t(m.querySelector('.mp-sub')), note: t(m.querySelector('.mp-note')),
      rows: within(m, '.mp-row').map((r) => ({
        cls: r.className, name: t(r.querySelector('.mp-name')), role: t(r.querySelector('.mp-role')),
        state: t(r.querySelector('.mp-state')), line: t(r.querySelector('.mp-line')) || null,
      })),
      buttons: within(m, '.mp-btn').filter(shown).map((b) => ({ text: t(b), disabled: b.disabled })),
    } : null;
    const pl = els.planner;
    const planner = pl ? {
      title: t(pl.querySelector('.tp-title')), dest: t(pl.querySelector('.rd-dest')),
      labelsShown: within(pl, '.tp-label').filter(shown).map(t),
      labelsHidden: within(pl, '.tp-label').filter((e) => !shown(e)).map(t),
      preview: t(pl.querySelector('.tp-preview')).slice(0, 900),
      provNote: t(pl.querySelector('.tp-prov-note')) || null,
      gold: t(pl.querySelector('.tp-gold')),
      buttons: within(pl, '.tp-depart').filter(shown).map((b) => ({ text: t(b), disabled: b.disabled })),
      companionsShown: shown(pl.querySelector('.tp-comp-list')),
    } : null;
    const jb = els.journey;
    const journey = jb ? { head: t(jb.querySelector('.jb-head')), pips: t(jb.querySelector('.jb-pips')),
      buttons: within(jb, '.jb-btn').map(t) } : null;
    const dl = els.dialogue;
    const dialogue = dl ? { title: t(dl.querySelector('.dlg-title')), log: t(dl.querySelector('.dlg-log')).slice(0, 2000),
      chips: within(dl, '.dlg-chip').filter(shown).map(t) } : null;
    const wb = firstShown(WAIT_BTN);
    const tick = wb ? { html: wb.innerHTML, cls: wb.className, disabled: wb.disabled, title: wb.title,
      left: t(wb.querySelector('.tick-wait-left')) || null } : null;
    return {
      rects, overlaps, bodyClasses: [...document.body.classList], muster, planner, journey, dialogue, tick,
      feed: els.feed ? t(els.feed).slice(0, 1500) : null,
    };
  }, WAIT_BTN);
}

/** The world labels on screen (Babylon GUI TextBlocks), boxed in CSS px from
 *  the measure the GUI laid them out with: centred on the link point, as wide
 *  as the longest line. */
async function guiLabels(page) {
  return page.evaluate(() => {
    const s = window.__sovereign.scene();
    if (!s) return [];
    const eng = s.getEngine();
    const sx = window.innerWidth / eng.getRenderWidth();
    const sy = window.innerHeight / eng.getRenderHeight();
    const out = [];
    for (const tex of s.textures) {
      if (typeof tex.getDescendants !== 'function') continue;
      for (const c of tex.getDescendants(false)) {
        if (typeof c.text !== 'string' || !c.text.trim()) continue;
        const m = c._currentMeasure;
        if (!m) continue;
        const lines = Array.isArray(c.lines) ? c.lines : [];
        const w = lines.length ? Math.max(...lines.map((l) => l.width || 0)) : 0;
        const fh = c._fontOffset?.height || (parseFloat(c.fontSize) || 12) * 1.25;
        const h = Math.max(1, lines.length) * fh;
        const cx = m.left + m.width / 2;
        const cy = m.top + m.height / 2;
        let shown = c.isVisible && !c.notRenderable && c.alpha > 0.01;
        for (let p = c.parent; p && shown; p = p.parent) shown = p.isVisible !== false;
        out.push({ name: c.name, text: c.text, shown,
          box: [Math.round((cx - w / 2) * sx), Math.round((cy - h / 2) * sy), Math.round(w * sx), Math.round(h * sy)] });
      }
    }
    return out;
  });
}

const JOURNEY_LABEL = (l) =>
  /^label:(live|traveller):/.test(l.name ?? '') || /^(TONIGHT|NIGHT \d|YOUR )/.test(l.text ?? '');

/** The labels on screen, the journey's own in full, and every overlap that
 *  involves one of the journey's labels. */
function summarizeLabels(all, vp) {
  const on = all.filter((l) => l.shown && l.box[2] > 0 && l.box[0] + l.box[2] > 0 && l.box[1] + l.box[3] > 0 &&
    l.box[0] < vp.width && l.box[1] < vp.height);
  const mine = on.filter(JOURNEY_LABEL);
  const overlaps = [];
  for (const a of mine) {
    for (const b of on) {
      if (a === b || (JOURNEY_LABEL(b) && on.indexOf(b) < on.indexOf(a))) continue;
      const w = Math.min(a.box[0] + a.box[2], b.box[0] + b.box[2]) - Math.max(a.box[0], b.box[0]);
      const h = Math.min(a.box[1] + a.box[3], b.box[1] + b.box[3]) - Math.max(a.box[1], b.box[1]);
      if (w > 1 && h > 1) overlaps.push({ a: a.text, b: b.text, w, h });
    }
  }
  return { onScreen: on.length, journey: mine.map((l) => ({ text: l.text, box: l.box })), overlaps };
}

/** Every wisp in the scene: where its core stands and, for a ghost figure,
 *  the figure mesh's world box (a figure tipped over or floating shows here). */
async function wispReport(page) {
  return page.evaluate(() => {
    const s = window.__sovereign.scene();
    const r2 = (v) => Math.round(v * 100) / 100;
    return (window.__sovereign.meshes() ?? [])
      .filter((m) => /^wisp:.+:core$/.test(m.name))
      .map((m) => {
        const id = m.name.slice(5, -5);
        const core = window.__sovereign.meshWorld(m.name);
        const fig = s?.getMeshByName(`wisp:${id}:figure`);
        let figure = null;
        if (fig && fig.isEnabled()) {
          fig.computeWorldMatrix(true);
          const bb = fig.getBoundingInfo().boundingBox;
          const lo = bb.minimumWorld;
          const hi = bb.maximumWorld;
          figure = { min: [r2(lo.x), r2(lo.y), r2(lo.z)], max: [r2(hi.x), r2(hi.y), r2(hi.z)],
            height: r2(hi.y - lo.y), visible: fig.isVisible };
        }
        return { name: m.name, enabled: m.enabled, visible: m.visible,
          core: core ? [r2(core.x), r2(core.y), r2(core.z)] : null, figure };
      });
  });
}

async function snap(g, name, extra = {}) {
  await g.page.waitForTimeout(300);
  const png = path.join(job.outDir, `${name}.png`);
  await g.page.screenshot({ path: png });
  const vp = g.page.viewportSize();
  const rec = {
    name, png, viewport: vp,
    tier: await g.page.evaluate(() => window.__sovereign.tier()),
    camera: await g.page.evaluate(() => window.__sovereign.camera()),
    ui: await uiReport(g.page),
    labels: summarizeLabels(await guiLabels(g.page), vp),
    ...extra,
  };
  fs.writeFileSync(path.join(job.outDir, `${name}.json`), JSON.stringify(rec, null, 2));
  results.shots.push({ name, png, overlaps: rec.ui.overlaps, labelOverlaps: rec.labels.overlaps.length });
  log(`  ${name}.png  ui-overlaps=${JSON.stringify(rec.ui.overlaps)} ` +
    `journey-labels=${rec.labels.journey.length} label-overlaps=${rec.labels.overlaps.length}`);
  return rec;
}

/** The overworld pose that takes in a set of [x, z] points. */
function fitPose(name, pts, beta = 0.62) {
  if (!pts || pts.length < 1) return null;
  const xs = pts.map((p) => p[0]);
  const zs = pts.map((p) => p[1]);
  const [x0, x1, z0, z1] = [Math.min(...xs), Math.max(...xs), Math.min(...zs), Math.max(...zs)];
  const half = Math.tan(0.8 / 2);        // Babylon's default fov, 0.8 rad vertical
  const aspect = job.width / job.height;
  const r = Math.max(((z1 - z0) * 1.3) / (2 * half), ((x1 - x0) * 1.3) / (2 * half * aspect));
  return { name, target: [(x0 + x1) / 2, null, (z0 + z1) / 2], radius: Math.min(1250, Math.max(160, r)),
    alpha: -HALF_PI, beta };
}

/** home (the seat), near (the seat, the party and the next three nights),
 *  route (the whole road). */
async function overworldPoses(g) {
  const route = (await api('GET', '/api/travel/live_route')).route;
  const home = await resolvePose(g.page, HOME_POSE);
  const party = await g.page.evaluate(() => window.__sovereign.meshWorld('live:party'));
  const seat = [home.target[0], home.target[2]];
  const nights = (route?.legs ?? []).map((l) => l.stop).filter((s) => s && s.x != null && s.type !== 'arrive');
  const ahead = nights.filter((_s, i) => i >= (route?.leg_index ?? 0)).slice(0, 3).map((s) => [s.x, s.y]);
  const near = fitPose('near', [seat, ...(party ? [[party.x, party.z]] : []), ...ahead], 0.72);
  const whole = fitPose('route', route?.path ?? []);
  return { route, poses: [home, near, whole].filter(Boolean) };
}

async function waitJourney(g, wantButton) {
  return waitUntil(g.page, (want) => {
    const jb = document.querySelector('.journey-bar');
    if (!jb || getComputedStyle(jb).display === 'none') return false;
    if (want && ![...jb.querySelectorAll('.jb-btn')].some((b) => b.textContent.includes(want))) return false;
    return !!window.__sovereign.scene()?.getMeshByName('live:party');
  }, wantButton ?? null, 30000);
}

/** The same poses again at each --wide-sizes viewport. */
async function wideShots(g, base, poses) {
  for (const [w, h] of job.stateRun.wideSizes ?? []) {
    await g.page.setViewportSize({ width: w, height: h });
    await g.page.waitForTimeout(1500);
    for (const p of poses) {
      await posed(g, p);
      await snap(g, `${base}__${p.name}@${w}x${h}`);
    }
  }
  await g.page.setViewportSize({ width: job.width, height: job.height });
  await g.page.waitForTimeout(1200);
}

/** The muster card with each companion's line where the server's contract
 *  puts one (a 'here' companion's, a 'begs off' one's). The understudy
 *  speaks none — NO_LLM decides, it does not talk — so the look of a line is
 *  shown by adding one to the served rows, marked as the bench's own. */
async function snapWithLines(g, name) {
  const pattern = '**/api/travel/pending';
  const inject = async (route) => {
    const resp = await route.fetch();
    const body = await resp.json();
    let added = 0;
    for (const r of body?.muster_status ?? []) {
      if (!r.guard && !r.line && (r.state === 'arrived' || r.state === 'declined')) {
        r.line = r.state === 'arrived'
          ? '(bench-injected: what she said to his face on arriving at the muster)'
          : '(bench-injected: the word her runner brought back)';
        added++;
      }
    }
    await route.fulfill({ response: resp, json: body });
    return added;
  };
  await g.page.route(pattern, inject);
  await g.page.evaluate(() => window.dispatchEvent(new Event('sovereign:muster')));
  await g.page.waitForTimeout(1500);
  const rec = await snap(g, name, { injectedLines: true });
  await g.page.unroute(pattern, inject);
  await g.page.evaluate(() => window.dispatchEvent(new Event('sovereign:muster')));
  await g.page.waitForTimeout(800);
  return rec;
}

async function stateMuster(browser, info) {
  const sr = job.stateRun;
  const pulses = [];
  const g = await openGame(browser, { tag: 'muster' });
  // The castle grounds of his own keep; the lord stands at the muster.
  await gotoTier(g, 'settlement', info.home);
  await g.page.evaluate(() => window.dispatchEvent(new Event('sovereign:muster')));
  await g.page.waitForTimeout(1500);
  await snap(g, 'muster__start', { pending: await api('GET', '/api/travel/pending') });
  let last = 0;
  let gatheringShot = false;
  let done = null;
  let throttled = 0;
  for (let k = 1; k <= sr.maxPulses; k++) {
    const gap = 5200 - (Date.now() - last);
    if (gap > 0) await sleep(gap);
    const res = await api('POST', '/api/idle/pulse', {});
    last = Date.now();
    if (res?.throttled && throttled++ < 5) {
      k--;
      continue;
    }
    // What the client does with a pulse (BackendAPI.idlePulse raises
    // sovereign:muster; the grounds loop raises refresh-life). Its toasts
    // cannot be raised from here: the pulse's events are recorded instead.
    await g.page.evaluate((r) => {
      if (r?.muster) window.dispatchEvent(new Event('sovereign:muster'));
      if (r?.refresh) window.dispatchEvent(new Event('sovereign:refresh-life'));
    }, res);
    await g.page.waitForTimeout(1200);
    const pend = await api('GET', '/api/travel/pending');
    const rows = pend?.muster_status ?? [];
    const st = Object.fromEntries(rows.map((r) => [r.id, r.state]));
    pulses.push({ pulse: k, muster: !!res?.muster, refresh: !!res?.refresh, worked: res?.worked ?? null,
      events: res?.events ?? [], gathered: pend?.gathered ?? null,
      rows: rows.map((r) => ({ id: r.id, name: r.name, guard: r.guard, state: r.state, line: r.line ?? null })) });
    log(`  pulse ${k}: muster=${!!res?.muster} events=${(res?.events ?? []).length} ` +
      rows.map((r) => `${r.guard ? 'g' : 'c'}:${r.state}`).join(' '));
    const guardsHere = rows.filter((r) => r.guard).every((r) => r.state === 'arrived');
    const anyHere = rows.some((r) => r.state === 'arrived');
    const anyComing = rows.some((r) => r.state !== 'arrived' && r.state !== 'declined');
    if (!gatheringShot && anyHere && anyComing) {
      await g.page.evaluate(() => window.dispatchEvent(new Event('sovereign:refresh-life')));
      await g.page.waitForTimeout(1500);
      await snap(g, 'muster__gathering', { pulse: k });
      gatheringShot = true;
    }
    if (st[info.warm] === 'arrived' && st[info.cold] === 'declined' && guardsHere) {
      done = k;
      break;
    }
  }
  results.stateLogs.muster = { pulses, doneAtPulse: done };
  await g.page.evaluate(() => {
    window.dispatchEvent(new Event('sovereign:refresh-life'));
    window.dispatchEvent(new Event('sovereign:muster'));
  });
  await g.page.waitForTimeout(3000);
  await snap(g, 'muster__chip-off', { doneAtPulse: done });
  await snapWithLines(g, 'muster__chip-off-lines');
  await g.context.close();

  // Debug mode on, the idle-engine monitor collapsed to its chip.
  const debug = { ...job.settings, debugDossier: true };
  const c = await openGame(browser, { tag: 'muster-chip', settings: debug, local: { 'sovereign:idlemon-open': 'chip' } });
  await gotoTier(c, 'settlement', info.home);
  await c.page.waitForTimeout(1500);
  await snap(c, 'muster__chip-on');
  await snapWithLines(c, 'muster__chip-on-lines');
  await c.context.close();

  // Debug mode on, the monitor open (its default when debug is first on).
  const o = await openGame(browser, { tag: 'muster-monitor', settings: debug, local: { 'sovereign:idlemon-open': 'open' } });
  await gotoTier(o, 'settlement', info.home);
  await o.page.waitForTimeout(1500);
  await snap(o, 'muster__monitor-open');
  await o.context.close();
}

async function stateWaitTurning(browser, info) {
  const g = await openGame(browser, { tag: 'wait' });
  await gotoTier(g, 'settlement', info.home);
  await g.page.waitForTimeout(1000);
  const out = {};
  const idle = await snap(g, 'wait-turning__idle');
  out.idle = { hud: idle.ui.rects.hud, wait: idle.ui.rects.wait, tick: idle.ui.tick };
  // A lane is over when its last /api/tick has ANSWERED and the button reads
  // "Wait" again. (The label alone is no test: runWait leaves it unchanged
  // for its whole first stride, and a click then is the brake, not the menu.)
  const tickAnswered = () => g.page.waitForResponse((r) => r.url().includes('/api/tick'), { timeout: 180000 })
    .then(() => true, () => false);
  const labelBack = async (answered) => {
    const ok = await answered;
    await g.page.waitForTimeout(600);
    return ok && waitUntil(g.page, (sel) => {
      const b = document.querySelector(sel);
      return !!b && !b.classList.contains('turning') && /^Wait\b/.test(b.textContent.trim()) && !b.disabled;
    }, WAIT_BTN, 30000);
  };

  // 1. "A minute" — UIOverlay.runTick, the lane the 'turning' state belongs
  //    to — with its /api/tick held in flight.
  let release = null;
  let held = 0;
  const hold = async (route) => {
    held++;
    await new Promise((r) => { release = r; });
    await route.continue();
  };
  await g.page.route('**/api/tick', hold);
  await g.page.click('.hud-minute');
  await waitUntil(g.page, (sel) => document.querySelector(sel)?.classList.contains('turning'), WAIT_BTN, 5000);
  await g.page.waitForTimeout(800);
  const a = await snap(g, 'wait-turning__minute-inflight', { held });
  await g.page.waitForTimeout(700);
  const a2 = await snap(g, 'wait-turning__minute-inflight-2', { held });
  out.minute = { held, hud: a.ui.rects.hud, wait: a.ui.rects.wait, tick: a.ui.tick, tick2: a2.ui.tick };
  let answered = tickAnswered();
  release?.();
  out.minute.back = await labelBack(answered);
  await g.page.unroute('**/api/tick', hold);

  // 2. The Wait button itself: its menu, then "Wait 1 hour" (UIOverlay.runWait).
  release = null;
  held = 0;
  await g.page.route('**/api/tick', hold);
  await g.page.click(WAIT_BTN);
  await g.page.waitForTimeout(500);
  const menu = await snap(g, 'wait-turning__wait-menu');
  out.menu = { rects: menu.ui.rects.menu ?? null };
  await g.page.locator('.ctx-menu .ctx-item', { hasText: 'Wait 1 hour' }).first().click();
  for (let i = 0; i < 50 && !held; i++) await sleep(100);
  await g.page.waitForTimeout(800);
  const b = await snap(g, 'wait-turning__wait-1h-inflight', { held });
  out.hour = { held, hud: b.ui.rects.hud, wait: b.ui.rects.wait, tick: b.ui.tick };
  answered = tickAnswered();
  release?.();
  out.hour.back = await labelBack(answered);
  await g.page.unroute('**/api/tick', hold);

  // 3. "Wait 1 week": its label counts down between strides. Every stride
  //    is re-sent as ONE minute (the countdown is the client's alone), the
  //    second held, the brake pulled once the shot is taken.
  release = null;
  let n = 0;
  const week = async (route) => {
    n++;
    let body = {};
    try {
      body = JSON.parse(route.request().postData() || '{}');
    } catch {
      /* keep {} */
    }
    body.minutes = 1;
    if (n === 2) await new Promise((r) => { release = r; });
    await route.continue({ postData: JSON.stringify(body) });
  };
  await g.page.route('**/api/tick', week);
  await g.page.click(WAIT_BTN);
  await g.page.waitForTimeout(400);
  await g.page.locator('.ctx-menu .ctx-item', { hasText: 'Wait 1 week' }).first().click();
  for (let i = 0; i < 600 && n < 2; i++) await sleep(100);
  await g.page.waitForTimeout(800);
  const c = await snap(g, 'wait-turning__wait-week-midway', { strides: n });
  out.week = { strides: n, hud: c.ui.rects.hud, wait: c.ui.rects.wait, tick: c.ui.tick };
  await g.page.click(WAIT_BTN);        // the brake: mid-wait the button stops it
  answered = tickAnswered();
  release?.();
  out.week.back = await labelBack(answered);
  await g.page.unroute('**/api/tick', week);
  results.stateLogs['wait-turning'] = out;
  await g.context.close();
}

async function stateRiding(browser, info) {
  const g = await openGame(browser, { tag: 'riding' });
  // Where MusterPanel.setOut takes the lord: the overworld.
  await gotoTier(g, 'overworld', null);
  const ready = await waitJourney(g, null);
  const out = { barAndRoad: ready };
  let { poses } = await overworldPoses(g);
  const home = poses.find((p) => p.name === 'home');
  await posed(g, home);
  const seat = await snap(g, 'riding__at-seat', { journeys: await api('GET', '/api/world/journeys') });
  out.atSeat = seat.labels;
  // Ride some hours the client's own way (__sovereign.tick -> UIOverlay.runTick,
  // which raises sovereign:tick for the road layer and the journey bar).
  const minutes = Math.max(60, Math.min(240, Math.floor((info.until_interrupt ?? 480) - 60)));
  const t = await g.page.evaluate((m) => window.__sovereign.tick(m), minutes);
  out.tick = { minutes, date: t?.date ?? null, time: t?.time ?? null, interrupt: t?.journey_interrupt ?? null };
  await g.page.waitForTimeout(2500);
  await g.quiet(800, 15000);
  ({ poses } = await overworldPoses(g));
  out.status = (await api('GET', '/api/travel/status')).journey;
  for (const p of poses) {
    await posed(g, p);
    await snap(g, `riding__${p.name}`);
  }
  await wideShots(g, 'riding', poses.filter((p) => p.name !== 'route'));
  results.stateLogs.riding = out;
  await g.context.close();
}

async function stateHalt(browser, info, want) {
  const g = await openGame(browser, { tag: 'halt' });
  await gotoTier(g, 'overworld', null);
  const out = { barAndRoad: await waitJourney(g, 'Edit route') };
  const { poses } = await overworldPoses(g);
  if (want.has('halt')) {
    for (const p of poses) {
      await posed(g, p);
      await snap(g, `halt__${p.name}`);
    }
    await wideShots(g, 'halt', poses.filter((p) => p.name !== 'route'));
    // Edit route: the planner in amend mode, from tonight's halt.
    await g.page.locator('.journey-bar .jb-btn', { hasText: 'Edit route' }).first().click();
    out.amendLoaded = await waitUntil(g.page, () => {
      const d = document.querySelector('.route-dock');
      return !!d && getComputedStyle(d).display !== 'none' &&
        !!(d.querySelector('.tp-legs .tp-leg') || d.querySelector('.tp-error'));
    }, undefined, 60000);
    await settle(g.page, g.quiet, 2000);
    const amend = await snap(g, 'halt__amend', {
      amendPreview: await api('POST', '/api/travel/plan/amend/preview', { target_id: info.target }).catch((e) => String(e)),
    });
    out.amend = amend.ui.planner;
    const [w, h] = (job.stateRun.wideSizes ?? [])[0] ?? [];
    if (w) {
      await g.page.setViewportSize({ width: w, height: h });
      await g.page.waitForTimeout(1500);
      await snap(g, `halt__amend@${w}x${h}`);
      await g.page.setViewportSize({ width: job.width, height: job.height });
      await g.page.waitForTimeout(1000);
    }
    // A change: the other road preference. Only now is the road traced
    // anew, and only now is there a road to take.
    const pref = await g.page.evaluate(() =>
      [...document.querySelectorAll('.route-dock .tp-road-row .tp-chip')].find((c) => !c.classList.contains('active'))
        ?.textContent ?? null);
    if (pref) {
      await g.page.locator('.route-dock .tp-road-row .tp-chip', { hasText: pref }).first().click();
      out.amendChanged = await waitUntil(g.page, () => {
        const d = document.querySelector('.route-dock');
        const b = d?.querySelector('.tp-foot .tp-depart:not(.tp-depart-dawn)');
        return !!b && !b.disabled && !d.querySelector('.tp-preview.tp-tracing');
      }, undefined, 60000);
      await settle(g.page, g.quiet, 1500);
      const changed = await snap(g, 'halt__amend-changed', { changedTo: pref });
      out.amendChangedPlanner = changed.ui.planner;
    }
    // Put the planner down (RoutePlannerPanel.close hands the map back).
    await g.page.click('.route-dock .tp-close');
    await waitUntil(g.page, () => window.__sovereign.tier() === 'overworld', undefined, 30000);
    await settle(g.page, g.quiet, 1500);
    out.afterClose = await waitJourney(g, 'The evening');
    await g.page.waitForTimeout(1500);
    const closed = await snap(g, 'halt__amend-closed', {
      party: await g.page.evaluate(() => window.__sovereign.meshWorld('live:party')),
    });
    out.afterCloseCamera = closed.camera;
  }
  // The evening, the way the bar offers it.
  await waitJourney(g, 'The evening');
  await g.page.locator('.journey-bar .jb-btn', { hasText: 'The evening' }).first().click();
  out.evening = await waitUntil(g.page, () => {
    const d = document.querySelector('.dialogue-panel');
    return !!d && getComputedStyle(d).display !== 'none' && d.querySelectorAll('.dlg-chip').length > 0;
  }, undefined, 30000);
  await g.page.waitForTimeout(1000);
  const stop = await api('GET', '/api/travel/stop');
  out.stop = stop;
  await snap(g, 'halt__evening', { stop });
  if (want.has('camp')) {
    await g.page.locator('.dialogue-panel .dlg-chip', { hasText: 'Sit by the fire' }).first().click();
    out.inCamp = await waitUntil(g.page, () => window.__sovereign.tier() === 'interior', undefined, 60000);
    await settle(g.page, g.quiet, job.settleMs);
    const party = { leader: info.leader, guards: info.guards ?? [], companions: info.companions ?? [] };
    const opening = await snap(g, 'camp__opening', { wisps: await wispReport(g.page), party, stop });
    out.campWisps = opening.wisps;
    for (const recipe of CAMP_POSES) {
      const p = await resolvePose(g.page, recipe);
      await posed(g, p);
      await snap(g, `camp__${p.name}`, { wisps: await wispReport(g.page), party });
    }
  }
  results.stateLogs.halt = out;
  await g.context.close();
}

// ---------------------------------------------------------------------------
// UI moments for HUD / map comparisons (hud-home, hud-panel, parley-open,
// prompt, atlas-route, county-card). Every one is reached through the game's
// own paths: tier goto, the HUD's find-me and group buttons, __sovereignTalk
// (talkTo), the trip planner and a right click on the map, the county tier's
// own card hook. Nothing is sent to the LLM: no line is spoken.
// ---------------------------------------------------------------------------

/** The lord inside his keep's Great Hall (the interior tier), camera on him. */
async function keepHome(g, info, tag) {
  await gotoTier(g, 'interior', info.keep);
  await g.page.waitForTimeout(4500);
  await g.quiet(800, 20000);
  // The client's own find-me path puts the camera on the lord's wisp.
  await g.page.click('.hud-findme[title="Go to my location"]').catch(() => {});
  await g.page.waitForTimeout(1800);
  await g.quiet(600, 10000);
  log(`[${tag}] keep ${info.keep}, hall ${info.hall}, npcs there: ${(info.npcs ?? []).length}`);
}

// The chronicle's kin slides and a kin soul's dossier with the body in rows
// (10-22 batch). The intro is REBUILT first (?refresh=true): a world copy
// carries the chronicle frozen at its forge, under the code of that day.
async function introKinShots(g, out) {
  const intro = await g.page.evaluate(async () => {
    const base = new URL(location.href).searchParams.get('backend') ?? '';
    const r = await fetch(`${base}/api/player/intro?refresh=true`);
    return r.ok ? r.json() : null;
  });
  const kin = (intro?.slides ?? []).filter((s) => s.char_id && s.kin && !s.self);
  out.introHeadings = (intro?.slides ?? []).map((s) => s.heading ?? s.title ?? '');
  await g.page.evaluate(async () => {
    const [{ IntroSlideshow }, { BackendAPI }] = await Promise.all([
      import('/src/ui/menu/IntroSlideshow.ts'), import('/src/net/BackendAPI.ts')]);
    // Without a model a rebuilt intro is not saved, so the slideshow's own
    // fetch must ask for the rebuild too.
    const api = new BackendAPI();
    const orig = api.playerIntro.bind(api);
    api.playerIntro = () => orig(true);
    void IntroSlideshow.play(api);
  });
  await waitUntil(g.page, () => !!document.querySelector('.intro-heading'), undefined, 20000);
  let shots = 0;
  for (let i = 0; i < 24 && shots < 3; i++) {
    const head = await g.page.evaluate(() => document.querySelector('.intro-heading')?.textContent ?? '');
    if (/YOUR (TWIN|SPOUSE|WIFE|HUSBAND|SIBLING|PARENT)/i.test(head)) {
      await g.page.waitForTimeout(1500);
      await snap(g, `intro_kin_${shots}`);
      shots++;
    }
    const next = await g.page.$('button.mm-btn:has-text("Next")');
    if (!next) break;
    await next.click();
    await g.page.waitForTimeout(700);
  }
  const skip = await g.page.$('button.mm-btn:has-text("Skip")');
  if (skip) await skip.click();
  await g.page.waitForTimeout(1200);
  const cid = kin[0]?.char_id;
  if (cid) {
    await g.page.evaluate((id) => window.__sovereign.dossier(id), cid);
    await waitUntil(g.page, () => !!document.querySelector('.char-card-veil .dossier-tab'), undefined, 15000);
    // Appearance lives on the Look leaf.
    await g.page.click('.char-card-veil .dossier-tab:has-text("Look")').catch(() => {});
    await waitUntil(g.page, () => !!document.querySelector('.char-card-veil .dossier-appearance-toggle'), undefined, 15000);
    await g.page.click('.cc-section-title.dossier-appearance-toggle').catch(() => {});
    await g.page.waitForTimeout(500);
    await g.page.evaluate(() => document.querySelector('.dossier-body-rows')?.scrollIntoView({ block: 'center' }));
    out.bodyRows = await g.page.evaluate(() => document.querySelectorAll('.dossier-body-rows dt').length);
    await snap(g, 'dossier_body_rows');
  }
}

async function stateKeep(browser, info, want) {
  const g = await openGame(browser, { tag: 'keep' });
  const out = { hall: info.hall, npcs: info.npcs };
  await keepHome(g, info, 'keep');
  if (want.has('intro_kin')) await introKinShots(g, out);
  if (want.has('hud-home')) {
    const r = await snap(g, 'hud-home');
    out.hudHome = { hud: r.ui.rects.hud, clock: r.ui.rects.clock };
  }
  if (want.has('hud-home')) {
    // The floors panel folded to its tab (then unfolded again): a second shot.
    if (await g.page.$('.floor-fold')) {
      await g.page.click('.floor-fold');
      await g.page.waitForTimeout(500);
      await snap(g, 'hud-floors-folded');
      await g.page.click('.floor-tab');
      await g.page.waitForTimeout(300);
    }
  }
  if (want.has('hud-panel')) {
    // The Council tab opens the Council WINDOW now (realm statecraft 2.3);
    // the slide-out is shot through the Court tab, which still uses it.
    await g.page.click('.hud-group[data-tab="council"]');
    const seats = await waitUntil(g.page, () => document.querySelectorAll('.council-panel .cw-seat').length > 0, undefined, 15000);
    await g.page.waitForTimeout(800);
    await snap(g, 'hud-council-window', { seats });
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    await g.page.click('.hud-group[data-panel="court"]');
    const rows = await waitUntil(g.page, () => {
      const b = document.querySelector('.hud-panel-body');
      return !!b && b.children.length > 0 && !/Consulting/.test(b.textContent ?? '');
    }, undefined, 15000);
    await g.page.waitForTimeout(800);
    await snap(g, 'hud-panel', { panelRows: rows });
    out.hudPanel = { rows, seats, text: await g.page.evaluate(() => (document.querySelector('.hud-panel')?.innerText ?? '').slice(0, 300)) };
    // Close it again so the next shot is the plain HUD.
    await g.page.click('.hud-panel-close').catch(() => {});
    await g.page.waitForTimeout(500);
  }
  if (want.has('prompt')) {
    const hasHook = await g.page.evaluate(() => typeof window.__sovereign.notice === 'function');
    if (!hasHook) throw new Error('prompt: this checkout has no __sovereign.notice hook (DebugAPI.ts); carry the bench-ui-states commit\'s DebugAPI change over');
    await g.page.evaluate(() => {
      const s = window.__sovereign;
      s.notice('Maud is waiting in the Great Hall and would speak with you.', { key: 'bench-prompt', labels: ['Join', 'Later'] });
      s.notice('The cook sends word that supper will be late.');
      s.notice('A rider has come in from the north road.');
    });
    await g.page.waitForTimeout(700);
    const r = await snap(g, 'prompt');
    out.prompt = { feed: r.ui.rects.feed, text: await g.page.evaluate(() => (document.querySelector('.events-feed')?.innerText ?? '').slice(0, 300)) };
    await g.page.evaluate(() => { for (const el of document.querySelectorAll('.events-feed .event-toast')) el.remove(); });
  }
  if (want.has('controls')) {
    // F1 raises the Controls page over the world; Escape lowers it again.
    await g.page.keyboard.press('F1');
    await g.page.waitForTimeout(900);
    await snap(g, 'controls');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(600);
  }
  if (want.has('c3_counterplay')) {
    // C3 COUNTERPLAY (10-31): the lord's answers to a plot - bench payloads on
    // the real routes and fixture doors, at the job's size and 5120x2160.
    // 1. The Deeds sheet of a plot deed: Lay before the court / Send to the
    //    cells for a doer under his roof, the why for one who is not.
    // 2. The Council's spymaster: "Investigate the court" one chip; then
    //    sweeping, with "Stand down".
    // 3. A 1-on-1 talk: "Hear <Name>'s news" on the chips row; Put it to and
    //    Arrest on the deed; "Call the guards"; then the tyranny question.
    const c3 = {};
    const wide = async (name) => {
      const vp = g.page.viewportSize();
      await g.page.setViewportSize({ width: 5120, height: 2160 });
      await g.page.waitForTimeout(900);
      await snap(g, `${name}-wide`);
      await g.page.setViewportSize(vp);
      await g.page.waitForTimeout(500);
    };
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    const tName = target?.name ?? 'Osric';
    const tid = target?.id ?? 'n_osric';
    const plotDeed = 'deed_bench_pledged';
    // --- 1. the Deeds sheet -------------------------------------------------
    const dView = {
      about: null, total: 1, yours_seen: [],
      groups: [
        { key: 'wrongs', label: 'Wrongs and grievances', rows: [
          { id: plotDeed, kind: 'pledged', kind_label: 'Pledged to a plot', year: 1067, date: '3 April 1067',
            place: 'Cinderfall', status: '', status_label: '', text: `${tName} swore himself to a plot against you`, names: [tName] }] },
        { key: 'life', label: 'Your own life', rows: [] },
        { key: 'realm', label: 'The household and realm', rows: [] },
      ],
    };
    const dSheet = {
      id: plotDeed, kind: 'pledged', kind_label: 'Pledged to a plot', group: 'wrongs', year: 1067, date: '3 April 1067',
      place: { id: 'l_c', name: 'Cinderfall' }, text: `${tName} swore himself to a plot against you`, own_words: null,
      parties: [{ cid: tid, name: tName, role_label: 'Sworn', is_you: false }],
      witnesses: [], facts: [], status: '', status_label: '',
      how_you_know: 'You were told', learned_date: '5 April 1067', your_memory: null,
      belief: 'believed', belief_words: '', told_by: 'Wulfric the spymaster',
      counterplay: [
        { cid: tid, name: tName, can_accuse: true, matter: 'treason', court_can_arrest: true, arrest_lawful: true,
          arrest_cause: 'treason', arrest_warning: '', arrest_why_not: '' },
        { cid: 'n_bench_far', name: 'Sir Hugh of Wendham', can_accuse: true, matter: 'treason', court_can_arrest: false,
          arrest_lawful: false, arrest_cause: '', arrest_warning: '', arrest_why_not: 'He is not here to seize; lay it before the court.' },
      ],
    };
    c3.deedsHook = await g.page.evaluate(([v, s]) => {
      if (!window.__deedsFixture) return false;
      window.__deedsFixture(v, s, null);
      return true;
    }, [dView, dSheet]);
    await g.page.waitForTimeout(900);
    await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
    c3.sheetChips = await g.page.evaluate(() => [...document.querySelectorAll('.deeds-panel .dw-cp button')].map((b) => `${b.textContent?.trim()}${b.disabled ? ' [off]' : ''}`));
    await snap(g, 'c3-deeds-counterplay');
    await wide('c3-deeds-counterplay');
    // the armed step of Send to the cells
    await g.page.click('.deeds-panel [data-act="cp-arrest"]').catch(() => {});
    await g.page.waitForTimeout(300);
    await snap(g, 'c3-deeds-arrest-armed');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
    // --- 2. the Council's spymaster ---------------------------------------
    try {
      const book = await api('GET', '/api/council/book');
      const spyCid = (info.npcs ?? []).map((n) => n.id).find((id) => id !== tid) ?? 'n_bench_spy';
      const homeTid = (book.seats ?? []).flatMap((s) => s.missions ?? []).flatMap((m) => m.targets ?? [])[0]?.id ?? 't_home';
      const spySeat = (b, task) => ({
        ...b,
        seats: (b.seats ?? []).map((s) => s.seat !== 'spymaster' ? s : {
          ...s,
          holder: s.holder ?? { cid: spyCid, name: 'Wulfric' },
          skill: s.skill ?? { name: 'intrigue', value: 12, word: 'sharp' },
          on_duty: !task, duty: 'watches the court', task,
          missions: [
            { kind: 'investigate_court', label: 'investigate the court', available: !task,
              why_not: task ? 'he is already about another matter' : '', cost_month: 36, travel: false,
              targets: task ? [] : [{ id: homeTid, name: 'your own court', odds: 'an even chance' }] },
            { kind: 'spy_on_realm', label: 'spy on a realm', available: !task,
              why_not: task ? 'he is already about another matter' : '', cost_month: 120, travel: true,
              targets: task ? [] : [{ id: 't_x', name: 'the Kingdom of Aldmere', odds: 'unlikely' }] },
          ],
        }),
      });
      c3.councilHook = await g.page.evaluate((b) => { if (!window.__councilFixture) return false; window.__councilFixture(b, { seat: 'spymaster' }); return true; }, spySeat(book, null));
      await g.page.waitForTimeout(900);
      c3.councilIdle = await g.page.evaluate(() => [...document.querySelectorAll('.council-panel .cw-sec')].map((s) => s.textContent?.replace(/\s+/g, ' ').trim().slice(0, 160)));
      await snap(g, 'c3-council-spymaster');
      await wide('c3-council-spymaster');
      const task = { mission_id: 'm_bench_sweep', kind: 'investigate_court', label: 'investigate the court',
        target_tid: homeTid, target_name: 'the Kingdom of Bench', state: 'running', phase: 'at work', days_left: 61,
        odds: 'an even chance', can_recall: true };
      await g.page.evaluate((b) => window.__councilFixture?.(b, { seat: 'spymaster' }), spySeat(book, task));
      await g.page.waitForTimeout(900);
      c3.councilSweep = await g.page.evaluate(() => [...document.querySelectorAll('.council-panel .cw-sec')].map((s) => s.textContent?.replace(/\s+/g, ' ').trim().slice(0, 160)));
      await snap(g, 'c3-council-sweeping');
      await wide('c3-council-sweeping');
    } catch (err) {
      c3.councilError = String(err);
    }
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
    // --- 3. the talk -------------------------------------------------------
    if (target) {
      let lawful = true;
      const fulfil = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) });
      await g.page.route((u) => u.pathname === '/api/parley/confrontable', (r) => fulfil(r, { deeds: [
        { deed_id: plotDeed, doer_id: tid, doer: tName, text: `${tName} swore himself to a plot against you`, kind: 'pledged', is_plot: true, belief: 'believed', minute: 1 }] }));
      await g.page.route((u) => u.pathname === '/api/parley/tellable', (r) => fulfil(r, { deeds: [] }));
      await g.page.route((u) => u.pathname === '/api/parley/accusable', (r) => fulfil(r, { deeds: [
        { deed_id: plotDeed, doer_id: tid, doer: tName, text: `${tName} swore himself to a plot against you`, matter: 'treason', pressable: true }] }));
      await g.page.route((u) => u.pathname === '/api/parley/chip_menu', (r) => fulfil(r, {
        invitable: [], debts_to: {},
        pending_news: [{ cid: tid, name: tName, count: 1 }],
        arrestable: { [tid]: lawful
          ? { lawful: true, cause: 'treason', deed_id: plotDeed, warning: '' }
          : { lawful: false, cause: 'tyranny', deed_id: '', warning: 'You hold no proof of a crime; the court will see tyranny.' } },
      }));
      c3.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), tid);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
      await g.page.waitForTimeout(2500);
      await g.quiet(800, 15000);
      c3.newsChip = await waitUntil(g.page, () => [...document.querySelectorAll('.dialogue-panel [data-chip-tag="news"]')].length > 0, undefined, 15000);
      // crime-flow G: the book opens the docked page; the asks are on it (.pmw-asks)
      const openAsks = () => openBookPage(g);
      // the turn's own beat re-reads the lists; the bench has no turn, so the tab's opening does
      await openAsks();
      c3.drawer = await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks button')].map((b) => b.textContent?.trim()).filter(Boolean));
      await snap(g, 'c3-parley-asks');
      await wide('c3-parley-asks');
      // the armed chip over the pen: Hear his news
      await g.page.evaluate(() => document.querySelector('.dialogue-panel [data-chip-tag="news"]')?.click());
      await g.page.waitForTimeout(500);
      c3.armedNews = await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tokens, .dialogue-panel .dlg-armed')?.textContent?.trim() ?? null);
      await snap(g, 'c3-parley-news-armed');
      // bare suspicion: the question before the chip arms (crime-flow G: Arrest is an order on the
      // PERSON - the dossier's Orders, opened from the talk's portrait; in the talk it arms the chip)
      lawful = false;
      await g.page.evaluate(() => window.__sovereign.dialogue().refreshChipMenu?.());
      await g.page.waitForTimeout(600);
      c3.dossier = await openDossierOrders(g, tid);
      await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order-btn')].find((b) => /^Arrest/.test(b.textContent ?? ''))?.click());
      await g.page.waitForTimeout(600);
      c3.tyranny = await g.page.evaluate(() => document.querySelector('.dossier-order-ask')?.textContent?.replace(/\s+/g, ' ').trim() ?? null);
      await snap(g, 'c3-parley-tyranny');
      await wide('c3-parley-tyranny');
      await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order-ask button.warn')][0]?.click());
      await g.page.waitForTimeout(500);
      c3.armedArrest = await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tokens, .dialogue-panel .dlg-armed')?.textContent?.trim() ?? null);
      await snap(g, 'c3-parley-arrest-armed');
    }
    out.c3 = c3;
    log(`[c3] ${JSON.stringify(c3)}`);
  }
  if (want.has('reception')) {
    // THE HALL'S RECEPTION (court arrivals, 10-31). Two visitors cried into
    // the lord's own great hall - one a lord visiting his liege, one a soul
    // seeking service - served on the real routes; the keep is re-entered so
    // the client's threshold read (POST /api/arrivals/hall) finds them. The
    // pulse is off under webdriver, so the threshold is the only door here.
    const rc = {};
    const now = 1_000_000;
    const hall = {
      in_player_great_hall: true, in_host_great_hall: false, player_visit: null,
      receptions: [
        { id: 'arr|bench|1', visitor_cid: 'bench_v1', name: 'Count Robert of Mortain', known: true,
          style: 'Count of Mortain', kind: 'noble', reason_label: 'Visiting his liege',
          seeking_service: false, sender_name: '', party_count: 3, arrived_min: now,
          prompt_until_min: now + 1440, is_prompt: true, cried_in_hall: true },
        { id: 'arr|bench|2', visitor_cid: 'bench_v2', name: 'a lean man in a travel-stained cloak', known: false,
          style: '', kind: 'seeker', reason_label: 'Seeking service',
          seeking_service: true, sender_name: '', party_count: 1, arrived_min: now,
          prompt_until_min: now + 1440, is_prompt: true, cried_in_hall: true },
        // Not yet cried: the lord has not heard of him - never offered.
        { id: 'arr|bench|3', visitor_cid: 'bench_v3', name: 'Lady Ermengarde', known: true,
          style: '', kind: 'guest', reason_label: 'Invited guest',
          seeking_service: false, sender_name: '', party_count: 1, arrived_min: now,
          prompt_until_min: now + 1440, is_prompt: true, cried_in_hall: false },
      ],
    };
    const serveHall = (route) => route.fulfill({ json: { ...hall, cried_player: false, cried_visitors: [] } });
    await g.page.route((u) => u.pathname === '/api/arrivals/hall', serveHall);
    await g.page.route((u) => u.pathname === '/api/arrivals/state', (route) => route.fulfill({ json: hall }));
    await keepHome(g, info, 'reception');
    rc.cards = await waitUntil(g.page, () => document.querySelectorAll('.event-prompt[data-prompt-key^="hall-reception:"]').length >= 2, undefined, 20000);
    rc.text = await g.page.evaluate(() => [...document.querySelectorAll('.event-prompt[data-prompt-key^="hall-reception:"]')].map((e) => e.textContent?.replace(/\s+/g, ' ').trim()));
    await snap(g, 'reception');
    {
      const vpR = g.page.viewportSize();
      await g.page.setViewportSize({ width: 5120, height: 2160 });
      await g.page.waitForTimeout(700);
      await snap(g, 'reception-wide');
      await g.page.setViewportSize(vpR);
      await g.page.waitForTimeout(400);
    }
    for (const k of ['hall-reception:arr|bench|1', 'hall-reception:arr|bench|2']) {
      await g.page.evaluate((key) => { for (const el of document.querySelectorAll(`.event-prompt[data-prompt-key="${key}"]`)) el.remove(); }, k);
    }
    // The herald's appointment list: the first candidate flagged a seeker.
    await g.page.route((u) => u.pathname === '/api/herald', async (route) => {
      const r = await route.fetch();
      const body = await r.json();
      if (Array.isArray(body.candidates) && body.candidates.length) body.candidates[0].seeking_service = true;
      else body.candidates = [{ cid: 'bench_v2', name: 'a lean man in a travel-stained cloak', role: '', seeking_service: true }];
      await route.fulfill({ json: body });
    });
    await g.page.click('.hud-group[data-tab="council"]').catch(() => {});
    await waitUntil(g.page, () => document.querySelectorAll('.council-panel .cw-seat').length > 0, undefined, 20000);
    await g.page.click('.council-panel [data-act="herald"]').catch(() => {});
    await g.page.waitForTimeout(600);
    await g.page.click('.council-panel [data-act="herald-list"]').catch(() => {});
    rc.pill = await waitUntil(g.page, () => !!document.querySelector('.council-panel .cw-seekpill'), undefined, 15000);
    await g.page.waitForTimeout(600);
    await snap(g, 'reception-herald-pill');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    out.reception = rc;
  }
  if (want.has('appointment')) {
    // ARRANGE A MEETING (calendar epic P4), through the calendar's own door:
    // the plaque's date, tomorrow's order, "Arrange a meeting on this day".
    // Two of the household ticked (one bound to obey, one who must be asked,
    // where both stand here), a room of the keep, a council morning first
    // (the clash marked — shot), then tomorrow afternoon with a matter typed
    // (shot). Sent for REAL to the bench backend; the calendar the composer
    // turns to is shot with the meeting on it ("sent for" — no pulse runs
    // under webdriver, so no word comes back). Then the Escape order. The
    // matter's words are the BENCH'S, marked so.
    const a = {};
    const rest = () => g.page.mouse.move(Math.round(job.width / 2), Math.round(job.height * 0.035));
    const composerUp = () => g.page.evaluate(() => !!document.querySelector('.appt-veil'));
    const calendarUp = () => g.page.evaluate(() => !!document.querySelector('.cal-veil'));
    const paused = () => g.page.evaluate(() => document.body.classList.contains('menu-open'));
    const cal29 = await api('GET', '/api/calendar?days=29');
    const tomorrow = cal29.days[1].iso;
    a.today = cal29.today;
    const invitees = (await api('GET', '/api/appointment/invitees'))?.invitees ?? [];
    const venues = (await api('GET', '/api/appointment/venues'))?.venues ?? [];
    a.invitees = invitees.map((i) => `${i.name}${i.obeys ? ' [obeys]' : ''}${i.councillor ? ' [council]' : ''} (${(i.roles ?? []).join(', ')})`);
    a.venues = venues.map((v) => `${v.group}/${v.kind}: ${v.name}${v.own ? ' [own]' : ''}${v.council ? ' [council]' : ''}`);
    log(`[keep] appointment: ${invitees.length} invitees, ${venues.length} venues`);
    if (!invitees.length || !venues.length) {
      throw new Error(`appointment: nobody to ask or nowhere to meet (${JSON.stringify({ invitees: a.invitees, venues: a.venues })})`);
    }
    await g.page.click('.hud-clock .clock-date');
    await waitUntil(g.page, () => !!document.querySelector('.cal-veil'), undefined, 10000);
    await g.page.evaluate((iso) => window.__sovereignCalendar?.instance?.open({ day: iso }), tomorrow);
    a.offer = await waitUntil(g.page, (iso) => !!document.querySelector(`.cal-day[data-iso="${iso}"] .cal-arrange:not([hidden])`), tomorrow, 20000);
    await g.page.click('.cal-arrange');
    a.opened = await waitUntil(g.page, () => document.querySelectorAll('.appt-person').length > 0
      && document.querySelectorAll('.appt-place').length > 0
      && document.querySelectorAll('.appt-lday').length > 0, undefined, 30000);
    const named = (i) => !/^(a|an|the)\s/i.test(i.name ?? '');
    const pick = [];
    const asked = invitees.find((i) => !i.obeys && named(i));
    const bound = invitees.find((i) => i.obeys && named(i)) ?? invitees.find((i) => i.obeys);
    if (asked) pick.push(asked);
    if (bound) pick.push(bound);
    for (const i of invitees) {
      if (pick.length >= 2) break;
      if (!pick.includes(i)) pick.push(i);
    }
    for (const p of pick) await g.page.click(`.appt-person[data-cid="${p.id}"]`);
    a.picked = pick.map((p) => p.name);
    const venue = venues.find((v) => v.group === 'here' && /great hall/i.test(v.name))
      ?? venues.find((v) => v.group === 'here') ?? venues[0];
    await g.page.click(`.appt-place[data-id="${venue.id}"]`);
    a.venue = venue.name;
    const orderIn = () => waitUntil(g.page, () => !!document.querySelector('.appt-rib-b'), undefined, 15000);
    const councilDay = (cal29.days ?? []).find((d, i) => i > 0 && d.entries.some((e) => e.kind === 'council'))?.iso;
    if (councilDay) {
      await g.page.click(`.appt-lday[data-iso="${councilDay}"]`);
      await orderIn();
      await g.page.click('.appt-hour[data-minute="540"]').catch(() => {});
      await g.page.waitForTimeout(400);
      await rest();
      await snap(g, 'appointment-council');
      a.councilDay = councilDay;
      a.councilNote = await g.page.evaluate(() => document.querySelector('.appt-note')?.textContent ?? null);
    }
    await g.page.click(`.appt-lday[data-iso="${tomorrow}"]`);
    a.order = await orderIn();
    const hour = await g.page.evaluate(() => {
      const ok = [...document.querySelectorAll('.appt-hour:not(:disabled)')];
      return (ok.find((b) => b.dataset.minute === '840') ?? ok[0])?.dataset.minute ?? null;
    });
    if (!hour) throw new Error('appointment: no hour of tomorrow can be had');
    await g.page.click(`.appt-hour[data-minute="${hour}"]`);
    await g.page.fill('.appt-matter .appt-input', '[bench] The roof of the tithe barn');
    await g.page.waitForTimeout(500);
    await rest();
    await snap(g, 'appointment');
    a.summary = await g.page.evaluate(() => document.querySelector('.appt-sum')?.textContent ?? null);
    a.note = await g.page.evaluate(() => document.querySelector('.appt-note')?.textContent ?? null);
    await g.page.click('.appt-go');
    a.sentOrClosed = await waitUntil(g.page, () => !document.querySelector('.appt-veil')
      || !!document.querySelector('.appt-sent') || !!document.querySelector('.appt-note.bad'), undefined, 30000);
    if (await g.page.$('.appt-note.bad')) {
      a.refused = await g.page.evaluate(() => document.querySelector('.appt-note.bad')?.textContent ?? null);
      await snap(g, 'appointment-refused');
      throw new Error(`appointment: refused — ${a.refused}`);
    }
    if (await g.page.$('.appt-sent')) {
      a.warnings = await g.page.evaluate(() => [...document.querySelectorAll('.appt-sent .appt-note')].map((n) => n.textContent));
      await rest();
      await snap(g, 'appointment-sent');
      await g.page.click('.appt-go');
    }
    a.onCalendar = await waitUntil(g.page, (iso) => !!document.querySelector(
      `.cal-pane .cal-day[data-iso="${iso}"] .cal-e.k-appointment .cal-who`), tomorrow, 20000);
    await g.page.waitForTimeout(700);
    await rest();
    await snap(g, 'appointment-calendar');
    a.calText = await g.page.evaluate(() => (document.querySelector('.cal-pane')?.innerText ?? '').slice(0, 1500));
    const made = ((await api('GET', '/api/appointment/list'))?.appointments ?? []).find((x) => x.date === tomorrow);
    a.made = made ?? null;
    if (made) out.realAppt = { id: made.id, date: made.date };
    // ESCAPE ORDER: the composer over the calendar takes the first Esc and
    // closes only itself; the second closes the calendar; nothing pauses.
    await g.page.click(`.cal-day[data-iso="${tomorrow}"] .cal-arrange`);
    a.reopened = await waitUntil(g.page, () => !!document.querySelector('.appt-veil'), undefined, 10000);
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    a.esc1 = { composerClosed: !(await composerUp()), calendarKept: await calendarUp(), paused: await paused() };
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    a.esc2 = { calendarClosed: !(await calendarUp()), paused: await paused() };
    if (a.esc1.paused || a.esc2.paused) {
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(400);
    }
    log(`[keep] appointment: ${JSON.stringify({ opened: a.opened, picked: a.picked, venue: a.venue, hour, summary: a.summary, onCalendar: a.onCalendar, made: made ? { id: made.id, state: made.state, minute: made.minute, invitees: made.invitees } : null, esc1: a.esc1, esc2: a.esc2 })}`);
    out.appointment = a;
  }
  if (want.has('calendar') || want.has('calendar-day')) {
    // THE CALENDAR (calendar epic P2): the plaque's date opens it; Today
    // turns the reading to the day's order; Escape closes it WITHOUT pausing;
    // H opens and closes it again.
    const c = {};
    const isOpen = () => g.page.evaluate(() => !!document.querySelector('.cal-veil'));
    const paused = () => g.page.evaluate(() => document.body.classList.contains('menu-open'));
    const ready = (sel) => waitUntil(g.page, (s) => {
      const grid = document.querySelector('.cal-grid');
      return !!document.querySelector(`.cal-pane ${s}`) && !!grid && !grid.classList.contains('cal-grid-wait');
    }, sel, 20000);
    const paneText = () => g.page.evaluate(() => (document.querySelector('.cal-pane')?.innerText ?? '').slice(0, 2000));
    c.dateTitle = await g.page.evaluate(() => document.querySelector('.hud-clock .clock-date')?.title ?? null);
    await g.page.click('.hud-clock .clock-date');
    c.opened = await ready('.cal-ahead');
    await g.page.waitForTimeout(700);
    c.header = await g.page.evaluate(() => document.querySelector('.cal-sub')?.textContent ?? null);
    // The pointer off the sheet's buttons, so no hover or tooltip is shot.
    const rest = () => g.page.mouse.move(Math.round(job.width / 2), Math.round(job.height * 0.07));
    if (want.has('calendar')) {
      await rest();
      await snap(g, 'calendar');
      c.ahead = await paneText();
      c.cells = await g.page.evaluate(() => [...document.querySelectorAll('.cal-cell')]
        .filter((x) => x.querySelector('.cal-marks, .cal-hl')).map((x) => x.title).slice(0, 20));
      // What the next two months hold, by kind (feasts, quarter days…).
      const ahead = await api('GET', `/api/calendar?days=62`);
      c.kinds62 = {};
      for (const d of ahead?.days ?? []) for (const e of d.entries) c.kinds62[e.kind] = (c.kinds62[e.kind] ?? 0) + 1;
      // The next page of the almanac.
      await g.page.click('.cal-mhead .cal-nav:nth-of-type(2)');
      await ready('.cal-ahead');
      await g.page.waitForTimeout(800);
      await rest();
      await snap(g, 'calendar-next-month');
      await g.page.click('.cal-mhead .cal-nav:first-child');
      await ready('.cal-ahead');
      await g.page.waitForTimeout(500);
    }
    if (want.has('calendar-day')) {
      await g.page.click('.cal-todaybtn');
      c.day = await ready('.cal-day');
      await g.page.waitForTimeout(600);
      await rest();
      await snap(g, 'calendar-day');
      c.dayText = await paneText();
      c.arrangeShown = await g.page.evaluate(() => !document.querySelector('.cal-arrange')?.hidden);
      if (out.realAppt) {
        // THE REAL MEETING (P4): the appointment state made one through the
        // composer against this backend — its day, its invitees as the
        // server reports them ("sent for" until each one's word comes).
        await g.page.evaluate((iso) => window.__sovereignCalendar?.instance?.open({ day: iso }), out.realAppt.date);
        c.appt = await waitUntil(g.page, (iso) => !!document.querySelector(`.cal-pane .cal-day[data-iso="${iso}"] .cal-who`),
          out.realAppt.date, 20000);
        await g.page.waitForTimeout(600);
        await rest();
        await snap(g, 'calendar-day-appt');
        c.apptText = await paneText();
        await g.page.evaluate(() => { const p = document.querySelector('.cal-pane'); if (p) p.scrollTop = p.scrollHeight; });
        await g.page.waitForTimeout(300);
        await snap(g, 'calendar-day-foot');
        await g.page.click('.cal-switch .fo-copt:first-child');
        await ready('.cal-ahead .cal-who');
        await g.page.waitForTimeout(500);
        await rest();
        await snap(g, 'calendar-ahead-appt');
      } else {
        // An appointment as P3 will write it, served over the real payloads
        // (this world mints none yet): three of the hall's own souls asked —
        // one will come, one declined, one's word not yet back. The answer
        // lines are the BENCH'S, marked so; no model spoke them.
        const names = (info.npcs ?? []).map((n) => n.name).filter((n) => n && !/^(a|an|the)\s/i.test(n));
        const who = [
          { cid: 'bench-1', name: names[0] ?? 'Aldith', answer: 'yes', line: '[bench] I shall come at the hour, my lord.' },
          { cid: 'bench-2', name: names[1] ?? 'Wulfric', answer: 'no', line: '[bench] The mill will not wait on me, lord.' },
          { cid: 'bench-3', name: names[2] ?? 'Edith', answer: 'sent' },
        ];
        const todayIso = (await api('GET', '/api/calendar?days=1'))?.today?.iso;
        c.todayIso = todayIso;
        const a = {
          kind: 'appointment', title: 'To settle the matter of the east field', minute: 14 * 60, until: 15 * 60,
          place: 'The Great Hall', place_id: info.hall, who, ref: 'bench-appt', mine: true, state: 'scheduled',
        };
        await g.page.route(/\/api\/calendar\/day(\?|$)/, async (route) => {
          const response = await route.fetch();
          const json = await response.json();
          if (json.iso === todayIso) {
            json.rows = [...(json.rows ?? []), { minute: a.minute, until: a.until, kind: 'appointment', title: a.title,
              place: a.place, place_id: a.place_id, ref: a.ref, who }].sort((x, y) => x.minute - y.minute);
          }
          await route.fulfill({ response, json });
        });
        await g.page.route(/\/api\/calendar(\?|$)/, async (route) => {
          const response = await route.fetch();
          const json = await response.json();
          for (const d of json.days ?? []) {
            if (d.iso === todayIso) d.entries = [...d.entries, a];
          }
          await route.fulfill({ response, json });
        });
        await g.page.evaluate(() => window.__sovereignCalendar?.instance?.refresh());
        c.appt = await waitUntil(g.page, () => !!document.querySelector('.cal-pane .cal-day .cal-who'), undefined, 20000);
        await g.page.waitForTimeout(600);
        await rest();
        await snap(g, 'calendar-day-appt');
        c.apptText = await paneText();
        c.arrangeShown = await g.page.evaluate(() => !document.querySelector('.cal-arrange')?.hidden);
        // The foot of the day: the arrange offer (P4 registers its handler).
        await g.page.evaluate(() => { const p = document.querySelector('.cal-pane'); if (p) p.scrollTop = p.scrollHeight; });
        await g.page.waitForTimeout(300);
        await snap(g, 'calendar-day-foot');
        // The days ahead, carrying the same served appointment.
        await g.page.click('.cal-switch .fo-copt:first-child');
        await ready('.cal-ahead .cal-who');
        await g.page.waitForTimeout(500);
        await rest();
        await snap(g, 'calendar-ahead-appt');
        await g.page.unroute(/\/api\/calendar\/day(\?|$)/);
        await g.page.unroute(/\/api\/calendar(\?|$)/);
      }
    }
    // Escape closes it and does not pause; H opens and closes it again.
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    c.escClosed = !(await isOpen());
    c.escPaused = await paused();
    if (c.escPaused) { await g.page.keyboard.press('Escape'); await g.page.waitForTimeout(400); }
    await g.page.keyboard.press('h');
    await g.page.waitForTimeout(500);
    c.hOpened = await isOpen();
    await g.page.keyboard.press('h');
    await g.page.waitForTimeout(400);
    c.hClosed = !(await isOpen());
    log(`[keep] calendar: ${JSON.stringify({ opened: c.opened, header: c.header, escClosed: c.escClosed, escPaused: c.escPaused, hOpened: c.hOpened, hClosed: c.hClosed, kinds62: c.kinds62, arrangeShown: c.arrangeShown, realAppt: !!out.realAppt })}`);
    out.calendar = c;
  }
  if (want.has('moot')) {
    // THE MOOT (deeds book P9: the old Moot Roll retired into the Deeds book): the
    // Moot button and M open the book at the court, In hand unfolded. Empty first,
    // then with a dev-minted case against someone in the hall, then synthetic
    // rolls (none, long); Escape and M both close it. The shot names are the old roll's.
    const MOOT = '.hud-group[data-label="Moot"]';
    const HAND = () => g.page.evaluate(() => (document.querySelector('.deeds-panel .dw-hand')?.innerText ?? '').slice(0, 1200));
    const paused = () => g.page.evaluate(() => document.body.classList.contains('menu-open'));
    const shown = () => g.page.evaluate(() => {
      const p = document.querySelector('.deeds-panel');
      return !!p && p.style.display === 'flex';
    });
    const body = () => waitUntil(g.page, () => {
      const p = document.querySelector('.deeds-panel');
      return !!p && p.style.display === 'flex' && !/Reading the record/.test(p.textContent ?? '') && !!p.querySelector('.dw-hand');
    }, undefined, 15000);
    const m = { tabLabel: await g.page.evaluate((s) => document.querySelector(s)?.title ?? null, MOOT) };
    await g.page.click(MOOT);
    m.emptyRows = await body();
    await g.page.waitForTimeout(500);
    await snap(g, 'moot-empty');
    m.emptyText = await HAND();
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    m.escClosed = !(await shown());
    m.escPaused = await paused();
    if (await paused()) { await g.page.keyboard.press('Escape'); await g.page.waitForTimeout(400); }
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (target) {
      m.accuse = await api('GET', `/api/dev/justice/accuse/${encodeURIComponent(target.id)}`);
      m.accuse2 = await api('GET', `/api/dev/justice/accuse/${encodeURIComponent(target.id)}?crime=theft`);
    }
    await g.page.keyboard.press('m');
    m.fullRows = await body();
    await g.page.waitForTimeout(500);
    await snap(g, 'moot-cases');
    m.fullText = await HAND();
    await g.page.keyboard.press('m');
    await g.page.waitForTimeout(400);
    m.mToggledClosed = !(await shown());
    // Synthetic rolls (the page's own fetch is answered locally, the book's
    // /api/justice/cases shape): a wholly empty roll, then a long one with the
    // lord's own matter, cases to be heard and bound-over rows.
    const row = (i, st, extra = {}) => ({ id: `c${i}`, state: st, crime: 'theft', word: 'theft', day: i, court: 'hall',
      line: `Wulfric Miller of the lower mill, for the stolen ewe number ${i}, which he denies`,
      doom_line: 'Fined six pence and bidden to keep the peace.', ...extra });
    const serve = (payload) => g.page.route('**/api/justice/cases', (r) => r.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(payload) }));
    await serve({ moot: null, shire: null, mine: null, against: [], heard: [], read: [], church: [], bound: [], settled: [] });
    await g.page.keyboard.press('m');
    m.noneRows = await body();
    await g.page.waitForTimeout(500);
    await snap(g, 'moot-none');
    m.noneText = await HAND();
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    if (await shown()) { await g.page.click('.deeds-panel .lw-close').catch(() => {}); await g.page.waitForTimeout(300); }
    await g.page.unroute('**/api/justice/cases');
    await serve({
      moot: { line: 'Your moot sits on Thursday, in three days, at the third hour; you judge.' },
      shire: null,
      against: [],
      heard: [1, 2, 3, 4, 5, 6].map((i) => row(i, 'accused', { docket_line: 'To be heard before you.' })),
      read: [],
      church: [],
      bound: [7, 8].map((i) => row(i, 'bound_over', { court: 'shire', court_line: 'The hundred sits in 3 days.' })),
      settled: [9, 10, 11, 12, 13].map((i) => row(i, i === 13 ? 'moot' : 'settled')),
      mine: row(99, 'bound_over', { line: 'you, for the death of Godric the reeve', court_line: 'YOU stand accused. 1 of 3 oaths pledged; the hundred sits in 2 days.', oaths_sworn: 1, oaths_needed: 3 }),
    });
    await g.page.keyboard.press('m');
    m.longRows = await body();
    await g.page.waitForTimeout(500);
    await snap(g, 'moot-long');
    m.scroll = await g.page.evaluate(() => { const b = document.querySelector('.deeds-panel .dw-handlist'); return b ? { sh: b.scrollHeight, ch: b.clientHeight, oy: getComputedStyle(b).overflowY } : null; });
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    await g.page.unroute('**/api/justice/cases');
    out.moot = m;
  }
  if (want.has('letters')) {
    // THE LETTERS WINDOW (realm statecraft 1.6): the desk is not reachable
    // under webdriver, so the book is drawn from a bench payload through the
    // panel's own fixture door (window.__lettersFixture) — a ruler's thread
    // with a pending instrument focused, then the composer over the real
    // /api/letter/recipients. Escape must close it without pausing.
    const ord = (y, m, d) => Math.round((Date.UTC(y, m - 1, d) - Date.UTC(1970, 0, 1)) / 86400000) + 719163;
    const npc = (i) => (info.npcs ?? [])[i]?.id ?? `ch_bench${i}`;
    const fixture = {
      threads: [
        { cid: npc(0), name: 'Godwine of Aldmere', title_name: 'Earldom of Aldmere', portrait: null, unread: 1, letters: [
          { id: 'ltr_b1', dir: 'in', day: ord(1066, 8, 30), intent: 'news', unread: false,
            greeting: 'To my neighbour of Cinderfall, greeting,', closing: 'Yours in good faith', written_at: 'Aldmere',
            body: 'The harvest is in at Aldmere and the barns are full. My reeve tells me your men were seen on the ford road at Lammas; I trust it was only hunting.\n\nWe should speak before the winter closes the passes.' },
          { id: 'ltr_b2', dir: 'out', day: ord(1066, 9, 6), intent: 'request', unread: false,
            greeting: 'Godwine,', closing: 'As our fathers were', written_at: 'Cinderfall',
            body: 'It was hunting. Send your steward to me at Michaelmas and we will settle the matter of the ford between us, as our fathers did.' },
          { id: 'ltr_b3', dir: 'in', day: ord(1066, 10, 9), intent: 'news', instrument_id: 'ins_bench1', unread: false, kind: 'peace_offer',
            narration: 'Godwine of Aldmere offers peace: the ford and its mill to remain his, the hostages to be returned on both sides before Martinmas, and twenty marks paid to you each Easter for three years.' },
        ] },
        { cid: npc(1), name: 'Hild', title_name: '', portrait: null, unread: 1, letters: [
          { id: 'ltr_b4', dir: 'in', day: ord(1066, 10, 11), intent: 'affection', body: 'Come home before the frost.', unread: true, on_desk: true },
        ] },
        { cid: 'ch_bench_steward', name: 'Edric the Steward', title_name: '', portrait: null, unread: 0, letters: [
          { id: 'ltr_b6', dir: 'in', day: ord(1066, 10, 1), intent: 'news', unread: false, written_at: 'Cinderfall',
            greeting: 'My lord,', closing: 'Your faithful servant',
            body: 'The month was kinder than the last. The mill paid its due and the tolls on the ford road came in whole, but the masons ate more than I had hoped.\n\nI would have you mark the arrears to the smith before Martinmas.',
            form: { kind: 'account', title: 'County', house: 'Cinderfall', day: 1, month: 'October', year: 1066, lines: [
              { label: 'Rents of the demesne', amount: 1440, dir: 'in' }, { label: 'Tolls on the ford road', amount: 312, dir: 'in' },
              { label: 'Wages of the household', amount: 980, dir: 'out' }, { label: 'The masons at the wall', amount: 520, dir: 'out' },
              { label: 'The reeves speak of grumbling at the wells', amount: 0, dir: '' }] } },
        ] },
        { cid: 'ch_bench_unknown', name: 'a name unknown to you', title_name: '', portrait: null, unread: 0, letters: [
          { id: 'ltr_b5', dir: 'in', day: ord(1066, 9, 20), intent: 'warning', body: 'Watch the men who drink at the mill.' },
        ] },
      ],
      pending: [
        { inst_id: 'ins_bench1', kind: 'peace_offer', from_name: 'Godwine of Aldmere', from_title_name: 'Earldom of Aldmere',
          arrived_day: ord(1066, 10, 12), line: '', answers: [
            { id: 'accept', label: 'Accept the terms' }, { id: 'counter', label: 'Ask better terms' }, { id: 'refuse', label: 'Refuse' }] },
        { inst_id: 'summons:bench', kind: 'summons', from_name: 'your liege', from_title_name: '', arrived_day: 0,
          line: 'The banners of Wessex are called to muster; 12 days remain to answer.', answers: [
            { id: 'answer_call', label: 'Answer the call' }, { id: 'send_banners', label: 'Send the banners' },
            { id: 'beg_off', label: 'Beg off, paying scutage' }, { id: 'refuse', label: 'Refuse the call' }] },
      ],
      on_the_road: [
        { kind: 'letter', to_name: 'Hild', arrive_day: null, days_left: null },
        { kind: 'recall', to_name: 'Godwine of Aldmere', arrive_day: ord(1066, 10, 16), days_left: 3 },
      ],
    };
    // HERALDRY (P3): the ruler's thread and the peace offer drawn on a REAL
    // known ruler and his title, and the lord himself, so the seals press real
    // arms (an invented cid has none to give).
    try {
      const ix = await api('GET', '/api/rulers/index');
      const realm = (ix.titles ?? []).find((t) => t.holder && t.relation !== 'mine' && t.knowledge !== 'unknown');
      if (realm) {
        Object.assign(fixture.threads[0], { cid: realm.holder.id, title_id: realm.id });
        Object.assign(fixture.pending[0], { from_cid: realm.holder.id, from_title_id: realm.id });
      }
      if (ix.me?.id) fixture.me = ix.me.id;
    } catch {
      /* the fixture stands as it was */
    }
    const lt = {};
    lt.hook = await g.page.evaluate((f) => {
      if (!window.__lettersFixture) return false;
      window.__lettersFixture(f, { cid: f.threads[0].cid, focus: 'ltr_b3' });
      return true;
    }, fixture);
    lt.up = await waitUntil(g.page, () => !!document.querySelector('.letter-panel .lw-doc'), undefined, 10000);
    await g.page.waitForTimeout(800);
    await snap(g, 'letters-thread');
    // Letters as letters (2026-10-19): the first letter of the thread, a
    // sealed one lying on the desk, and the steward's account.
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: f.threads[0].cid, focus: 'ltr_b1' }), fixture);
    await g.page.waitForTimeout(600);
    await snap(g, 'letters-letter');
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: f.threads[1].cid, focus: 'ltr_b4' }), fixture);
    await g.page.waitForTimeout(600);
    await snap(g, 'letters-desk');
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: 'ch_bench_steward', focus: 'ltr_b6' }), fixture);
    await g.page.waitForTimeout(600);
    await snap(g, 'letters-account');
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: f.threads[0].cid, focus: 'ltr_b3' }), fixture);
    await g.page.waitForTimeout(400);
    // The summons: an answer with no letter in a thread.
    await g.page.click('.letter-panel .lw-pend[data-inst="summons:bench"]').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'letters-summons');
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { compose: true }), fixture);
    lt.people = await waitUntil(g.page, () => document.querySelectorAll('.letter-panel .lw-person').length > 0, undefined, 20000);
    if (lt.people) await g.page.click('.letter-panel .lw-person');
    await g.page.fill('.letter-panel .lw-greet-in', 'Godwine, greeting,').catch(() => {});
    await g.page.fill('.letter-panel .lw-pen', 'The ford road is open again. Come to the hall at Michaelmas and bring your reeve.').catch(() => {});
    await g.page.fill('.letter-panel .lw-close-in', 'Your neighbour').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'letters-compose');
    // bf1104 (user 11-04): a REPLY sits under its thread; and a reply carrying a matter's answer.
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { compose: true, cid: f.threads[0].cid }), fixture);
    await g.page.waitForTimeout(700);
    await snap(g, 'letters-reply');
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { compose: true, cid: f.threads[0].cid, answering: {
      cid: f.threads[0].cid, name: f.threads[0].name, matter_id: 'petition:bench', verb: 'grant', choice: null,
      prefill: 'I grant what you ask.', line: 'Asks for a place in your household', label: 'Grant' } }), fixture);
    await g.page.waitForTimeout(700);
    await snap(g, 'letters-answer');
    // MAKE KNOWN (2026-10-19): the picker over the real /api/letters/tellable.
    await g.page.click('.letter-panel .lw-known-btn').catch(() => {});
    await g.page.waitForTimeout(1200);
    await g.page.click('.letter-panel .lw-known-row').catch(() => {});
    await g.page.waitForTimeout(400);
    await snap(g, 'letters-known');
    // The instrument tab (realm statecraft 2.3): each instrument by its own door.
    await g.page.click('.letter-panel .lw-ctabs [data-tab="instrument"]').catch(() => {});
    lt.instruments = await waitUntil(g.page, () => !!document.querySelector('.letter-panel .lw-instlist'), undefined, 15000);
    await g.page.waitForTimeout(500);
    await snap(g, 'letters-instrument');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    lt.esc = {
      closed: await g.page.evaluate(() => getComputedStyle(document.querySelector('.letter-panel')).display === 'none'),
      paused: await g.page.evaluate(() => document.body.classList.contains('menu-open')),
    };
    if (lt.esc.paused) await g.page.keyboard.press('Escape');
    out.letters = lt;
    log(`[letters] ${JSON.stringify(lt)}`);
  }
  if (want.has('rulers')) {
    // REALMS & RULERS (realm statecraft 2.3) over the REAL bench world: the
    // lord's own realm (REAL, read live), a KNOWN neighbour and an UNKNOWN
    // realm, each through the window's own door (R, then __rulersOpen). The
    // Intelligence leaf is where the tiers differ, so each is shot there.
    const ix = await api('GET', '/api/rulers/index');
    const rows = ix.titles ?? [];
    const rank = { Empire: 4, Kingdom: 3, Duchy: 2, County: 1 };
    const byRank = (a, b) => (rank[b.rank] ?? 0) - (rank[a.rank] ?? 0) || String(a.id).localeCompare(String(b.id));
    const own = rows.filter((t) => t.held).sort(byRank)[0];
    const known = rows.filter((t) => t.knowledge === 'known' && !t.held && !t.serves).sort(byRank)[0];
    const unknown = rows.filter((t) => t.knowledge === 'unknown' && !t.vacant).sort(byRank)[0];
    const rw = { titles: rows.length, own: own?.id, known: known?.id, unknown: unknown?.id };
    await g.page.keyboard.press('r');
    rw.up = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-card'), undefined, 20000);
    await g.page.waitForTimeout(900);
    await snap(g, 'rulers-own');
    const leafShot = async (id, leaf, name) => {
      if (!id) return;
      await g.page.evaluate(({ id, leaf }) => window.__rulersOpen?.(id, leaf), { id, leaf });
      await waitUntil(g.page, (id) => !!document.querySelector(`.rulers-panel .rw-row.on[data-id="${id}"]`) || !!document.querySelector('.rulers-panel .rw-card'), id, 20000);
      await g.page.waitForTimeout(900);
      await snap(g, name);
    };
    await leafShot(own?.id, 'intel', 'rulers-own-intel');
    await leafShot(own?.id, 'family', 'rulers-own-family');
    await leafShot(own?.id, 'diplomacy', 'rulers-own-diplomacy');
    await leafShot(known?.id, 'intel', 'rulers-known-intel');
    await leafShot(known?.id, 'ruler', 'rulers-known-ruler');
    await leafShot(unknown?.id, 'intel', 'rulers-unknown-intel');
    await leafShot(unknown?.id, 'ruler', 'rulers-unknown-ruler');
    // The neighbours filter, and a find.
    await g.page.click('.rulers-panel .fo-copt[data-f="neighbours"]').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'rulers-neighbours');
    rw.texts = await g.page.evaluate(() => (document.querySelector('.rulers-panel .rw-leaf')?.innerText ?? '').slice(0, 600));
    // "Send an embassy" opens the Council window at the chancellor's seat.
    if (unknown?.id) {
      await g.page.evaluate((id) => window.__rulersOpen?.(id, 'intel'), unknown.id);
      await g.page.waitForTimeout(900);
      await g.page.click('.rulers-panel .rw-cardchips [data-kind="embassy"]').catch(() => {});
      rw.councilFromRulers = await waitUntil(g.page, () => !!document.querySelector('.council-panel .cw-seat.on'), undefined, 15000);
      await g.page.waitForTimeout(900);
      await snap(g, 'rulers-to-council');
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(400);
    }
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    rw.esc = {
      closed: await g.page.evaluate(() => getComputedStyle(document.querySelector('.rulers-panel')).display === 'none'),
      paused: await g.page.evaluate(() => document.body.classList.contains('menu-open')),
    };
    if (rw.esc.paused) await g.page.keyboard.press('Escape');
    out.rulers = rw;
    log(`[rulers] ${JSON.stringify(rw)}`);
  }
  if (want.has('council')) {
    // THE COUNCIL (realm statecraft 2.2/2.3) over the real bench world,
    // through the HUD's Council tab: the chancellor's seat, a target chosen,
    // then the marshal and the envoys.
    const cw = {};
    await g.page.click('.hud-group[data-tab="council"]');
    cw.up = await waitUntil(g.page, () => document.querySelectorAll('.council-panel .cw-seat').length > 0, undefined, 20000);
    await g.page.waitForTimeout(1200);
    cw.faces = await g.page.evaluate(() => ({
      circles: document.querySelectorAll('.council-panel .hud-portrait').length,
      painted: document.querySelectorAll('.council-panel .hud-portrait.has-face').length,
    }));
    await snap(g, 'council-chancellor');
    // A councillor's dossier over the window: the card above the book, the
    // skills row (known by station), Escape back to the book.
    await g.page.click('.council-panel .cw-thead [data-act="dossier"]').catch(() => {});
    cw.dossier = await waitUntil(g.page, () => !!document.querySelector('.char-card .dossier-skills'), undefined, 15000);
    await g.page.waitForTimeout(800);
    await snap(g, 'council-dossier');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    cw.backToBook = await g.page.evaluate(() => getComputedStyle(document.querySelector('.council-panel')).display !== 'none'
      && document.querySelector('.council-panel').style.zIndex === '');
    await g.page.click('.council-panel .cw-target').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'council-target');
    await g.page.click('.council-panel .cw-seat[data-seat="spymaster"]').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'council-spymaster');
    await g.page.click('.council-panel .cw-seat[data-seat="marshal"]').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'council-marshal');
    // Knights II K5: the sixth seat, the Captain of the Guard (the watch's
    // link to the Military book), also at 5120x2160.
    await g.page.click('.council-panel .cw-seat[data-seat="captain"]').catch(() => {});
    await g.page.waitForTimeout(500);
    cw.captainSeat = await g.page.evaluate(() => !!document.querySelector('.council-panel .cw-seat[data-seat="captain"]'));
    await snap(g, 'council-captain');
    {
      const vpC = g.page.viewportSize();
      await g.page.setViewportSize({ width: 5120, height: 2160 });
      await g.page.waitForTimeout(700);
      await snap(g, 'council-captain-wide');
      await g.page.setViewportSize(vpC);
      await g.page.waitForTimeout(400);
    }
    // HIRE AND FIRE (2.5): the marshal's Appoint list, then the seat put out
    // (Dismiss, armed two-step) and standing empty in its grace.
    await g.page.click('.council-panel [data-act="appoint-open"][data-seat="marshal"]').catch(() => {});
    cw.hireList = await waitUntil(g.page, () => !!document.querySelector('.council-panel .cw-cand, .council-panel .cw-cands-none'), undefined, 20000);
    await g.page.waitForTimeout(900);
    cw.hireCands = await g.page.evaluate(() => [...document.querySelectorAll('.council-panel .cw-cand')].slice(0, 12).map((r) => r.textContent?.replace(/\s+/g, ' ').trim()));
    await snap(g, 'council-hire-candidates');
    await g.page.click('.council-panel [data-act="appoint-close"]').catch(() => {});
    await g.page.click('.council-panel .cw-dismiss').catch(() => {});
    await g.page.waitForTimeout(200);
    await g.page.click('.council-panel .cw-dismiss').catch(() => {});
    cw.hireEmpty = await waitUntil(g.page, () => !!document.querySelector('.council-panel .cw-seat.cw-empty[data-seat="marshal"]'), undefined, 20000);
    await g.page.waitForTimeout(900);
    await snap(g, 'council-hire-empty');
    await g.page.click('.council-panel .cw-envrow').catch(() => {});
    await g.page.waitForTimeout(500);
    await snap(g, 'council-envoys');
    // A narrow window: the pages stack.
    const vp = g.page.viewportSize();
    await g.page.setViewportSize({ width: 760, height: 900 });
    await g.page.waitForTimeout(600);
    await snap(g, 'council-narrow');
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(400);
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    cw.esc = {
      closed: await g.page.evaluate(() => getComputedStyle(document.querySelector('.council-panel')).display === 'none'),
      paused: await g.page.evaluate(() => document.body.classList.contains('menu-open')),
    };
    if (cw.esc.paused) await g.page.keyboard.press('Escape');
    out.council = cw;
    log(`[council] ${JSON.stringify(cw)}`);
  }
  if (want.has('prisoners')) {
    // THE PRISONERS (realm statecraft 2.4). The real gaol first (a fresh
    // world holds no one: the empty page), then a bench payload through the
    // window's fixture door — two prisoners (a cell, house arrest), a fled
    // man with his Search chip, the tidings — the card, an armed grave
    // chip, the council's pick, the escape.
    const pw = {};
    await g.page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:open-prisoners')));
    pw.real = await waitUntil(g.page, () => !!document.querySelector('.prisoners-panel .lw-blank, .prisoners-panel .pw-row'), undefined, 15000);
    await g.page.waitForTimeout(700);
    await snap(g, 'prisoners-real');
    const ord = (y, m, d) => Math.round((Date.UTC(y, m - 1, d) - Date.UTC(1970, 0, 1)) / 86400000) + 719163;
    const npc = (i) => (info.npcs ?? [])[i]?.id ?? `ch_bench${i}`;
    const fates = (gates) => [
      ['release', 'Set free'], ['ransom', 'Ask a ransom'], ['execute', 'Execute'], ['sacrifice', 'Give to the gods'],
      ['concubine', 'Take as concubine'], ['conversion', 'Demand conversion'], ['torture', 'Torture'],
      ['price', 'Demand a price'], ['banish', 'Banish'], ['recruit', 'Offer a place'], ['cell', 'To the cells'],
      ['house_arrest', 'House arrest'],
    ].map(([fate, label]) => ({ fate, label, available: !gates[fate], why_not: gates[fate] ?? '',
      ...(fate === 'price' && !gates[fate] ? { options: [{ arg: 'fealty', label: 'swear fealty' }, { arg: 'renounce:t1', label: 'renounce a claim' }] } : {}) }));
    const view = {
      ok: true,
      prisoners: [
        { cid: npc(0), name: 'Godwine of Aldmere', captor_top: 't_me', war_id: 'war_b', since_day: ord(1066, 9, 2), days_held: 41,
          worth: 2400, worth_line: '£10', place: 'cell', room: '', room_name: 'The Gaol', cause: 'war', rank: 'Count',
          kin: [{ cid: npc(1), name: 'Edith of Aldmere' }, { cid: 'ch_b_k2', name: 'Wulfric' }],
          ransom: null,
          fates: fates({ sacrifice: 'your gods do not ask for that', concubine: 'your faith keeps no concubines',
            conversion: 'he keeps your faith already', recruit: 'a landed lord keeps his own court', cell: 'he is in the cells already' }) },
        { cid: npc(2), name: 'Sir Ralf the Younger', captor_top: 't_me', war_id: 'war_b', since_day: ord(1066, 10, 1), days_held: 12,
          worth: 600, worth_line: '50s', place: 'house', room: '', room_name: '', cause: 'war', rank: '',
          kin: [], ransom: { inst_id: 'ins_b', state: 'riding', arrive_day: ord(1066, 10, 19) },
          fates: fates({ ransom: 'a ransom is already asked', sacrifice: 'your gods do not ask for that',
            concubine: 'your faith keeps no concubines', conversion: 'he keeps your faith already',
            price: 'he has nothing you would take', house_arrest: 'he is under house arrest already' }) },
      ],
      escapes: [
        { esc_id: 'esc_b1', cid: 'ch_b_fled', name: 'Osric the reeve’s son', day: ord(1066, 10, 11), alarmed: true,
          search: { available: true, why_not: '' }, found: null, home: false },
      ],
      tidings: [
        { day: ord(1066, 10, 1), line: 'Sir Ralf the Younger is brought in from the field and lodged in the keep.', esc_id: null },
        { day: ord(1066, 10, 11), line: 'At dawn the gaoler finds a cell empty: Osric the reeve’s son is gone.', esc_id: 'esc_b1' },
      ],
    };
    pw.hook = await g.page.evaluate((v) => {
      if (!window.__prisonersFixture) return false;
      window.__prisonersFixture(v, { cid: v.prisoners[0].cid });
      return true;
    }, view);
    await g.page.waitForTimeout(800);
    await snap(g, 'prisoners-card');
    await g.page.click('.prisoners-panel .pw-grave:not([disabled])').catch(() => {});
    await g.page.waitForTimeout(300);
    await snap(g, 'prisoners-armed');
    await g.page.click('.prisoners-panel [data-act="council-open"]').catch(() => {});
    await g.page.waitForTimeout(300);
    await g.page.evaluate(() => document.querySelector('.prisoners-panel .pw-leaf')?.scrollTo(0, 99999));
    await g.page.waitForTimeout(300);
    await snap(g, 'prisoners-council');
    await g.page.click('.prisoners-panel .pw-row[data-cid]:nth-of-type(2)').catch(() => {});
    await g.page.evaluate((v) => window.__prisonersFixture?.(v, { cid: v.prisoners[1].cid }), view);
    await g.page.waitForTimeout(500);
    await snap(g, 'prisoners-house');
    await g.page.evaluate((v) => window.__prisonersFixture?.(v, { esc: 'esc_b1' }), view);
    await g.page.waitForTimeout(500);
    await snap(g, 'prisoners-escape');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    pw.esc = {
      closed: await g.page.evaluate(() => getComputedStyle(document.querySelector('.prisoners-panel')).display === 'none'),
      paused: await g.page.evaluate(() => document.body.classList.contains('menu-open')),
    };
    if (pw.esc.paused) await g.page.keyboard.press('Escape');
    out.prisoners = pw;
    log(`[prisoners] ${JSON.stringify(pw)}`);
  }
  if (want.has('matters')) {
    // BEFORE YOU — the docket (matters epic P4). The real world's docket by
    // its own key (B), then a BUSY bench payload through the window's fixture
    // door (every band, every kind's right page, an answer's choices, the
    // agenda leaf), an empty docket, the gloss card, and a narrow window.
    const mw = {};
    await g.page.keyboard.press('b');
    mw.up = await waitUntil(g.page, () => {
      const p = document.querySelector('.matters-panel');
      return !!p && getComputedStyle(p).display !== 'none' && !document.querySelector('.matters-panel .lw-wait');
    }, undefined, 25000);
    await g.page.waitForTimeout(900);
    mw.realText = await g.page.evaluate(() => (document.querySelector('.matters-panel')?.innerText ?? '').slice(0, 1500));
    await snap(g, 'matters-real');
    const T = 389500;
    const M = (o) => ({ about: [], title_id: 't', raised_day: T - 3, due_day: 0, cost_of_ignoring: '', stakes: [], verbs: [], motion: null, tabled: false, ...o });
    const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
    const fixture = {
      ok: true, today: T, notes: ['the lord’s wish to begin the granary at Harrowmere was settled in the Economy book'],
      aims: ['to see Edith wed into a house that can stand beside ours', 'to hold Ravensworth before I am forty', 'to keep the abbey’s debt from the chest'],
      council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true },
      agenda: [
        { matter_id: 'fiscal:t:loan_due:abbey', kind: 'repay_loan' },
        { matter_id: 'prisoner:p1', kind: 'prisoner_fate' },
        { matter_id: 'motion:start_work:aa11', kind: 'start_work' },
      ],
      matters: [
        M({ id: 'case:c1', kind: 'grievance', source: 'justice', glyph: 'scales', source_label: 'Your court', line: 'the theft of a silver cup from the buttery', due_day: T + 2, about: ['n_tom'],
          lede: 'Tom the under-butler was seen leaving the buttery with the steward’s silver cup beneath his cloak. Agnes the cook saw it and told your steward.',
          cost_of_ignoring: 'Unheard, the grievance lapses on Wednesday and the cup is never answered for.',
          stakes: [{ cid: 'n_agnes', name: 'Agnes', side: 'for', why: 'saw it done' }, { cid: 'n_wat', name: 'Walter the steward', side: 'for', why: 'the wronged' }, { cid: 'n_meg', name: 'Meg', side: 'against', why: 'shares his purse' }],
          unknown_stakes: 1,
          verbs: [V('decree', 'Decree', true, '', { choices: [{ id: 'press', label: 'Press it' }, { id: 'pardon', label: 'Pardon him' }], armed: true }), V('table', 'Put to the council'), V('delegate', 'Hand it to the Chancellor', false, 'This is yours to decide.'), V('defer', 'Not now')] }),
        M({ id: 'inst:i1', kind: 'match_offer', source: 'statecraft', glyph: 'seal', source_label: 'A letter from Leofric of Dunmoor', line: 'an offer to match your daughter Edith with Leofric’s heir', due_day: T + 5, about: ['n_leof'],
          lede: 'Leofric of Dunmoor writes in his own hand: his son Aldred, nineteen, for your daughter Edith, sixteen; and with the match, a promise between the houses.',
          cost_of_ignoring: 'Unanswered, the offer lapses on Sunday and Leofric is told you did not reply.',
          stakes: [{ cid: 'n_leof', name: 'Leofric of Dunmoor', side: 'for', why: 'asks it' }],
          verbs: [V('answer', 'Answer', true, '', { choices: [{ id: 'accept', label: 'Accept the match' }, { id: 'refuse', label: 'Refuse it' }], armed: true }), V('table', 'Put to the council'), V('defer', 'Not now')] }),
        M({ id: 'fiscal:t:loan_due:abbey', kind: 'loan_due', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'the abbey’s loan, falling due', due_day: T + 6, tabled: true,
          lede: 'The abbey of St Ives lent you £12 at Lady Day; the second instalment of £4 6s falls due on Monday. The chest holds £9.',
          cost_of_ignoring: 'Unpaid after thirty days’ grace, the abbey takes the render of Harrowmere in gage.',
          stakes: [{ cid: 'n_wat', name: 'Walter the steward', side: 'for', why: 'asks it' }],
          verbs: [V('decree', 'Decree'), V('untable', 'Take off the agenda'), V('delegate', 'Hand it to the Steward'), V('defer', 'Not now')] }),
        M({ id: 'prisoner:p1', kind: 'prisoner', source: 'dungeon', glyph: 'keys', source_label: 'The cells', line: 'Sir Hugh of Blackmere, taken at Fennick Ford', about: ['n_hugh'], tabled: true,
          lede: 'Sir Hugh of Blackmere was taken at Fennick Ford and lies in the west cell. His brother holds Blackmere and has written nothing.',
          verbs: [V('decree', 'Decree', true, '', { choices: [{ id: 'ransom', label: 'Set a ransom' }, { id: 'release', label: 'Release him' }, { id: 'cell', label: 'Keep him in the cell' }, { id: 'execute', label: 'Execute him', enabled: false }], armed: true }), V('untable', 'Take off the agenda'), V('defer', 'Not now')] }),
        M({ id: 'fiscal:t:banditry:harrow', kind: 'banditry', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'outlaws on the roads of Harrowmere', due_day: T + 20,
          lede: 'Two trains were robbed on the Harrowmere road this month; the reeve counts the banditry there as heavy.',
          cost_of_ignoring: 'The roads of Harrowmere bleed the render and rob the trains while it stands.',
          verbs: [V('decree', 'Decree'), V('table', 'Put to the council'), V('delegate', 'Hand it to the Marshal'), V('defer', 'Not now')] }),
        M({ id: 'case:c2', kind: 'wergild', source: 'justice', glyph: 'scales', source_label: 'Your court', line: 'the blood-price for Osric the miller', due_day: T + 11, about: ['n_god'],
          lede: 'Godric’s kin demand twenty shillings for Osric, slain in the mill-race quarrel. The shire will hear it if it goes unpaid.',
          cost_of_ignoring: 'Unanswered, it goes before the shire at the quarter day.',
          verbs: [V('decree', 'Decree', false, 'Only the kin can take the blood-price, face to face.'), V('table', 'Put to the council', false, 'Not yet a council matter.'), V('defer', 'Not now')] }),
        M({ id: 'cause:cb_claim:k1', kind: 'press_claim', source: 'military', glyph: 'sword', source_label: 'The war council', line: 'the claim the officers found, upon Ravensworth', due_day: 0,
          lede: 'Your chancellor’s errand is done: a claim upon Ravensworth, good in law for ten years. The council must hear it before the herald rides.',
          verbs: [V('table', 'Put to the council'), V('decree', 'Decree', false, 'A cause of war must be heard by the council first.'), V('defer', 'Not now')] }),
        M({ id: 'sentence:s1', kind: 'sentence', source: 'justice', glyph: 'keys', source_label: 'Your court', line: 'Will Thatcher, in the gaol for brawling', due_day: T + 40,
          lede: 'Will Thatcher was doomed to forty days for the brawl at the Michaelmas fair. Twelve are served.',
          verbs: [V('decree', 'Release', true, '', { armed: true }), V('table', 'Put to the council'), V('defer', 'Not now')] }),
        M({ id: 'fiscal:t:stalled_work:harrow', kind: 'stalled_work', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'the masons idle at Harrowmere mill', due_day: T + 1,
          lede: 'The new mill at Harrowmere wants its last £3 10s; the masons have downed tools.',
          cost_of_ignoring: 'Given up within the week, half its cost lost.',
          verbs: [V('decree', 'Decree'), V('table', 'Put to the council'), V('defer', 'Not now')] }),
        M({ id: 'inst:i2', kind: 'call_to_arms', source: 'statecraft', glyph: 'seal', source_label: 'A letter from Duke Eadric', line: 'Duke Eadric’s call to arms against Wessex', due_day: T + 30,
          lede: 'Your ally Duke Eadric calls your banners against the King of Wessex, by the pact sworn at Candlemas.',
          cost_of_ignoring: 'Left unanswered for forty-five days, the call lapses; he will not forget it.',
          verbs: [V('answer', 'Answer', true, '', { choices: [{ id: 'join', label: 'Join him' }, { id: 'refuse', label: 'Refuse' }], armed: true }), V('table', 'Put to the council'), V('defer', 'Not now')] }),
        M({ id: 'case:c3', kind: 'charge', source: 'justice', glyph: 'scales', source_label: 'The shire', line: 'a charge against you: the beating of a tenant', due_day: T + 50,
          lede: 'The widow Hild has pressed a charge of assault against you before the shire.',
          verbs: [V('decree', 'Decree', false, 'This is a charge against you — the shire hears it.'), V('table', 'Put to the council', false, 'This is a charge against you — the shire hears it.'), V('defer', 'Not now')] }),
        M({ id: 'motion:start_work:aa11', kind: 'start_work', source: 'agenda', glyph: 'scroll', source_label: 'The council’s agenda', line: 'the lord’s wish to begin the granary at Harrowmere', tabled: true,
          verbs: [V('decree', 'Decree'), V('untable', 'Take off the agenda')] }),
        M({ id: 'fiscal:t:unrest:harrow', kind: 'unrest', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'grumbling in Harrowmere', due_day: 0, deferred_until: T + 7,
          lede: 'The tenants of Harrowmere grumble at the render.',
          verbs: [V('undefer', 'Take it up again'), V('decree', 'Decree')] }),
        M({ id: 'inst:i3', kind: 'alliance_offer', source: 'statecraft', glyph: 'seal', source_label: 'A letter from Count Wulfstan', line: 'Count Wulfstan’s offer of alliance', due_day: T + 80,
          lede: 'Count Wulfstan of the Marches offers a pact of mutual defence.',
          verbs: [V('answer', 'Answer', true, '', { choices: [{ id: 'accept', label: 'Accept' }, { id: 'refuse', label: 'Refuse' }], armed: true }), V('table', 'Put to the council'), V('defer', 'Not now')] }),
      ],
    };
    await g.page.evaluate((f) => window.__mattersFixture(f, { id: 'case:c1' }), fixture);
    await g.page.waitForTimeout(700);
    await snap(g, 'matters-busy-grievance');
    await g.page.click('.matters-panel [data-act="aims"]').catch(() => {});
    await g.page.waitForTimeout(400);
    await snap(g, 'matters-aims-open');
    await g.page.click('.matters-panel [data-act="aims"]').catch(() => {});
    const pick = async (id, name, after) => {
      await g.page.click(`.matters-panel [data-act="pick"][data-id="${id}"]`).catch(() => {});
      await g.page.waitForTimeout(400);
      if (after) { await after(); await g.page.waitForTimeout(350); }
      await snap(g, name);
    };
    await pick('inst:i1', 'matters-busy-letter-choices', () => g.page.click('.matters-panel .mw-verb[data-verb="answer"]').catch(() => {}));
    await pick('fiscal:t:loan_due:abbey', 'matters-busy-treasury');
    await pick('prisoner:p1', 'matters-busy-prisoner-choices', () => g.page.click('.matters-panel .mw-verb[data-verb="decree"]').catch(() => {}));
    await pick('case:c3', 'matters-busy-charge-against-you');
    await g.page.click('.matters-panel [data-act="aside"]').catch(() => {});
    await g.page.waitForTimeout(400);
    await pick('fiscal:t:unrest:harrow', 'matters-busy-set-aside');
    await g.page.click('.matters-panel [data-act="filter"][data-filter="treasury"]').catch(() => {});
    await g.page.waitForTimeout(400);
    await snap(g, 'matters-busy-filter-treasury');
    await g.page.click('.matters-panel [data-act="filter"][data-filter="all"]').catch(() => {});
    await g.page.click('.matters-panel [data-act="leaf"][data-leaf="agenda"]').catch(() => {});
    await g.page.waitForTimeout(400);
    await snap(g, 'matters-agenda');
    await g.page.evaluate((f) => window.__mattersFixture({ ...f, matters: [], agenda: [] }, { agenda: false }), fixture);
    await g.page.click('.matters-panel [data-act="leaf"][data-leaf="before"]').catch(() => {});
    await g.page.waitForTimeout(400);
    await snap(g, 'matters-empty');
    const vp = g.page.viewportSize();
    await g.page.evaluate((f) => window.__mattersFixture(f, { id: 'case:c1' }), fixture);
    await g.page.setViewportSize({ width: 1280, height: 720 });
    await g.page.waitForTimeout(600);
    await snap(g, 'matters-1280');
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(300);
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    mw.closed = await g.page.evaluate(() => getComputedStyle(document.querySelector('.matters-panel')).display === 'none');
    // The gloss: ONE card from the pulse's summary.
    await g.page.evaluate(() => {
      try { window.localStorage.removeItem('sovereign.matters.dismissed'); } catch { /* none */ }
      window.dispatchEvent(new CustomEvent('sovereign:matters', { detail: { count: 9, due_soon: 3, top_line: 'the theft of a silver cup' } }));
    });
    await g.page.waitForTimeout(500);
    mw.gloss = await g.page.evaluate(() => document.querySelector('.event-prompt[data-prompt-key="matters"] .prompt-text')?.textContent ?? '');
    mw.badge = await g.page.evaluate(() => document.querySelector('.hud-tab-badge')?.textContent ?? '');
    await snap(g, 'matters-gloss');
    // THE SITTING'S MATTER CARD and the agenda picker (matters epic P3), on
    // the council strip inside a real talk, as the court state draws it.
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (target) {
      await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
      await g.page.waitForTimeout(2000);
      await g.quiet(800, 15000);
      const card = fixture.matters[0];
      await g.page.evaluate((c) => {
        window.__benchVerbs = { onMotion() {}, onAdjourn: async () => {}, onDivision: async () => {}, onDecree: async () => {}, onChairMotion: async () => {} };
        window.__sovereign.dialogue().setCouncil({
          live: true, mode: 'council', chair: { cid: null, name: 'Chancellor Aldric' }, phase: 'matter',
          motion: '', matter: c.line, has_proposal: true, decided: [], seated: [], votes: [],
          matter_card: c,
          agenda: [
            { matter_id: 'case:c1', line: 'the theft of a silver cup from the buttery', kind: 'press_case' },
            { matter_id: 'fiscal:t:loan_due:abbey', line: 'the abbey’s loan, falling due', kind: 'repay_loan' },
            { matter_id: 'prisoner:p1', line: 'Sir Hugh of Blackmere, taken at Fennick Ford', kind: 'prisoner_fate' },
          ],
        }, window.__benchVerbs);
      }, card);
      await g.page.waitForTimeout(500);
      await snap(g, 'matters-sitting-card');
      await g.page.evaluate(() => {
        const b = [...document.querySelectorAll('.dlg-council button')].find((x) => /From the agenda/.test(x.textContent ?? ''));
        b?.click();
      });
      await g.page.waitForTimeout(400);
      await snap(g, 'matters-sitting-agenda');
      await g.page.evaluate(() => window.__sovereign.dialogue().setCouncil(null));
      // THE TALK'S MATTERS (matters epic P5): the chip group, closed, the list,
      // then one matter's verbs and choices.
      await g.page.evaluate((cid) => {
        window.__sovereign.dialogue().setMatterChips([
          { id: 'fiscal:t:loan_due:abbey', line: 'the abbey’s loan, falling due', cid, name: 'Walter the steward',
            verbs: [{ id: 'decree', label: 'Decree', enabled: true, why_not: '' }, { id: 'table', label: 'Put to the council', enabled: true, why_not: '' },
              { id: 'defer', label: 'Not now', enabled: true, why_not: '' }] },
          { id: 'inst:i1', line: 'an offer to match your daughter Edith with Leofric’s heir', cid, name: 'Leofric',
            verbs: [{ id: 'answer', label: 'Answer', enabled: true, why_not: '', armed: true, choices: [{ id: 'accept', label: 'Accept the match' }, { id: 'refuse', label: 'Refuse it' }] },
              { id: 'table', label: 'Put to the council', enabled: true, why_not: '' }] },
        ]);
      }, target.id);
      await g.page.waitForTimeout(300);
      await snap(g, 'matters-parley-chip');
      await g.page.evaluate(() => [...document.querySelectorAll('.dlg-chips [data-chip-tag="matters"]')][0]?.click());
      await g.page.waitForTimeout(300);
      await snap(g, 'matters-parley-list');
      await g.page.evaluate(() => [...document.querySelectorAll('.dlg-chips [data-chip-tag="matters"]')][1]?.click());
      await g.page.waitForTimeout(300);
      await snap(g, 'matters-parley-verbs');
      // DEEDS YOU KNOW (2026-10-19): Tell and Accuse in the Asks tab, from a
      // bench list (the server's /api/parley/tellable and /accusable shapes).
      await g.page.evaluate((cid) => {
        const d = window.__sovereign.dialogue();
        d.setTellable([
          { deed_id: 'bench_d1', text: 'Edric took a purse of silver from Hild in the hall at Cinderfall, in March.', doers: [cid], matter: 'a theft', fresh: 1, belief: 'believed', told_by: 'Wulfric the steward' },
          { deed_id: 'bench_d2', text: 'Ada lay with the miller while her husband was at the fair.', doers: ['y'], matter: 'adultery', fresh: 1, belief: 'heard', told_by: 'a groom of the stables' },
        ]);
        d.setAccusable([{ deed_id: 'bench_d1', doer_id: cid, doer: 'Edric', text: 'Edric took a purse of silver from Hild.', matter: 'a theft', pressable: true }]);
      }, target.id);
      await g.page.waitForTimeout(300);
      // The deeds live in the Asks tab (10-20); open it the way the person
      // menu's Gossip... does (The Word W4c) - the old accuse chip is gone.
      await g.page.evaluate((cid) => window.__sovereign.dialogue().openAsks?.(cid), target.id);
      await g.page.waitForTimeout(400);
      await snap(g, 'parley-deeds');
      // THE WORD W4c: Keep quiet... (how? ask / pay / threaten), then the
      // Ask about... picker at the head of the Asks drawer.
      // (11-23: the deeds live in the Matters window the book brings beside the talk.)
      await g.page.evaluate(() => {
        document.querySelector('.pmw-panel [data-act="pick"][data-id^="deed:"]')?.click();
        document.querySelector('.pmw-panel [data-act="deed"][data-key="hush"]')?.click();
      });
      await g.page.waitForTimeout(400);
      await snap(g, 'parley-hush-how');
      await g.page.evaluate(() => {
        const t = [...document.querySelectorAll('.dlg-askabout-row button')][0];
        t?.click();
      });
      await g.page.waitForTimeout(1200);
      await snap(g, 'parley-askabout');
      // THE WORD W6: Spread word that... - whom, what (the real
      // /api/deeds/kinds), against whom ("No one named" heads it), armed.
      await g.page.evaluate((cid) => window.__sovereign.dialogue().openAsks?.(cid), target.id);
      await g.page.waitForTimeout(400);
      const pill = (label) => g.page.evaluate((label) => {
        const ps = [...document.querySelectorAll('.dlg-drawer-ask .dlg-pill')];
        (label ? ps.find((b) => b.textContent === label) : ps[0])?.click();
        return ps.length;
      }, label);
      await g.page.evaluate(() => [...document.querySelectorAll('.dlg-askabout-row button')][1]?.click());
      await g.page.waitForTimeout(1500);
      await snap(g, 'parley-spread-who');
      mw.spreadWho = await pill(null);
      await g.page.waitForTimeout(1500);
      await snap(g, 'parley-spread-kind');
      mw.spreadKinds = await pill('Theft');
      await g.page.waitForTimeout(1500);
      await snap(g, 'parley-spread-against');
      mw.spreadAgainst = await pill('No one named');
      await g.page.waitForTimeout(400);
      await snap(g, 'parley-spread-armed');
      mw.spreadChip = await g.page.evaluate(() => [...document.querySelectorAll('.dlg-token, .dlg-tokens *')]
        .map((e) => e.textContent).filter(Boolean).slice(0, 4));
    } else {
      mw.sitting = 'nobody in the hall to talk to';
    }
    out.matters = mw;
    log(`[matters] ${JSON.stringify(mw)}`);
  }
  if (want.has('deed_reactions')) await deedReactionsShots(g, info, out);
  if (want.has('c5_intrigue')) await c5IntrigueShots(g, info, out);
  if (want.has('c6_spies')) await c6SpiesShots(g, info, out);
  if (want.has('c7_blackmail')) await c7BlackmailShots(g, info, out);
  if (want.has('c8_ui')) await c8UiShots(g, info, out);
  if (want.has('economy')) {
    // THE ECONOMY BOOK (G) over the real bench world, every leaf in turn; the
    // real payload is saved beside the shots. LOOK_ECONOMY_FIXTURE names a
    // payload file to draw instead (a busy book: debts, works, a geld).
    const ew = {};
    const real = await api('GET', '/api/finance/economy');
    fs.writeFileSync(path.join(job.outDir, 'economy-payload.json'), JSON.stringify(real, null, 1));
    const shoot = async (prefix) => {
      await waitUntil(g.page, () => document.querySelectorAll('.economy-panel:not(.military-panel) :is(.economy-tab, .ew-tab)').length > 0, undefined, 20000);
      await g.page.waitForTimeout(700);
      const n = await g.page.evaluate(() => document.querySelectorAll('.economy-panel:not(.military-panel) :is(.economy-tab, .ew-tab)').length);
      ew[`${prefix}Tabs`] = n;
      for (let i = 0; i < n; i++) {
        const id = await g.page.evaluate((i) => {
          const b = document.querySelectorAll('.economy-panel:not(.military-panel) :is(.economy-tab, .ew-tab)')[i];
          b?.click();
          return b?.dataset.tab ?? String(i);
        }, i);
        await g.page.waitForTimeout(450);
        await snap(g, `${prefix}-${id}`);
      }
    };
    await g.page.click('.hud-group[data-tab="coffers"]').catch(() => g.page.keyboard.press('g'));
    await shoot('economy-real');
    const fx = process.env.LOOK_ECONOMY_FIXTURE;
    if (fx && fs.existsSync(fx)) {
      const payload = JSON.parse(fs.readFileSync(fx, 'utf8'));
      await g.page.evaluate((p) => window.__economyFixture?.(p), payload);
      await shoot('economy-busy');
      // The (i) cards: pin one open on a few leaves, and Escape must shut the
      // card before the book.
      for (const [tab, key] of [['coffers', 'month'], ['coffers', 'geld'], ['demesne', 'kept'], ['household', 'env:works_auto'], ['arms', 'patrol']]) {
        await g.page.evaluate((t) => document.querySelector(`.economy-panel:not(.military-panel) .ew-tab[data-tab="${t}"]`)?.click(), tab);
        await g.page.waitForTimeout(350);
        const shown = await g.page.evaluate((k) => {
          const b = document.querySelector(`.economy-panel:not(.military-panel) [data-info="${k}"]`);
          b?.scrollIntoView({ block: 'center' });
          b?.click();
          return !!document.querySelector('.economy-panel .fo-tip.on');
        }, key);
        ew[`info:${key}`] = shown;
        await g.page.waitForTimeout(250);
        await snap(g, `economy-info-${key.replace(/[^a-z_]/gi, '-')}`);
      }
      // (The Military book wears .economy-panel too: never take the first match.)
      const bookUp = () => (document.querySelector('.economy-panel:not(.military-panel) .fo-frame')?.getBoundingClientRect().width ?? 0) > 0;
      // A pinned card (the last above: patrol, on Arms) stays put while the
      // pointer crosses another (i).
      await g.page.hover('.economy-panel:not(.military-panel) [data-info="drill"]').catch(() => {});
      await g.page.waitForTimeout(200);
      ew.pinHeldOnHover = await g.page.evaluate(() => document.querySelector('.economy-panel:not(.military-panel) .fo-tip.on .fo-tip-h')?.textContent ?? '');
      ew.cardBeforeEsc = await g.page.evaluate(() => !!document.querySelector('.economy-panel:not(.military-panel) .fo-tip.on'));
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(250);
      ew.cardAfterEsc = await g.page.evaluate(() => !!document.querySelector('.economy-panel:not(.military-panel) .fo-tip.on'));
      ew.bookAfterEsc = await g.page.evaluate(bookUp);
      ew.escShutCard = ew.cardBeforeEsc && !ew.cardAfterEsc && ew.bookAfterEsc;
      ew.infoCount = await g.page.evaluate(() => document.querySelectorAll('.economy-panel:not(.military-panel) .fo-info').length);
      // A narrow window: the book must still read at 1280 wide.
      const vp = g.page.viewportSize();
      await g.page.setViewportSize({ width: 1280, height: 760 });
      await g.page.evaluate((p) => window.__economyFixture?.(p), payload);
      await g.page.waitForTimeout(600);
      await snap(g, 'economy-busy-narrow');
      await g.page.setViewportSize(vp);
    }
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    ew.closed = await g.page.evaluate(() => {
      const p = document.querySelector('.economy-panel');
      return !p || p.getBoundingClientRect().width === 0;
    });
    if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
    out.economy = ew;
    log(`[economy] ${JSON.stringify(ew)}`);
  }
  if (want.has('war-card')) {
    // THE WAR CARD (realm statecraft 1.9): the Military book's wars leaf drawn
    // from a bench payload through the panel's fixture door
    // (window.__militaryFixture) - tide, clock, balance, edge, then the host.
    const view = {
      tide: { demand: 38.3, white_band: 60, tide_line: 'The war runs well for you; he must give ground.' },
      clock: { age_days: 128, line: 'Four months in.', stage: 'besieging', stage_line: 'Our host lies before the walls.',
        fatigue_day: 0, fatigue_line: 'If neither side is clearly ahead by the feast of St Martin, 1067, the war ends in a white peace.',
        broke: 'theirs', broke_line: 'Their chest is empty; the war wears out sooner.' },
      balance: { unknown: false, ours: 0.62, theirs: 0.38, line: 'The marshal likes our count of banners.',
        counsel: 'The marshal likes our count of banners.', risk: 'favoured' },
      edge: {
        ours: ['Sir Ralf commands — a seasoned soldier.', 'A few knights ride with us.', 'The levy is well drilled.',
          'A company of spears serves with the host.', 'The banners were blessed.'],
        theirs: ['Aldric commands — an untried commander.', 'They hold their own ground.', 'Their chest is empty.'],
      },
    };
    const book = {
      wars: {
        wars: [{ id: 'war_bench1', line: 'You war upon the Earldom of Aldmere — an old claim.', state: 'The war goes well for you.', holy: false }],
        truces: [], your_part: null,
        my_wars: [{ war_id: 'war_bench1', side: 'attacker', losing_badly: false, peace_offers: [],
          demand_line: 'The war runs well for you; he must give ground.',
          host: { mustered: true, line: 'Your host lies before Aldmere Keep, seeking battle.', kind: 'advance', stance: 'seek',
            at_side: false, eta_line: 'A rider needs about three days to reach it.', kinds: ['advance', 'hold', 'withdraw'], targets: [] },
          view }],
      },
    };
    const wc = {};
    wc.hook = await g.page.evaluate((b) => {
      if (!window.__militaryFixture) return false;
      window.__militaryFixture(b);
      return true;
    }, book);
    await g.page.waitForTimeout(500);
    await g.page.click('.military-panel :is(.economy-tab, .ew-tab)[data-tab="wars"]').catch(() => {});
    wc.up = await waitUntil(g.page, () => !!document.querySelector('.military-panel .wv'), undefined, 10000);
    await g.page.waitForTimeout(600);
    await snap(g, 'war-card');
    out.warCard = wc;
    log(`[war-card] ${JSON.stringify(wc)}`);
  }
  if (want.has('military')) {
    // THE MILITARY BOOK (crossed swords): every leaf over the real bench
    // world (the HUD's own button), then a busy bench payload through the
    // fixture door (window.__militaryFixture) - every leaf, the muster and the
    // wars scrolled to their foot, an (i) pinned, and the book at 1280x760 and
    // 5120x2160. Selectors read both the old sheet and the folio book.
    const mw = {};
    const real = await api('GET', '/api/military/book').catch((e) => ({ error: String(e) }));
    fs.writeFileSync(path.join(job.outDir, 'military-payload.json'), JSON.stringify(real, null, 1));
    const TAB = '.military-panel :is(.economy-tab, .ew-tab)[data-act="tab"][data-tab]';
    const LEAF = '.military-panel :is(.economy-leaf, .fw-scroll)';
    const shoot = async (prefix, foot = []) => {
      await waitUntil(g.page, (sel) => document.querySelectorAll(sel).length > 0, TAB, 20000);
      await g.page.waitForTimeout(700);
      const ids = await g.page.evaluate((sel) => [...document.querySelectorAll(sel)].map((b) => b.dataset.tab), TAB);
      mw[`${prefix}Tabs`] = ids;
      for (const id of ids) {
        await g.page.evaluate((id) => document.querySelector(`.military-panel [data-act="tab"][data-tab="${id}"]`)?.click(), id);
        await g.page.waitForTimeout(450);
        await snap(g, `${prefix}-${id}`);
        if (foot.includes(id)) {
          await g.page.evaluate((sel) => { const l = document.querySelector(sel); if (l) l.scrollTop = l.scrollHeight; }, LEAF);
          await g.page.waitForTimeout(250);
          await snap(g, `${prefix}-${id}-foot`);
        }
      }
    };
    await g.page.click('.hud-group[data-tab="military"]').catch(() => {});
    await shoot('military-real', ['muster']);
    const book = {
      lord: {
        cid: 'ch_bench', name: 'Osric of Wendham', kind: 'vassal', war_title: 't_wend',
        liege: { title_id: 't_king', name: 'the Kingdom of Aldmere', ruler_name: 'King Harald' },
        titles: [
          { id: 't_wend', name: 'County of Wendham', tier: 'county', primary: true, county_id: 'c_wend' },
          { id: 't_ash', name: 'County of Ashby', tier: 'county', county_id: 'c_ash', governor: { cid: 'ch_g1', name: 'Sir Edwin' } },
          { id: 't_fen', name: 'County of Fenmarch', tier: 'county', county_id: 'c_fen', governor: null },
        ],
      },
      muster: {
        counties: [
          { county_id: 'c_wend', title_id: 't_wend', name: 'Wendham',
            people: { total: 1840, cap: 2200, jobs: { fields: 1290, crafts: 220, trade: 130, arms: 200 },
              target: { fields: 0.65, crafts: 0.12, trade: 0.08, arms: 0.15 },
              shares: { fields: 0.7, crafts: 0.12, trade: 0.07, arms: 0.11 }, levy_pool: 184,
              summary: 'Most of the county works the fields; a few hands keep the forges.' },
            adders: { company_slots: 1, levy_edge: 0.5, muster_days: -7, walls: 1 }, works_built: ['training_yard', 'armoury'] },
          { county_id: 'c_ash', title_id: 't_ash', name: 'Ashby',
            people: { total: 950, cap: 1000, jobs: { fields: 900, crafts: 50, trade: 0, arms: 0 },
              target: { fields: 0.95, crafts: 0.05, trade: 0, arms: 0 }, shares: { fields: 0.95, crafts: 0.05, trade: 0, arms: 0 }, levy_pool: 48 },
            adders: null, works_built: [] },
          { county_id: 'c_fen', name: 'Fenmarch', people: null, adders: null, works_built: [] },
        ],
        retinue: { title_id: 't_wend', retinue: 3, retinue_next: 2, cap: 5, base_cap: 1, barracks: true, wage_each: 30,
          drill: 'some', drill_next: 'hard', drill_levels: [{ key: 'none', cost: 0, edge: 0 }, { key: 'some', cost: 120, edge: 0.5 }, { key: 'hard', cost: 360, edge: 1 }],
          walls: 1, walls_max: 3, patrol: 1, escort: 0, in_hall: 2,
          bill: { retinue: 90, drill: 120, total: 210 }, bill_after: { retinue: 60, drill: 360, total: 420 },
          treasury: 2400, arrears_months: 1, facts: ['the men grumble at the late pay'], marshal_ask: null },
        companies: [
          { id: 'co1', kind: 'spearmen', name: 'The Wendham Spears', home: 'Wendham', home_loc: 'l_wend', size: 38, size_full: 50, drill: 'some' },
          { id: 'co2', kind: 'archers', home: 'Ashby', home_loc: 'l_ash', size: 30 },
        ],
        company_kinds: [
          { kind: 'spearmen', label: 'A company of spears', size: 50, wage: 240 },
          { kind: 'archers', label: 'A company of bowmen', size: 30, wage: 300, needs_work: ['archery_butts'] },
        ],
        hire_options: [{ kind: 'spearmen', home_loc: 'l_wend', home_name: 'Wendham' }, { kind: 'archers', home_loc: 'l_ash', home_name: 'Ashby' }],
        slots_free: 0,
      },
      claims: {
        held: [{ kind: 'fabricated', title_id: 't_rav', title_name: 'County of Ravensworth', holder_name: 'Count Aldric', expires_in_days: 212, heard: 'carried' }],
        missions: [{ id: 'm1', kind: 'forge_pretext', officer_cid: 'ch_spy', target_tid: 't_rav', days_left: 41, state: 'underway', cost_month: 60 }],
        officers: { chancellor: { cid: 'ch_ch', name: 'Brother Anselm' }, spymaster: { cid: 'ch_spy', name: 'Wulfric' }, chaplain: null, marshal: { cid: 'ch_m', name: 'Sir Ralf' } },
        causes: { eligible: true, causes: [
          { cb: 'cb_claim', def_top: 't_rav', line: 'Your claim upon Ravensworth', counsel: 'The marshal thinks Aldric weak in men.', needs_hearing: true, heard: 'carried', terms: [] },
          { cb: 'cb_border', def_top: 't_hol', line: 'A border quarrel with Holm', counsel: 'Holm has friends at court.', private: true, needs_hearing: true, heard: null },
        ] },
        win: 'A war won on a claim gives you the county.',
      },
      wars: {
        wars: [{ id: 'war_b1', line: 'You war upon the County of Ravensworth — an old claim.', state: 'The war goes well for you.', holy: false,
          front: { war_id: 'war_b1', at_front: false, line: 'The hosts will meet within days, near Ravensworth Ford.', target_id: 'l_rav' } }],
        truces: ['A truce binds you and the County of Holm until Michaelmas.'],
        your_part: null,
        my_wars: [{ war_id: 'war_b1', side: 'attacker', losing_badly: false, peace_offers: [],
          demand_line: 'The war runs well for you; he must give ground.',
          host: { mustered: true, line: 'Your host lies before Ravensworth Keep, seeking battle.', kind: 'advance', stance: 'seek',
            at_side: false, eta_line: 'A rider needs about three days to reach it.', kinds: ['advance', 'hold', 'withdraw'], targets: [{ loc_id: 'l_rav', name: 'Ravensworth Keep', goal: true }] },
          view: {
            tide: { demand: 38.3, white_band: 60, tide_line: 'The war runs well for you; he must give ground.' },
            clock: { age_days: 128, line: 'Four months in.', stage: 'besieging', stage_line: 'Our host lies before the walls.',
              fatigue_day: 0, fatigue_line: 'If neither side is clearly ahead by the feast of St Martin, the war ends in a white peace.', broke: '', broke_line: '' },
            balance: { unknown: false, ours: 0.62, theirs: 0.38, line: 'The marshal likes our count of banners.', counsel: '', risk: 'favoured' },
            edge: { ours: ['Sir Ralf commands — a seasoned soldier.', 'The levy is well drilled.'], theirs: ['They hold their own ground.'] },
          } }],
        church: { lines: ['The bishop frowns on Christian blood spilt in Lent.'], call_holy_war: false, peace_of_god: true },
        prisoners: [{ cid: 'ch_p1', line: 'Sir Hugh of Ravensworth is held under your roof.', war_id: 'war_b1' }],
        mercy: true, captive: false,
      },
      realm: {
        duchies: [{ title_id: 'd_east', name: 'the Duchy of Eastmarch', holder_name: 'Duke Leofric', held: 3, total: 5, claimed: false, mine: false }],
        kingdoms: [{ title_id: 't_king', name: 'the Kingdom of Aldmere', holder_name: 'King Harald', held: 0, total: 4 }],
        empire: { eligible: false, held_kingdoms: 0, exists: false },
        independence_cause: null,
        governor_candidates: [{ cid: 'ch_k1', name: 'Eadgar', kin: true, age: 24 }, { cid: 'ch_k2', name: 'Sir Odo', age: 41 }],
        charter: { duchy_tid: 'd_east', gift: 4800, eligible: true },
      },
    };
    const busy = async () => g.page.evaluate((b) => { if (!window.__militaryFixture) return false; window.__militaryFixture(b); return true; }, book);
    mw.hook = await busy();
    if (mw.hook) {
      await shoot('military-busy', ['muster', 'wars']);
      // An (i) pinned open on the muster roll, when the book has them.
      await g.page.evaluate(() => document.querySelector('.military-panel [data-act="tab"][data-tab="muster"]')?.click());
      await g.page.waitForTimeout(350);
      mw.infoCount = await g.page.evaluate(() => document.querySelectorAll('.military-panel .fo-info').length);
      mw.infoShown = await g.page.evaluate(() => {
        const b = document.querySelector('.military-panel [data-info]');
        b?.click();
        return !!document.querySelector('.military-panel .fo-tip.on');
      });
      await g.page.waitForTimeout(250);
      await snap(g, 'military-busy-info');
      await g.page.mouse.click(5, 5).catch(() => {});
      const vp = g.page.viewportSize();
      for (const [w, h, tag] of [[1280, 760, 'narrow'], [5120, 2160, 'wide']]) {
        await g.page.setViewportSize({ width: w, height: h });
        await busy();
        await g.page.waitForTimeout(600);
        for (const id of ['muster', 'wars']) {
          await g.page.evaluate((id) => document.querySelector(`.military-panel [data-act="tab"][data-tab="${id}"]`)?.click(), id);
          await g.page.waitForTimeout(400);
          await snap(g, `military-busy-${tag}-${id}`);
        }
      }
      await g.page.setViewportSize(vp);
    }
    // Knights leaf (roster rows, hedge knight, worthy men, squires, captain):
    await g.page.evaluate(() => {
      const btn = document.querySelector('.military-panel [data-act="tab"][data-tab="knights"]');
      if (btn) {
        btn.click();
      } else {
        window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'knights' } }));
      }
    });
    await waitUntil(g.page, () => {
      const wait = document.querySelector('.military-panel .lw-wait');
      const leaf = document.querySelector('.military-panel :is(.economy-leaf, .fw-scroll)');
      return !wait && !!leaf && (
        !!leaf.querySelector('.mb-knight') ||
        !!leaf.querySelector('[data-act="kn-send"]') ||
        !!leaf.querySelector('.lw-quiet') ||
        (leaf.textContent || '').includes('household knights')
      );
    }, undefined, 20000);
    await g.page.waitForTimeout(450);
    await g.quiet(600, 10000);
    await snap(g, 'military-knights');
    out.knights = await g.page.evaluate(() => {
      const panel = document.querySelector('.military-panel');
      const leaf = panel?.querySelector(':is(.economy-leaf, .fw-scroll)') ?? panel;
      if (!leaf) {
        return {
          rowCount: 0,
          rows: 0,
          buttonLabels: [],
          buttons: [],
          captainPresent: false,
          hasCaptain: false,
        };
      }
      const rosterRows = leaf.querySelectorAll('.mb-knight').length;
      const allRows = leaf.querySelectorAll('.mb-knight, .mb-prow').length;
      const buttons = [...leaf.querySelectorAll('button')].map((b) => (b.textContent || '').trim()).filter(Boolean);
      const captain = !!(
        leaf.querySelector('[data-act="kn-captain"], [data-act="kn-uncaptain"], .mil-kcap') ||
        [...leaf.querySelectorAll('section, h2, h3, .ew-head, .ew-cht')].some((el) => (el.textContent || '').includes('Captain of the Guard'))
      );
      return {
        rowCount: rosterRows,
        rows: rosterRows,
        allRows,
        buttonLabels: buttons,
        buttons,
        captainPresent: captain,
        hasCaptain: captain,
        captain,
      };
    });
    log(`[knights] ${JSON.stringify(out.knights)}`);
    // Knights II: every duty a knight can stand in (patrol riding / home
    // between rounds / recalled), every band word, each judge, a Dame, the
    // lances, no cap — through the leaf's fixture door, then at 5120x2160.
    const kn = (cid, name, duty, slug, word, by, extra = {}) => ({
      cid, name, duty, duty_label: '', band: slug, band_label: word, band_slug: slug, band_word: word, judged_by: by,
      squire: null, rides: duty === 'hall', can_let_go: duty === 'hall', can_assign: ['hall', 'patrol', 'escort'].includes(duty), ...extra,
    });
    const knightsFixture = {
      title_id: 't_wend', title_name: 'County of Wendham', cap: null, count: 8, barracks: true,
      cost_month: 8 * 30 + 26 * 15, wage_month: '£2 12s 6d',
      knights: [
        kn('ch_k1', 'Sir Ralf of Esk', 'hall', 'veteran', 'a veteran captain', 'marshal', { lance_men: 3, squire: { cid: 'ch_s1', name: 'Wulfstan' } }),
        kn('ch_k2', 'Dame Aelfgifu', 'patrol', 'seasoned', 'a seasoned soldier', 'marshal', { lance_men: 4, out: true, recalled: false }),
        kn('ch_k3', 'Sir Odo', 'patrol', 'green', 'a green hand with a blade', 'self', { lance_men: 2, out: false, recalled: false }),
        kn('ch_k4', 'Sir Hugh', 'patrol', 'hopeless', 'a hopeless soldier', 'marshal', { lance_men: 1, out: true, recalled: true }),
        kn('ch_k5', 'Sir Brand', 'escort', 'master', 'a master of war', 'self', { lance_men: 4 }),
        kn('ch_k6', 'Sir Wido', 'riding', '', 'untried', 'none', { lance_men: 3 }),
        kn('ch_k7', 'Sir Cuthwine', 'with_lord', 'seasoned', 'a seasoned soldier', 'marshal', { lance_men: 0 }),
        kn('ch_k8', 'Sir Ealdred', 'captive', 'green', 'a green hand with a blade', 'marshal', { lance_men: 2 }),
      ],
      muster_ids: ['ch_k1'],
      hedge: { sent_for: false, detail: '' },
      worthy: [{ cid: 'ch_w1', name: 'Godric', role: 'Guard', band: 'seasoned', band_label: 'a seasoned soldier', band_slug: 'seasoned', band_word: 'a seasoned soldier', judged_by: 'marshal' }],
      squires_of_age: [{ cid: 'ch_s1', name: 'Wulfstan' }],
      ceremonies: [],
      room: { free: null },
      captain: { cid: 'ch_c1', name: 'Eadric', gender: 'Male', band: 'seasoned', band_label: 'a seasoned soldier', watch: 'steady', candidates: [] },
      captain_candidates: [],
      watch: 'steady',
    };
    await g.page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'knights' } })));
    await g.page.waitForTimeout(1200);
    mw.knightsHook = await g.page.evaluate((k) => { if (!window.__knightsFixture) return false; window.__knightsFixture(k); return true; }, knightsFixture);
    if (mw.knightsHook) {
      await g.page.waitForTimeout(500);
      await snap(g, 'military-knights-fixture');
      for (const [i, y] of [[1, 520], [2, 1040], [3, 1560]]) {
        await g.page.evaluate(([sel, top]) => { const l = document.querySelector(sel); if (l) l.scrollTop = top; }, [LEAF, y]);
        await g.page.waitForTimeout(300);
        await snap(g, `military-knights-fixture-mid${i}`);
      }
      await g.page.evaluate((sel) => { const l = document.querySelector(sel); if (l) l.scrollTop = l.scrollHeight; }, LEAF);
      await g.page.waitForTimeout(300);
      await snap(g, 'military-knights-fixture-foot');
      const vpK = g.page.viewportSize();
      await g.page.setViewportSize({ width: 5120, height: 2160 });
      await g.page.evaluate((k) => window.__knightsFixture?.(k), knightsFixture);
      await g.page.waitForTimeout(700);
      await snap(g, 'military-knights-fixture-wide');
      await g.page.setViewportSize(vpK);
    }
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(400);
    mw.closedByEsc = await g.page.evaluate(() => {
      const p = document.querySelector('.military-panel');
      return !p || p.getBoundingClientRect().width === 0;
    });
    if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
    out.military = mw;
    log(`[military] ${JSON.stringify(mw)}`);
  }
  if (want.has('parley-open')) {
    // A named soul over a nameless guard, when the hall holds one.
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (!target) throw new Error(`parley-open: nobody shares the Great Hall at 10:15 (npcs: ${JSON.stringify(info.npcs)})`);
    const talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
    const up = await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(2500);
    await g.quiet(800, 15000);
    const r = await snap(g, 'parley-open', { talkedTo: target, talked });
    out.parley = { talked, up, target, dialogue: r.ui.rects.dialogue };
  }
  if (want.has('parley-offers')) {
    // A named soul over a nameless guard, when the hall holds one.
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (!target) throw new Error(`parley-offers: nobody shares the Great Hall at 10:15 (npcs: ${JSON.stringify(info.npcs)})`);
    const dlgUp = await g.page.evaluate(() => {
      const d = document.querySelector('.dialogue-panel');
      return !!d && getComputedStyle(d).display !== 'none' && !!document.querySelector('.parley-rail');
    });
    let talked = true;
    if (!dlgUp) {
      talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
      await g.page.waitForTimeout(2500);
      await g.quiet(800, 15000);
    }
    // crime-flow G: the Offers left the drawer for the PERSON - the dossier's Orders ("Offers…",
    // its forms beneath), opened from the talk's portrait (G2)
    await openDossierOrders(g, target.id);
    await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order-btn')].find((b) => /^Offers/.test(b.textContent ?? ''))?.click());
    await waitUntil(g.page, () => !!document.querySelector('.dossier-order-subs button'), undefined, 20000);
    await g.page.waitForTimeout(400);
    await g.quiet(600, 10000);
    await snap(g, 'parley-offers', { talkedTo: target });
    const chipLabels = await g.page.evaluate(() => {
      const chips = [...document.querySelectorAll('.dossier-order-subs button')];
      return chips.map((c) => (c.textContent || '').trim()).filter(Boolean);
    });
    let leafOpened = false;
    if (chipLabels.length > 0) {
      await g.page.click('.dossier-order-subs button:not([disabled])');
      leafOpened = await waitUntil(g.page, () => !!document.querySelector('.ofr, .ofr-panel, [class*="ofr-"]'), undefined, 20000);
      await g.page.waitForTimeout(400);
      await g.quiet(600, 10000);
      await snap(g, 'parley-offer-leaf', { talkedTo: target });
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(400);
      if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
    }
    out.offers = {
      talked,
      target,
      chipLabels,
      chips: chipLabels,
      leafOpened: !!leafOpened,
      opened: !!leafOpened,
    };
    log(`[offers] ${JSON.stringify(out.offers)}`);
  }
  if (want.has('appointment')) {
    // THE PAGE'S DOOR: the parley's Orders tab, "Your page" — the tile, then
    // the composer it opens (door 'page'); Escape closes the composer and
    // leaves the talk standing. Then CALLING THE MEETING OFF from the
    // calendar: the ask (shot), the yes, and the server's state.
    const a = out.appointment ?? {};
    const dlgUp = () => g.page.evaluate(() => {
      const d = document.querySelector('.dialogue-panel');
      return !!d && getComputedStyle(d).display !== 'none';
    });
    if (!(await dlgUp())) {
      const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
      if (target) await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel .dlg-tab-command'), undefined, 20000);
      await g.page.waitForTimeout(1500);
    }
    if (await g.page.$('.dialogue-panel .dlg-tab-command')) {
      await g.page.click('.dialogue-panel .dlg-tab-command');
      a.pageTile = await waitUntil(g.page, () => [...document.querySelectorAll('.dlg-tile')]
        .some((b) => /Arrange a meeting/.test(b.textContent ?? '')), undefined, 10000);
      await g.page.waitForTimeout(500);
      await snap(g, 'appointment-page-tile');
      await g.page.locator('.dlg-tile', { hasText: 'Arrange a meeting' }).first().click();
      a.pageComposer = await waitUntil(g.page, () => /page carries/i.test(document.querySelector('.appt-sub')?.textContent ?? '')
        && document.querySelectorAll('.appt-person').length > 0, undefined, 20000);
      if (!a.pageComposer) {
        a.pageNote = await g.page.evaluate(() => document.querySelector('.dlg-drawer-note')?.textContent ?? null);
      } else {
        await g.page.mouse.move(Math.round(job.width / 2), Math.round(job.height * 0.035));
        await snap(g, 'appointment-page-composer');
        await g.page.keyboard.press('Escape');
        await g.page.waitForTimeout(400);
        a.pageEsc = {
          composerClosed: !(await g.page.evaluate(() => !!document.querySelector('.appt-veil'))),
          talkKept: await dlgUp(),
          paused: await g.page.evaluate(() => document.body.classList.contains('menu-open')),
        };
        if (a.pageEsc.paused) await g.page.keyboard.press('Escape');
      }
    } else {
      a.pageTile = 'no parley could be opened';
    }
    if (out.realAppt) {
      await g.page.evaluate((iso) => window.__sovereignCalendar?.instance?.open({ day: iso }), out.realAppt.date);
      await waitUntil(g.page, () => !!document.querySelector('.cal-pane .cal-calloff .cal-act'), undefined, 20000);
      await g.page.click('.cal-pane .cal-calloff .cal-act');
      await g.page.waitForTimeout(300);
      await g.page.mouse.move(Math.round(job.width / 2), Math.round(job.height * 0.035));
      await snap(g, 'appointment-calloff');
      await g.page.click('.cal-pane .cal-calloff .cal-act-yes');
      a.calledOff = await waitUntil(g.page, () => !document.querySelector('.cal-pane .cal-e.k-appointment'), undefined, 20000);
      const after = ((await api('GET', '/api/appointment/list'))?.appointments ?? []).find((x) => x.id === out.realAppt.id);
      a.stateAfterCallOff = after?.state ?? null;
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(300);
    }
    log(`[keep] appointment doors: ${JSON.stringify({ pageTile: a.pageTile, pageComposer: a.pageComposer, pageNote: a.pageNote, pageEsc: a.pageEsc, calledOff: a.calledOff, stateAfterCallOff: a.stateAfterCallOff })}`);
    out.appointment = a;
  }
  results.stateLogs.keep = out;
  await g.context.close();
}

/** DEED REACTIONS P6 (2026-10-21): the UI of matches, appeals, nights, the
 *  word's "how they took it", the herald - every leaf from a bench payload
 *  through the windows' own fixture doors (the contract shapes of
 *  db/contracts.cards, matters._adapt_*, deeds_api.detail, herald_api), each
 *  shot beside a reference shot of the window it builds on (dr-ref-*), at the
 *  same pose, so the two can be laid side by side. */
/** C5 THE INTRIGUE BOOK (11-01): the book with every bucket populated (each
 *  page in turn, the Spies leaf), the target view from a dossier (options with
 *  their reasons; drawing a soul in by letter; one under your own roof), the
 *  talk's plot-ask chips (aloud and whispered), a read letter with its invite
 *  choices, and the docket's plot_invite card - bench payloads through the
 *  fixture doors and the real routes (page.route), at 1920x1080 and 5120x2160. */
async function c5IntrigueShots(g, info, out) {
  const c5 = {};
  const T = 389500;
  const npcs = info.npcs ?? [];
  const npc = (i) => npcs[i]?.id ?? `ch_bench${i}`;
  const nm = (i, f) => npcs[i]?.name && !/^(a|an|the)\s/i.test(npcs[i].name) ? npcs[i].name : f;
  const N = (i, f) => ({ id: npc(i), name: nm(i, f), known: true });
  const U = { id: 'ch_bench_unknown', name: '', known: false };
  const wide = async (name) => {
    const vp = g.page.viewportSize();
    await g.page.setViewportSize({ width: 5120, height: 2160 });
    await g.page.waitForTimeout(900);
    await snap(g, `${name}-wide`);
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(500);
  };
  const closeAll = async () => {
    await g.page.evaluate(() => {
      for (const b of document.querySelectorAll('.fw-panel .lw-close, .letter-panel .lw-close')) {
        const p = b.closest('.fw-panel, .letter-panel');
        if (p && getComputedStyle(p).display !== 'none') b.click();
      }
    });
    await g.page.waitForTimeout(400);
  };
  const quarry = N(0, 'Lord Osbern');
  const cook = N(1, 'Wulfric');
  const vassal = N(2, 'Countess Edith');
  const duke = N(3, 'Duke Leofric');
  const ME = { id: 'ch_bench_me', name: 'You', known: true };
  const book = {
    ok: true,
    buckets: {
      running: [{
        id: 'plt_bench_run', kind: 'kill', aim: 'poison', aim_label: 'Poison their cup', state: 'brewing',
        target: quarry, court: { id: 'loc_fort_bench' }, odds_band: 'doubtful', secrecy_band: 'guarded',
        ripeness: { ripe: false, band: 'soon' },
        members: [
          { ...ME, cid: ME.id, role: 'leader', job: 'hand' },
          { ...cook, cid: cook.id, role: 'recruit', job: 'food' },
          { ...U, cid: U.id, role: 'supporter', job: '' },
        ],
        pending_invites: [{ ...vassal, cid: vassal.id, role: 'supporter', via: 'letter', state: 'riding' }],
        can_strike: false, strike_why_not: 'The scheme is not yet ripe.', can_abandon: true,
      }],
      backing: [
        { id: 'plt_bench_back', kind: 'undermine', aim: 'council', aim_label: 'Turn their council', state: 'ripe',
          target: N(4, 'Master Anselm'), court: { id: 'loc_fort_2' }, my_role: 'supporter', my_job: '',
          membership_state: 'member', leader: duke, can_withdraw: true },
        { id: 'plt_bench_back2', kind: 'undermine', aim: 'dues', aim_label: 'Hold back customary dues', state: 'brewing',
          target: N(5, 'King Harold'), court: { id: 'loc_fort_3' }, my_role: 'recruit', my_job: 'payer',
          membership_state: 'reply_riding', leader: N(6, 'Earl Morcar'), can_withdraw: true },
      ],
      against_you: [{
        id: 'plt_bench_ag', kind: 'kill', aim: 'blade', aim_label: 'Waylay with steel', state: 'brewing',
        target: { id: 'ch_bench_heir', name: 'Young Edmund', known: true }, court: { id: 'loc_fort_bench' },
        known_members: [{ ...N(7, 'Sir Eadric'), cid: npc(7), role: 'leader', job: '' }],
        deed_ids: ['deed_plot_begun_plt_bench_ag'],
      }],
      known_elsewhere: [{
        id: 'plt_bench_else', kind: 'undermine', aim: 'slander', aim_label: 'Blacken their name', state: 'brewing',
        target: N(5, 'King Harold'), court: { id: 'loc_fort_3' }, known_members: [], deed_ids: ['deed_plot_begun_plt_bench_else'],
      }],
      invitations: [{
        plot_id: 'plt_bench_inv', matter_id: 'plot_invite:plt_bench_inv', kind: 'kill', aim: 'poison', aim_label: 'Poison their cup',
        leader: N(8, 'Count Sweyn'), target: N(9, 'Duke Edwin'), offered_role: 'recruit', offered_job: 'food', via: 'letter',
        letter_id: 'ltr_bench_plot',
      }],
      ended: [{
        id: 'plt_bench_end', kind: 'undermine', aim: 'slander', aim_label: 'Blacken their name', state: 'succeeded',
        target: quarry, court: { id: 'loc_fort_bench' }, my_role: 'leader',
      }],
      leverage: { secrets_held: [], demands_on_you: [] },
    },
    spies: { spymaster: { ...N(10, 'Mistress Judith'), skill_word: 'shrewd' }, agents: [], informers: [] },
  };
  // --- 1. the book, every page -----------------------------------------------
  c5.bookHook = await g.page.evaluate((b) => {
    if (!window.__intrigueFixture) return false;
    window.__intrigueFixture(b, { plot: 'plt_bench_run' });
    return true;
  }, book);
  await g.page.waitForTimeout(900);
  c5.bookText = await g.page.evaluate(() => (document.querySelector('.intrigue-panel')?.innerText ?? '').slice(0, 2500));
  await snap(g, 'c5-book-running');
  await wide('c5-book-running');
  for (const [plot, name] of [['plt_bench_inv', 'c5-book-invitation'], ['plt_bench_back2', 'c5-book-backing'],
    ['plt_bench_ag', 'c5-book-against'], ['plt_bench_end', 'c5-book-ended']]) {
    await g.page.evaluate(([b, p]) => window.__intrigueFixture?.(b, { plot: p }), [book, plot]);
    await g.page.waitForTimeout(600);
    await snap(g, name);
  }
  await wide('c5-book-ended');
  // the armed answer: Inform on them
  await g.page.evaluate((b) => window.__intrigueFixture?.(b, { plot: 'plt_bench_inv' }), book);
  await g.page.waitForTimeout(500);
  await g.page.click('.intrigue-panel [data-act="answer"][data-choice="report"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'c5-book-invitation-armed');
  await g.page.evaluate((b) => window.__intrigueFixture?.(b, { leaf: 'spies' }), book);
  await g.page.waitForTimeout(400);
  await g.page.click('.intrigue-panel [data-act="spymaster"]').catch(() => {});
  await g.page.waitForTimeout(500);
  await snap(g, 'c5-book-spies');
  // --- 2. the target view ----------------------------------------------------
  const opts = (blocked) => [
    { kind: 'kill', aim: 'poison', label: 'Poison their cup', ok: !blocked, reason: blocked ? 'You already lead an active scheme.' : '' },
    { kind: 'kill', aim: 'blade', label: 'Waylay with steel', ok: !blocked, reason: blocked ? 'You already lead an active scheme.' : '' },
    { kind: 'undermine', aim: 'council', label: 'Turn their council', ok: false, reason: 'They hold no seat on a council.' },
    { kind: 'undermine', aim: 'dues', label: 'Hold back customary dues', ok: false, reason: 'Only a lord and his vassal owe each other a render.' },
    { kind: 'undermine', aim: 'slander', label: 'Blacken their name', ok: !blocked, reason: blocked ? 'You already lead an active scheme.' : '' },
    { kind: 'undermine', aim: 'skim', label: 'Skim their tallies', ok: false, reason: 'They keep no tallies of their own.' },
  ];
  const tv = { ok: true, target_id: quarry.id, can_start: true, busy_plot_id: null, options: opts(false), recruiting_for: null, active_plots: [] };
  await g.page.evaluate(([b, t]) => window.__intrigueFixture?.(b, { target: t }), [{ ...book, buckets: { ...book.buckets, running: [] } }, { cid: quarry.id, name: quarry.name, view: tv }]);
  await g.page.waitForTimeout(800);
  c5.targetText = await g.page.evaluate(() => (document.querySelector('.intrigue-panel .fw-right')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c5-target-start');
  await wide('c5-target-start');
  const rec = (byLetter) => ({
    plot_id: 'plt_bench_run', kind: 'kill', aim: 'poison', aim_label: 'Poison their cup', target_id: quarry.id, target_name: quarry.name,
    can_recruit: true, can_seek_support: true, can_invite_by_letter: byLetter,
    jobs: [{ key: 'food', label: 'A hand at the board or kitchen', fit: true }, { key: 'hand', label: 'A quiet hand', fit: false }],
  });
  const tvFar = { ...tv, can_start: false, busy_plot_id: 'plt_bench_run', options: opts(true), recruiting_for: rec(true) };
  await g.page.evaluate(([b, t]) => window.__intrigueFixture?.(b, { target: t }), [book, { cid: vassal.id, name: vassal.name, view: tvFar }]);
  await g.page.waitForTimeout(600);
  await g.page.click('.intrigue-panel [data-act="compose"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await g.page.click('.intrigue-panel [data-act="role"][data-job="food"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await g.page.fill('.intrigue-panel .iw-pen', 'Cousin, there is a matter I would put to you that I cannot set down plainly. Burn this when you have read it.').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'c5-target-letter');
  await wide('c5-target-letter');
  const tvRoof = { ...tvFar, recruiting_for: rec(false) };
  await g.page.evaluate(([b, t]) => window.__intrigueFixture?.(b, { target: t }), [book, { cid: cook.id, name: cook.name, view: tvRoof }]);
  await g.page.waitForTimeout(600);
  await snap(g, 'c5-target-roof');
  await closeAll();
  // --- 3. the letter with its invite choices --------------------------------
  const ord = (y, m, d) => Math.floor(Date.UTC(y, m - 1, d) / 86_400_000) + 719163;
  const letters = {
    threads: [{
      cid: npc(8), name: nm(8, 'Count Sweyn'), title_name: '', portrait: null, unread: 0, letters: [{
        id: 'ltr_bench_plot', dir: 'in', day: ord(1066, 10, 9), intent: 'proposal', unread: false, written_at: 'Wendham',
        greeting: 'Cousin,', closing: 'Your friend in this',
        body: 'There is a cup at Duke Edwin’s board that wants a careful hand. You know the kitchens there better than any man of mine. Think on it, and answer me by a rider you trust.',
        plot_invites: [{
          plot_id: 'plt_bench_inv', leader: N(8, 'Count Sweyn'), target: N(9, 'Duke Edwin'), kind: 'kill', aim: 'poison',
          aim_label: 'Poison their cup', offered_role: 'recruit', offered_job: 'food', offered_job_label: 'A hand at the board or kitchen',
          state: 'awaiting', choices: [
            { id: 'join', label: 'Join', enabled: true, why_not: '' },
            { id: 'back', label: 'Back it', enabled: true, why_not: '' },
            { id: 'refuse', label: 'Refuse', enabled: true, why_not: '' },
            { id: 'report', label: 'Inform on them', enabled: true, why_not: '' }],
        }],
      }],
    }],
    pending: [], on_the_road: [],
  };
  c5.letterHook = await g.page.evaluate((f) => {
    if (!window.__lettersFixture) return false;
    window.__lettersFixture(f, { cid: f.threads[0].cid, focus: 'ltr_bench_plot' });
    return true;
  }, letters);
  await g.page.waitForTimeout(1200);
  await g.page.evaluate(() => document.querySelector('.lw-plotinv')?.scrollIntoView({ block: 'center' }));
  await g.page.waitForTimeout(300);
  c5.letterChips = await g.page.evaluate(() => [...document.querySelectorAll('.lw-plotinv button')].map((b) => b.textContent?.trim()));
  await snap(g, 'c5-letter-invite');
  await wide('c5-letter-invite');
  // answered: the rider's note
  letters.threads[0].letters[0].plot_invites[0] = { ...letters.threads[0].letters[0].plot_invites[0], state: 'reply_riding', choices: [] };
  await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: f.threads[0].cid, focus: 'ltr_bench_plot' }), letters);
  await g.page.waitForTimeout(800);
  await g.page.evaluate(() => document.querySelector('.lw-plotinv')?.scrollIntoView({ block: 'center' }));
  await snap(g, 'c5-letter-riding');
  await closeAll();
  // --- 4. the docket card ------------------------------------------------------
  const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
  const sweyn = nm(8, 'Count Sweyn');
  const edwin = nm(9, 'Duke Edwin');
  const docket = {
    ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [],
    matters: [{
      id: 'plot_invite:plt_bench_inv', kind: 'plot_invite', source: 'intrigue', glyph: 'seal', source_label: 'A quiet word',
      line: `${sweyn} sounds you out against ${edwin}`, about: [npc(8)], proposer_cid: npc(8), title_id: 't', raised_day: T - 2,
      due_day: T + 19, cost_of_ignoring: '', stakes: [], unknown_stakes: 0, motion: null, tabled: false, band: 'month',
      lede: `${sweyn} would have you join a scheme against ${edwin} (poison their cup), taking this part: a hand at the board or kitchen. It came to you by letter.`,
      ref: { plot_id: 'plt_bench_inv' },
      verbs: [V('answer', 'Answer', true, '', { choices: [
        { id: 'join', label: 'Join' }, { id: 'back', label: 'Back it' }, { id: 'refuse', label: 'Refuse' }, { id: 'report', label: 'Inform on them' }], armed: true }),
      V('table', 'Put to the council', false, 'A conspiracy is not a council’s matter.'), V('defer', 'Not now')],
    }],
  };
  c5.docketHook = await g.page.evaluate((f) => {
    if (!window.__mattersFixture) return false;
    window.__mattersFixture(f, { id: 'plot_invite:plt_bench_inv' });
    return true;
  }, docket);
  await g.page.waitForTimeout(900);
  await g.page.click('.matters-panel [data-act="open-verb"][data-verb="answer"]').catch(() => {});
  await g.page.waitForTimeout(400);
  c5.docketText = await g.page.evaluate(() => (document.querySelector('.matters-panel .fw-right')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c5-docket');
  await wide('c5-docket');
  await closeAll();
  // --- 5. the talk: Ask him to join / to back it ----------------------------
  const target = npcs.find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? npcs[0];
  if (target) {
    const tid = target.id;
    const fulfil = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) });
    await g.page.route((u) => u.pathname === '/api/parley/chip_menu', (r) => fulfil(r, {
      invitable: [{ cid: 'ch_bench_boy', name: 'a kitchen boy' }], debts_to: {}, pending_news: [], arrestable: {},
      plot_asks: { [tid]: {
        // the quarry is never the soul asked (the server leaves them out)
        plot_id: 'plt_bench_run', kind: 'kill', aim: 'poison', aim_label: 'Poison their cup',
        target_id: (npcs.find((n) => n.id !== tid) ?? quarry).id ?? quarry.id,
        target_name: npcs.find((n) => n.id !== tid && !/^(a|an|the)\s/i.test(n.name ?? ''))?.name ?? 'Lord Osbern',
        can_recruit: true, can_seek_support: true,
        jobs: [{ key: 'food', label: 'A hand at the board or kitchen', fit: true }, { key: 'hand', label: 'A quiet hand', fit: false }] } },
    }));
    c5.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), tid);
    await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(2500);
    await g.quiet(800, 15000);
    // crime-flow G: the book opens the docked page; the asks are on it (.pmw-asks)
    const openAsks = () => openBookPage(g);
    await openAsks();
    c5.drawer = await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-plot-row button, .pmw-asks .dlg-plot-ears')].map((b) => b.textContent?.trim()));
    await snap(g, 'c5-parley-asks');
    await wide('c5-parley-asks');
    // whispered: the drawer says so
    await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-whisper-toggle')?.click());
    await g.page.waitForTimeout(500);
    await openAsks();
    c5.whispered = await g.page.evaluate(() => document.querySelector('.pmw-asks .dlg-plot-ears')?.textContent ?? null);
    await snap(g, 'c5-parley-asks-whisper');
    // armed over the pen
    await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-plot-row button')][1]?.click());
    await g.page.waitForTimeout(500);
    c5.armed = await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tokens, .dialogue-panel .dlg-armed')?.textContent?.trim() ?? null);
    await snap(g, 'c5-parley-recruit-armed');
  } else {
    c5.talk = 'nobody in the hall to talk to';
  }
  out.c5 = c5;
  log(`[c5] ${JSON.stringify(c5)}`);
}

async function c7BlackmailShots(g, info, out) {
  // C7 (11-01): blackmail both ways. The talk's Use what you know (the secret,
  // the price, the earshot line, the armed chip), a demand's Comply / Refuse
  // pair on the chips row, the letter composer's price on silence, a received
  // demand letter (open, and one he cannot meet), the docket card, and the
  // Intrigue Book's two Leverage buckets. Bench payloads on the real routes
  // and through the fixture doors.
  const c7 = {};
  const T = 389500;
  const npcs = info.npcs ?? [];
  const npc = (i) => npcs[i]?.id ?? `ch_bench${i}`;
  const nm = (i, f) => npcs[i]?.name && !/^(a|an|the)\s/i.test(npcs[i].name) ? npcs[i].name : f;
  const wide = async (name) => {
    const vp = g.page.viewportSize();
    await g.page.setViewportSize({ width: 5120, height: 2160 });
    await g.page.waitForTimeout(900);
    await snap(g, `${name}-wide`);
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(500);
  };
  const closeAll = async () => {
    await g.page.evaluate(() => {
      for (const b of document.querySelectorAll('.fw-panel .lw-close, .letter-panel .lw-close')) {
        const p = b.closest('.fw-panel, .letter-panel');
        if (p && getComputedStyle(p).display !== 'none') b.click();
      }
    });
    await g.page.waitForTimeout(400);
  };
  const fulfil = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) });
  const opts = (canPay = true, motions = true, plot = true) => ({
    coin: { enabled: true, recommended: 30, tiers: [15, 30, 45], target_can_pay: canPay },
    silence: { enabled: true, deeds: [{ deed_id: 'deed_bench_mine', sentence: 'You struck a carter on the Wendham road.' }] },
    vote: { enabled: motions, motions: motions ? [{ title_id: 't_bench', motion_key: 'tallage|{}', line: 'the tallage on the market', sides: ['for', 'against'] }] : [] },
    favour: { enabled: true, owed_by_target: false, options: [
      ...(plot ? [{ subtype: 'join_plot', plot_id: 'plt_bench_run', aim: 'poison', kind: 'kill', label: 'Join my plot' }] : []),
      { subtype: 'owed_favour', plot_id: '', aim: '', kind: '', label: 'Owe a favour' }] },
  });
  const deed = (id, tcid, tname, sentence, extra = {}) => ({
    deed_id: id, kind: 'embezzlement', crime_key: 'embezzlement', target_cid: tcid, target_name: tname, sentence,
    via: 'seen', belief: 'believed', severity: 2, extort_count: 0, active_demand_id: '', options: opts(), ...extra,
  });
  const steward = { id: npc(1), name: nm(1, 'Master Anselm') };
  const aunt = { id: npc(2), name: nm(2, 'Lady Edith') };
  // --- 1. the talk: Use what you know, and a demand put to him ---------------
  const target = npcs.find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? npcs[0];
  if (target) {
    const tid = target.id;
    const tname = target.name;
    const lev = {
      targets: [{ target_cid: tid, target_name: tname, deeds: [
        deed('deed_bench_skim', tid, tname, `${tname} skimmed the hall's tallies at Michaelmas.`),
        deed('deed_bench_affair', tid, tname, `${tname} lay with the miller's wife.`, { kind: 'adultery', crime_key: '', extort_count: 1 }),
      ] }],
      demands_on_you: [{
        id: 'bm_bench_on', matter_id: 'blackmail:bm_bench_on', from_cid: tid, from_name: tname, to_cid: 'ch_me',
        demand_kind: 'coin', amount: 40, deed_line: 'you took the abbot’s tithe for your own chest', demand_line: '40 pence',
        extort_n: 1, status: 'open', via: 'in_person', due_day: T + 14, can_comply: true, why_cannot: '',
        terms: `${tname} holds that you took the abbot’s tithe for your own chest, and sets this price on keeping it close: 40 pence. Refused, the matter will be carried to those it would hurt most.`,
      }],
    };
    await g.page.route((u) => u.pathname === '/api/parley/leverage', (r) => fulfil(r, lev));
    c7.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), tid);
    await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(2500);
    await g.quiet(800, 15000);
    // crime-flow G: the book opens the docked page; the asks are on it (.pmw-asks)
    const openAsks = () => openBookPage(g);
    c7.demandChips = await g.page.evaluate(() => [...document.querySelectorAll('.dialogue-panel [data-chip-tag="blackmail"]')]
      .map((b) => ({ text: b.textContent?.trim(), disabled: b.disabled, title: b.title })));
    await snap(g, 'c7-talk-demand-pair');
    await wide('c7-talk-demand-pair');
    await openAsks();
    c7.drawer = await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-bm-row button, .pmw-asks .dlg-bm-ears, .pmw-asks .dlg-bm-terms')].map((b) => b.textContent?.trim()));
    await snap(g, 'c7-talk-asks');
    await wide('c7-talk-asks');
    // Press them: which secret?
    await g.page.evaluate(() => document.querySelector('.pmw-asks .dlg-bm-row button')?.click());
    await g.page.waitForTimeout(600);
    await g.page.evaluate(() => document.querySelector('.pmw-asks')?.lastElementChild?.scrollIntoView({ block: 'end' }));
    await snap(g, 'c7-talk-secret');
    // the secret picked: the price
    await g.page.evaluate(() => document.querySelector('.pmw-asks .dlg-drawer-ask .dlg-pill')?.click());
    await g.page.waitForTimeout(600);
    await g.page.evaluate(() => document.querySelector('.pmw-asks')?.lastElementChild?.scrollIntoView({ block: 'end' }));
    c7.prices = await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-drawer-ask .dlg-pill, .pmw-asks .dlg-drawer-sub')].map((b) => b.textContent?.trim()));
    await snap(g, 'c7-talk-price');
    await wide('c7-talk-price');
    // whispered: the ears line says so
    await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-whisper-toggle')?.click());
    await g.page.waitForTimeout(500);
    await openAsks();
    c7.whispered = await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-bm-ears')?.textContent ?? null);
    await snap(g, 'c7-talk-asks-whisper');
    await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-whisper-toggle')?.click());
    await g.page.waitForTimeout(400);
    // arm a price: the chip over the pen
    await openAsks();
    await g.page.evaluate(() => document.querySelector('.pmw-asks .dlg-bm-row button')?.click());
    await g.page.waitForTimeout(400);
    await g.page.evaluate(() => document.querySelector('.pmw-asks .dlg-drawer-ask .dlg-pill')?.click());
    await g.page.waitForTimeout(400);
    await g.page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-drawer-ask .dlg-pill')][1]?.click());
    await g.page.waitForTimeout(500);
    c7.armed = await g.page.evaluate(() => [...document.querySelectorAll('.dialogue-panel .dlg-token-chip')].map((e) => e.textContent?.trim()));
    await snap(g, 'c7-talk-armed');
    // the yield chip armed instead
    await g.page.evaluate(() => document.querySelector('.dialogue-panel [data-chip-tag="blackmail"]')?.click());
    await g.page.waitForTimeout(400);
    c7.armedYield = await g.page.evaluate(() => [...document.querySelectorAll('.dialogue-panel .dlg-token-chip')].map((e) => e.textContent?.trim()));
    await snap(g, 'c7-talk-yield-armed');
    await g.page.unroute((u) => u.pathname === '/api/parley/leverage').catch(() => {});
    // (no Escape: it raises the PAUSE menu over every later shot)
    await g.page.waitForTimeout(400);
  } else {
    c7.talk = 'nobody in the hall to talk to';
  }
  // --- 2. the letter composer: put a price on your silence ---------------------
  const ord = (y, m, d) => Math.floor(Date.UTC(y, m - 1, d) / 86_400_000) + 719163;
  await g.page.route((u) => u.pathname === '/api/letters/leverage', (r) => fulfil(r, { ok: true, deeds: [
    deed('deed_bench_l1', steward.id, steward.name, `${steward.name} sold your wool at Wendham and kept a third.`),
    deed('deed_bench_l2', steward.id, steward.name, `${steward.name} lay with a married woman of the village.`, { kind: 'adultery', crime_key: '' }),
  ] }));
  const emptyBook = { threads: [], pending: [], on_the_road: [] };
  c7.composeHook = await g.page.evaluate(([f, cid]) => {
    if (!window.__lettersFixture) return false;
    window.__lettersFixture(f, { compose: true, cid });
    return true;
  }, [emptyBook, steward.id]);
  await g.page.waitForTimeout(1500);
  await g.page.click('.letter-panel [data-act="bm-open"]').catch(() => {});
  await g.page.waitForTimeout(400);
  await g.page.evaluate(() => document.querySelector('.letter-panel .lw-known')?.scrollIntoView({ block: 'start' }));
  await snap(g, 'c7-letter-compose-secret');
  await g.page.click('.letter-panel [data-act="bm-deed"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await g.page.click('.letter-panel [data-act="bm-price"][data-key="coin:30"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await g.page.evaluate(() => document.querySelector('.letter-panel .lw-bm-seal')?.scrollIntoView({ block: 'center' }));
  c7.composeText = await g.page.evaluate(() => (document.querySelector('.letter-panel .lw-known')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c7-letter-compose-price');
  await wide('c7-letter-compose-price');
  await g.page.unroute((u) => u.pathname === '/api/letters/leverage').catch(() => {});
  await closeAll();
  // --- 3. a demand received by letter ------------------------------------------
  const terms = `${aunt.name} holds that you lay with the reeve's widow, and sets this price on keeping it close: 60 pence. Refused, the matter will be carried to those it would hurt most.`;
  const letters = (canPay) => ({
    threads: [{
      cid: aunt.id, name: aunt.name, title_name: '', portrait: null, unread: 0, letters: [{
        id: 'ltr_bench_bm', dir: 'in', day: ord(1066, 10, 9), intent: 'demand', unread: false, written_at: 'Wendham',
        signed: true, greeting: '', closing: '',
        body: terms,
        blackmail: { kind: 'demand', bm_id: 'bm_bench_l', matter_id: 'blackmail:bm_bench_l', status: 'open', terms,
          can_comply: canPay, why_cannot: canPay ? '' : 'You lack the coin demanded.', due_day: ord(1066, 10, 23) },
      }],
    }],
    pending: [], on_the_road: [],
  });
  c7.letterHook = await g.page.evaluate((f) => {
    if (!window.__lettersFixture) return false;
    window.__lettersFixture(f, { cid: f.threads[0].cid, focus: 'ltr_bench_bm' });
    return true;
  }, letters(true));
  await g.page.waitForTimeout(1200);
  await g.page.evaluate(() => document.querySelector('.lw-bm')?.scrollIntoView({ block: 'center' }));
  c7.letterChips = await g.page.evaluate(() => [...document.querySelectorAll('.lw-bm button')].map((b) => ({ text: b.textContent?.trim(), disabled: b.disabled })));
  await snap(g, 'c7-letter-demand');
  await wide('c7-letter-demand');
  await g.page.evaluate((f) => window.__lettersFixture?.(f, { cid: f.threads[0].cid, focus: 'ltr_bench_bm' }), letters(false));
  await g.page.waitForTimeout(800);
  await g.page.evaluate(() => document.querySelector('.lw-bm')?.scrollIntoView({ block: 'center' }));
  await snap(g, 'c7-letter-demand-cannot');
  await closeAll();
  // --- 4. the docket card --------------------------------------------------------
  const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
  const docket = {
    ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [],
    matters: [{
      id: 'blackmail:bm_bench_l', kind: 'blackmail', source: 'blackmail', glyph: 'dagger', source_label: 'Word from afar',
      line: `${aunt.name} demands 60 pence for silence`, about: [aunt.id], proposer_cid: aunt.id, title_id: 't', raised_day: T - 1,
      due_day: T + 13, cost_of_ignoring: 'Left unanswered past the day, they mean to make what they know public.',
      stakes: [], unknown_stakes: 0, motion: null, tabled: false, band: 'month', lede: terms,
      ref: { bm_id: 'bm_bench_l', from_cid: aunt.id, via: 'letter', demand_kind: 'coin', amount: 60, extort_n: 1 },
      verbs: [V('comply', 'Comply', true, '', { armed: true }), V('refuse', 'Refuse', true, '', { armed: true }),
        V('table', 'Put to the council', false, 'This is not a matter for the council board.'), V('defer', 'Not now')],
    }],
  };
  c7.docketHook = await g.page.evaluate((f) => {
    if (!window.__mattersFixture) return false;
    window.__mattersFixture(f, { id: 'blackmail:bm_bench_l' });
    return true;
  }, docket);
  await g.page.waitForTimeout(900);
  c7.docketText = await g.page.evaluate(() => (document.querySelector('.matters-panel .fw-right')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c7-docket');
  await wide('c7-docket');
  await g.page.click('.matters-panel [data-verb="refuse"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'c7-docket-refuse-armed');
  await closeAll();
  // --- 5. the Intrigue Book: the Leverage buckets ------------------------------
  const sec = deed('deed_bench_b1', steward.id, steward.name, `${steward.name} sold your wool at Wendham and kept a third.`);
  const lv = {
    secrets_held: [sec],
    demands_on_you: [],
    you_hold: {
      secrets: [sec, deed('deed_bench_b2', npc(3), nm(3, 'Sir Eadric'), `${nm(3, 'Sir Eadric')} is pledged to a scheme against the Earl.`,
        { kind: 'pledged', crime_key: '', active_demand_id: 'bm_bench_m1', options: undefined })],
      demands: [
        { id: 'bm_bench_m1', from_cid: 'ch_me', to_cid: npc(3), to_name: nm(3, 'Sir Eadric'), deed_id: 'deed_bench_b2', demand_kind: 'vote',
          amount: 0, motion_line: 'the tallage on the market', vote_side: 'for', via: 'letter', status: 'in_flight', due_day: T + 14, created_min: T * 1440,
          deed_line: `${nm(3, 'Sir Eadric')} is pledged to a scheme against the Earl.` },
        { id: 'bm_bench_m0', from_cid: 'ch_me', to_cid: npc(4), to_name: nm(4, 'Wulfric'), deed_id: 'deed_bench_b3', demand_kind: 'coin',
          amount: 36, via: 'in_person', status: 'complied', due_day: T - 20, created_min: (T - 30) * 1440,
          deed_line: `${nm(4, 'Wulfric')} poached in the lord's warren.` },
      ],
      votes: [{ bm_id: 'bm_bench_v', by: 'ch_me', voter: npc(5), voter_name: nm(5, 'Master Aldred'), title_id: 't', motion_key: 'm',
        motion_line: 'the tallage on the market', side: 'for', deed_id: 'd', day: T - 3 }],
      silences: [],
      favours: [{ bm_id: 'bm_bench_f', debtor: npc(6), debtor_name: nm(6, 'Goodwife Hild'), creditor: 'ch_me', deed_id: 'd', day: T - 9 }],
    },
    held_on_you: {
      open: [{
        id: 'bm_bench_l', matter_id: 'blackmail:bm_bench_l', from_cid: aunt.id, from_name: aunt.name, to_cid: 'ch_me',
        demand_kind: 'coin', amount: 60, deed_line: 'you lay with the reeve’s widow', demand_line: '60 pence', extort_n: 1,
        status: 'open', via: 'letter', due_day: T + 13, can_comply: true, why_cannot: '', terms,
      }],
      settled: [{ id: 'bm_bench_s', from_cid: npc(7), from_name: nm(7, 'Sir Osric'), to_cid: 'ch_me', deed_id: 'd', demand_kind: 'silence',
        amount: 0, via: 'in_person', status: 'complied', due_day: T - 40, created_min: (T - 50) * 1440,
        demand_line: 'that you say nothing of Sir Osric struck down a pedlar', deed_line: 'you burned the mill at Ashby' }],
      silences: [{ bm_id: 'bm_bench_s', by: npc(7), by_name: nm(7, 'Sir Osric'), silenced: 'ch_me', silence_deed_id: 'd2', held_deed_id: 'd',
        day: T - 40, broken: false, silence_line: `${nm(7, 'Sir Osric')} struck down a pedlar on the Ashby road.` }],
      votes: [],
      favours: [],
    },
  };
  const book = {
    ok: true,
    buckets: { running: [], backing: [], against_you: [], known_elsewhere: [], invitations: [], ended: [], leverage: lv },
    spies: { spymaster: null, agents: [], informers: [] },
  };
  for (const [key, name] of [['on:bm_bench_l', 'c7-book-demand-on-you'], [`secret:deed_bench_b1:${steward.id}`, 'c7-book-secret'],
    ['mine:bm_bench_m1', 'c7-book-your-price'], [`fav:${npc(6)}`, 'c7-book-favour'], ['swore:d2', 'c7-book-silence-sworn']]) {
    c7.bookHook = await g.page.evaluate(([b, k]) => {
      if (!window.__intrigueFixture) return false;
      window.__intrigueFixture(b, { pick: { kind: 'lev', key: k } });
      return true;
    }, [book, key]);
    await g.page.waitForTimeout(700);
    if (name === 'c7-book-demand-on-you') {
      c7.bookText = await g.page.evaluate(() => (document.querySelector('.intrigue-panel')?.innerText ?? '').slice(0, 3000));
    }
    await snap(g, name);
    if (name === 'c7-book-demand-on-you' || name === 'c7-book-secret') await wide(name);
  }
  await closeAll();
  out.c7 = c7;
  log(`[c7] ${JSON.stringify(c7)}`);
}

async function c8UiShots(g, info, out) {
  // C8 client pass (11-01): the betrayed gate's fight at the hall doors (the
  // leaguer's real runner over routed scenes), the council's ultimatum on the
  // docket, the depose group of a target view, a traitor's offer on a letter
  // (open / cannot pay / paying), selling what you know in the composer, and
  // the Intrigue Book's Call it in on a favour owed. Bench payloads on the real
  // routes and through the fixture doors.
  const c8 = {};
  const T = 389500;
  const npcs = info.npcs ?? [];
  const npc = (i) => npcs[i]?.id ?? `ch_bench${i}`;
  const nm = (i, f) => npcs[i]?.name && !/^(a|an|the)\s/i.test(npcs[i].name) ? npcs[i].name : f;
  const me = info.pid ?? 'ch_me';
  const wide = async (name) => {
    const vp = g.page.viewportSize();
    await g.page.setViewportSize({ width: 5120, height: 2160 });
    await g.page.waitForTimeout(900);
    await snap(g, `${name}-wide`);
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(500);
  };
  const closeAll = async () => {
    await g.page.evaluate(() => {
      for (const b of document.querySelectorAll('.fw-panel .lw-close, .letter-panel .lw-close')) {
        const p = b.closest('.fw-panel, .letter-panel');
        if (p && getComputedStyle(p).display !== 'none') b.click();
      }
    });
    await g.page.waitForTimeout(400);
  };
  const fulfil = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) });
  const clickText = (sel, re) => g.page.evaluate(({ sel, re }) => {
    const rx = new RegExp(re);
    const b = [...document.querySelectorAll(sel)].find((x) => rx.test(x.textContent ?? ''));
    if (!b) return false;
    b.click();
    return true;
  }, { sel, re });
  // --- 1. the betrayed gate: the leaguer's runner opens the fight strip ---------
  const fighter = (cid, name, side, isPlayer, extra = {}) => ({
    cid, name, side, weapon: isPlayer ? 'sword' : 'spear', is_player: isPlayer, down: false, held_by: '', out: false,
    dead: false, yielded: false, fled: false, sev_taken: 0, sev_dealt: 0, ...extra,
  });
  const fight = {
    fight_id: 'fight_bench_gate', kind: 'steel', room_id: info.hall ?? '', exchange: 0, surprise: '',
    meta: { war_leaguer: 'gate', war_id: 'war_bench' }, awaiting_yield: false,
    available_moves: ['strike', 'guard', 'taunt', 'restrain', 'flee', 'yield'],
    a: [npc(1), npc(2)], b: [me],
    fighters: {
      [npc(1)]: fighter(npc(1), nm(1, 'A man-at-arms'), 'a', false),
      [npc(2)]: fighter(npc(2), nm(2, 'A spearman'), 'a', false),
      [me]: fighter(me, 'You', 'b', true),
    },
    ended: false, log: [],
  };
  let phase = 'escalade_dawn';
  await g.page.route((u) => u.pathname === '/api/war/field', (r) => fulfil(r, { live: false, phase: 'none', war_id: '' }));
  await g.page.route((u) => u.pathname === '/api/war/leaguer', (r) => fulfil(r, phase === 'escalade_dawn'
    ? { live: true, phase, war_id: 'war_bench', title: 'Your own walls', banner_line: 'LADDERS — they are coming over the wall today.', chip: { id: 'man_the_walls', label: 'Man the walls' }, building_id: null }
    : { live: true, phase, war_id: 'war_bench', title: 'Your own walls', banner_line: 'The day is not done with you.', chip: { id: 'resume', label: 'Back to it' }, building_id: null }));
  await g.page.route((u) => u.pathname === '/api/war/leaguer/act', async (r) => {
    const body = JSON.parse(r.request().postData() ?? '{}');
    if (body.action === 'man_the_walls') {
      phase = 'esc_station';
      return fulfil(r, { ok: true, scene: { phase: 'esc_station', title: 'The walls', done: false,
        narration: ['The ladders are coming. Where will you stand?'],
        chips: [{ id: 'station_walls', label: 'Take the wall-walk with the men' }, { id: 'station_gatehouse', label: 'Stand over the gate' }, { id: 'station_keep', label: 'Bar the keep with your family' }] } });
    }
    phase = 'esc_fight';
    return fulfil(r, { ok: true, fight, fight_id: fight.fight_id, scene: { phase: 'esc_fight', title: 'The hall doors', done: false, chips: [],
      narration: ['The postern was never barred. They are in the yard before the bell, and the first of them is already at the hall doors.'] } });
  });
  await g.page.route((u) => u.pathname === '/api/fight/state', (r) => fulfil(r, phase === 'esc_fight' ? fight : null));
  await g.page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:warfield')));
  await waitUntil(g.page, () => { const b = document.querySelector('.war-bar'); return !!b && b.style.display !== 'none'; }, undefined, 20000);
  await g.page.waitForTimeout(600);
  c8.gateBar = await g.page.evaluate(() => document.querySelector('.war-bar')?.innerText ?? null);
  await snap(g, 'c8-gate-bar');
  await g.page.evaluate(() => document.querySelector('.war-bar .wb-btn')?.click());
  await waitUntil(g.page, () => [...document.querySelectorAll('.dialogue-panel .dlg-chip')].length > 0, undefined, 15000);
  await g.page.waitForTimeout(600);
  await snap(g, 'c8-gate-station');
  c8.station = await clickText('.dialogue-panel .dlg-chip', 'Stand over the gate');
  await waitUntil(g.page, () => { const f = document.querySelector('.fight-strip'); return !!f && f.style.display !== 'none'; }, undefined, 15000);
  await g.page.waitForTimeout(2500);
  c8.gateFight = await g.page.evaluate(() => ({
    strip: (document.querySelector('.fight-strip')?.innerText ?? '').slice(0, 600),
    dialogueOpen: (() => { const d = document.querySelector('.dialogue-panel'); return !!d && d.style.display !== 'none'; })(),
    warBar: document.querySelector('.war-bar')?.style.display ?? null,
  }));
  await snap(g, 'c8-gate-fight');
  await wide('c8-gate-fight');
  // the strip closes again (the fight is over server-side) before the next shots
  phase = 'done';
  await g.page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:fight', { detail: null })));
  await g.page.waitForTimeout(1200);
  for (const p of ['/api/war/leaguer/act', '/api/war/leaguer', '/api/war/field', '/api/fight/state']) {
    await g.page.unroute((u) => u.pathname === p).catch(() => {});
  }
  // --- 2. the council's ultimatum on the docket ---------------------------------
  const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
  const bloc = [npc(3), npc(4), npc(5)];
  const blocNames = [nm(3, 'Sir Eadric'), nm(4, 'Master Aldred'), nm(5, 'Father Osmund')];
  const docket = {
    ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [],
    matters: [{
      id: 'council_turning:plt_bench_dep', kind: 'council_turning', source: 'council_turning', glyph: 'crown', source_label: 'Your council',
      line: `Your council would put ${nm(6, 'Lord Wystan')} in your place`, about: [npc(6)], proposer_cid: '', title_id: 't', raised_day: T,
      due_day: 0, cost_of_ignoring: 'Left unanswered, the council goes on without you.',
      stakes: [], unknown_stakes: 0, motion: null, tabled: false, band: 'week',
      lede: `Your council has turned: ${blocNames.join(', ')}.`,
      ref: { plot_id: 'plt_bench_dep', claimant_cid: npc(6), bloc_cids: bloc, bloc_names: blocNames, leader_id: npc(3) },
      verbs: [V('yield_crown', 'Yield the seat', true, '', { armed: true }), V('defy_council', 'Defy the table', true, '', { armed: true }),
        V('table', 'Put to the council', false, 'The council is the party to this, not its judge.')],
    }],
  };
  c8.docketHook = await g.page.evaluate((f) => {
    if (!window.__mattersFixture) return false;
    window.__mattersFixture(f, { id: 'council_turning:plt_bench_dep' });
    return true;
  }, docket);
  await g.page.waitForTimeout(1000);
  c8.docketText = await g.page.evaluate(() => (document.querySelector('.matters-panel .fw-right')?.innerText ?? '').slice(0, 2000));
  await snap(g, 'c8-ultimatum');
  await wide('c8-ultimatum');
  await g.page.evaluate(() => document.querySelector('.matters-panel .mw-turning')?.scrollIntoView({ block: 'start' }));
  await g.page.click('.matters-panel [data-verb="yield_crown"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'c8-ultimatum-yield-armed');
  await closeAll();
  // --- 3. laying a depose plot: the target view's "To unseat them" -------------
  const lord = { cid: npc(6), name: nm(6, 'Lord Wystan') };
  const opt = (kind, aim, label, ok, reason = '') => ({ kind, aim, label, ok, reason });
  const tview = (deposeOk) => ({
    ok: true, target_id: lord.cid, can_start: true, busy_plot_id: null, recruiting_for: null, active_plots: [], holds_seat: true,
    options: [
      opt('kill', 'poison', 'Poison their cup', true), opt('kill', 'blade', 'Waylay with steel', true),
      opt('undermine', 'council', 'Turn their council', true), opt('undermine', 'dues', 'Hold back customary dues', false, 'Only a lord and his vassal owe each other a render.'),
      opt('undermine', 'slander', 'Blacken their name', true), opt('undermine', 'skim', 'Skim their tallies', true),
      opt('depose', 'rising', 'Raise a claim to their seat', deposeOk, deposeOk ? '' : 'You have no claim or standing to unseat them that way.'),
      opt('depose', 'council', 'Turn their council against them', deposeOk, deposeOk ? '' : 'You have no claim or standing to unseat them that way.'),
      opt('depose', 'vassal', 'Lead their vassals out of fealty', false, 'You have no claim or standing to unseat them that way.'),
    ],
  });
  const emptyIntrigue = { ok: true, buckets: { running: [], backing: [], against_you: [], known_elsewhere: [], invitations: [], ended: [] },
    spies: { spymaster: null, agents: [], informers: [] } };
  for (const [ok, name] of [[true, 'c8-depose-options'], [false, 'c8-depose-closed']]) {
    c8.targetHook = await g.page.evaluate(([b, t]) => {
      if (!window.__intrigueFixture) return false;
      window.__intrigueFixture(b, { target: t });
      return true;
    }, [emptyIntrigue, { cid: lord.cid, name: lord.name, view: tview(ok) }]);
    await g.page.waitForTimeout(800);
    await g.page.evaluate(() => {
      const el = [...document.querySelectorAll('.intrigue-panel .iw-grade')].find((e) => /unseat/.test(e.textContent ?? ''));
      el?.scrollIntoView({ block: 'center' });
    });
    c8[name] = await g.page.evaluate(() => (document.querySelector('.intrigue-panel .dw-body')?.innerText ?? '').slice(0, 1500));
    await snap(g, name);
    if (ok) {
      await g.page.click('.intrigue-panel [data-act="start"][data-kind="depose"]').catch(() => {});
      await g.page.waitForTimeout(300);
      await snap(g, 'c8-depose-armed');
      await wide('c8-depose-options');
    }
  }
  await closeAll();
  // --- 4. a traitor's offer, on its letter ----------------------------------------
  const ord = (y, m, d) => Math.floor(Date.UTC(y, m - 1, d) / 86_400_000) + 719163;
  const seller = { id: npc(7), name: nm(7, 'Master Gervase') };
  const offerBody = `My lord, I keep the rolls at ${lord.name}'s table, and I know what he would not have known. For a price it is yours. Send it by a rider you trust.`;
  const letterWith = (bo) => ({
    threads: [{
      cid: seller.id, name: seller.name, title_name: '', portrait: null, unread: 0, letters: [{
        id: 'ltr_bench_bo', dir: 'in', day: ord(1066, 10, 9), intent: 'news', unread: false, written_at: 'Wendham',
        signed: true, greeting: 'My lord,', closing: 'Your servant in this', body: offerBody, betray_offer: bo,
      }],
    }],
    pending: [], on_the_road: [],
  });
  const bo = (extra = {}) => ({ plot_id: 'plt_bench_bo', price_d: 72, preview_only: true, status: 'open', seller_gone: false,
    can_pay: true, why_cannot_pay: '', target_known: true, target_name: lord.name,
    purses: { privy: { can: true, why: '' }, treasury: { can: true, why: '' } }, ...extra });
  const gone = { can: false, why: 'There is no one left to pay.' };
  for (const [b, name] of [[bo(), 'c8-letter-offer'],
    [bo({ purses: { privy: { can: false, why: 'It does not hold so much.' }, treasury: { can: true, why: '' } } }), 'c8-letter-offer-cannot-pay'],
    [bo({ can_pay: false, seller_gone: true, why_cannot_pay: 'There is no one left to pay.', purses: { privy: gone, treasury: gone } }), 'c8-letter-offer-seller-dead'],
    [bo({ status: 'paying', can_pay: false }), 'c8-letter-offer-paying']]) {
    c8.letterHook = await g.page.evaluate((f) => {
      if (!window.__lettersFixture) return false;
      window.__lettersFixture(f, { cid: f.threads[0].cid, focus: 'ltr_bench_bo' });
      return true;
    }, letterWith(b));
    await g.page.waitForTimeout(1000);
    await g.page.evaluate(() => document.querySelector('.lw-bo')?.scrollIntoView({ block: 'center' }));
    c8[name] = await g.page.evaluate(() => [...document.querySelectorAll('.lw-bo button')].map((x) => ({ text: x.textContent?.trim(), disabled: x.disabled })));
    await snap(g, name);
    if (name === 'c8-letter-offer') await wide(name);
  }
  await closeAll();
  // --- 5. selling what you know, in the composer --------------------------------
  const buyer = { id: npc(8), name: nm(8, 'Lord Ranulf') };
  await g.page.route((u) => u.pathname === '/api/letters/leverage', (r) => fulfil(r, { ok: true, deeds: [] }));
  await g.page.route((u) => u.pathname === '/api/letters/sellable', (r) => fulfil(r, { targets: [
    { target_cid: lord.cid, target_name: lord.name, secrets: 2, intel: true, price_d: 96 },
  ] }));
  c8.composeHook = await g.page.evaluate(([f, cid]) => {
    if (!window.__lettersFixture) return false;
    window.__lettersFixture(f, { compose: true, cid });
    return true;
  }, [{ threads: [], pending: [], on_the_road: [] }, buyer.id]);
  await g.page.waitForTimeout(1500);
  await g.page.click('.letter-panel [data-act="bo-open"]').catch(() => {});
  await g.page.waitForTimeout(400);
  await g.page.evaluate(() => document.querySelector('.letter-panel [data-act="bo-open"]')?.scrollIntoView({ block: 'start' }));
  c8.sellOpen = await g.page.evaluate(() => (document.querySelector('.letter-panel .lw-known')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c8-letter-sell-open');
  await g.page.evaluate(() => [...document.querySelectorAll('.letter-panel [data-act="bo-price"]')][1]?.click());
  await g.page.waitForTimeout(400);
  await g.page.evaluate(() => document.querySelector('.letter-panel [data-act="bo-open"]')?.scrollIntoView({ block: 'start' }));
  c8.sellPicked = await g.page.evaluate(() => (document.querySelector('.letter-panel .lw-known')?.innerText ?? '').slice(0, 800));
  await snap(g, 'c8-letter-sell-picked');
  await wide('c8-letter-sell-picked');
  await g.page.unroute((u) => u.pathname === '/api/letters/leverage').catch(() => {});
  await g.page.unroute((u) => u.pathname === '/api/letters/sellable').catch(() => {});
  await closeAll();
  // --- 6. the Intrigue Book: Call it in ---------------------------------------
  const debtor = { id: npc(9), name: nm(9, 'Goodwife Hild') };
  const lv = {
    secrets_held: [], demands_on_you: [],
    you_hold: { secrets: [], demands: [], votes: [], silences: [], favours: [
      { bm_id: 'bm_bench_f', debtor: debtor.id, debtor_name: debtor.name, creditor: me, deed_id: 'd', day: T - 9,
        plots: [{ plot_id: 'plt_bench_run', aim_label: 'Raise a claim to their seat', target_name: lord.name }],
        motions: [{ title_id: 't', motion_key: 'tallage|{}', line: 'the tallage on the market', sides: ['for', 'against'] }] },
    ] },
    held_on_you: { open: [], settled: [], silences: [], votes: [], favours: [] },
  };
  const book = { ...emptyIntrigue, buckets: { ...emptyIntrigue.buckets, leverage: lv } };
  c8.favourHook = await g.page.evaluate(([b, k]) => {
    if (!window.__intrigueFixture) return false;
    window.__intrigueFixture(b, { pick: { kind: 'lev', key: k } });
    return true;
  }, [book, `fav:${debtor.id}`]);
  await g.page.waitForTimeout(800);
  c8.favourText = await g.page.evaluate(() => (document.querySelector('.intrigue-panel .dw-body')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c8-book-favour');
  await wide('c8-book-favour');
  await g.page.click('.intrigue-panel [data-act="favour"]').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'c8-book-favour-armed');
  await closeAll();
  out.c8 = c8;
  log(`[c8] ${JSON.stringify(c8)}`);
}

async function c6SpiesShots(g, info, out) {
  // C6 (11-01): the spymaster's staff, the envoys' tasks and the gift purse,
  // the Intrigue Book's Spies leaf with kin abroad, a ruler's Word of war and
  // your people there, the talk's tidings seal, 'Offer a post', the docket
  // cards. Bench payloads through the fixture doors and the real routes.
  const c6 = {};
  const T = 389500;
  const npcs = info.npcs ?? [];
  const npc = (i) => npcs[i]?.id ?? `ch_bench${i}`;
  const nm = (i, f) => npcs[i]?.name && !/^(a|an|the)\s/i.test(npcs[i].name) ? npcs[i].name : f;
  const wide = async (name) => {
    const vp = g.page.viewportSize();
    await g.page.setViewportSize({ width: 5120, height: 2160 });
    await g.page.waitForTimeout(900);
    await snap(g, `${name}-wide`);
    await g.page.setViewportSize(vp);
    await g.page.waitForTimeout(500);
  };
  const closeAll = async () => {
    await g.page.evaluate(() => {
      for (const b of document.querySelectorAll('.fw-panel .lw-close, .letter-panel .lw-close')) {
        const p = b.closest('.fw-panel, .letter-panel');
        if (p && getComputedStyle(p).display !== 'none') b.click();
      }
    });
    await g.page.waitForTimeout(400);
  };
  const click = async (sel) => {
    await g.page.evaluate((s) => document.querySelector(s)?.click(), sel);
    await g.page.waitForTimeout(350);
  };
  const scrollTo = async (sel) => {
    await g.page.evaluate((s) => document.querySelector(s)?.scrollIntoView({ block: 'start' }), sel);
    await g.page.waitForTimeout(300);
  };
  const fulfil = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(body) });
  const courts = [
    { id: 't_bench_aldmere', name: 'Kingdom of Aldmere' },
    { id: 't_bench_wessex', name: 'Duchy of Wendham' },
    { id: 't_bench_mercia', name: 'County of Harrowby' },
  ];
  const agents = [
    { id: 'sag_1', cid: npc(1), name: nm(1, 'Wulfric'), state: 'running', task: 'watch', task_label: 'Keep watch',
      target_tid: courts[0].id, target_name: courts[0].name, arrive_day: T - 9, due_day: T + 8, days_left: 8,
      last_result: '', awaiting_ready: false, order_pending: false, odds: { p: 0.6, word: 'likely' }, stipend_d: 60 },
    { id: 'sag_2', cid: npc(2), name: nm(2, 'Godric'), state: 'awaiting_orders', task: 'sow_unrest', task_label: 'Sow unrest',
      target_tid: courts[1].id, target_name: courts[1].name, arrive_day: T - 30, due_day: T - 2, days_left: 0,
      last_result: 'partial', awaiting_ready: true, order_pending: false, odds: { p: 0.4, word: 'an even chance' }, stipend_d: 60 },
    { id: 'sag_3', cid: npc(3), name: nm(3, 'Eadwig'), state: 'caught', task: 'steal', task_label: 'Steal coin',
      target_tid: courts[2].id, target_name: courts[2].name, arrive_day: T - 40, due_day: T - 20, days_left: 0,
      last_result: '', awaiting_ready: false, order_pending: false, odds: null, stipend_d: 60 },
    { id: 'sag_4', cid: npc(4), name: nm(4, 'Aelfwine'), state: 'roster', task: '', task_label: '',
      target_tid: '', target_name: '', arrive_day: 0, due_day: 0, days_left: 0,
      last_result: '', awaiting_ready: false, order_pending: false, odds: null, stipend_d: 60 },
  ];
  const staff = {
    span: 3, active_count: 4, overload: 1, at_home: true, spymaster: npc(10), agent_stipend: 60,
    agents,
    informers: [
      { id: 'inf_1', cid: npc(5), name: nm(5, 'Hild'), state: 'active', target_tid: courts[0].id, target_name: courts[0].name, station: 'high', stipend_d: 90 },
      { id: 'inf_2', cid: npc(6), name: nm(6, 'Oswy'), state: 'sounding', target_tid: courts[1].id, target_name: courts[1].name, station: 'low', stipend_d: 30 },
    ],
    candidates: [
      { cid: npc(7), name: nm(7, 'Brother Cuthbert'), intrigue: 13, intrigue_word: 'sharp', role: 'Clerk', on_roster: false, placeholder: false },
      { cid: npc(8), name: nm(8, 'Sigrid'), intrigue: 9, intrigue_word: 'fair', role: 'Courtier', on_roster: false, placeholder: true },
      { cid: npc(4), name: nm(4, 'Aelfwine'), intrigue: 11, intrigue_word: 'shrewd', role: 'Courtier', on_roster: true, placeholder: false },
    ],
    courts,
    tasks: [
      { id: 'watch', label: 'Keep watch' }, { id: 'recruit_locals', label: 'Recruit informer' },
      { id: 'sow_unrest', label: 'Sow unrest' }, { id: 'forge', label: 'Forge papers' },
      { id: 'steal', label: 'Steal coin' }, { id: 'kill', label: 'Kill target' },
    ],
  };
  const envTasks = [
    { key: 'improve_relations', label: 'Improve relations', days: 30, asks: [] },
    { key: 'carry_gifts', label: 'Carry gifts', days: 20, asks: ['gift_d', 'gift_from'] },
    { key: 'befriend_courtier', label: 'Befriend a courtier', days: 30, asks: ['target_cid'] },
    { key: 'sound_out_match', label: 'Sound out a match', days: 25, asks: ['ours', 'theirs'] },
    { key: 'sound_out_alliance', label: 'Sound out an alliance', days: 25, asks: [] },
    { key: 'ransom_captive', label: "Treat for a captive's ransom", days: 20, asks: ['target_cid'] },
  ];
  const envoys = {
    abroad: [
      { envoy_id: 'env_1', cid: npc(11), name: nm(11, 'Ealdred'), court: courts[0].name, to_tid: courts[0].id, state: 'posted',
        since: T - 50, at_court: true, can_recall: true,
        task: { envoy_id: 'env_1', task: 'improve_relations', task_label: 'Improve relations', due_day: T + 12, awaiting_continue: false, last_outcome: '' },
        courtiers: [{ cid: npc(12), name: nm(12, 'Lady Aelfgifu') }, { cid: npc(13), name: nm(13, 'Sir Brand') }],
        captives: [{ cid: npc(3), name: nm(3, 'Eadwig') }] },
      { envoy_id: 'env_2', cid: npc(14), name: nm(14, 'Father Oda'), court: courts[1].name, to_tid: courts[1].id, state: 'posted',
        since: T - 80, at_court: true, can_recall: true,
        task: { envoy_id: 'env_2', task: 'sound_out_alliance', task_label: 'Sound out an alliance', due_day: T - 1, awaiting_continue: true, last_outcome: 'success' },
        courtiers: [], captives: [] },
    ],
    max: 3, stipend: 60,
    candidates: [
      { cid: npc(7), name: nm(7, 'Brother Cuthbert'), pool: 'clerk', pool_label: 'Clerk', diplomacy_word: 'skilled' },
      { cid: npc(9), name: nm(9, 'Sir Hereward'), pool: 'knight', pool_label: 'Household Knight', diplomacy_word: '' },
    ],
    courts: [courts[2]], available: true, why_not: '',
    tasks: envTasks, gift_min_d: 120, purses: { title_d: 48210, purse_d: 3360, chooses: true },
    suggestion: { id: 'envsug_1', chancellor_cid: npc(15), candidate_cid: npc(9), target_tid: courts[2].id, task: 'improve_relations', created_day: T - 3, expires_day: T + 11 },
  };
  // --- 1. the Council: the spymaster's staff, the envoys --------------------
  try {
    const real = await api('GET', '/api/council/book');
    const book = {
      ...real, day: T, spies: staff, envoys,
      seats: (real.seats ?? []).map((s) => s.seat !== 'spymaster' ? s : {
        ...s, holder: { cid: npc(10), name: nm(10, 'Mistress Judith') },
        skill: { name: 'intrigue', value: 12, word: 'sharp' }, on_duty: true, duty: 'watches the court', task: null, move_why: '',
        missions: [],
      }),
    };
    c6.councilHook = await g.page.evaluate((b) => { if (!window.__councilFixture) return false; window.__councilFixture(b, { seat: 'spymaster' }); return true; }, book);
    await g.page.waitForTimeout(900);
    await scrollTo('.council-panel .cw-staff');
    c6.staffText = await g.page.evaluate(() => (document.querySelector('.council-panel .cw-staff')?.innerText ?? '').slice(0, 1200));
    await snap(g, 'c6-council-staff');
    await wide('c6-council-staff');
    // new orders for one abroad, armed on Kill
    await click('.council-panel [data-act="spy-order-open"][data-id="sag_1"]');
    await click('.council-panel [data-act="spy-order-task"][data-id="recruit_locals"]');
    await scrollTo('.council-panel .cw-staff');
    await snap(g, 'c6-council-staff-order');
    // the placing composer, all three chosen
    await click('.council-panel [data-act="spy-order-open"][data-id="sag_1"]');
    await click('.council-panel [data-act="spy-court"][data-id="t_bench_aldmere"]');
    await click('.council-panel [data-act="spy-task"][data-id="watch"]');
    await scrollTo('.council-panel .cw-spyplace');
    c6.placeText = await g.page.evaluate(() => (document.querySelector('.council-panel .cw-spyplace')?.innerText ?? '').slice(0, 800));
    await snap(g, 'c6-council-staff-place');
    // informers and who might serve
    await click('.council-panel [data-act="inf-court"][data-id="t_bench_wessex"]');
    await scrollTo('.council-panel .cw-cands');
    await snap(g, 'c6-council-staff-informers');
    await wide('c6-council-staff-informers');
    // the envoys: a task, the gift and the two purses
    await g.page.evaluate((b) => window.__councilFixture?.(b, { envoys: true }), book);
    await g.page.waitForTimeout(800);
    c6.envoysText = await g.page.evaluate(() => (document.querySelector('.council-panel .fw-right')?.innerText ?? '').slice(0, 1500));
    await snap(g, 'c6-council-envoys');
    await click('.council-panel [data-act="env-open"][data-id="env_1"]');
    await click('.council-panel [data-act="env-task"][data-task="carry_gifts"]');
    await click('.council-panel [data-act="env-gift"][data-d="480"]');
    await click('.council-panel [data-act="env-from"][data-from="purse"]');
    await scrollTo('.council-panel .cw-envcomp');
    c6.giftText = await g.page.evaluate(() => (document.querySelector('.council-panel .cw-envcomp')?.innerText ?? '').slice(0, 800));
    await snap(g, 'c6-council-envoys-gift');
    await wide('c6-council-envoys-gift');
    await click('.council-panel [data-act="env-task"][data-task="befriend_courtier"]');
    await click('.council-panel [data-act="env-target"]');
    await scrollTo('.council-panel .cw-envcomp');
    await snap(g, 'c6-council-envoys-befriend');
  } catch (err) {
    c6.councilError = String(err);
  }
  await closeAll();
  // --- 2. the Intrigue Book's Spies leaf -------------------------------------
  const ibook = {
    ok: true,
    buckets: { running: [], invitations: [], backing: [], against_you: [], known_elsewhere: [], ended: [], leverage: { secrets_held: [], demands_on_you: [] } },
    spies: { spymaster: { id: npc(10), name: nm(10, 'Mistress Judith'), known: true, skill_word: 'sharp' }, agents: [], informers: [] },
  };
  const kin = {
    ok: true, lines: [], day: T,
    abroad: [
      { cid: npc(16), name: nm(16, 'Lady Aethelflaed'), kind: 'married', relation: 'sister', court_ruler: npc(17), court_ruler_name: nm(17, 'Duke Leofric'),
        court_tid: courts[1].id, court_name: courts[1].name, home_ruler: 'ch_bench_me', host_ruler: npc(17), recipient: 'ch_bench_me',
        mode: 'letters_home', task: '', task_label: '', task_target: '', due_day: 0, pending_task: '', awaiting_continue: false,
        last_outcome: '', held: false, ruling_consort: true, diplomacy_word: 'skilled', intrigue_word: '' },
      { cid: npc(18), name: nm(18, 'Young Edmund'), kind: 'ward', relation: 'son', court_ruler: npc(19), court_ruler_name: nm(19, 'Earl Morcar'),
        court_tid: courts[2].id, court_name: courts[2].name, home_ruler: 'ch_bench_me', host_ruler: npc(19), recipient: 'ch_bench_me',
        mode: 'envoy_task', task: 'improve_relations', task_label: 'Improve relations', task_target: '', due_day: T - 1, pending_task: '',
        awaiting_continue: true, last_outcome: 'partial', held: false, ruling_consort: false, diplomacy_word: '', intrigue_word: '' },
    ],
    in_my_court: [
      { cid: npc(20), name: nm(20, 'Lady Gytha'), kind: 'married', relation: 'of the house of Earl Morcar', court_ruler: 'ch_bench_me',
        home_ruler: npc(19), host_ruler: 'ch_bench_me', recipient: npc(19), mode: 'letters_home', task: '', task_label: '', task_target: '',
        due_day: 0, pending_task: '', awaiting_continue: false, last_outcome: '', held: false, ruling_consort: false },
    ],
    tasks: envTasks.map(({ key, label, days }) => ({ key, label, days })),
    spy_tasks: [{ key: 'spy_watch', label: 'Watch that court', days: 30 }, { key: 'spy_plots', label: 'Listen for plots', days: 30 }],
  };
  c6.intrigueHook = await g.page.evaluate(([b, s, k]) => {
    if (!window.__intrigueFixture) return false;
    window.__intrigueFixture(b, { leaf: 'spies', staff: s, kin: k, pick: { kind: 'agent', id: 'sag_2' } });
    return true;
  }, [ibook, staff, kin]);
  await g.page.waitForTimeout(900);
  c6.spiesLeft = await g.page.evaluate(() => (document.querySelector('.intrigue-panel .fw-left')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c6-intrigue-spies-agent');
  await wide('c6-intrigue-spies-agent');
  await g.page.evaluate(([b, s, k]) => window.__intrigueFixture?.(b, { leaf: 'spies', staff: s, kin: k, pick: { kind: 'agent', id: 'sag_3' } }), [ibook, staff, kin]);
  await g.page.waitForTimeout(600);
  await snap(g, 'c6-intrigue-spies-caught');
  await g.page.evaluate(([b, s, k]) => window.__intrigueFixture?.(b, { leaf: 'spies', staff: s, kin: k, pick: { kind: 'kin', cid: k.abroad[0].cid } }), [ibook, staff, kin]);
  await g.page.waitForTimeout(600);
  await click('.intrigue-panel [data-act="kin-ask"][data-mode="spy_work"]');
  await click('.intrigue-panel [data-act="kin-task"][data-key="spy_plots"]');
  c6.kinText = await g.page.evaluate(() => (document.querySelector('.intrigue-panel .fw-right')?.innerText ?? '').slice(0, 1200));
  await snap(g, 'c6-intrigue-kin-spy');
  await wide('c6-intrigue-kin-spy');
  await g.page.evaluate(([b, s, k]) => window.__intrigueFixture?.(b, { leaf: 'spies', staff: s, kin: k, pick: { kind: 'kin', cid: k.abroad[1].cid } }), [ibook, staff, kin]);
  await g.page.waitForTimeout(600);
  await snap(g, 'c6-intrigue-kin-continue');
  await closeAll();
  // --- 3. a ruler's sheet: Word of war and your people there ----------------
  try {
    const ix = await api('GET', '/api/rulers/index');
    const rows = ix.titles ?? [];
    const unknown = rows.find((t) => t.knowledge === 'unknown' && !t.vacant && !t.held);
    const known = rows.find((t) => t.knowledge === 'known' && !t.held && !t.serves);
    const intent = (lvl) => ({
      level: lvl, attacker_top: 'x', target_top: lvl === 'sure' ? 't_me' : null, target_name: lvl === 'sure' ? 'your own realm' : null,
      stage: lvl === 'rumour' ? null : 'gathering', cause: lvl === 'sure' ? 'cb_claim' : null,
      signs: lvl === 'rumour' ? [] : ['chest', 'companies', 'envoys'], source: lvl === 'sure' ? 'agent' : 'informer',
      carrier: { id: npc(1), name: nm(1, 'Wulfric') }, seen_day: T - 12, reached_day: T - 3,
      seen_date: '28 September 1066', reached_date: '7 October 1066', age_days: 12, fresh: true,
    });
    const people = {
      agents: [agents[0]],
      informers: [{ id: 'inf_1', cid: npc(5), name: nm(5, 'Hild'), station: 'high' }],
      known_plots: [{ id: 'plt_x', kind: 'undermine', aim: 'council', state: 'brewing' }],
    };
    const shootSheet = async (row, lvl, name) => {
      if (!row) return;
      await g.page.unroute((u) => u.pathname.startsWith('/api/rulers/') && !u.pathname.endsWith('/index')).catch(() => {});
      await g.page.route((u) => u.pathname.startsWith('/api/rulers/') && !u.pathname.endsWith('/index'), async (route) => {
        const resp = await route.fetch();
        const body = await resp.json().catch(() => ({}));
        await fulfil(route, { ...body, war_intent: intent(lvl), your_spies: people });
      });
      await g.page.evaluate((id) => window.__rulersOpen?.(id, 'intel'), row.id);
      await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-card'), undefined, 20000);
      await g.page.waitForTimeout(1200);
      await snap(g, name);
    };
    await shootSheet(unknown, 'signs', 'c6-rulers-unknown-intent');
    await wide('c6-rulers-unknown-intent');
    await shootSheet(known, 'sure', 'c6-rulers-known-intent');
    c6.rulersText = await g.page.evaluate(() => (document.querySelector('.rulers-panel .rw-leaf')?.innerText ?? '').slice(0, 1200));
    await g.page.unroute((u) => u.pathname.startsWith('/api/rulers/') && !u.pathname.endsWith('/index')).catch(() => {});
  } catch (err) {
    c6.rulersError = String(err);
  }
  await closeAll();
  // --- 4. the docket cards ----------------------------------------------------
  const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
  const base = { title_id: 't', stakes: [], unknown_stakes: 0, motion: null, tabled: false, band: 'month', cost_of_ignoring: '' };
  const docket = {
    ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [],
    matters: [
      { ...base, id: `spy_suggest:${npc(7)}`, kind: 'spy_suggest', source: 'spies', glyph: 'seal', source_label: 'Your spymaster',
        line: `${nm(10, 'Mistress Judith')} would take ${nm(7, 'Brother Cuthbert')} into the spy staff`, about: [npc(10)], proposer_cid: npc(10),
        raised_day: T - 1, due_day: 0, lede: `${nm(10, 'Mistress Judith')} would take ${nm(7, 'Brother Cuthbert')} into the spy staff.`,
        ref: { subject_cid: npc(7) }, verbs: [V('appoint_spy', 'Take into the spy staff'), V('let_it_go', 'Let it go'), V('defer', 'Not now')] },
      { ...base, id: 'spy_continue:sag_2', kind: 'spy_continue', source: 'spies', glyph: 'seal', source_label: 'Your spymaster',
        line: `${nm(2, 'Godric')} has finished his errand at ${courts[1].name} (sow unrest) and awaits your word`, about: [npc(10)],
        raised_day: T - 2, due_day: 0, lede: `${nm(2, 'Godric')} has finished his errand at ${courts[1].name} (sow unrest) and awaits your word.`,
        ref: { agent_id: 'sag_2' }, verbs: [V('spy_continue', 'Continue task'), V('spy_watch', 'Keep watch instead'), V('spy_stand_down', 'Call him home', true, '', { armed: true })] },
      { ...base, id: 'envoy_suggest:envsug_1', kind: 'envoy_suggest', source: 'envoys', glyph: 'seal', source_label: 'Your chancellor',
        line: `${nm(15, 'Bishop Wulfstan')} would send ${nm(9, 'Sir Hereward')} to keep your name at the court of ${courts[2].name}`, about: [npc(15)],
        raised_day: T - 3, due_day: T + 11, lede: 'x', ref: { suggestion_id: 'envsug_1' }, verbs: [V('envoy_offer', 'Offer the envoy post'), V('envoy_decline', 'Not this one')] },
      { ...base, id: 'envoy_continue:env_2', kind: 'envoy_continue', source: 'envoys', glyph: 'seal', source_label: 'Your envoy',
        line: `${nm(14, 'Father Oda')}, your envoy at ${courts[1].name}, has finished his errand and asks your leave`, about: [npc(14)],
        raised_day: T - 1, due_day: T + 6, lede: 'x', ref: { envoy_id: 'env_2' }, verbs: [V('envoy_continue', 'Press on'), V('envoy_polite', 'Let him keep court')] },
      { ...base, id: 'handoff:ho_1', kind: 'post_handoff', source: 'household', glyph: 'seal', source_label: 'Your household',
        line: `Seat ${nm(7, 'Brother Cuthbert')} as the physician in place of ${nm(21, 'Master Anselm')} - bring it before the council`,
        about: [npc(21), npc(7)], raised_day: T - 1, due_day: 0, lede: 'x',
        cost_of_ignoring: `Left standing, ${nm(7, 'Brother Cuthbert')} waits on a post that is still ${nm(21, 'Master Anselm')}'s.`,
        motion: { kind: 'post_handoff', args: { handoff_id: 'ho_1' } },
        ref: { handoff_id: 'ho_1' }, verbs: [V('table', 'Put to the council'), V('decree', 'Decree it', false, 'The council is to weigh it first.'),
          V('withdraw_handoff', `Let ${nm(21, 'Master Anselm')} keep the post`, true, '', { armed: true })] },
    ],
  };
  for (const m of docket.matters) if (m.lede === 'x') m.lede = `${m.line}.`;
  c6.docketHook = await g.page.evaluate((f) => {
    if (!window.__mattersFixture) return false;
    window.__mattersFixture(f, { id: f.matters[0].id });
    return true;
  }, docket);
  await g.page.waitForTimeout(900);
  c6.docketLeft = await g.page.evaluate(() => (document.querySelector('.matters-panel .fw-left')?.innerText ?? '').slice(0, 1500));
  await snap(g, 'c6-docket-spy-suggest');
  await wide('c6-docket-spy-suggest');
  for (const [i, name] of [[1, 'c6-docket-spy-continue'], [3, 'c6-docket-envoy-continue'], [4, 'c6-docket-handoff']]) {
    await g.page.evaluate(([f, id]) => window.__mattersFixture?.(f, { id }), [docket, docket.matters[i].id]);
    await g.page.waitForTimeout(700);
    await snap(g, name);
  }
  await closeAll();
  // --- 5. the talk: the tidings seal, Hear his news, Offer a post ------------
  const target = npcs.find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? npcs[0];
  if (target) {
    const tid = target.id;
    await g.page.route((u) => u.pathname === '/api/parley/chip_menu', (r) => fulfil(r, {
      invitable: [], debts_to: {}, arrestable: {}, plot_asks: {},
      pending_news: [{ cid: tid, name: target.name, count: 1 }],
      tidings: { [tid]: { count: 1, kinds: ['envoy_report'], source_kinds: ['envoy'], subjects: ['t_bench_aldmere'], oldest_day: T - 1 } },
    }));
    await g.page.route((u) => u.pathname === '/api/offers', async (route) => {
      const resp = await route.fetch();
      const body = await resp.json().catch(() => ({ ok: true, offers: [], items: [] }));
      const post = (post_key, family, label, filled_name = '', extra = {}) => ({
        post_key, family, role: label, seat: '', fort_id: 'f', target_tids: [], label, skill: '', filled_by: filled_name ? 'ch_x' : '', filled_name, ...extra });
      const svc = {
        kind: 'household_service', ok: true, label: 'Offer a post', reason: '',
        detail: { roles: ['Page'], posts: [
          post('council:chancellor', 'council', 'Chancellor', nm(15, 'Bishop Wulfstan')),
          post('council:spymaster', 'council', 'Spymaster', ''),
          post('envoy', 'envoy', 'Envoy', '', { target_tids: courts.map((c) => c.id), targets: courts }),
          post('herald', 'herald', 'Herald', nm(22, 'Ulf')),
          post('spy_agent', 'spy', 'Spy (placed agent)'),
          post('staff:physician', 'staff', 'Physician', nm(21, 'Master Anselm')),
          post('staff:tutor', 'staff', 'Tutor'),
          post('service:Page', 'service', 'Page'),
        ] },
      };
      const items = [svc, ...((body.items ?? body.offers ?? []).filter((o) => o.kind !== 'household_service'))];
      await fulfil(route, { ...body, ok: true, offers: items, items });
    });
    c6.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), tid);
    await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(2500);
    await g.quiet(800, 15000);
    c6.seal = await g.page.evaluate(() => document.querySelector('.parley-rail .pr-tidings')?.textContent ?? null);
    c6.newsChip = await g.page.evaluate(() => [...document.querySelectorAll('.dialogue-panel button, .dialogue-panel .dlg-chip')]
      .map((b) => b.textContent?.trim() ?? '').filter((t) => /news/i.test(t)).slice(0, 3));
    await snap(g, 'c6-talk-tidings');
    await wide('c6-talk-tidings');
    // the dossier's Orders (crime-flow G: the Offers are an order on the PERSON), then Offer a post
    await openDossierOrders(g, tid);
    await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order-btn')].find((b) => /^Offers/.test(b.textContent ?? ''))?.click());
    await waitUntil(g.page, () => !!document.querySelector('.dossier-order-subs button'), undefined, 20000);
    await g.page.waitForTimeout(600);
    c6.offerTile = await g.page.evaluate(() => {
      const b = [...document.querySelectorAll('.dossier-order-subs button')].find((x) => /offer a post/i.test(x.textContent ?? ''));
      if (!b) return false;
      b.click();
      return true;
    });
    await g.page.waitForTimeout(1000);
    await snap(g, 'c6-offer-post-list');
    await g.page.evaluate(() => document.querySelector('.ofr-panel [data-act="post"][data-key="staff:physician"]')?.click());
    await g.page.waitForTimeout(500);
    c6.offerText = await g.page.evaluate(() => (document.querySelector('.ofr-panel')?.innerText ?? '').slice(0, 1500));
    await snap(g, 'c6-offer-post-filled');
    await wide('c6-offer-post-filled');
    await g.page.evaluate(() => document.querySelector('.ofr-panel [data-act="post"][data-key="envoy"]')?.click());
    await g.page.waitForTimeout(400);
    await snap(g, 'c6-offer-post-envoy');
  } else {
    c6.talk = 'nobody in the hall to talk to';
  }
  out.c6 = c6;
  log(`[c6] ${JSON.stringify(c6)}`);
}

async function deedReactionsShots(g, info, out) {
  const dr = {};
  const T = 389500;
  const npc = (i) => (info.npcs ?? [])[i]?.id ?? `ch_bench${i}`;
  const closeAll = async () => {
    await g.page.evaluate(() => {
      for (const b of document.querySelectorAll('.fw-panel .lw-close, .letter-panel .lw-close')) {
        const p = b.closest('.fw-panel, .letter-panel');
        if (p && getComputedStyle(p).display !== 'none') b.click();
      }
    });
    await g.page.waitForTimeout(400);
  };
  const M = (o) => ({ about: [], title_id: 't', raised_day: T - 3, due_day: 0, cost_of_ignoring: '', stakes: [], verbs: [], motion: null, tabled: false, ...o });
  const V = (id, label, enabled = true, why_not = '', extra = {}) => ({ id, label, enabled, why_not, ...extra });
  const P = (cid, name, role, side, o = {}) => ({ cid, name, role, side, knows: false, answered: false, answer: '', channel: '', appeal: '',
    minor: false, in_flight: false, reached: false, for: '', for_name: '', is_you: false, ...o });
  const ME = 'ch_bench_me';
  const housekeeping = [V('table', 'Put to the council', false, 'A match is yours to arrange.'), V('delegate', 'Hand it to the officer', false, 'This is yours to decide.'), V('defer', 'Not now')];
  const edith = npc(0);
  const aldred = npc(1);
  const leofric = npc(2);
  const chanc = npc(3);
  const matters = [
    M({ id: 'case:c1', kind: 'grievance', source: 'justice', glyph: 'scales', source_label: 'Your court', line: 'the theft of a silver cup from the buttery', due_day: T + 2,
      lede: 'Tom the under-butler was seen leaving the buttery with the steward’s silver cup beneath his cloak. Agnes the cook saw it and told your steward.',
      cost_of_ignoring: 'Unheard, the grievance lapses on Wednesday and the cup is never answered for.',
      stakes: [{ cid: 'n_agnes', name: 'Agnes', side: 'for', why: 'saw it done' }, { cid: 'n_wat', name: 'Walter the steward', side: 'for', why: 'the wronged' }, { cid: 'n_meg', name: 'Meg', side: 'against', why: 'shares his purse' }],
      verbs: [V('decree', 'Decree', true, '', { choices: [{ id: 'press', label: 'Press it' }, { id: 'pardon', label: 'Pardon him' }], armed: true }), V('table', 'Put to the council'), V('defer', 'Not now')] }),
    M({ id: 'contract:c1', kind: 'contract', source: 'contract', glyph: 'seal', source_label: 'A match', line: 'your proposal of a match: Edith and Aldred of Dunmoor',
      lede: 'Your proposal of a match: Edith and Aldred of Dunmoor.', raised_day: T - 6, due_day: T + 9, about: [edith, chanc],
      cost_of_ignoring: 'Unsettled, it lapses on 3 March 1067.',
      ref: { iid: 'ins_c1', state: 'open', from_cid: ME, own: false, ended_day: 0,
        pair: [{ cid: edith, name: 'Edith', is_you: false }, { cid: aldred, name: 'Aldred of Dunmoor', is_you: false }],
        parties: [P(ME, 'Osbern', 'proposer', 'ours', { knows: true, answered: true, answer: 'yes', channel: 'own', reached: true, is_you: true }),
          P(leofric, 'Leofric of Dunmoor', 'counterparty', 'theirs', { knows: true, answered: true, answer: 'yes', channel: 'letter', reached: true }),
          P(edith, 'Edith', 'subject', 'ours'),
          P(aldred, 'Aldred of Dunmoor', 'subject', 'theirs', { knows: true, channel: 'talk' })] },
      verbs: [V('tell', 'Tell them of it', true, '', { choices: [{ id: edith, label: 'Edith', enabled: true }], needs: ['choice'] }),
        V('envoy', 'Send word by an envoy', true, '', { choices: [{ id: `${chanc}|${edith}`, label: 'Send your chancellor to Edith', enabled: true, why_not: '' },
          { id: `ch_herald|${edith}`, label: 'Send your herald to Edith', enabled: false, why_not: 'He is away on another errand.' }], needs: ['choice'] }), ...housekeeping] }),
    M({ id: 'contract:c2', kind: 'contract', source: 'contract', glyph: 'seal', source_label: 'A match', line: 'a proposal of a match: your son Aldwyn and Godgifu of the Marches',
      raised_day: T - 2, due_day: T + 24, about: [leofric],
      cost_of_ignoring: 'Unsettled, it lapses on 18 March 1067.',
      ref: { iid: 'ins_c2', state: 'open', from_cid: leofric, own: false, ended_day: 0,
        pair: [{ cid: 'n_godgifu', name: 'Godgifu of the Marches' }, { cid: 'n_aldwyn', name: 'Aldwyn' }],
        parties: [P('n_wulf', 'Count Wulfstan', 'proposer', 'ours', { knows: true, answered: true, answer: 'yes', channel: 'own', reached: true }),
          P(ME, 'Osbern', 'counterparty', 'theirs', { knows: true, is_you: true }),
          P('n_godgifu', 'Godgifu of the Marches', 'subject', 'ours', { knows: true, channel: 'talk' }),
          P('n_aldwyn', 'Aldwyn', 'subject', 'theirs', { knows: true, channel: 'talk', answered: true, answer: 'yes', reached: true })] },
      verbs: [V('answer', 'Answer', true, '', { choices: [{ id: 'accept', label: 'Accept the match' }, { id: 'refuse', label: 'Refuse it' }], armed: true }), ...housekeeping] }),
    M({ id: 'contract:c3', kind: 'contract', source: 'contract', glyph: 'seal', source_label: 'A match', line: 'the match of Osric and Wenna is sealed',
      raised_day: T - 30, due_day: 0, about: [npc(4)],
      ref: { iid: 'ins_c3', state: 'sealed', from_cid: ME, own: false, ended_day: T - 4,
        pair: [{ cid: npc(4), name: 'Osric' }, { cid: 'n_wenna', name: 'Wenna of Fenmarch' }],
        parties: [P(ME, 'Osbern', 'proposer', 'ours', { knows: true, answered: true, answer: 'yes', channel: 'own', reached: true, is_you: true }),
          P('n_cuth', 'Cuthred of Fenmarch', 'counterparty', 'theirs', { knows: true, answered: true, answer: 'yes', reached: true }),
          P(npc(4), 'Osric', 'subject', 'ours'),
          P('n_wenna', 'Wenna of Fenmarch', 'subject', 'theirs', { knows: true, answered: true, answer: 'submitted', reached: true, channel: 'letter' })] },
      verbs: [V('tell', 'Tell them of it', true, '', { choices: [{ id: npc(4), label: 'Osric', enabled: true }], needs: ['choice'] }), ...housekeeping] }),
    M({ id: 'contract:c4', kind: 'contract', source: 'contract', glyph: 'seal', source_label: 'A match', line: 'a match made for you by Earl Godwine: Hild of Aldmere',
      raised_day: T - 1, due_day: T + 40, about: ['n_godwine'],
      cost_of_ignoring: 'Unsettled, it lapses on 3 April 1067.',
      ref: { iid: 'ins_c4', state: 'open', from_cid: 'n_godwine', own: true, ended_day: 0,
        pair: [{ cid: ME, name: 'Osbern', is_you: true }, { cid: 'n_hild', name: 'Hild of Aldmere' }],
        parties: [P('n_godwine', 'Earl Godwine', 'proposer', 'ours', { knows: true, answered: true, answer: 'yes', reached: true }),
          P('n_eadric', 'Eadric of Aldmere', 'counterparty', 'theirs', { knows: true, answered: true, answer: 'yes', reached: false }),
          P(ME, 'Osbern', 'subject', 'ours', { knows: true, channel: 'letter', is_you: true }),
          P('n_hild', 'Hild of Aldmere', 'subject', 'theirs')] },
      verbs: [V('consent', 'Give your consent', true, '', { armed: true }), V('appeal', 'Appeal to Earl Godwine', true, '', { armed: true }), ...housekeeping] }),
    M({ id: 'contract:c5', kind: 'contract', source: 'contract', glyph: 'seal', source_label: 'A match', line: 'the match of Ælfric and Mildred lapsed',
      raised_day: T - 95, due_day: 0, about: [],
      ref: { iid: 'ins_c5', state: 'lapsed', lapsed: true, from_cid: ME, own: false, ended_day: T - 2,
        pair: [{ cid: 'n_aelf', name: 'Ælfric' }, { cid: 'n_mild', name: 'Mildred of Ashby' }],
        parties: [P(ME, 'Osbern', 'proposer', 'ours', { knows: true, answered: true, answer: 'yes', channel: 'own', reached: true, is_you: true }),
          P('n_ashby', 'Wulfric of Ashby', 'counterparty', 'theirs', { in_flight: true }),
          P('n_aelf', 'Ælfric', 'subject', 'ours', { knows: true, channel: 'envoy', answered: true, answer: 'yes', reached: true }),
          P('n_mild', 'Mildred of Ashby', 'subject', 'theirs')] },
      verbs: [V('defer', 'Not now')] }),
    M({ id: 'petition:edith:appeal:ins_c1', kind: 'appeal', source: 'petition', glyph: 'scroll', source_label: 'An appeal',
      line: 'Edith’s appeal: that you think again on the match of Edith and Aldred of Dunmoor', raised_day: T - 1, due_day: T + 9, about: [edith],
      lede: 'Edith, your daughter, begs you that you think again on the match of Edith and Aldred of Dunmoor.',
      cost_of_ignoring: 'Unanswered, the match waits on it until its day passes.',
      ref: { petition_id: 'petition:edith:appeal:ins_c1', petition_kind: 'appeal', cid: edith, name: 'Edith', role: 'your daughter',
        target_cid: aldred, target_name: 'Aldred of Dunmoor', stance: 'unwilling', why: 'set_aside_lover', sealed: false, appeal_seq: 0, child: '', child_name: '' },
      verbs: [V('hold_firm', 'Hold firm', true, '', { armed: true }), V('relent', 'Relent', true, '', { armed: true }), V('bargain', 'Bargain', true, '', { armed: true }),
        V('table', 'Put to the council', false, 'An appeal is yours alone to answer.'), V('delegate', 'Hand it to the officer', false, 'This is yours to decide.'), V('defer', 'Not now')] }),
    M({ id: 'night:n1', kind: 'one_night', source: 'night', glyph: 'scroll', source_label: 'A night', line: 'the night with Ælfgifu', raised_day: T - 1, due_day: T + 6, about: [npc(5)],
      lede: 'The night with Ælfgifu.', cost_of_ignoring: 'Left unanswered, it was once and no more.',
      ref: { night_id: 'night:n1', cid: npc(5), name: 'Ælfgifu' },
      verbs: [V('again', 'Another night'), V('once_was_enough', 'Once was enough'), V('table', 'Put to the council', false, 'This is no council’s business.'), V('delegate', 'Hand it to the officer', false, 'This is yours to decide.'), V('defer', 'Not now')] }),
    M({ id: 'fiscal:t:loan_due:abbey', kind: 'loan_due', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'the abbey’s loan, falling due', due_day: T + 6,
      lede: 'The abbey of St Ives lent you £12 at Lady Day; the second instalment of £4 6s falls due on Monday.',
      verbs: [V('decree', 'Decree'), V('table', 'Put to the council'), V('defer', 'Not now')] }),
  ];
  const fixture = { ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [], matters };
  const pickM = async (id) => {
    await g.page.click(`.matters-panel [data-act="pick"][data-id="${id}"]`).catch(() => {});
    await g.page.waitForTimeout(450);
  };
  dr.mattersHook = await g.page.evaluate((f) => { if (!window.__mattersFixture) return false; window.__mattersFixture(f, { id: 'case:c1' }); return true; }, fixture);
  await g.page.waitForTimeout(800);
  await snap(g, 'dr-ref-matters-grievance');
  for (const [id, name] of [['contract:c1', 'dr-matters-contract-proposal'], ['contract:c2', 'dr-matters-contract-asked'],
    ['contract:c3', 'dr-matters-contract-sealed'], ['contract:c4', 'dr-matters-contract-made-for-you'], ['contract:c5', 'dr-matters-contract-lapsed'],
    ['petition:edith:appeal:ins_c1', 'dr-matters-appeal'], ['night:n1', 'dr-matters-night']]) {
    await pickM(id);
    await snap(g, name);
  }
  await pickM('contract:c1');
  await g.page.click('.matters-panel .mw-verb[data-verb="envoy"]').catch(() => {});
  await g.page.waitForTimeout(350);
  await g.page.evaluate(() => document.querySelector('.matters-panel .mw-leafbody')?.scrollTo(0, 99999));
  await g.page.waitForTimeout(350);
  await snap(g, 'dr-matters-contract-envoy-choices');
  await g.page.click('.matters-panel .mw-cancel').catch(() => {});
  await g.page.evaluate(() => document.querySelector('.matters-panel .mw-leafbody')?.scrollTo(0, 0));
  await g.page.hover('.matters-panel [data-info="binding"]').catch(() => {});
  await g.page.waitForTimeout(450);
  await snap(g, 'dr-matters-info-binding');
  await pickM('petition:edith:appeal:ins_c1');
  await g.page.evaluate(() => document.querySelector('.matters-panel .mw-leafbody')?.scrollTo(0, 99999));
  await g.page.hover('.matters-panel [data-info="appeal"]').catch(() => {});
  await g.page.waitForTimeout(450);
  await snap(g, 'dr-matters-info-appeal');
  dr.mattersText = await g.page.evaluate(() => (document.querySelector('.matters-panel .fw-right')?.innerText ?? '').slice(0, 1200));
  await closeAll();

  // THE DEEDS WINDOW: a betrothal sheet with how they took it and the cry; the
  // list with the awaiting strip and a flagged row.
  const row = (id, kind, kind_label, year, date, place, text, extra = {}) =>
    ({ id, kind, kind_label, year, date, place, text, status: '', status_label: '', names: [], ...extra });
  const view = {
    about: null, total: 6, yours_seen: [],
    awaiting: [{ matter_id: 'contract:c1', line: 'your proposal of a match: Edith and Aldred of Dunmoor', state: 'open', cids: [edith, aldred], deed_id: '' },
      { matter_id: 'contract:c3', line: 'the match of Osric and Wenna is sealed', state: 'sealed', cids: [npc(4)], deed_id: 'd_b1' }],
    groups: [
      { key: 'wrongs', label: 'Wrongs and grievances', rows: [row('w1', 'theft', 'Theft', 1067, '14 March 1067', 'the Great Hall', 'Tom the under-butler stole a silver cup from your high table', { status: 'pressed', status_label: 'Before your moot' })] },
      { key: 'life', label: 'Your own life', rows: [row('l1', 'feast', 'A feast', 1067, '1 January 1067', 'the Great Hall', 'You kept the New Year feast for your household and the hall was full')] },
      { key: 'realm', label: 'The household and realm', rows: [
        row('d_b1', 'betrothal', 'A betrothal', 1067, '20 February 1067', 'Cinderfall', 'Osric was promised to Wenna of Fenmarch', { awaiting: 'contract:c3' }),
        row('r2', 'birth', 'A birth', 1066, 'Lent 1066', null, 'A son was born to Agnes the cook'),
        row('r3', 'succession', 'A succession', 1065, '', 'Aldmere', 'The crown of Aldmere passed to King Harald'),
        row('r4', 'wedding', 'A wedding', 1064, '', 'Ashby', 'Wulfric of Ashby wed the miller’s daughter')] },
    ],
  };
  const sheet = {
    id: 'd_b1', kind: 'betrothal', kind_label: 'A betrothal', group: 'realm', year: 1067, date: '20 February 1067',
    place: { id: 'l_c', name: 'Cinderfall' }, text: 'Osric was promised to Wenna of Fenmarch, by your word and Cuthred’s', own_words: null,
    parties: [{ cid: null, name: 'You', role_label: 'Arranger', is_you: true }, { cid: npc(4), name: 'Osric', role_label: 'Groom', is_you: false },
      { cid: 'n_wenna', name: 'Wenna of Fenmarch', role_label: 'Bride', is_you: false }, { cid: 'n_cuth', name: 'Cuthred of Fenmarch', role_label: 'Arranger', is_you: false }],
    witnesses: [], facts: ['The wedding to be kept at Michaelmas'], status: '', status_label: '',
    how_you_know: 'You were part of it', learned_date: null, your_memory: null,
    reactions: [{ cid: 'n_wenna', name: 'Wenna of Fenmarch', words: 'is set against it', role_label: 'Bride', how: 'They wrote of it to you' },
      { cid: 'n_cuth', name: 'Cuthred of Fenmarch', words: 'is glad of it', role_label: 'Arranger', how: 'They said as much to you' }],
    awaiting: [{ matter_id: 'contract:c3', line: 'the match of Osric and Wenna is sealed', state: 'sealed', cids: [npc(4)], deed_id: 'd_b1' }],
    can_cry: true,
  };
  const places = [{ id: 'p_seat', name: 'Cinderfall', kind: 'a castle', seat: true }, { id: 'p_ash', name: 'Ashby', kind: 'a town', seat: false },
    { id: 'p_fen', name: 'Fenmarch', kind: 'a village', seat: false }, { id: 'p_wen', name: 'Wendham', kind: 'a village', seat: false }];
  const herald = { herald: { cid: npc(6), name: 'Wilfred the herald', free: true, why: '' }, candidates: [{ cid: npc(7), name: 'Sigeric', role: 'courtier' }, { cid: npc(8), name: 'Sir Brand', role: 'household knight' }],
    busy: false, cry: null, places, wage: 25 };
  dr.deedsHook = await g.page.evaluate(([v, s]) => {
    if (!window.__deedsFixture) return false;
    const plain = { ...s, reactions: [], awaiting: [], can_cry: false };
    window.__deedsFixture(v, plain, null);
    return true;
  }, [view, sheet]);
  await g.page.waitForTimeout(800);
  await snap(g, 'dr-ref-deeds-sheet');
  await g.page.evaluate(([v, s, h]) => window.__deedsFixture?.(v, s, h), [view, sheet, herald]);
  await g.page.waitForTimeout(800);
  await snap(g, 'dr-deeds-sheet-took-it');
  await g.page.click('.deeds-panel [data-act="cry-open"]').catch(() => {});
  await g.page.waitForTimeout(350);
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
  await g.page.waitForTimeout(350);
  await snap(g, 'dr-deeds-cry-places');
  await g.page.click('.deeds-panel .dw-place').catch(() => {});
  await g.page.waitForTimeout(300);
  await snap(g, 'dr-deeds-cry-armed');
  await g.page.evaluate(([v, s, h]) => window.__deedsFixture?.(v, s, { ...h, busy: true,
    cry: { deed_id: 'd_b1', kind_label: 'A betrothal', place_id: 'p_ash', place_name: 'Ashby', arrive_day: 389502, days: 2 } }), [view, sheet, herald]);
  await g.page.waitForTimeout(500);
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
  await snap(g, 'dr-deeds-cry-out');
  await g.page.evaluate(([v, s]) => window.__deedsFixture?.(v, s, { herald: null, candidates: [], busy: false, cry: null, places: [], wage: 0 }), [view, sheet]);
  await g.page.waitForTimeout(500);
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
  await snap(g, 'dr-deeds-no-herald');
  // THE WORD W6: a tale he was told - who told him, how far he holds it,
  // and its acts as Phase D names them: "Open a case" on a crime with none, "Send someone to
  // inquire" once it has one, else "Ask the spymaster to find out whether it is true" (then: the
  // spymaster is about it).
  const told = { ...sheet, id: 'd_t1', kind: 'theft', kind_label: 'Theft', group: 'wrongs',
    text: 'Edric took a purse of silver from Hild in the hall at Cinderfall', parties: sheet.parties.slice(1, 3),
    reactions: [], awaiting: [], can_cry: false, facts: [], how_you_know: 'You were told', learned_date: '3 April 1067',
    belief: 'heard', belief_words: 'You have only heard it said', told_by: 'Wulfric the steward', can_look_into: true, looking_into: false };
  await g.page.evaluate(([v, s]) => window.__deedsFixture?.(v, s, null), [view, told]);
  await g.page.waitForTimeout(600);
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
  await snap(g, 'dr-deeds-told-look');
  await g.page.evaluate(([v, s]) => window.__deedsFixture?.(v, s, null), [view, { ...told, looking_into: true }]);
  await g.page.waitForTimeout(600);
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-body')?.scrollTo(0, 99999));
  await snap(g, 'dr-deeds-told-looking');
  await closeAll();

  // THE COUNCIL: the herald beside the seats (the real book; the herald from
  // the bench payload), his page with Appoint… open, and out on a cry.
  try {
    const book = await api('GET', '/api/council/book');
    dr.councilHook = await g.page.evaluate((b) => { if (!window.__councilFixture) return false; window.__councilFixture(b, { seat: 'chancellor' }); return true; }, book);
    await g.page.waitForTimeout(900);
    await snap(g, 'dr-ref-council-seat');
    await g.page.evaluate(([b, h]) => window.__councilFixture?.(b, { herald: h, heraldPage: true, heraldList: true }), [book, herald]);
    await g.page.waitForTimeout(800);
    await snap(g, 'dr-council-herald-appoint');
    await g.page.evaluate(([b, h]) => window.__councilFixture?.(b, { herald: { ...h, busy: true,
      cry: { deed_id: 'd_b1', kind_label: 'A betrothal', place_id: 'p_ash', place_name: 'Ashby', arrive_day: 389502, days: 2 } }, heraldPage: true }), [book, herald]);
    await g.page.waitForTimeout(800);
    await snap(g, 'dr-council-herald-cry');
    await g.page.evaluate(([b, c]) => window.__councilFixture?.(b, { herald: { herald: null, candidates: c, busy: false, cry: null, places: [], wage: 0 }, heraldPage: true, heraldList: true }), [book, herald.candidates]);
    await g.page.waitForTimeout(800);
    await snap(g, 'dr-council-herald-empty');
  } catch (err) {
    dr.council = String(err);
  }
  await closeAll();

  // THE LETTER COMPOSER: "Tell of a match…" beside Make known, over a routed
  // docket whose match may be told to the first real recipient.
  try {
    const rec = await api('GET', '/api/letter/recipients');
    const to = (rec.recipients ?? [])[0];
    if (to) {
      const routed = JSON.parse(JSON.stringify(fixture));
      const c1 = routed.matters.find((m) => m.id === 'contract:c1');
      c1.verbs[0].choices = [{ id: to.cid, label: to.name, enabled: true }];
      await g.page.route((u) => u.pathname === '/api/matters', (route) => route.fulfill({ json: routed }));
      await g.page.evaluate((cid) => window.__lettersFixture?.({ threads: [], pending: [], on_the_road: [] }, { compose: true, cid }), to.cid);
      await waitUntil(g.page, () => document.querySelectorAll('.letter-panel .lw-person').length > 0, undefined, 20000);
      await g.page.fill('.letter-panel .lw-pen', 'There is a match I would have you hear of before it is made.').catch(() => {});
      await g.page.click('.letter-panel .lw-known-btn[data-act="matches"]').catch(() => {});
      await g.page.waitForTimeout(1200);
      await g.page.click('.letter-panel .lw-known-row[data-act="match"]').catch(() => {});
      await g.page.waitForTimeout(400);
      await snap(g, 'dr-letter-tell-of-a-match');
      dr.letterTo = to.name;
      await g.page.unroute((u) => u.pathname === '/api/matters').catch(() => {});
    }
  } catch (err) {
    dr.letter = String(err);
  }
  await closeAll();

  // THE TALK: the match chips as matters.for_members scopes them (the
  // telling with the untold, the answer with the proposer, the appeal).
  const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
  if (target) {
    await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
    await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(1500);
    await g.quiet(800, 15000);
    await g.page.evaluate((cid) => {
      window.__sovereign.dialogue().setMatterChips([
        { id: 'contract:c1', line: 'your proposal of a match: Edith and Aldred of Dunmoor', cid, name: 'Edith',
          verbs: [{ id: 'tell', label: 'Tell them of the match', enabled: true, why_not: '' }] },
        { id: 'contract:c2', line: 'a proposal of a match: your son Aldwyn and Godgifu of the Marches', cid, name: 'Count Wulfstan',
          verbs: [{ id: 'answer', label: 'Answer', enabled: true, why_not: '', armed: true, choices: [{ id: 'accept', label: 'Accept the match' }, { id: 'refuse', label: 'Refuse it' }] }] },
        { id: 'petition:edith:appeal:ins_c1', line: 'Edith’s appeal: that you think again on the match', cid, name: 'Edith',
          verbs: [{ id: 'hold_firm', label: 'Hold firm', enabled: true, why_not: '', armed: true }, { id: 'relent', label: 'Relent', enabled: true, why_not: '', armed: true },
            { id: 'bargain', label: 'Bargain', enabled: true, why_not: '', armed: true }] },
      ]);
    }, target.id);
    await g.page.waitForTimeout(300);
    await g.page.evaluate(() => [...document.querySelectorAll('.dlg-chips [data-chip-tag="matters"]')][0]?.click());
    await g.page.waitForTimeout(300);
    await snap(g, 'dr-parley-match-list');
    await g.page.evaluate(() => [...document.querySelectorAll('.dlg-chips [data-chip-tag="matters"]')][1]?.click());
    await g.page.waitForTimeout(300);
    await snap(g, 'dr-parley-match-answer');
  } else {
    dr.parley = 'nobody in the hall to talk to';
  }
  out.deed_reactions = dr;
  log(`[deed_reactions] ${JSON.stringify(dr).slice(0, 2000)}`);
}

/** THE DEEDS WINDOW's bench payload (bug inbox 2026-10-20), in the payload
 *  contract's shape (plans/deeds-window.md): three groups, what a soul saw of
 *  the lord, and hand-made sheets for the rows the shots open. `ids`/`names`
 *  are the staged world's own souls, so a party's name opens a real dossier.
 *  `big` repeats the realm rows to 300 for the long-list shot. */
function deedsBenchFixture(ids, names, big = false) {
  const N = (k) => names[k] || 'a man';
  const row = (id, group, kind, kind_label, year, date, place, text, who = [], status = '', status_label = '') =>
    ({ id, group, kind, kind_label, year, date, place, text, status, status_label, names: who.map((k) => N(k)), _who: who.map((k) => ids[k]).filter(Boolean) });
  const rows = [
    row('w1', 'wrongs', 'theft', 'Theft', 1067, '14 March 1067', 'the Great Hall', `${N('W1')} stole a silver cup from your high table`, ['W1'], 'pressed', 'Before your moot'),
    row('w2', 'wrongs', 'slander', 'Slander', 1067, '2 February 1067', 'Ashby market', 'A man spoke ill of your house before the market crowd', [], 'unpressed', 'Unpressed'),
    row('w3', 'wrongs', 'intimacy', 'An affair', 1066, 'since 1066', null, 'You lie with a woman wed to another man, and have since the harvest', [], 'unpressed', 'Unpressed'),
    row('w4', 'wrongs', 'murder', 'Murder', 1064, 'Midsummer 1064', 'the Fenmarch road', `${N('G')} killed the reeve of Fenmarch on the road at dusk and left him in the ditch`, ['G'], 'doomed', 'Judged: outlawed'),
    row('w5', 'wrongs', 'concealment', 'A secret kept', null, '', null, 'You keep a letter from your liege that you should have burned', [], 'unpressed', 'Unpressed'),
    row('w6', 'wrongs', 'assault', 'An assault', 1063, '9 October 1063', 'the Wendham alehouse', `${N('G')} struck a carter who would not give way`, ['G'], 'absolved', 'Forgiven'),
    row('l1', 'life', 'feast', 'A feast', 1067, '1 January 1067', 'the Great Hall', 'You kept the New Year feast for your household and the hall was full', ['G', 'spouse']),
    row('l2', 'life', 'hunt', 'A hunt', 1066, '20 September 1066', 'Ashwood', `You hunted the hart in Ashwood with ${N('G')}`, ['G']),
    row('l3', 'life', 'naming', 'A naming', 1065, '3 May 1065', 'the chapel', 'Your son was named at the font'),
    row('l4', 'life', 'battle_fought', 'A battle', 1064, '11 August 1064', 'Ravensworth Ford', 'You fought at Ravensworth Ford and held the crossing'),
    row('l5', 'life', 'wedding', 'A wedding', 1062, '24 June 1062', 'Wendham church', `You wed ${N('spouse')}`, ['spouse']),
    row('l6', 'life', 'oath_of_fealty', 'An oath of fealty', 1060, '', 'Aldmere', 'You swore fealty to the King of Aldmere'),
    row('l7', 'life', 'knighting', 'A knighting', 1058, '', 'Aldmere', 'You were knighted by the old king'),
    row('l8', 'life', 'pilgrimage', 'A pilgrimage', 1057, '', null, 'You walked the pilgrim road to the shrine of Saint Cuthred'),
    row('l9', 'life', 'funeral', 'A burial', 1056, '', 'Wendham church', 'You buried your father'),
    row('l10', 'life', 'birth', 'A birth', 1038, '', 'Wendham', 'You were born'),
    row('r1', 'realm', 'wedding', 'A wedding', 1067, '8 April 1067', 'Ashby', `${N('G')} wed the miller's daughter of Ashby`, ['G']),
    row('r2', 'realm', 'calamity', 'A flood', 1066, 'Lent 1066', 'Fenmarch', 'The river broke its banks at Fenmarch and drowned the low fields'),
    row('r3', 'realm', 'succession', 'A succession', 1065, '', 'Aldmere', 'The crown of Aldmere passed to King Harald'),
    row('r4', 'realm', 'tournament', 'A tournament', 1065, '', 'Aldmere', 'A knight unknown to you won the tourney at Aldmere'),
    row('r5', 'realm', 'birth', 'A birth', 1063, '', null, `${N('W1')} was born`, ['W1']),
    row('r6', 'realm', 'prisoner_ransomed', 'A ransom', 1061, '', null, 'Sir Hugh of Ravensworth was ransomed for forty marks'),
  ];
  if (big) {
    const realm = rows.filter((r) => r.group === 'realm');
    for (let i = 0; rows.filter((r) => r.group === 'realm').length < 300 - 16; i++) {
      const src = realm[i % realm.length];
      rows.push({ ...src, id: `${src.id}_x${i}`, year: src.year ? src.year - 1 - Math.floor(i / realm.length) : null });
    }
  }
  const seen = [
    row('w3', 'wrongs', 'intimacy', 'An affair', 1066, 'since 1066', null, 'You lie with a woman wed to another man, and have since the harvest', [], 'unpressed', 'Unpressed'),
    row('l2', 'life', 'hunt', 'A hunt', 1066, '20 September 1066', 'Ashwood', `You hunted the hart in Ashwood with ${N('G')}`, ['G']),
  ];
  const labels = { wrongs: 'Wrongs and grievances', life: 'Your own life', realm: 'The household and realm' };
  const strip = ({ group: _g, _who: _w, ...r }) => r;
  const list = (about) => {
    const pick = about ? rows.filter((r) => r._who.includes(about)) : rows;
    const groups = ['wrongs', 'life', 'realm'].map((key) => ({ key, label: labels[key], rows: pick.filter((r) => r.group === key).map(strip) }));
    const who = Object.keys(ids).find((k) => ids[k] === about);
    return {
      about: about ? { cid: about, name: names[who] || 'a man', infamy_word: who === 'G' ? 'of ill repute' : null } : null,
      groups,
      yours_seen: about === ids.G ? seen.map(strip) : [],
      total: groups.reduce((n, g) => n + g.rows.length, 0),
    };
  };
  const base = (r) => ({
    id: r.id, kind: r.kind, kind_label: r.kind_label, group: r.group, year: r.year, date: r.date,
    place: r.place ? { id: `l_${r.id}`, name: r.place } : null, text: r.text, own_words: null,
    parties: [], witnesses: [], facts: [], status: r.status, status_label: r.status_label,
    how_you_know: r.group === 'life' ? 'You were there' : 'You were told', learned_date: null, your_memory: null,
  });
  const sheets = Object.fromEntries(rows.map((r) => [r.id, base(r)]));
  Object.assign(sheets.w1, {
    parties: [
      { cid: ids.W1 ?? null, name: N('W1'), role_label: 'the thief', is_you: false },
      { cid: null, name: 'you', role_label: 'whose cup it was', is_you: true },
    ],
    witnesses: [{ cid: ids.G ?? null, name: N('G') }, { cid: null, name: 'a serving girl' }],
    facts: ['a silver cup, worth twelve shillings', 'taken at the Candlemas feast'],
    how_you_know: 'You were told', learned_date: '15 March 1067',
  });
  Object.assign(sheets.w3, {
    own_words: 'I go to her when her husband rides to the shire court',
    parties: [
      { cid: null, name: 'you', role_label: 'the lover', is_you: true },
      { cid: null, name: 'a woman', role_label: 'your lover', is_you: false },
    ],
    witnesses: [{ cid: ids.G ?? null, name: N('G') }],
    how_you_know: 'You did it', learned_date: null,
  });
  Object.assign(sheets.l1, {
    parties: [
      { cid: null, name: 'you', role_label: 'the host', is_you: true },
      { cid: ids.spouse ?? null, name: N('spouse'), role_label: 'a guest', is_you: false },
      { cid: ids.G ?? null, name: N('G'), role_label: 'a guest', is_you: false },
      { cid: null, name: 'a minstrel', role_label: 'a guest', is_you: false },
    ],
    facts: ['forty guests', 'a boar and two swans on the board'],
    how_you_know: 'You were there',
    your_memory: {
      summary: 'The hall was warm and loud, and for one night nobody spoke of the harvest.',
      narrative: 'The hall was warm and loud, and for one night nobody spoke of the harvest.\n\nThe minstrel sang the old song of the ford until the candles guttered, and the household stamped the boards for more. You remember the smoke, and the cold of the yard after.',
    },
  });
  return { list, sheets };
}

/** The Deeds window over the deeds staging, from the bench payload served on
 *  the REAL routes (page.route): the HUD tab and the L key, a wrong's sheet,
 *  the lord's own secret, a bare deed, the search (typing must not be eaten
 *  by hotkeys), a folded group, the Escape order with a dossier opened from
 *  the window, the dossier's Deeds button (filtered, re-filtered while up,
 *  disabled at 0), 300 rows, a failed read, and the 5120x2160 viewport. */
async function deedsWindowShots(g, info, out) {
  const dw = {};
  const ids = { G: info.G, W1: info.W1, spouse: info.spouse };
  const names = {};
  for (const [k, cid] of Object.entries(ids)) {
    if (!cid) continue;
    try { names[k] = (await api('GET', `/api/character/${encodeURIComponent(cid)}/dossier`))?.name; } catch { /* unnamed */ }
  }
  dw.names = names;
  let fx = deedsBenchFixture(ids, names);
  let failing = false;
  const onList = async (route) => {
    if (failing) return route.fulfill({ status: 500, body: 'bench: a failed read' });
    const about = new URL(route.request().url()).searchParams.get('about');
    await route.fulfill({ json: fx.list(about) });
  };
  const onSheet = async (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop() ?? '');
    const s = fx.sheets[id];
    if (!s) return route.fulfill({ status: 404, body: 'not known' });
    await route.fulfill({ json: s });
  };
  const onDossier = async (route) => {
    const resp = await route.fetch();
    const body = await resp.json().catch(() => null);
    if (body && body.id) body.deeds_known = body.id === ids.spouse ? 0 : fx.list(body.id).total;
    await route.fulfill({ response: resp, json: body });
  };
  const listUrl = (u) => u.pathname === '/api/deeds';
  const sheetUrl = (u) => u.pathname.startsWith('/api/deed/');
  const dossierUrl = (u) => /^\/api\/character\/[^/]+\/dossier$/.test(u.pathname);
  await g.page.route(listUrl, onList);
  await g.page.route(sheetUrl, onSheet);
  await g.page.route(dossierUrl, onDossier);

  const up = () => g.page.evaluate(() => document.querySelector('.deeds-panel')?.style.display === 'flex');
  const listed = () => waitUntil(g.page, () => document.querySelectorAll('.deeds-panel .dw-row').length > 0
    || !!document.querySelector('.deeds-panel .dw-none, .deeds-panel .dw-fail'), undefined, 15000);
  const sheetUp = () => waitUntil(g.page, () => !!document.querySelector('.deeds-panel .dw-chapter'), undefined, 10000);
  const pick = async (id) => {
    await g.page.evaluate((id) => document.querySelector(`.deeds-panel .dw-row[data-id="${id}"]`)?.click(), id);
    await sheetUp();
    await g.page.waitForTimeout(350);
  };

  // 1. the HUD tab; Escape; the L key opens it again
  await g.page.click('.hud-group[data-tab="deeds"]');
  dw.listed = await listed();
  await g.page.waitForTimeout(500);
  dw.sub = await g.page.evaluate(() => document.querySelector('.deeds-panel .fw-sub')?.textContent);
  dw.rows = await g.page.evaluate(() => document.querySelectorAll('.deeds-panel .dw-row').length);
  await snap(g, 'deeds_window');
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  dw.escClosed = !(await up());
  dw.escNoMenu = !(await g.page.evaluate(() => document.body.classList.contains('menu-open')));
  await g.page.keyboard.press('l');
  await listed();
  dw.hotkeyOpens = await up();

  // 2. sheets: a wrong, his own secret, a feast with a memory, a bare deed
  await pick('w1');
  await snap(g, 'deeds_window_sheet');
  await pick('w3');
  await snap(g, 'deeds_window_own');
  await pick('l1');
  await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="memory"]')?.click());
  await g.page.waitForTimeout(300);
  await snap(g, 'deeds_window_memory');
  await pick('w5');
  await snap(g, 'deeds_window_bare');

  // 3. the search: typing "hall" (an L in it) must neither close the window
  //    nor lose the box's focus
  await g.page.click('.deeds-panel .dw-search input');
  await g.page.keyboard.type('hall', { delay: 40 });
  await g.page.waitForTimeout(300);
  dw.searchKeptOpen = await up();
  dw.searchFocus = await g.page.evaluate(() => document.activeElement?.closest?.('.dw-search') != null);
  dw.searchValue = await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-search input')?.value);
  dw.searchRows = await g.page.evaluate(() => document.querySelectorAll('.deeds-panel .dw-row').length);
  await snap(g, 'deeds_window_search');
  await g.page.fill('.deeds-panel .dw-search input', '');
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-search input')?.dispatchEvent(new Event('input', { bubbles: true })));
  await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="fold"][data-key="life"]')?.click());
  await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="filter"][data-filter="all"]')?.focus());
  await g.page.waitForTimeout(300);
  await snap(g, 'deeds_window_folded');
  await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="fold"][data-key="life"]')?.click());
  // the (i): how a deed becomes known
  await g.page.evaluate(() => document.querySelector('.deeds-panel [data-info="known"]')?.click());
  await g.page.waitForTimeout(300);
  dw.infoShown = await g.page.evaluate(() => !!document.querySelector('.deeds-panel .fo-tip.on'));
  await snap(g, 'deeds_window_info');
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(200);
  dw.infoEscKeptWindow = await up();

  // 4. the Escape order: a party's name opens their dossier above the window;
  //    Escape shuts the dossier, the next the window, and no pause menu
  await pick('w1');
  await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-soul[data-act="dossier"]')?.click());
  dw.dossierOver = await waitUntil(g.page, () => document.querySelector('.char-card-veil')?.style.display !== 'none'
    && !!document.querySelector('.char-card-veil .cc-deeds'), undefined, 15000);
  await g.page.waitForTimeout(500);
  await snap(g, 'deeds_window_dossier_over');
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  dw.esc1 = { card: await g.page.evaluate(() => document.querySelector('.char-card-veil')?.style.display !== 'none'), window: await up() };
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  dw.esc2 = { window: await up(), menu: await g.page.evaluate(() => document.body.classList.contains('menu-open')) };
  if (dw.esc2.menu) await g.page.keyboard.press('Escape');

  // 5. the dossier's Deeds button: filtered to the soul; a second soul's
  //    button while the window is up re-filters it; disabled at 0
  const viaDossier = async (cid, tag) => {
    await g.page.evaluate((id) => window.__sovereign.dossier(id), cid);
    await waitUntil(g.page, () => !!document.querySelector('.char-card-veil .cc-deeds'), undefined, 15000);
    await g.page.waitForTimeout(500);
    const btn = await g.page.evaluate(() => {
      const b = document.querySelector('.cc-deeds');
      return b ? { text: b.textContent, title: b.title, disabled: b.getAttribute('aria-disabled') === 'true' } : null;
    });
    await snap(g, `deeds_dossier_${tag}`);
    await g.page.click('.char-card-veil .cc-deeds').catch(() => {});
    await g.page.waitForTimeout(400);
    await listed();
    await g.page.waitForTimeout(400);
    return btn;
  };
  if (ids.G) {
    dw.btnG = await viaDossier(ids.G, 'G');
    dw.aboutG = await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-aboutn')?.textContent);
    dw.cardShut = await g.page.evaluate(() => document.querySelector('.char-card-veil')?.style.display === 'none');
    await snap(g, 'deeds_window_about');
    await pick('w4');
    await snap(g, 'deeds_window_about_sheet');
  }
  if (ids.W1) {
    // the window is up on G: W1's dossier, opened from a party's name in the
    // window (the books step down beneath it), re-filters it through its own
    // Deeds button
    await g.page.evaluate(() => window.__sovereignOpenDeeds?.(undefined, 'w1'));
    await listed();
    await sheetUp();
    await g.page.waitForTimeout(300);
    await g.page.evaluate((id) => document.querySelector(`.deeds-panel .dw-soul[data-cid="${id}"]`)?.click(), ids.W1);
    await waitUntil(g.page, () => document.querySelector('.char-card-veil')?.style.display !== 'none'
      && !!document.querySelector('.char-card-veil .cc-deeds'), undefined, 15000);
    await g.page.waitForTimeout(400);
    await g.page.click('.char-card-veil .cc-deeds').catch(() => {});
    await g.page.waitForTimeout(400);
    await listed();
    await g.page.waitForTimeout(300);
    dw.aboutW1 = await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-aboutn')?.textContent);
    await snap(g, 'deeds_window_refilter');
    await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="unfilter"]')?.click());
    await listed();
    await g.page.waitForTimeout(300);
    dw.clearedAbout = await g.page.evaluate(() => !document.querySelector('.deeds-panel .dw-about'));
  }
  for (let i = 0; i < 3 && (await up()); i++) {
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(300);
  }
  dw.closedBeforeSpouse = !(await up());
  if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await g.page.keyboard.press('Escape');
  if (ids.spouse) {
    dw.btnSpouse = await viaDossier(ids.spouse, 'spouse_disabled');
    dw.disabledNoop = !(await up()) && (await g.page.evaluate(() => document.querySelector('.char-card-veil')?.style.display !== 'none'));
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(300);
  }

  // 6. 300 rows, then a failed read
  fx = deedsBenchFixture(ids, names, true);
  await g.page.click('.hud-group[data-tab="deeds"]');
  await listed();
  await g.page.waitForTimeout(500);
  dw.bigRows = await g.page.evaluate(() => document.querySelectorAll('.deeds-panel .dw-row').length);
  await snap(g, 'deeds_window_300');
  await g.page.evaluate(() => { const l = document.querySelector('.deeds-panel .dw-list'); if (l) l.scrollTop = l.scrollHeight; });
  await g.page.waitForTimeout(300);
  await snap(g, 'deeds_window_300_foot');
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  failing = true;
  await g.page.click('.hud-group[data-tab="deeds"]');
  await listed();
  await g.page.waitForTimeout(400);
  await snap(g, 'deeds_window_fail');
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  failing = false;
  fx = deedsBenchFixture(ids, names);

  // 7. the wide screen: unfiltered with a sheet, filtered, the Journal
  const vp = g.page.viewportSize();
  await g.page.setViewportSize({ width: 5120, height: 2160 });
  await g.page.waitForTimeout(800);
  await g.page.click('.hud-group[data-tab="deeds"]');
  await listed();
  await pick('w1');
  await snap(g, 'deeds_window_wide_sheet');
  if (ids.G) {
    await g.page.evaluate((id) => window.__sovereignOpenDeeds?.(id), ids.G);
    await listed();
    await g.page.waitForTimeout(400);
    await pick('l1');
    await snap(g, 'deeds_window_wide_about');
  }
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(300);
  if (ids.G) {
    await g.page.evaluate((id) => window.__sovereign.dossier(id), ids.G);
    await waitUntil(g.page, () => !!document.querySelector('.char-card-veil .cc-deeds'), undefined, 15000);
    await g.page.waitForTimeout(500);
    await snap(g, 'deeds_dossier_wide');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(300);
  }
  await g.page.click('.hud-group[data-panel="journal"]');
  await waitUntil(g.page, () => !!document.querySelector('.hud-journal-tab'), undefined, 15000);
  await g.page.click('.hud-journal-tab[data-tab="chronicle"]').catch(() => {});
  await g.page.waitForTimeout(500);
  await snap(g, 'journal_chronicle_wide');
  await g.page.click('.hud-panel-close').catch(() => {});
  await g.page.setViewportSize(vp);

  await g.page.unroute(listUrl, onList);
  await g.page.unroute(sheetUrl, onSheet);
  await g.page.unroute(dossierUrl, onDossier);
  out.deedsWindow = dw;
  log(`[deeds_window] ${JSON.stringify(dw)}`);
}

/** Crimes & Punishment C5b: the lord with deeds staged (deeds_ui_probe), on a
 *  moot morning. The moot notice in the margin, the Journal's Deeds tab, the
 *  Moot Roll with a grievance against him, a dossier's Deeds block, and the
 *  court strip beside the council's. */
async function stateDeeds(browser, info, want) {
  const g = await openGame(browser, { tag: 'deeds' });
  const out = { hall: info.hall, ids: { G: info.G, W1: info.W1, spouse: info.spouse } };
  await keepHome(g, info, 'deeds');
  const bodyReady = () => waitUntil(g.page, () => {
    const b = document.querySelector('.hud-panel-body');
    return !!b && b.children.length > 0 && !/Consulting/.test(b.textContent ?? '');
  }, undefined, 15000);
  const stripLook = (sel) => g.page.evaluate((sel) => {
    const el = document.querySelector(sel);
    const line = el?.querySelector('.council-line');
    const cs = (n) => n ? (({ fontSize, lineHeight, fontFamily, padding, color }) => ({ fontSize, lineHeight, fontFamily: fontFamily.slice(0, 40), padding, color }))(getComputedStyle(n)) : null;
    return { h: el?.getBoundingClientRect().height, strip: cs(el), line: cs(line), chip: cs(el?.querySelector('.dlg-chip')) };
  }, sel);
  if (want.has('journal_deeds')) {
    // THE JOURNAL after the Deeds window (bug inbox 2026-10-20): two leaves
    // (Conversations, Chronicle), the Chronicle banded by year with the years
    // before at its foot. A memory dealt from a deed carries "Open the deed";
    // the bench marks the first two dated entries with a deed id (page.route)
    // so the link is seen even on a backend that sends none.
    const markJournal = async (route) => {
      const resp = await route.fetch();
      const body = await resp.json().catch(() => null);
      let n = 0;
      for (const e of body?.entries ?? []) {
        if (n < 2 && e.date && e.type !== 'edge_history' && e.type !== 'short_term' && !e.deed_id) {
          e.deed_id = `bench_journal_${n++}`;
        }
      }
      await route.fulfill({ response: resp, json: body });
    };
    await g.page.route('**/api/player/journal', markJournal);
    await g.page.click('.hud-group[data-panel="journal"]');
    out.journalRows = await bodyReady();
    out.journalTabs = await g.page.evaluate(() => [...document.querySelectorAll('.hud-journal-tab')].map((b) => b.dataset.tab));
    await g.page.click('.hud-journal-tab[data-tab="chronicle"]').catch(() => {});
    await g.page.waitForTimeout(600);
    out.chronicleText = await g.page.evaluate(() => (document.querySelector('.hud-panel')?.innerText ?? '').slice(0, 3000));
    out.chronicleYears = await g.page.evaluate(() => [...document.querySelectorAll('.hud-journal-year')].map((h) => h.textContent));
    out.deedLinks = await g.page.evaluate(() => document.querySelectorAll('.hud-journal-deed').length);
    await snap(g, 'journal_chronicle');
    // the panel scrolls: the foot of the list (the years before) as well
    await g.page.evaluate(() => { const b = document.querySelector('.hud-panel-body'); if (b) b.scrollTop = b.scrollHeight; });
    await g.page.waitForTimeout(300);
    await snap(g, 'journal_chronicle_foot');
    await g.page.unroute('**/api/player/journal', markJournal);
    // The Deeds tab beside the Journal opens the window over the REAL routes.
    await g.page.click('.hud-group[data-tab="deeds"]').catch(() => {});
    out.deedsReal = await waitUntil(g.page, () => {
      const p = document.querySelector('.deeds-panel');
      return !!p && p.style.display === 'flex' && !/Reading the record/.test(p.textContent ?? '');
    }, undefined, 15000);
    await g.page.waitForTimeout(500);
    out.deedsRealText = await g.page.evaluate(() => (document.querySelector('.deeds-panel')?.innerText ?? '').slice(0, 1500));
    await snap(g, 'deeds_real');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(300);
    await g.page.click('.hud-panel-close').catch(() => {});
    await g.page.waitForTimeout(400);
  }
  if (want.has('moot_deeds')) {
    // the Moot button opens the Deeds book at the court (P9: the Moot Roll retired into it)
    await g.page.click('.hud-group[data-label="Moot"]');
    out.mootRows = await waitUntil(g.page, () => {
      const p = document.querySelector('.deeds-panel');
      return !!p && p.style.display === 'flex' && !/Reading the record/.test(p.textContent ?? '') && !!p.querySelector('.dw-hand');
    }, undefined, 15000);
    await g.page.waitForTimeout(400);
    out.mootText = await g.page.evaluate(() => (document.querySelector('.deeds-panel .dw-hand')?.innerText ?? '').slice(0, 2500));
    await snap(g, 'moot_deeds');
    await g.page.click('.deeds-panel .lw-close').catch(() => {});
    await g.page.waitForTimeout(400);
  }
  if (want.has('dossier_deeds')) {
    // The dossier keeps no deeds block (bug inbox 2026-10-20): its header's
    // Deeds button opens the Deeds window filtered to the soul, over the REAL
    // routes (the deeds_window state shoots it with a bench payload).
    for (const [tag, cid] of [['G', info.G], ['W1', info.W1]]) {
      await g.page.evaluate((id) => window.__sovereign.dossier(id), cid);
      out[`card${tag}`] = await waitUntil(g.page, () => !!document.querySelector('.char-card-veil .cc-deeds'), undefined, 15000);
      await g.page.waitForTimeout(600);
      out[`deedsBlockGone${tag}`] = await g.page.evaluate(() => !document.querySelector('.dossier-deeds'));
      out[`button${tag}`] = await g.page.evaluate(() => {
        const b = document.querySelector('.cc-deeds');
        return b ? { text: b.textContent, title: b.title, disabled: b.getAttribute('aria-disabled') === 'true' } : null;
      });
      await snap(g, `dossier_deeds_${tag}`);
      await g.page.click('.cc-deeds').catch(() => {});
      out[`window${tag}`] = await waitUntil(g.page, () => {
        const p = document.querySelector('.deeds-panel');
        return !!p && p.style.display === 'flex' && !/Reading the record/.test(p.textContent ?? '');
      }, undefined, 15000);
      out[`cardClosed${tag}`] = await g.page.evaluate(() => document.querySelector('.char-card-veil')?.style.display === 'none');
      await g.page.waitForTimeout(400);
      await snap(g, `dossier_deeds_${tag}_window`);
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(300);
    }
  }
  if (want.has('deeds_window')) await deedsWindowShots(g, info, out);
  if (want.has('court')) {
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (!target) throw new Error('court: nobody shares the Great Hall');
    out.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
    await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await g.page.waitForTimeout(2500);
    await g.quiet(800, 15000);
    // the strips' handlers live in the page (functions cannot be serialized in)
    await g.page.evaluate(() => {
      window.__benchVerbs = { onProceed: async () => {}, onDoom: async () => {}, onAdjourn: async () => {}, onMotion() {},
        onDivision: async () => {}, onDecree: async () => {}, onChairMotion: async () => {} };
    });
    // the council's strip first (the standard), then the court's beside it
    await g.page.evaluate(() => {
      const v = window.__benchVerbs;
      const d = window.__sovereign.dialogue();
      d.setCouncil({ live: true, mode: 'council', chair: { cid: null, name: 'Steward Aldric' }, phase: 'debate',
        motion: 'Raise the toll on the mill road', tally: { for: 2, against: 1, abstain: 0 }, standing: 'carried', unspoken: 1,
        votes: [], decided: [], seated: [] }, v);
    });
    await g.page.waitForTimeout(500);
    out.councilStrip = await stripLook('.dlg-council');
    await snap(g, 'court__council');
    await g.page.evaluate(() => window.__sovereign.dialogue().setCouncil(null));
    await g.page.evaluate(() => {
      const v = window.__benchVerbs;
      const d = window.__sovereign.dialogue();
      d.setCourt({ live: true, mode: 'court', court_role: 'judge', ev_id: 'moot', chair: { cid: null, name: 'Steward Aldric' },
        case: { case_id: 'c1', crime: 'murder', crime_word: 'slaying', accuser: 'Maud Cooper', accused: 'Wulfric Miller', severity: 9 },
        remaining: 2, queued: 3, awaiting_doom: false, finished: false,
        chips: [{ verb: 'doom_wergild', kind: 'doom', label: 'Doom the blood-price' }, { verb: 'send_to_shire', kind: 'doom', label: 'Bind over to the shire' },
          { verb: 'acquit', kind: 'doom', label: 'Acquit' }, { verb: 'next_week', kind: 'next_week', label: 'Hear it next week' },
          { verb: 'adjourn', kind: 'adjourn', label: 'Adjourn the moot' }] }, v);
    });
    await g.page.waitForTimeout(500);
    out.courtStrip = await stripLook('.dlg-court');
    await snap(g, 'court__strip');
    // the spent queue: the judge's doom is awaited
    await g.page.evaluate(() => {
      const v = window.__benchVerbs;
      const d = window.__sovereign.dialogue();
      d.setCourt({ live: true, mode: 'court', court_role: 'judge', ev_id: 'moot', chair: { cid: null, name: 'Steward Aldric' },
        case: { case_id: 'c1', crime: 'theft', crime_word: 'theft', accuser: '', accused: 'Derbforgaill Ashby', severity: 3 },
        remaining: 0, awaiting_doom: true,
        chips: [{ verb: 'doom_bot', kind: 'doom', label: 'Doom bot and wite' }, { verb: 'acquit', kind: 'doom', label: 'Acquit' },
          { verb: 'adjourn', kind: 'adjourn', label: 'Adjourn the moot' }] }, v);
    });
    await g.page.waitForTimeout(400);
    await snap(g, 'court__doom');
  }
  results.stateLogs.deeds = out;
  await g.context.close();
}

/** The moot morning, the lord OUT of the hall (in it, the room's own
 *  "Convene the moot" card stands in): the HUD's margin notice, no toast. */
async function stateMootMorning(browser, info) {
  const g = await openGame(browser, { tag: 'mootmorn' });
  const out = {};
  await gotoTier(g, 'settlement', info.home);
  await g.page.waitForTimeout(2500);
  out.noticeUp = await waitUntil(g.page, () => !!document.querySelector('.event-prompt[data-prompt-key="moot-morning"]'), undefined, 20000);
  out.noticeText = await g.page.evaluate(() => document.querySelector('.event-prompt[data-prompt-key="moot-morning"] .prompt-text')?.textContent ?? null);
  out.toasts = await g.page.evaluate(() => [...document.querySelectorAll('.event-toast:not(.event-prompt)')].map((e) => e.textContent));
  out.clock = await g.page.evaluate(() => document.querySelector('.clock-time')?.textContent ?? null);
  await snap(g, 'moot_morning');
  results.stateLogs.mootmorn = out;
  await g.context.close();
}

/** Atlas with the route planner docked toward a real destination, map key open. */
async function atlasRoute(g) {
  await gotoTier(g, 'overworld', null);
  await g.page.waitForTimeout(1500);
  await g.page.evaluate(() => window.__sovereign.planTrip());
  await g.page.waitForSelector('.route-dock', { state: 'visible', timeout: 20000 });
  await g.page.waitForTimeout(2000);
  const world = await api('GET', '/api/world/overworld');
  const hud = await api('GET', '/api/player/hud');
  const chain = new Set((hud.location?.chain ?? []).map((l) => l.id));
  const hx = hud.location?.nav?.x ?? 0;
  const hy = hud.location?.nav?.y ?? 0;
  // A settlement a good ride out (the nearest of those over 150 units).
  const far = world.locations
    .filter((l) => l.type === 'Settlement' && !chain.has(l.id))
    .map((l) => ({ l, d: Math.hypot(l.x - hx, l.y - hy) }))
    .filter((e) => e.d > 150)
    .sort((a, b) => a.d - b.d)[0]?.l
    ?? world.locations.find((l) => l.type === 'Settlement' && !chain.has(l.id));
  if (!far) throw new Error('atlas-route: no far settlement');
  await g.page.evaluate(([x, y]) => window.__sovereign.view(x, y, 300), [far.x, far.y]);
  await g.page.waitForTimeout(1500);
  const cx = Math.round(job.width / 2);
  const cy = Math.round(job.height / 2);
  let aimed = false;
  outer: for (let r = 0; r <= 200; r += 50) {
    for (const [dx, dy] of r === 0 ? [[0, 0]] : [[r, 0], [-r, 0], [0, r], [0, -r]]) {
      await g.page.mouse.click(cx + dx, cy + dy, { button: 'right' });
      await g.page.waitForTimeout(150);
      const menu = g.page.locator('.ctx-menu');
      if (await menu.isVisible().catch(() => false)) {
        const text = (await menu.textContent()) ?? '';
        if (text.includes('Set destination')) {
          await g.page.locator('.ctx-item', { hasText: 'Set destination' }).first().click();
          aimed = true;
          break outer;
        }
        await g.page.mouse.click(30, 200);
        await g.page.waitForTimeout(80);
      }
    }
  }
  if (!aimed) throw new Error(`atlas-route: no right click near ${far.name} offered Set destination`);
  const eta = await g.page.waitForSelector('.route-dock .tp-eta', { state: 'visible', timeout: 30000 }).then(() => true, () => false);
  await g.page.waitForTimeout(1500);
  // The map key, expanded.
  const keyOpened = await g.page.evaluate(() => {
    const k = document.querySelector('.map-key');
    if (!k) return null;
    if (k.classList.contains('closed')) k.querySelector('.map-key-head')?.click();
    return !k.classList.contains('closed');
  });
  await g.page.waitForTimeout(800);
  await g.quiet(600, 10000);
  const rec = await snap(g, 'atlas-route', { destination: far.name });
  return { destination: far.name, eta, keyOpened, planner: rec.ui.rects.planner };
}

/** The county tier with a PlaceCard up on a place with nothing to open. */
async function countyCard(g) {
  const hud = await api('GET', '/api/player/hud');
  const chain = hud.location?.chain ?? [];
  const county = chain.find((l) => /county/i.test(l.type ?? '')) ?? null;
  if (!county) throw new Error(`county-card: no county in the lord's chain: ${JSON.stringify(chain).slice(0, 300)}`);
  await gotoTier(g, 'county', county.id);
  await g.page.waitForTimeout(2500);
  await g.quiet(800, 20000);
  const markers = await g.page.evaluate(() => window.__sovereign.scene()?.metadata?.mapMarkers ?? []);
  // A place the county has nothing to open for (PlaceCard's own 'card' action:
  // a toll house, an open-country point): any kind that is not a holding.
  const HOLDING = /keep|castle|town|village|city|hamlet|port|inn|fort|abbey|manor|mill|farm/i;
  const rank = (m) => (HOLDING.test(String(m.kind ?? '')) ? 99 : 0);
  const cands = [...markers].sort((a, b) => rank(a) - rank(b));
  let opened = null;
  for (const m of cands.slice(0, 40)) {
    const ok = await g.page.evaluate((n) => window.__sovereignCountyCard?.(n) ?? false, m.name);
    if (!ok) continue;
    const shown = await waitUntil(g.page, () => {
      const c = document.querySelector('.place-card');
      return !!c && getComputedStyle(c).display !== 'none' && c.getBoundingClientRect().width > 0;
    }, undefined, 3000);
    if (shown) {
      opened = m;
      break;
    }
  }
  if (!opened) throw new Error(`county-card: no place card came up (${markers.length} markers; kinds ${[...new Set(markers.map((m) => m.kind))].join(',')})`);
  await g.page.waitForTimeout(1200);
  await snap(g, 'county-card', { place: opened });
  return { county: county.name, place: opened, markerKinds: [...new Set(markers.map((m) => m.kind))] };
}

async function stateHomeMaps(browser, want) {
  const out = {};
  if (want.has('atlas-route')) {
    const g = await openGame(browser, { tag: 'atlas-route' });
    try { out.atlasRoute = await atlasRoute(g); } finally { await g.context.close(); }
  }
  if (want.has('county-card')) {
    const g = await openGame(browser, { tag: 'county-card' });
    try { out.countyCard = await countyCard(g); } finally { await g.context.close(); }
  }
  results.stateLogs.homeMaps = out;
}

/**
 * REALM STATECRAFT WAVE 3 (3.4): the windows over a world staged through the
 * game's own doors (look_bench_states._stage_w3ui): the Diplomacy leaf of an
 * allied house, the match form drawn up (a soul each side, the matrilineal
 * box), the house picker, the lord's own alliances, the call form from the
 * war card, the Letters instrument rows, the dossier's Seek a match and a
 * promised child, the war card with its ally, and the talk's Statecraft
 * group face to face with a ruler stood in the hall.
 */
async function stateW3ui(browser, info) {
  const g = await openGame(browser, { tag: 'w3ui' });
  const out = { staged: { B: info.B, D: info.D, E: info.E, allied: info.allied, war: info.war, promised: info.promised, seek: info.seek } };
  const settleShot = async (name, ms = 900) => {
    await g.page.waitForTimeout(ms);
    return snap(g, name);
  };
  const leafText = () => g.page.evaluate(() => (document.querySelector('.rulers-panel .rw-leaf')?.innerText ?? '').slice(0, 900));
  try {
    await keepHome(g, info, 'w3ui');
    const ally = (info.allied ?? [])[0] ?? info.B;
    // 1. An allied house's Diplomacy leaf.
    await g.page.evaluate((id) => window.__rulersOpen?.(id, 'diplomacy'), ally);
    out.allyLeaf = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-deals'), undefined, 20000);
    await settleShot('w3-diplomacy-ally');
    out.allyText = await leafText();
    // 2. The match form on that house: a soul each side, the box ticked.
    await g.page.evaluate((id) => window.__rulersDiplomacy?.({ form: 'match', tid: id }), ally);
    out.matchForm = await waitUntil(g.page, () => document.querySelectorAll('.rulers-panel .rw-form .rw-soul').length > 0
      || !!document.querySelector('.rulers-panel .rw-form .lw-quiet'), undefined, 20000);
    await g.page.click('.rulers-panel .rw-form [data-act="form-ours"]:not([disabled])').catch(() => {});
    await g.page.waitForTimeout(500);
    await g.page.click('.rulers-panel .rw-form [data-act="form-theirs"]:not([disabled])').catch(() => {});
    await g.page.waitForTimeout(500);
    await g.page.click('.rulers-panel .rw-form input[data-box="matrilineal"]').catch(() => {});
    await waitUntil(g.page, () => /The odds/.test(document.querySelector('.rulers-panel .rw-odds')?.textContent ?? ''), undefined, 10000);
    await settleShot('w3-match-form');
    out.matchText = await leafText();
    // 3. With no house: the picker (from the instrument row's door).
    await g.page.evaluate(() => window.__rulersDiplomacy?.({ form: 'match' }));
    out.picker = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-houses'), undefined, 20000);
    await settleShot('w3-match-picker');
    // 4. The lord's own alliances, with their doors.
    await g.page.evaluate((id) => window.__rulersOpen?.(id, 'diplomacy'), info.mine);
    await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-pact, .rulers-panel .rw-doors'), undefined, 20000);
    await g.page.evaluate(() => document.querySelector('.rulers-panel .rw-pact')?.scrollIntoView({ block: 'center' }));
    await settleShot('w3-own-alliances');
    // 5. The call form, as the war card opens it (the war chosen).
    await g.page.evaluate((war) => window.__rulersDiplomacy?.({ form: 'call', war }), info.war);
    out.callForm = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-form-call .rw-seal'), undefined, 20000);
    await settleShot('w3-call-form');
    out.callText = await leafText();
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    // 6. The war card: its ally, the call riding, "Call an ally".
    try {
      const ov = await api('GET', '/api/war/overview');
      out.overview = { wars: (ov.wars ?? []).map((w) => w.id), my: (ov.my_wars ?? []).map((w) => [w.war_id, !!w.view, w.ally ?? false]) };
    } catch (err) {
      out.overview = String(err);
    }
    await g.page.click('.hud-group[data-tab="military"]').catch(() => {});
    await waitUntil(g.page, () => !!document.querySelector('.military-panel [data-tab="wars"]'), undefined, 20000);
    await g.page.click('.military-panel [data-act="tab"][data-tab="wars"]').catch(() => {});
    out.warCard = await waitUntil(g.page, () => !!document.querySelector('.military-panel .mil-allies'), undefined, 20000);
    await g.page.evaluate(() => document.querySelector('.military-panel .mil-allies')?.scrollIntoView({ block: 'center' }));
    await settleShot('w3-war-card');
    out.warText = await g.page.evaluate(() => (document.querySelector('.military-panel .mil-allies')?.closest('.economy-card, .ew-card')?.innerText ?? '').slice(0, 900));
    // "Call an ally…" from the card opens the one call form, the war chosen.
    out.callChip = await g.page.evaluate(() => {
      const b = document.querySelector('.military-panel [data-act="call-ally"]');
      return b ? { disabled: b.disabled, title: b.title } : null;
    });
    if (out.callChip && !out.callChip.disabled) {
      await g.page.click('.military-panel [data-act="call-ally"]').catch(() => {});
      out.warToCall = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-form-call .rw-seal'), undefined, 20000);
      await g.page.click('.rulers-panel .rw-form-call [data-act="form-ally"]:not([disabled])').catch(() => {});
      await settleShot('w3-war-to-call');
      // Seal it (armed: twice), and the answer is written beside the form.
      await g.page.click('.rulers-panel .rw-form-call [data-act="form-seal"]').catch(() => {});
      await g.page.waitForTimeout(300);
      await g.page.click('.rulers-panel .rw-form-call [data-act="form-seal"]').catch(() => {});
      out.callSealed = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .lw-note'), undefined, 20000);
      out.callNote = await g.page.evaluate(() => document.querySelector('.rulers-panel .lw-note')?.textContent ?? null);
      await settleShot('w3-call-sealed');
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(500);
      // The card again: the call rides.
      await g.page.click('.military-panel :is(.tp-close, .lw-close)').catch(() => {});
      await g.page.waitForTimeout(400);
      await g.page.click('.hud-group[data-tab="military"]').catch(() => {});
      await waitUntil(g.page, () => !!document.querySelector('.military-panel [data-tab="wars"]'), undefined, 20000);
      await g.page.click('.military-panel [data-act="tab"][data-tab="wars"]').catch(() => {});
      out.callRides = await waitUntil(g.page, () => !!document.querySelector('.military-panel .mil-call-pend'), undefined, 20000);
      await g.page.evaluate(() => document.querySelector('.military-panel .mil-allies')?.scrollIntoView({ block: 'center' }));
      await settleShot('w3-war-card-call-rides');
    }
    await g.page.click('.military-panel :is(.tp-close, .lw-close)').catch(() => {});
    await g.page.waitForTimeout(500);
    // 7. The Letters window's instrument rows (the panel's own fixture door).
    const lettersBook = { threads: [], pending: [], on_the_road: [] };
    await g.page.evaluate((f) => window.__lettersFixture?.(f, { compose: true }), lettersBook);
    await waitUntil(g.page, () => !!document.querySelector('.letter-panel .lw-ctabs [data-tab="instrument"]'), undefined, 15000);
    await g.page.click('.letter-panel .lw-ctabs [data-tab="instrument"]').catch(() => {});
    out.instruments = await waitUntil(g.page, () => !!document.querySelector('.letter-panel .lw-inst[data-inst-act="rulers"]'), undefined, 20000);
    await settleShot('w3-instrument-rows');
    // ...and the first row opens the leaf on his own realm, asking which house.
    await g.page.click('.letter-panel .lw-inst[data-inst-act="rulers"][data-form="match"]').catch(() => {});
    out.rowOpens = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-form-match'), undefined, 20000);
    await settleShot('w3-instrument-to-form');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(500);
    // 8. The dossier: a promised child (Seek a match left the dossier 2026-10-19).
    for (const [cid, name, sel] of [[info.promised, 'w3-dossier-promised', '.dossier-promise']]) {
      if (!cid) continue;
      await g.page.evaluate((id) => window.__sovereign.dossier(id), cid);
      out[name] = await waitUntil(g.page, (s) => !!document.querySelector(s), sel, 15000);
      await g.page.evaluate((s) => document.querySelector(s)?.scrollIntoView({ block: 'center' }), sel);
      await settleShot(name, 1200);
      out[`${name}-text`] = await g.page.evaluate(() => (document.querySelector('.dossier-match')?.innerText ?? '').slice(0, 300));
      await g.page.keyboard.press('Escape');
      await g.page.waitForTimeout(500);
    }
    // 9. The talk: E's ruler in the hall, a word said, the Matters drawer.
    if (info.rE) {
      out.talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), info.rE);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel .dlg-input'), undefined, 20000);
      await g.page.waitForTimeout(1500);
      await g.page.fill('.dialogue-panel .dlg-input', 'Well met, my lord.').catch(() => {});
      await g.page.keyboard.press('Enter').catch(() => {});
      out.matters = await waitUntil(g.page, () => {
        const b = document.querySelector('.dialogue-panel .dlg-tab-matters');
        return !!b && b.style.display !== 'none';
      }, undefined, 60000);
      await g.page.click('.dialogue-panel .dlg-tab-matters').catch(() => {});
      // crime-flow G: the book docks the page; Statecraft is among the talk's asks on it
      out.statecraftGroup = await waitUntil(g.page, () => !!document.querySelector('.pmw-asks .dlg-statecraft'), undefined, 10000);
      await settleShot('w3-talk-statecraft', 1200);
      out.drawerText = await g.page.evaluate(() => (document.querySelector('.pmw-asks')?.innerText ?? '').slice(0, 400));
      // The form from the talk: face to face, sealed at once.
      await g.page.click('.pmw-asks .dlg-statecraft .dlg-tile').catch(() => {});
      out.talkForm = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-form .rw-via'), undefined, 20000);
      await g.page.click('.rulers-panel .rw-form [data-act="form-ours"]:not([disabled])').catch(() => {});
      await g.page.waitForTimeout(500);
      await g.page.click('.rulers-panel .rw-form [data-act="form-theirs"]:not([disabled])').catch(() => {});
      await settleShot('w3-talk-form', 1500);
    }
  } finally {
    results.stateLogs.w3ui = out;
    log(`[w3ui] ${JSON.stringify(out).slice(0, 2400)}`);
    await g.context.close();
  }
}

// ---------------------------------------------------------------------------
// --intro: photograph the new-game chronicle (the slideshow), slow then fast
// ---------------------------------------------------------------------------

const INTRO_NEXT = '.intro-nav button:last-child';
const countBuilds = (from, to) =>
  consoleLines.slice(from, to).filter((l) => /\[interior\] .*: \d+ rooms over \d+ floor/.test(l));

/** Idle: no goto in flight, veil gone, scene drawn, and it STAYS so for 0.7 s (a slide's switch starts
 *  after SWITCH_SETTLE_MS and an async room peek: a shorter window reads the gap before it as idle).
 *  Resolves with the ms until the idle stretch began (null: gave up). */
async function introIdle(page, timeout = 90000) {
  const t0 = Date.now();
  let ok = 0;
  let since = 0;
  while (Date.now() - t0 < timeout) {
    const idle = await page.evaluate(() => {
      const v = document.querySelector('.veil');
      const veilGone = !v || getComputedStyle(v).display === 'none' || parseFloat(getComputedStyle(v).opacity) < 0.01;
      const s = window.__sovereign?.scene?.();
      return window.__lb.inflight === 0 && veilGone && (!s || (s.isReady() && s.textures.every((t) => t.isReady())));
    });
    if (idle && !ok) since = Date.now();
    ok = idle ? ok + 1 : 0;
    if (ok >= 8) return since - t0;
    await page.waitForTimeout(80);
  }
  return null;
}

const introHeading = (page) => page.evaluate(() => document.querySelector('.intro-heading')?.textContent ?? '');

/** Next once; a click that only finished the typewriter is repeated. */
async function introNext(page, before) {
  await page.click(INTRO_NEXT);
  await page.waitForTimeout(120);
  if ((await introHeading(page)) === before) await page.click(INTRO_NEXT);
}

async function introFinal(g, name) {
  await waitUntil(g.page, () => window.__sovereign?.ready === true, undefined, 120000);
  const idleMs = await introIdle(g.page);
  await g.page.waitForTimeout(2500);
  const png = path.join(job.outDir, `${name}.png`);
  await g.page.screenshot({ path: png });
  const hud = await api('GET', '/api/player/hud').catch((e) => ({ error: String(e) }));
  const tier = await g.page.evaluate(() => window.__sovereign.tier());
  return { png, idleMs, tier, location: hud?.location ?? hud };
}

async function runIntro(browser) {
  const out = { slow: {}, fast: {}, errors: [] };
  // ---- slow walk: every slide, screenshot once idle ----
  let g = await openGame(browser, { intro: true, tag: 'slow' });
  const from = consoleLines.length;
  const slides = [];
  for (let i = 0; i < 40; i++) {
    const heading = await introHeading(g.page);
    const idleMs = await introIdle(g.page);
    await g.page.waitForTimeout(1500); // the typewriter and the dossier settle (not counted)
    const png = path.join(job.outDir, `intro_${String(i + 1).padStart(2, '0')}.png`);
    await g.page.screenshot({ path: png });
    const tier = await g.page.evaluate(() => window.__sovereign.tier());
    slides.push({ n: i + 1, heading, tier, idleMs, png });
    log(`intro ${i + 1}: ${heading} [${tier}] idle in ${idleMs} ms`);
    const label = await g.page.textContent(INTRO_NEXT);
    if (label.includes('Enter the Realm')) break;
    await introNext(g.page, heading);
  }
  const apiIntro = await api('GET', '/api/player/intro').catch(() => null);
  (apiIntro?.slides ?? []).forEach((s, i) => { if (slides[i]) Object.assign(slides[i], { char_id: s.char_id ?? null, key: s.key ?? null }); });
  await g.page.click(INTRO_NEXT); // Enter the Realm
  const slideBuilds = countBuilds(from).length; // the slides alone (the Enter click's own keep build is not in yet)
  out.slow = { slides, slideBuilds, final: await introFinal(g, 'intro_final_slow') };
  out.slow.builds = countBuilds(from).length; // with the build that wakes the lord in his keep
  out.slow.buildLines = countBuilds(from);
  await g.context.close();
  // ---- fast pass: Next every 150 ms, one Back mid-way, Escape in the keep ----
  g = await openGame(browser, { intro: true, tag: 'fast' });
  const from2 = consoleLines.length;
  const n = slides.length;
  const clicks = [];
  for (let i = 0; i < n - 2; i++) {
    if (i === Math.floor(n / 2)) { await g.page.click('.intro-nav button:first-child'); clicks.push('back'); }
    else { await g.page.click(INTRO_NEXT); clicks.push('next'); }
    await g.page.waitForTimeout(150);
  }
  const atEsc = await introHeading(g.page);
  await g.page.keyboard.press('Escape');
  await g.page.waitForTimeout(2000);
  const escapeClosed = (await g.page.locator('.intro-frame').count()) === 0;
  const diag = await g.page.evaluate(() => ({ focus: document.activeElement?.className ?? null, ready: window.__sovereign?.ready, menuOpen: document.body.classList.contains('menu-open') }));
  log(`Escape closed the chronicle: ${escapeClosed} ${JSON.stringify(diag)}`);
  if (!escapeClosed) await g.page.click('.intro-skip'); // the Skip button, so the final state can still be shot
  out.fast = { clicks: clicks.length, escapedAt: atEsc, escapeClosed, diag, final: await introFinal(g, 'intro_final_fast') };
  const fastBuilds = countBuilds(from2);
  out.fast.builds = fastBuilds.length;
  out.fast.buildLines = fastBuilds;
  await g.context.close();
  out.errors = consoleLines.filter((l) => /\[(error|pageerror)\]|Destroyed texture|postProcessManager/.test(l));
  fs.writeFileSync(path.join(job.outDir, 'intro.json'), JSON.stringify(out, null, 2));
  results.shots.push(...slides.map((s) => ({ name: path.basename(s.png, '.png'), png: s.png })));
}

// ---------------------------------------------------------------------------
// THE DEEDS BOOK REVIEW SET (11-26): one cast, from plans/deeds-window-fable's
// mockup (P = people, D = deeds), through the Deeds window's fixture door, at
// 1x / 1.5x / 2x. Names: <scene>_<scale>.png. Payloads are the bench's own;
// the HUD bar, Before You (cases routed in) and the hearing's rising use the
// real windows.
// ---------------------------------------------------------------------------

function deedsBookCast() {
  const LORD = 'ch_lord';
  const people = {
    you: { cid: LORD, name: 'You', group: 'you', groups: ['you'] },
    godwin: { cid: 'ch_godwin', name: 'Godwin', who: 'the steward’s man · talked of', group: 'household', groups: ['household'] },
    osric: { cid: 'ch_osric', name: 'Osric Fenn', who: 'councillor · of ill repute', group: 'council', groups: ['council'] },
    hawise: { cid: 'ch_hawise', name: 'Hawise', who: 'a widow’s daughter · of ill repute', group: 'household', groups: ['household'] },
    aldric: { cid: 'ch_aldric', name: 'Aldric', who: 'a knight · of ill repute', group: 'household', groups: ['household'] },
    griffith: { cid: 'ch_griffith', name: 'Griffith', who: 'steward, your father', group: 'household', groups: ['household', 'council'] },
    edith: { cid: 'ch_edith', name: 'Edith', group: 'household', groups: ['household'] },
    isabel: { cid: 'ch_isabel', name: 'Isabel Marsh', who: 'a miller’s wife', group: 'beyond', groups: ['beyond'] },
    matilda: { cid: 'ch_matilda', name: 'Matilda', who: 'Aldric’s wife', group: 'beyond', groups: ['beyond'] },
    emma: { cid: 'ch_emma', name: 'Emma Ashby', group: 'household', groups: ['household'] },
    halla: { cid: 'ch_halla', name: 'Halla', group: 'household', groups: ['household'] },
    roger: { cid: 'ch_roger', name: 'Sir Roger', group: 'council', groups: ['council'] },
  };
  const std = (looked, charged, end, label) => ({ looked, charged, end, label });
  // key: [id, kind, kind_label, family, tier, severity, head, text, date, year, place, group, via, belief, learned_min, standing, case_id, case_state, did, suffered, said, names]
  const D = {
    purse: { id: 'd_purse', kind: 'theft', kind_label: 'Theft', family: 'coin', tier: 1, severity: 3, head: 'Godwin took coin from Edith’s purse',
      text: 'Godwin took coin from Edith’s purse in the Great Hall', date: '14 March 1067', year: 1067, place: 'the Great Hall', group: 'wrongs',
      via: 'told', belief: 'believed', learned_min: 5000, standing: std(0, 1, '', 'Charged by Edith, to be read out at your moot'),
      case_id: 'case_purse', case_state: 'accused', did: ['godwin'], suffered: ['edith'], names: ['Godwin', 'Edith'], status: 'pressed', status_label: 'Before your moot' },
    ewer: { id: 'd_ewer', kind: 'theft', kind_label: 'Theft', family: 'coin', tier: 1, severity: 3, head: 'Someone took the silver ewer',
      text: 'Someone took the silver ewer from the high table', date: '24 February 1067', year: 1067, place: 'the high table', group: 'wrongs',
      via: 'told', belief: 'heard', learned_min: 800, standing: std(1, 0, '', 'Under inquiry; Sir Roger reports in about three days'),
      case_id: 'case_ewer', case_state: 'inquiry', did: [], suffered: [], names: [] },
    chest: { id: 'd_chest', kind: 'shortfall', kind_label: 'Shortfall', family: 'coin', tier: 2, severity: 4, head: '£1 14s is missing from the chest',
      text: '£1 14s is missing from the chest at the count', date: '30 December 1066', year: 1066, place: 'the treasury', group: 'wrongs',
      via: 'pieced', belief: 'believed', learned_min: 300, standing: std(1, 0, '', 'Under inquiry before your council'),
      case_id: 'case_chest', case_state: 'inquiry', did: [], suffered: [], said: ['griffith'], names: ['Griffith'] },
    lover: { id: 'd_lover', kind: 'adultery', kind_label: 'Adultery', family: 'bed', tier: 2, severity: 4, head: 'Hawise keeps a lover though wed',
      text: 'Hawise keeps Aldric as a lover though she is wed', date: 'since 1063', year: 1063, place: null, group: 'wrongs',
      via: 'told', belief: 'believed', learned_min: 200, standing: null, did: ['hawise', 'aldric'], suffered: [], names: ['Hawise', 'Aldric'] },
    mill: { id: 'd_mill', kind: 'assault', kind_label: 'Assault', family: 'blood', tier: 2, severity: 4, head: 'Osric Fenn struck the miller’s boy',
      text: 'Osric Fenn struck the miller’s boy at the mill', date: '2 February 1067', year: 1067, place: 'the mill', group: 'wrongs',
      via: 'saw', belief: 'certain', learned_min: 900, standing: null, did: ['osric'], suffered: [], names: ['Osric Fenn'] },
    reeve: { id: 'd_reeve', kind: 'assault', kind_label: 'Assault', family: 'blood', tier: 2, severity: 4, head: 'You struck the reeve’s son',
      text: 'You struck the reeve’s son in the yard', date: '8 January 1067', year: 1067, place: 'the yard', group: 'wrongs',
      via: 'did', belief: 'certain', learned_min: 100, standing: null, did: ['you'], suffered: [], names: ['You'] },
    quarrel: { id: 'd_quarrel', kind: 'quarrel', kind_label: 'Quarrel', family: 'blood', tier: 0, severity: 0, head: 'Godwin quarrelled with Osric Fenn',
      text: 'Godwin quarrelled with Osric Fenn in the hall', date: '3 March 1067', year: 1067, place: 'the hall', group: 'wrongs',
      via: 'saw', belief: 'certain', learned_min: 5200, standing: null, did: ['godwin', 'osric'], suffered: [], names: ['Godwin', 'Osric Fenn'] },
    wed: { id: 'd_wed', kind: 'wedding', kind_label: 'A wedding', family: 'life', tier: 1, severity: 0, head: 'Aldric wed Matilda',
      text: 'Aldric wed Matilda at Hollin chapel', date: '12 June 1066', year: 1066, place: 'Hollin chapel', group: 'realm',
      via: 'saw', belief: 'certain', learned_min: 50, standing: null, did: ['aldric', 'matilda'], suffered: [], names: ['Aldric', 'Matilda'] },
    roof: { id: 'd_roof', kind: 'kindness', kind_label: 'Kindness', family: 'grace', tier: 1, severity: 0, head: 'Isabel Marsh mended the chapel roof',
      text: 'Isabel Marsh mended the chapel roof at her own cost', date: '9 January 1067', year: 1067, place: 'the chapel', group: 'realm',
      via: 'told', belief: 'believed', learned_min: 120, standing: null, did: ['isabel'], suffered: [], names: ['Isabel Marsh'] },
  };
  return { LORD, people, D };
}

function deedsBookPayloads(cast, { disbelieve = [] } = {}) {
  const { people, D } = cast;
  const deeds = Object.entries(D).map(([k, d]) => ({ ...d, key: k, belief: disbelieve.includes(k) ? 'disbelieved' : d.belief }));
  const rowOf = (d, part) => {
    const r = { id: d.id, kind: d.kind, kind_label: d.kind_label, year: d.year, date: d.date, place: d.place, text: d.text,
      status: d.status ?? '', status_label: d.status_label ?? '', names: d.names, head: d.head, family: d.family, tier: d.tier,
      severity: d.severity, via: d.via, belief: d.belief, learned_min: d.learned_min, standing: d.standing,
      can_mark: !['did', 'saw', 'saw_unknown', 'confessed', 'worldgen'].includes(d.via) };
    if (d.case_id) { r.case_id = d.case_id; r.case_state = d.case_state; }
    if (part) r.part = part;
    return r;
  };
  const groupsOf = (list, partOf) => ['wrongs', 'life', 'realm'].map((key) => ({ key,
    label: { wrongs: 'Wrongs and grievances', life: 'Your own life', realm: 'The household and realm' }[key],
    rows: list.filter((d) => d.group === key).map((d) => rowOf(d, partOf ? partOf(d) : undefined)) }));
  const view = { about: null, total: deeds.length, yours_seen: [], awaiting: [], groups: groupsOf(deeds) };
  // the People leaf: one bar per deed they are the shown doer of, gravest first; a disbelieved deed adds no weight
  const plist = Object.entries(people).map(([k, p]) => {
    const mine = deeds.filter((d) => d.did.includes(k)).sort((a, b) => b.tier - a.tier);
    const touch = deeds.filter((d) => d.did.includes(k) || (d.suffered ?? []).includes(k) || (d.said ?? []).includes(k));
    return { cid: p.cid, name: p.name, who: p.who, has_face: false, group: p.group, groups: p.groups,
      bars: mine.map((d) => ({ deed_id: d.id, family: d.family, tier: d.tier })), bars_more: 0,
      weight: mine.filter((d) => d.belief !== 'disbelieved').reduce((n, d) => n + d.severity, 0),
      in_hand: mine.some((d) => d.case_id), deeds: touch.length,
      deed_ids: touch.map((d) => d.id), newest_min: touch.reduce((n, d) => Math.max(n, d.learned_min ?? 0), 0) };
  });
  const you = plist.filter((p) => p.group === 'you');
  const rest = plist.filter((p) => p.group !== 'you').sort((a, b) => b.weight - a.weight);
  const peoplePayload = { people: [...you, ...rest] };
  const cases = deeds.filter((d) => d.case_id).map((d) => ({ case_id: d.case_id, label: d.head, state: d.case_state }));
  const aboutOf = (k, infamy) => {
    const p = people[k];
    const part = (d) => (d.did.includes(k) ? 'did' : (d.suffered ?? []).includes(k) ? 'suffered' : (d.said ?? []).includes(k) ? 'said_of' : 'knows');
    const list = deeds.filter((d) => part(d) !== 'knows' || d.names.includes(p.name));
    return { about: { cid: p.cid, name: p.name, infamy_word: infamy ?? null }, total: list.length, yours_seen: [], awaiting: [],
      groups: groupsOf(list, part) };
  };
  return { deeds, view, peoplePayload, cases, aboutOf };
}

function deedsBookSheet(cast, key, over = {}) {
  const { people, D, LORD } = cast;
  const d = D[key];
  const party = (k, role) => ({ cid: people[k].cid === LORD ? null : people[k].cid, name: people[k].name, role_label: role, is_you: k === 'you' });
  const base = { id: d.id, kind: d.kind, kind_label: d.kind_label, group: d.group, year: d.year, date: d.date,
    place: d.place ? { id: 'l_' + d.id, name: d.place } : null, text: d.text, own_words: null, parties: [], witnesses: [], facts: [],
    status: d.status ?? '', status_label: d.status_label ?? '', how_you_know: '', learned_date: null, your_memory: null,
    reactions: [], awaiting: [], can_cry: false, belief: d.belief, belief_words: '', told_by: '', can_look_into: false, looking_into: false,
    knowers: [], severity: d.severity, learned_min: d.learned_min, via: d.via, standing: d.standing, head: d.head, family: d.family, tier: d.tier,
    can_mark: !['did', 'saw', 'saw_unknown', 'confessed', 'worldgen'].includes(d.via) };
  if (d.case_id) { base.case_id = d.case_id; base.case_state = d.case_state; }
  return { ...base, ...over };
}

function deedsBookFiles(cast) {
  const { people } = cast;
  const sus = (k, known = true) => ({ cid: people[k].cid, name: people[k].name, known });
  const mk = (id, state, label, o = {}) => ({ ok: true,
    case: { id, state, label, standing: '', accused_name: '', accuser_name: '' }, deed: { text: label, when: '' },
    items: [], lacking: [], leads: [], choices: [], board: { tags: {}, links: [], marks: {} }, suspects: [], ...o });
  return {
    case_purse: mk('case_purse', 'accused', 'Godwin took coin from Edith’s purse', {
      case: { id: 'case_purse', state: 'accused', label: 'Godwin took coin from Edith’s purse', standing: 'charged', accused_name: 'Godwin', accuser_name: 'Edith' },
      items: [{ kind: 'testimony', key: 't1', by: people.emma.cid, by_name: 'Emma Ashby', day: 70, claim: { kind: 'saw', refs_named: { doer: 'Godwin' } } },
        // S1: a line his officer reported, with the officer's own judgement of the witness
        { kind: 'testimony', key: 't2', by: people.halla.cid, by_name: 'Halla', day: 71, told_by: people.roger.cid, told_by_name: 'Sir Roger',
          officer_belief: 'disbelieved', claim: { kind: 'saw', refs_named: { doer: 'Godwin' } } }],
      board: { tags: { t1: 'b' }, links: [], marks: { [people.godwin.cid]: 's' } }, suspects: [sus('godwin')] }),
    case_ewer: mk('case_ewer', 'inquiry', 'Someone took the silver ewer', {
      items: [
        { kind: 'testimony', key: 't1', by: 'ch_groom', by_name: 'A groom', day: 57, claim: { kind: 'told', refs_named: { source: 'another groom' } } },
        { kind: 'testimony', key: 't2', by: people.isabel.cid, by_name: 'Isabel Marsh', day: 58, told_by: people.roger.cid, told_by_name: 'Sir Roger', officer_belief: 'heard', claim: { kind: 'saw_unknown', refs_named: { descriptor: 'a figure in a green cloak by the high table' } } },
        { kind: 'finding', key: 'f1', by: people.roger.cid, by_name: 'Sir Roger', day: 59, claim: { kind: 'record', refs_named: { record: 'the buttery roll lists the ewer as lent' } } },
      ],
      lacking: [{ key: 'doer', words: 'No one has said who took it.' }],
      leads: [{ kind: 'inquiry', officer_name: 'Sir Roger', due_words: 'in about three days' }],
      board: { tags: {}, links: [], marks: { [people.godwin.cid]: 's' } },
      suspects: [sus('godwin'), sus('halla')],
      proof: { first_hand: 0, hearsay: 2, records: 1 } }),
    case_chest: mk('case_chest', 'inquiry', '£1 14s is missing from the chest', {
      lacking: [{ key: 'keys', words: 'Who could open the chest.' }],
      leads: [{ kind: 'inquiry', officer_name: 'Sir Roger', due_words: 'before your council' }], suspects: [sus('griffith')] }),
  };
}

async function stateDeedsBook(browser, info) {
  const out = {};
  const cast = deedsBookCast();
  const P = deedsBookPayloads(cast);
  const Pdis = deedsBookPayloads(cast, { disbelieve: ['lover'] });
  const files = deedsBookFiles(cast);
  const { people, LORD } = cast;
  const sh = (key, over) => deedsBookSheet(cast, key, over);
  const sheets = {
    purse: sh('purse', { parties: [
        { cid: people.godwin.cid, name: 'Godwin', role_label: 'Named as the doer', is_you: false },
        { cid: people.edith.cid, name: 'Edith', role_label: 'Wronged', is_you: false }],
      how_you_know: 'You were told', learned_date: '15 March 1067', told_by: 'Emma Ashby', belief_words: 'You believe her',
      your_memory: { summary: 'Emma came to you after Mass, low-voiced, and would not sit.', narrative: null },
      reactions: [
        { cid: people.edith.cid, name: 'Edith', words: 'condemns it and would see him punished', role_label: 'Wronged', how: 'They said as much to you', of_deed: 'condemns', of_doer: 'punish' },
        { cid: people.halla.cid, name: 'Halla', words: 'would shield him', role_label: 'A maid', how: 'You saw how she took it', of_deed: '', of_doer: 'shield' }],
      knowers: [{ cid: people.emma.cid, name: 'Emma Ashby' }, { cid: people.halla.cid, name: 'Halla', told_by_you: true },
        { cid: 'ch_k1', name: 'Wulfric' }, { cid: 'ch_k2', name: 'Agnes' }, { cid: 'ch_k3', name: 'Tom' }],
      can_cry: true, can_look_into: true, can_withdraw: true, accuse: null, officer_name: 'Chancellor Aldric', due_day: 389503 }),
    ewer: sh('ewer', { parties: [], how_you_know: 'You were told', learned_date: '26 February 1067', told_by: 'a groom',
      belief_words: 'You have not made up your mind', your_memory: { summary: 'The groom had it at second hand and would not name his teller.', narrative: null },
      can_cry: true, officer_name: 'Sir Roger', due_day: 389503,
      knowers: [{ cid: people.isabel.cid, name: 'Isabel Marsh' }] }),
    mill: sh('mill', { parties: [{ cid: people.osric.cid, name: 'Osric Fenn', role_label: 'Did it', is_you: false },
        { cid: null, name: 'The miller’s boy', role_label: 'Wronged', is_you: false }],
      how_you_know: 'You saw it', learned_date: '2 February 1067', your_memory: { summary: 'One blow, open-handed, over a spilled sack.', narrative: null },
      can_cry: true, accuse: { doer_id: people.osric.cid, doer: 'Osric Fenn', matter: 'assault', pressable: true }, can_withdraw: false }),
    lover: sh('lover', { parties: [{ cid: people.hawise.cid, name: 'Hawise', role_label: 'Did it', is_you: false },
        { cid: people.aldric.cid, name: 'Aldric', role_label: 'Her lover', is_you: false }],
      how_you_know: 'You were told', learned_date: '4 May 1066', told_by: 'Hawise herself', belief_words: 'You do not believe it',
      your_memory: { summary: 'She said it plainly, and asked nothing of you.', narrative: null }, can_look_into: true }),
  };
  const gave = {};
  const T = 389500;
  const SCALES = [['1x', 1, 1920, 1080], ['1.5x', 1.5, 1920, 1080], ['2x', 2, 2560, 1440]];
  const WIDE_ONLY = new Set(['1x', '1.5x', '2x']);
  const main = new Set(['1x', '1.5x', '2x']);
  const fix = (page, args) => page.evaluate(({ v, s, p, c, x }) => {
    window.__deedsFixture(v, s, { herald: { cid: "ch_wilfred", name: "Wilfred the herald", free: true, why: "" }, candidates: [], busy: false, cry: null, places: [{ id: "p_seat", name: "Stagcross", kind: "a castle", seat: true }], wage: 25 }, p, c, x);
  }, args);
  const settle = async (g, ms = 700) => { await g.page.waitForTimeout(ms); };
  const leaf = async (g, l) => { await g.page.click(`.deeds-panel [data-act="leaf"][data-leaf="${l}"]`).catch(() => {}); await g.page.mouse.move(3, 3); await settle(g, 500); };
  const rightBottom = (g) => g.page.evaluate(() => { for (const e of document.querySelectorAll(".deeds-panel *")) { const r = e.getBoundingClientRect(); if (r.left > 820 * (parseFloat(document.getElementById("ui")?.style.zoom) || 1) && e.scrollHeight > e.clientHeight + 20 && /auto|scroll/.test(getComputedStyle(e).overflowY)) e.scrollTop = 99999; } });
  const closeDeeds = async (g) => {
    await g.page.click('.deeds-panel .lw-close').catch(() => {}); await settle(g, 400);
  };
  const scroll0 = (g) => g.page.evaluate(() => { for (const e of document.querySelectorAll('.deeds-panel .fw-scroll, .deeds-panel .dw-body, .deeds-panel .fw-right')) e.scrollTop = 0; });
  const withX = (ex) => ({ files, ...ex });
  for (const [scale, ui, w, h] of SCALES) {
    if (process.env.LB_DEEDS_COURT_ONLY === '1' && scale === '1.5x') continue;
    const tag = `db${scale}`;
    const save = [job.width, job.height];
    job.width = w; job.height = h;
    const g = await openGame(browser, { settings: { ...job.settings, uiScale: ui }, tag });
    [job.width, job.height] = save;
    await keepHome(g, info, tag);
    const shot = async (scene) => { await snap(g, `${scene}_${scale}`); };
    const eff = await g.page.evaluate(() => document.getElementById('ui')?.style.zoom ?? '');
    log(`[${tag}] viewport ${w}x${h} ui zoom ${eff}`);
    out[`zoom_${scale}`] = eff;
    await g.page.evaluate((lord) => { try { window.localStorage.setItem('sovereign.deeds.seen:' + lord, '1000'); } catch { /* none */ } }, LORD);
    const call = async (v, s, x = withX({}), c = P.cases) => { await fix(g.page, { v, s, p: P.peoplePayload, c, x }); await settle(g); };
    // 0. P9: THE MOOT BUTTON'S VIEW - the old Moot Roll in the book: In hand unfolded, the sitting's
    //    line, a court tag a row (a chancellor's case, a grievance against him, his oath tally), a
    //    roll-only case with its Withdraw and one whose withdrawal rides; then Dooms spoken unfolded.
    //    LB_DEEDS_COURT_ONLY=1 draws only these (1x and 2x) for a short rerun.
    if (scale !== '1.5x') {
      const J = (id, state, line, o = {}) => ({ id, state, crime: '', word: '', line, doom_line: '', day: 0, court: 'moot', ...o });
      const roll = {
        moot: { next_day: T + 3, days_away: 3, day_name: 'Thursday', hour: 9, judge_id: LORD, judge_name: 'You', judge_is_player: true, heard_per_sitting: 3,
          line: 'Your moot sits on Thursday, in three days, at the third hour; you judge.' },
        shire: { days_away: 12, line: 'The shire court sits in twelve days.' },
        mine: J('case_mine', 'bound_over', 'you, for the felling of the abbey’s oaks', { court_line: 'Bound over to your liege’s court; you must find oath-helpers to clear you.', oaths_sworn: 2, oaths_needed: 5 }),
        against: [J('case_griev', 'grievance', 'you, for the beating of Tom the under-butler', { kind: 'grievance', court_line: 'Witnessed, and no one has pressed it.' })],
        heard: [J('case_purse', 'accused', 'Godwin, for the theft from Edith’s purse', { docket_line: 'To be heard before you: a theft of some weight.' })],
        read: [
          J('case_hen', 'accused', 'Wat Cotter, for a stolen hen', { docket_line: 'To be read out; the Chancellor gives doom.', chancellor: true, chancellor_name: 'Chancellor Aldric' }),
          J('case_fence', 'accused', 'Hugh Reed, for a broken fence', { docket_line: 'To be read out; the Chancellor gives doom.', pressed_by_you: true, can_withdraw: true }),
        ],
        church: [J('case_feast', 'accused', 'Alfred the smith, for working on a feast day', { court: 'church', court_line: 'Before the court of the faith, at the minster.' })],
        bound: [J('case_road', 'bound_over', 'Roger Thorne, for a blow struck on the king’s road', { court: 'shire', court_line: 'Bound over to the shire court.',
          pressed_by_you: true, can_withdraw: true, riding: { kind: 'withdraw', to_name: 'Chancellor Aldric' } }),
          // a known case (In hand's list) with no deed in the book, his to withdraw: Withdraw beside its row
          J('case_mill', 'bound_over', 'Osric Fenn, for the blow struck at the mill', { court: 'shire', court_line: 'Bound over to the shire court.',
            pressed_by_you: true, can_withdraw: true })],
        settled: [
          J('case_ewe', 'settled', 'Edwin Hale, for a stolen ewe', { doom_line: 'fined two shillings, paid to the shepherd' }),
          J('case_barn', 'moot', 'someone, for the fire at the tithe barn'),
          J('case_purse', 'settled', 'Godwin, for the theft from Edith’s purse', { doom_line: 'drawn as its deed, never here' }),
        ],
      };
      // the known cases with case_mill added (no deed row): the cases against him still drawn first
      const courtCases = [...P.cases, { case_id: 'case_mill', label: 'the blow struck at the mill', state: 'bound_over' }];
      await call(P.view, null, withX({ roll, court: true }), courtCases);
      await leaf(g, 'people');
      await g.page.evaluate(() => { const h = document.querySelector('.deeds-panel .dw-handlist'); if (h) h.scrollTop = 0; });
      out[`court_${scale}`] = await g.page.evaluate(() => (document.querySelector('.deeds-panel .dw-hand')?.innerText ?? '').slice(0, 900));
      await shot('book_court');
      if (scale === '1x') {
        // M with nothing before the court: the heading and its one quiet line, never an empty band
        const none = { moot: null, shire: null, mine: null, against: [], heard: [], read: [], church: [], bound: [], settled: [] };
        await call(P.view, null, withX({ roll: none, court: true }), []);
        out[`court_empty_${scale}`] = await g.page.evaluate(() => (document.querySelector('.deeds-panel .dw-hand')?.innerText ?? '').slice(0, 300));
        await shot('book_court_empty');
      }
      if (scale === '1x') {
        await call(P.view, null, withX({ roll, dooms: true }));
        await leaf(g, 'deeds');
        await g.page.evaluate(() => document.querySelector('.deeds-panel .dw-dooms')?.scrollIntoView({ block: 'center' }));
        await settle(g, 300);
        out[`dooms_${scale}`] = await g.page.evaluate(() => (document.querySelector('.deeds-panel .dw-dooms')?.innerText ?? '').slice(0, 500));
        await shot('book_dooms');
      }
    }
    if (process.env.LB_DEEDS_COURT_ONLY === '1') { await g.context.close(); continue; }
    // 1. People leaf
    await call(P.view, null);
    await leaf(g, 'people');
    await shot('book_people');
    // 1b. In hand folded by its heading (remembered: unfolded again after)
    await g.page.click('.deeds-panel [data-act="hand-fold"]').catch(() => {}); await g.page.mouse.move(3, 3); await settle(g, 400);
    await shot('book_people_handfolded');
    await g.page.click('.deeds-panel [data-act="hand-fold"]').catch(() => {}); await settle(g, 300);
    // 2. Deeds leaf with In hand
    await call(P.view, null);
    await leaf(g, 'deeds');
    await shot('book_deeds');
    // 3. Godwin's theft
    await call(P.view, sheets.purse);
    await leaf(g, 'deeds');
    await shot('book_deed_theft');
    await rightBottom(g); await settle(g, 400);
    await shot('book_deed_theft_scrolled');
    await g.page.evaluate(() => { const b = document.querySelector('.deeds-panel .dw-right, .deeds-panel .fw-right, .deeds-panel .dw-body'); });
    // 4. the silver ewer with its case, then the charge chip once
    await call(P.view, sheets.ewer);
    await leaf(g, 'deeds');
    await shot('book_deed_ewer');
    const chip = await g.page.evaluate(() => {
      const b = document.querySelector('.deeds-panel [data-act="charge"]');
      if (!b) return false;
      b.scrollIntoView({ block: 'center' });
      return b.textContent;
    });
    out[`chargeChip_${scale}`] = chip;
    await settle(g, 400);
    await shot('book_deed_ewer_chip');
    await g.page.click('.deeds-panel [data-act="charge"]').catch(() => {});
    await settle(g, 500);
    await g.page.evaluate(() => document.querySelector('.deeds-panel [data-act="charge"]')?.scrollIntoView({ block: 'center' }));
    await settle(g, 300);
    out[`chargeArmed_${scale}`] = await g.page.evaluate(() => (document.querySelector('.deeds-panel .srch-osaid')?.textContent ?? '') + ' | ' + (document.querySelector('.deeds-panel [data-act="charge"]')?.textContent ?? ''));
    await shot('book_deed_ewer_armed');
    // 5. Godwin's file; 6. the lord's own
    await call(P.view, null, withX({ about: P.aboutOf('godwin', 'of ill repute'), person: people.godwin.cid }));
    await shot('book_person_godwin');
    await call(P.view, null, withX({ about: P.aboutOf('you'), person: LORD }));
    await shot('book_person_you');
    // 7. a disbelieved deed
    await call(Pdis.view, sh('lover', { ...sheets.lover, belief: 'disbelieved' }), withX({}));
    await leaf(g, 'deeds');
    await shot('book_disbelieved');
    if (scale === '1.5x') { await g.context.close(); continue; }
    // 8. Osric's assault with the court door
    await call(P.view, sheets.mill);
    await leaf(g, 'deeds');
    out[`accuseChip_${scale}`] = await g.page.evaluate(() => [...document.querySelectorAll('.deeds-panel button')].map((b) => b.textContent?.trim()).filter((t) => /court|accuse|lay/i.test(t ?? '')));
    await shot('book_osric_accuse');
    // 8b. ORDERS TRAVEL: the press sealed to his chancellor, on the road (the row's seal, the
    //     page's line, the act shut); then a looking-into that did not land (rubric, offered again)
    //     TWO orders about one deed ride at once (a charge and a cry): both lines, both acts shut
    const ride = { kind: 'accuse', to_name: 'Chancellor Aldric' };
    const rides = [ride, { kind: 'cry', to_name: 'Wat the herald' }];
    const Vride = { ...P.view, groups: P.view.groups.map((gr) => ({ ...gr, rows: gr.rows.map((r) => (r.id === 'd_mill' ? { ...r, riding: ride, ridings: rides } : r)) })) };
    await call(Vride, { ...sheets.mill, riding: ride, ridings: rides, accuse: { ...sheets.mill.accuse, pressable: false } });
    await leaf(g, 'deeds');
    await shot('book_order_riding');
    const miss = { kind: 'look_into', to_name: 'Sir Roger', reason: 'The officer no longer holds the seat.' };
    await call(P.view, { ...sheets.lover, order_failed: miss, orders_failed: [miss] });
    await leaf(g, 'deeds');
    await shot('book_order_failed');
    await closeDeeds(g);
    // 9. the bottom bar with Before You and its due-soon badge
    await g.page.evaluate(() => {
      try { window.localStorage.removeItem('sovereign.matters.dismissed'); } catch { /* none */ }
      window.dispatchEvent(new CustomEvent('sovereign:matters', { detail: { count: 4, due_soon: 3, top_line: 'the missing silver ewer' } }));
    });
    await settle(g, 700);
    out[`badge_${scale}`] = await g.page.evaluate(() => document.querySelector('.hud-tab-badge')?.textContent ?? '');
    await shot('hud_bar');
    // 10. Before You (key B): the docket and the cases he knows routed in, with In hand
    const M = (o) => ({ about: [], title_id: 't', raised_day: T - 3, due_day: 0, cost_of_ignoring: '', stakes: [], verbs: [], motion: null, tabled: false, ...o });
    const V = (id, label, enabled = true, why_not = '') => ({ id, label, enabled, why_not });
    const docket = { ok: true, today: T, notes: [], aims: [], council: { next_day: T + 2, day_name: 'Wednesday', days_away: 2, seated: true }, agenda: [],
      matters: [
        M({ id: 'fiscal:t:loan_due:abbey', kind: 'loan_due', source: 'finance', glyph: 'coin', source_label: 'The Treasury', line: 'the abbey’s loan, falling due', due_day: T + 6,
          lede: 'The abbey of St Ives lent you £12 at Lady Day; the second instalment of £4 6s falls due on Monday.', verbs: [V('decree', 'Decree'), V('table', 'Put to the council'), V('defer', 'Not now')] }),
        M({ id: 'inst:i1', kind: 'match_offer', source: 'statecraft', glyph: 'seal', source_label: 'A letter from Leofric of Dunmoor', line: 'an offer to match your daughter Edith with Leofric’s heir', due_day: T + 5,
          lede: 'Leofric of Dunmoor writes in his own hand.', verbs: [V('answer', 'Answer'), V('defer', 'Not now')] }),
      ] };
    const rMatters = (u) => u.pathname === '/api/matters';
    const rCases = (u) => u.pathname === '/api/cases/known';
    const hMatters = (route) => route.fulfill({ json: docket });
    const hCases = (route) => route.fulfill({ json: { ok: true, cases: P.cases } });
    await g.page.route(rMatters, hMatters);
    await g.page.route(rCases, hCases);
    await g.page.keyboard.press('b');
    out[`beforeYou_${scale}`] = await waitUntil(g.page, () => {
      const p = document.querySelector('.matters-panel');
      return !!p && getComputedStyle(p).display !== 'none' && !!p.querySelector('.mw-inhand');
    }, undefined, 25000);
    await settle(g, 900);
    out[`beforeYouText_${scale}`] = await g.page.evaluate(() => (document.querySelector('.matters-panel')?.innerText ?? '').slice(0, 700));
    await shot('before_you');
    await g.page.keyboard.press('Escape'); await settle(g, 400);
    await g.page.unroute(rMatters, hMatters);
    await g.page.unroute(rCases, hCases);
    // 11. the moot hearing's result page
    out[`hearingHook_${scale}`] = await g.page.evaluate(() => {
      if (!window.__hearingFixture) return false;
      window.__hearingFixture({
        dooms: [
          { case_id: 'case_purse', label: 'the theft from Edith’s purse', accused_name: 'Godwin', doom: 'fine', doom_label: 'fined twelve pence and bidden restore the coin' },
          { case_id: 'case_mill', label: 'the blow struck at the mill', accused_name: 'Osric Fenn', doom: 'amends', doom_label: 'to pay the miller’s boy five shillings' },
          { case_id: 'case_ewer', label: 'the silver ewer', accused_name: '', doom: 'dismissed', doom_label: 'put by, no one being named' }],
        attended_names: ['Chancellor Aldric', 'Sir Roger', 'Edith', 'Godwin', 'Emma Ashby', 'Halla', 'Osric Fenn', 'Isabel Marsh', 'Griffith', 'the reeve', 'the miller', 'Agnes the cook', 'Wulfric', 'Tom the under-butler']
          .map((n, i) => ({ cid: 'ch_a' + i, name: n })),
      });
      return true;
    });
    await settle(g, 800);
    await shot('hearing_risen');
    await g.page.evaluate(() => document.querySelector('.mhw-panel [data-act="close"]')?.click());
    await settle(g, 400);
    // 11b. S2: a dossier's On record block (the real dossier, four record lines added)
    const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
    if (target) {
      const rDos = (u) => /^\/api\/character\/[^/]+\/dossier$/.test(u.pathname);
      const hDos = async (route) => {
        const res = await route.fetch(); const j = await res.json();
        j.public_record = [
          { deed_id: 'd1', line: 'Doomed for theft at your moot, 1067: a fine.', minute: 4 },
          { deed_id: 'd2', line: 'Doomed for assault at your moot, 1067: to pay amends of five shillings.', minute: 3 },
          { deed_id: 'd3', line: 'Doomed for slander at your moot, 1066: put in the stocks a day.', minute: 2 },
          { deed_id: 'd4', line: 'Doomed for poaching at your moot, 1066: a fine.', minute: 1 }];
        await route.fulfill({ response: res, json: j });
      };
      await g.page.route(rDos, hDos);
      await g.page.evaluate((id) => window.__sovereign.dossier(id), target.id);
      out[`record_${scale}`] = await waitUntil(g.page, () => !!document.querySelector('.char-card .dossier-record'), undefined, 15000).catch(() => false);
      await settle(g, 900);
      await shot('dossier_record');
      await g.page.keyboard.press('Escape'); await settle(g, 400);
      await g.page.unroute(rDos, hDos);
    }
    // 12. the Matters page docked beside a talk (the parley's Asks drawer, as parley-deeds draws it)
    if (target) {
      await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000).catch(() => {});
      await settle(g, 2000);
      await g.quiet(800, 15000);
      await g.page.evaluate((cid) => {
        const d = window.__sovereign.dialogue();
        d.setTellable([{ deed_id: 'bench_d1', text: 'Godwin took coin from Edith’s purse in the Great Hall.', doers: [cid], matter: 'a theft', fresh: 1, belief: 'believed', told_by: 'Emma Ashby', via: 'told' },
          { deed_id: 'bench_d2', text: 'Osric Fenn struck the miller’s boy at the mill.', doers: [], matter: 'an assault', fresh: 1, belief: 'certain', told_by: '', via: 'saw' },
          { deed_id: 'bench_d3', text: 'Hawise lay with Aldric in the orchard.', doers: [], matter: 'adultery', fresh: 1, belief: 'heard', told_by: 'Halla', via: 'told' }]);
        d.setAccusable([{ deed_id: 'bench_d1', doer_id: cid, doer: 'Godwin', text: 'Godwin took coin from Edith’s purse.', matter: 'a theft', pressable: true }]);
      }, target.id);
      await settle(g, 300);
      await g.page.evaluate((cid) => window.__sovereign.dialogue().openAsks?.(cid), target.id);
      await settle(g, 1200);
      out[`docked_${scale}`] = await g.page.evaluate(() => !!document.querySelector('.pmw-panel') && getComputedStyle(document.querySelector('.pmw-panel')).display !== 'none');
      await shot('docked_matters');
    } else out[`docked_${scale}`] = 'nobody in the hall to talk to';
    await g.context.close();
  }
  fs.writeFileSync(path.join(job.outDir, 'deeds_book.json'), JSON.stringify(out, null, 2));
  log(`[deeds_book] ${JSON.stringify(out).slice(0, 2500)}`);
}

async function runStates(browser) {
  const sr = job.stateRun;
  const want = new Set(sr.states);
  log(`state run: ${sr.staging} (${sr.states.join(', ')})`);
  if (sr.script) {
    // --script FILE.mjs: a module exporting run(ctx) drives the staged world (ui_shots.mjs).
    const mod = await import(pathToFileURL(sr.script).href);
    await mod.run({ browser, openGame, snap, api, waitUntil, keepHome, gotoTier, job, results, consoleLines, info: sr.info, log, sleep });
    return;
  }
  if (sr.staging === 'muster') await stateMuster(browser, sr.info);
  else if (sr.staging === 'home') {
    if (want.has('wait-turning')) await stateWaitTurning(browser, sr.info);
    if (want.has('atlas-route') || want.has('county-card')) await stateHomeMaps(browser, want);
  } else if (sr.staging === 'keep') {
    if (want.has('deeds_book')) await stateDeedsBook(browser, sr.info);
    if ([...want].some((w) => w !== 'deeds_book')) await stateKeep(browser, sr.info, want);
  }
  else if (sr.staging === 'deeds') await stateDeeds(browser, sr.info, want);
  else if (sr.staging === 'mootmorn') await stateMootMorning(browser, sr.info);
  else if (sr.staging === 'riding') await stateRiding(browser, sr.info);
  else if (sr.staging === 'halt') await stateHalt(browser, sr.info, want);
  else if (sr.staging === 'w3ui') await stateW3ui(browser, sr.info);
  else throw new Error(`unknown staging ${sr.staging}`);
}

// ---------------------------------------------------------------------------

async function main() {
  fs.mkdirSync(job.outDir, { recursive: true });
  const server = await startVite();
  // The real GPU through ANGLE D3D11, and WebGPU exposed: headless Chromium
  // then finds a hardware adapter on a localhost page (engine 'auto' takes
  // it, as the game does; 'webgl2' forces ?gl=1). It must be the FULL
  // Chromium build (channel 'chromium', new headless): the headless shell
  // ships no dxil.dll, so its WebGPU requestDevice() fails and the page
  // falls back to WebGL2. --swiftshader is software WebGL2 in the shell.
  const browser = job.swiftshader
    ? await chromium.launch({ headless: true })
    : await chromium.launch({
      headless: true,
      channel: 'chromium',
      args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist', '--enable-unsafe-webgpu'],
    });
  try {
    if (job.introRun) {
      try {
        await runIntro(browser);
      } catch (err) {
        console.error(`[look-bench] FAILED intro: ${err?.stack ?? err}`);
        results.errors.push(`intro: ${err?.stack ?? err}`);
      }
      return results.errors.length === 0 ? 0 : 1;
    }
    if (job.stateRun) {
      try {
        await runStates(browser);
      } catch (err) {
        const msg = `${job.stateRun.staging}: ${err?.stack ?? err}`;
        console.error(`[look-bench] FAILED ${msg}`);
        results.errors.push(msg);
      }
      return results.errors.length === 0 ? 0 : 1;
    }
    const { page, quiet, hideUi } = await openGame(browser);
    // A pose with `showUi: true` (a hover shot, a key) lifts the hiding for itself.
    const setUiHidden = async (hidden) => {
      if (hideUi) await hideUi.evaluate((el, hidden) => { el.disabled = !hidden; }, hidden);
    };
    const evalSrc = job.evalFile ? fs.readFileSync(job.evalFile, 'utf8') : null;

    for (const sc of job.scenes) {
      const sceneOut = { key: sc.key, tier: sc.tier, id: sc.id ?? null, poses: [] };
      try {
        let stood = null;
        if (sc.standAt && job.presence) {
          stood = await teleport(sc.standAt);
          log(`${sc.key}: stand at ${sc.standAt} -> ${JSON.stringify(stood)}`);
          // Company for the lord (--camp-party): the souls placed in the same
          // room, so the room's own placement (stations, postures) seats them.
          for (const cid of sc.party ?? []) {
            try {
              const r = await fetch(`${job.backendUrl}/api/dev/place/${encodeURIComponent(cid)}/` +
                encodeURIComponent(sc.standAt));
              log(`${sc.key}: place ${cid} -> ${r.status}`);
            } catch (err) {
              log(`${sc.key}: place ${cid} failed: ${err}`);
            }
          }
        }
        const tl = Date.now();
        // buildMs: the old scene's disposal (SceneManager.switchTo, after its 180 ms
        // fade-out) to the new scene appearing (tier.create done, first frame
        // warmed), polled at 4 ms; the fades are not in it.
        const buildMs = await page.evaluate(async ({ tier, id }) => {
          const sov = window.__sovereign;
          const old = sov.scene();
          const t0 = performance.now();
          let tDisp = null, tNew = null;
          const iv = setInterval(() => {
            const cur = sov.scene();
            if (tDisp === null && (!old || old.isDisposed || cur !== old)) tDisp = performance.now();
            if (tNew === null && cur && cur !== old) tNew = performance.now();
          }, 4);
          await sov.goto(tier, id ? { id } : {});
          clearInterval(iv);
          return tNew === null ? null : Math.round(tNew - (tDisp ?? t0 + 180));
        }, { tier: sc.tier, id: sc.id ?? null });
        // SceneManager.goto resolves once the new tier has been created, has
        // drawn its first frame behind the veil and the veil has faded (a
        // fixed ~500 ms of fades): the first paint a look change is held to.
        const gotoMs = Date.now() - tl;
        const ready = await settle(page, quiet, job.settleMs);
        const loadMs = Date.now() - tl;
        const tierNow = await page.evaluate(() => window.__sovereign.tier());
        const presence = await page.evaluate(
          () => !!window.__sovereign.scene()?.getMeshByName('wisp:player:core'),
        );
        log(`${sc.key}: ${sc.tier} ${sc.id ?? ''} first frame in ${gotoMs} ms (goto), ready +${ready.readyMs} ms, loaded in ${loadMs} ms ` +
          `(ready=${ready.sceneReady}, quiet=${ready.netQuiet}, presence=${presence})`);
        if (job.dress) {
          // scene.metadata.atmos (render/atmosphere.ts installAtmosphere):
          // a latched dress is a cut, it outranks the clock.
          await page.evaluate((d) => window.__sovereign.scene()?.metadata?.atmos?.dress(d), job.dress);
          await page.waitForTimeout(600);
        }
        sceneOut.stood = stood;
        sceneOut.presence = presence;
        if (sc.tier === 'road') {
          // The column must be IN the scene (RoadTier builds it only while the
          // journey is riding): count the riders and say where they stand.
          sceneOut.riders = await wispReport(page);
          log(`${sc.key}: ${sceneOut.riders.length} wisps on the road; lead at ` +
            `${JSON.stringify(sceneOut.riders[0]?.core ?? null)}`);
          if (!sceneOut.riders.length) {
            throw new Error(`${sc.key}: the road scene holds no riders (is the journey riding?)`);
          }
        }
        if (ZF?.static) {
          try {
            results.zstatic.push(await zfightStatic(page, { outDir: job.outDir, key: sc.key, cfg: ZF, log }));
          } catch (err) {
            log(`  zstatic ${sc.key} failed: ${err?.message ?? err}`);
          }
        }
        if (sc.party?.length || sc.dumpRoom) {
          // The roster the client placed them from: activity, posture, pose.
          try {
            const room = await (await fetch(`${job.backendUrl}/api/room`)).json();
            fs.writeFileSync(path.join(job.outDir, `${sc.key}__room.json`), JSON.stringify(room, null, 2));
          } catch (err) {
            log(`${sc.key}: /api/room unreadable: ${err}`);
          }
        }

        // (the walls capsule's mode as last set here; null: not yet this scene)
        let wallModeSet = null;
        for (const recipe of sc.poses) {
          // An interior pose may name the storey on show first ('roof', or a
          // z_level): the tier's own floor-chip path (scene.metadata.floorView).
          if (recipe.floor !== undefined && recipe.floor !== null) {
            const ok = await page.evaluate((k) => {
              const fv = window.__sovereign.scene()?.metadata?.floorView;
              if (typeof fv !== 'function') return false;
              fv(String(k));
              return true;
            }, recipe.floor);
            if (!ok) throw new Error(`${sc.key}/${recipe.name}: the tier has no floorView hook`);
            await page.waitForTimeout(900);
          }
          if (recipe.keys?.length) {
            // Keys the tier reads off its own keyboard observable (an
            // interior's PageUp/PageDown floors and roof view), pressed
            // before the camera is set so the shot's numbers include them.
            await page.evaluate((keys) => {
              const s = window.__sovereign.scene();
              for (const key of keys) {
                s.onKeyboardObservable.notifyObservers({ type: 1, event: new KeyboardEvent('keydown', { key }) });
              }
            }, recipe.keys);
            await page.waitForTimeout(400);
          }
          {
            // The walls capsule per pose (`wallMode`: 'cutaway' | 'up' |
            // 'down'), through the tier's own hook (scene.metadata.wallMode,
            // the capsule's click path); a pose naming none is 'cutaway', so
            // a mode one pose chose (and the settings saved) never leaks on.
            const want = recipe.wallMode ?? 'cutaway';
            if (want !== wallModeSet) {
              const ok = await page.evaluate((m) => {
                const wm = window.__sovereign.scene()?.metadata?.wallMode;
                if (typeof wm !== 'function') return false;
                wm(m);
                return true;
              }, want);
              if (!ok && recipe.wallMode) throw new Error(`${sc.key}/${recipe.name}: the tier has no wallMode hook`);
              if (ok) await page.waitForTimeout(600);
              wallModeSet = ok ? want : wallModeSet;
            }
          }
          const pose = await resolvePose(page, recipe);
          if (pose.targetLevel !== undefined && pose.targetLevel !== null) {
            // A keep pose aimed at a room: its storey's floor height, read
            // off the tier (scene.metadata.floorLevels.y), plus the lift.
            const y = await page.evaluate(
              (z) => window.__sovereign.scene()?.metadata?.floorLevels?.y?.[String(z)],
              pose.targetLevel,
            );
            pose.target = [pose.target[0], (typeof y === 'number' ? y : 0) + (pose.targetLift ?? 1.1), pose.target[2]];
          }
          const applied = await applyPose(page, pose);
          if (!applied.ok) throw new Error(`${sc.key}/${pose.name}: ${applied.why}`);
          await page.waitForTimeout(job.poseSettleMs);
          await quiet(600, 10000);
          const camera = await readCamera(page, pose);
          const stats = await perfSample(page);
          // Where every body stands, and how tall it reads (a seated or
          // lying figure is shorter): the seating is checked in numbers too.
          const wisps = (sc.party?.length || sc.dumpRoom) ? await page.evaluate(() => {
            const s = window.__sovereign.scene();
            return s.meshes
              .filter((m) => /^wisp:(live:.*|player):core$/.test(m.name) && m.isEnabled())
              .map((m) => {
                const p = m.getAbsolutePosition();
                return { name: m.name, core: [p.x, p.y, p.z].map((v) => Math.round(v * 100) / 100) };
              });
          }) : undefined;
          const base = `${sc.key}__${pose.name}`;
          const png = path.join(job.outDir, `${base}.png`);
          if (pose.before) {
            // A pose may set the stage first (a clock hour, a map mode): its
            // `before` is page JS, awaited, and the light gets time to ease.
            await page.evaluate(`(async () => { ${pose.before} })()`);
            await page.waitForTimeout(2500);
          }
          const hover = await resolveHover(page, pose);
          if (pose.showUi) await setUiHidden(false);
          if (hover) {
            // Two moves: the first arms the tier's throttle, the second lands.
            await page.mouse.move(hover.screen[0] - 3, hover.screen[1] - 3);
            await page.waitForTimeout(120);
            await page.mouse.move(hover.screen[0], hover.screen[1]);
            await page.waitForTimeout(600);
            log(`  hover ${hover.what} at (${hover.screen[0].toFixed(0)}, ${hover.screen[1].toFixed(0)})`);
            if (pose.rightClick) {
              // A drag-free right click where the mouse rests: the tier's
              // context menu opens and its text rides the shot's JSON.
              await page.mouse.down({ button: 'right' });
              await page.mouse.up({ button: 'right' });
              await page.waitForTimeout(500);
              hover.menu = await page.evaluate(() => {
                const el = document.querySelector('.ctx-menu');
                if (!el || getComputedStyle(el).display === 'none') return null;
                return el.textContent?.replace(/\s+/g, ' ').trim() ?? null;
              });
              log(`  right-click menu: ${JSON.stringify(hover.menu)}`);
            }
          }
          await page.screenshot({ path: png });
          // LOOK_BENCH_PICK="x,y;x,y": name what is drawn at those pixels,
          // pickable or not — a forensic for "what is that white patch?".
          if (process.env.LOOK_BENCH_PICK) {
            const pts = process.env.LOOK_BENCH_PICK.split(';').map((p) => p.split(',').map(Number));
            const hits = await page.evaluate((pts) => {
              const s = window.__sovereign.scene();
              return pts.map(([x, y]) => {
                const h = s.pick(x, y, (m) => m.isEnabled() && m.isVisible && m.visibility > 0);
                return `${x},${y} -> ${h?.pickedMesh?.name ?? '(nothing)'}`;
              });
            }, pts);
            log(`  ${base} picks: ${hits.join(' | ')}`);
          }
          let evalOut;
          if (evalSrc) {
            try {
              evalOut = await page.evaluate(evalSrc);
            } catch (err) {
              evalOut = { error: String(err?.message ?? err) };
            }
            fs.writeFileSync(path.join(job.outDir, `${base}.eval.json`), JSON.stringify(evalOut, null, 2));
          }
          if (hover) await page.mouse.move(1, 1);
          if (pose.showUi) await setUiHidden(true);
          let zfight = null;
          if (ZF) {
            try {
              zfight = await zfightShot(page, { outDir: job.outDir, base, cfg: ZF, log });
              results.zfight.push(zfight);
            } catch (err) {
              log(`  zfight ${base} failed: ${err?.stack ?? err}`);
            }
          }
          const vramEst = await vramEstimate(page);
          const renderMsAvg = await renderCost(page);
          // A wild host (the Open Country look): every body's feet against the
          // ground under them, and how far the landmark's shell is lifted.
          const wild = await page.evaluate(() => window.__sovereignWild?.report?.() ?? null).catch(() => null);
          if (wild) log(`  wild: ${JSON.stringify(wild).slice(0, 400)}`);
          let picks = null;
          if (job.pickCheck && sc.tier === 'settlement') {
            picks = await pickCheck(page);
            log(`  pick-check ${sc.key}/${pose.name}: ${JSON.stringify(picks)}`);
          }
          const shot = {
            scene: sc.key,
            pose: pose.name,
            label: sc.label,
            tier: sc.tier,
            tierLoaded: tierNow,
            id: sc.id ?? null,
            name: sc.name ?? null,
            presence,
            sceneReady: ready.sceneReady,
            netQuiet: ready.netQuiet,
            readyMs: ready.readyMs,
            gotoMs,
            buildMs,
            ...vramEst,
            loadMs,
            requestedPose: pose,
            camera,
            wisps,
            wild: wild ?? undefined,
            hover,
            stats: { ...stats, renderMsAvg },
            picks,
            zfight: zfight ? { conflictPx: zfight.conflictPx, patches: zfight.patches, patchPx: zfight.patchPx,
              patchPpm: zfight.patchPpm, pairs: zfight.pairs } : undefined,
            gfx: job.gfx,
            engineParam: job.engine,
            viewport: [job.width, job.height],
            png,
          };
          fs.writeFileSync(path.join(job.outDir, `${base}.json`), JSON.stringify(shot, null, 2));
          results.shots.push(shot);
          sceneOut.poses.push(pose);
          log(`  ${base}.png  draw=${stats.drawCalls} tris=${stats.triangles} ` +
            `active=${stats.activeMeshes}/${stats.totalMeshes} verts=${stats.activeVerticesDrawn} ` +
            `tex=${stats.textureVramMB}MB gpu=${stats.gpuVramMB}MB render=${renderMsAvg}ms` +
            `${camera?.converged ? '' : '  (camera NOT converged)'}`);
        }
      } catch (err) {
        const msg = `${sc.key}: ${err?.stack ?? err}`;
        console.error(`[look-bench] FAILED ${msg}`);
        results.errors.push(msg);
      }
      results.scenes.push(sceneOut);
    }
  } finally {
    const clog = job.stateRun ? `console-${job.stateRun.staging}.log`
      : job.logTag ? `console-${job.logTag}.log` : 'console.log';
    fs.writeFileSync(path.join(job.outDir, clog), consoleLines.join('\n'));
    if (ZF && (results.zfight.length || results.zstatic.length)) zfightReport(job.outDir, results.zfight, results.zstatic);
    fs.writeFileSync(job.resultsPath, JSON.stringify(results, null, 2));
    await browser.close().catch(() => undefined);
    await server.close().catch(() => undefined);
  }
  return results.errors.length === 0 ? 0 : 1;
}

main().then(
  (code) => process.exit(code),
  (err) => {
    console.error('[look-bench] fatal:', err?.stack ?? err);
    process.exit(1);
  },
);
