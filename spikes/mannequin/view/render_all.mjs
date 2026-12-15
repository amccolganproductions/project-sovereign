/**
 * render_all.mjs — the mannequin VIEW lane in one command.
 *
 *   node spikes/mannequin/view/render_all.mjs
 *
 * re-renders EVERY shot from whatever GLBs are in the BAKE lane's out/ folder
 * right now (copied into ./out/glb first — the bake worktree is only read,
 * never written). Run it from anywhere, with the node on PATH. Options:
 *
 *   --bake <dir>        the bake out/ folder (default:
 *                       <main>/.claude/worktrees/mannequin-bake/spikes/mannequin/out)
 *   --only a,b          shot kinds: lineup,hall,close,glide_strip,layers,fabrics,
 *                       ab_ghost,webgpu_check,hall_rig_default,perf (default: all)
 *   --styles A,B,C      which styles (default: A,B,C)
 *   --probe "q1;q2"     look-dev: render these raw query strings (e.g.
 *                       "shot=poses&side=1") to out/probe/<query>.png instead
 *                       (a `name=<file>` in the query names the PNG)
 *   --probe-dir <dir>   where --probe and --film write (default: out/probe)
 *   --anim <dir>        the animation spike's clip folder (default:
 *                       spikes/mannequin/out/anim if it exists): its *.json are
 *                       served at /mq/anim/ for shot=clip and shot=clipplay
 *   --film "q1;q2"      step each query's clock and save every frame:
 *                       film_n=<frames> film_fps=<fps> film_t0=<s> in the query,
 *                       frames to <probe-dir>/<name>/f_0000.png ...
 *   --port <n>          serve on another port than 5191 (or MQ_PORT): its own copy of
 *                       the bake (out/glb_<n>) and vite cache, so two runners do not
 *                       tread on each other
 *   --serve             copy, then keep vite up on :5191 to orbit by hand:
 *                       http://127.0.0.1:5191/mannequinview.html?shot=hall&style=A&free=1
 *
 * Outputs (git-ignored): out/<style>/<shot>.png, out/ab_ghost.png,
 * out/webgpu_check.png, out/shots.json, out/perf.json, out/glb/ (the copy).
 *
 * HOW IT RUNS WITHOUT node_modules. A worktree has none and must never get
 * one (a junction is followed by `git worktree remove`, which has emptied
 * the real directory twice). So, exactly as game/tools/look_bench.mjs does:
 * vite and playwright are imported from the MAIN checkout's
 * game/node_modules by absolute file URL; vite serves THIS checkout's game/
 * from an inline config, with a resolveId plugin that re-resolves every bare
 * import as if it were made from MAIN/game; the vite cacheDir is private and
 * outside the worktree. Port 5191 only. The one listener this script starts
 * is closed on exit.
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WT = path.resolve(HERE, '..', '..', '..');
const WT_GAME = path.join(WT, 'game');
const OUT = path.join(HERE, 'out');
const log = (...a) => console.log('[mq-view]', ...a);

// ---------------------------------------------------------------------------
// arguments
// ---------------------------------------------------------------------------

const argv = process.argv.slice(2);
const arg = (name, dflt) => {
  const i = argv.indexOf(name);
  return i >= 0 && i + 1 < argv.length ? argv[i + 1] : dflt;
};
// --port: a second runner beside another (each has its own copy of the bake and its own vite cache)
const PORT = Number(arg('--port', process.env.MQ_PORT || 5191));
const GLB = path.join(OUT, PORT === 5191 ? 'glb' : `glb_${PORT}`);
const SERVE = argv.includes('--serve');
const PROBE = arg('--probe', null);
const FILM = arg('--film', null);
const ALL_KINDS = ['lineup', 'hall', 'close', 'glide_strip', 'layers', 'fabrics', 'ab_ghost', 'webgpu_check', 'hall_rig_default', 'perf'];
const KINDS = new Set((arg('--only', ALL_KINDS.join(','))).split(',').map((s) => s.trim()).filter(Boolean));
const STYLES = arg('--styles', 'A,B,C').split(',').map((s) => s.trim()).filter(Boolean);

/** The main checkout: the parent of git's common dir. */
function mainCheckout() {
  if (process.env.SOVEREIGN_MAIN) return process.env.SOVEREIGN_MAIN;
  const common = execFileSync('git', ['-C', WT, 'rev-parse', '--git-common-dir'], { encoding: 'utf8' }).trim();
  return path.dirname(path.resolve(WT, common));
}
const MAIN = mainCheckout();
const MAIN_GAME = path.join(MAIN, 'game');
const NM = path.join(MAIN_GAME, 'node_modules');
const BAKE = path.resolve(arg('--bake', path.join(MAIN, '.claude', 'worktrees', 'mannequin-bake', 'spikes', 'mannequin', 'out')));
const ANIM = path.resolve(arg('--anim', path.join(HERE, '..', 'out', 'anim')));
const PROBE_DIR = path.resolve(arg('--probe-dir', path.join(OUT, 'probe')));
const VITE_CACHE = path.join(os.tmpdir(), PORT === 5191 ? 'sovereign-mannequin-view-vite' : `sovereign-mannequin-view-vite-${PORT}`);
const VITE_ENTRY = path.join(NM, 'vite', 'dist', 'node', 'index.js');
const PW_ENTRY = path.join(NM, 'playwright', 'index.mjs');

for (const [what, p] of [['vite', VITE_ENTRY], ['playwright', PW_ENTRY], ['bake out/', BAKE]]) {
  if (!fs.existsSync(p)) {
    console.error(`[mq-view] ${what} not found at ${p}`);
    process.exit(2);
  }
}

// ---------------------------------------------------------------------------
// 1. copy the bake lane's current GLBs and write the manifest the page reads
// ---------------------------------------------------------------------------

/** category -> the station colour the GHOST figure wears (render/station.ts). */
const STATION = {
  lord: 'ruler', lady: 'noble', martial: 'martial', officer: 'officer', clergy: 'clergy',
  commoner_woman: 'commoner', thin_man: 'commoner', child: 'commoner', neutral: 'commoner',
};

/** backend/db/physique.py figure_of(), mirrored: the bundle a ghost is built from. */
function ageBucket(age) {
  if (age < 13) return 'child';
  if (age < 20) return 'youth';
  if (age < 50) return 'adult';
  return 'elder';
}
function figureOf(s) {
  const p = s.physique ?? {};
  const traits = s.physical_traits ?? [];
  return {
    sex: String(s.gender ?? '').toLowerCase().startsWith('f') ? 'f' : 'm',
    age_bucket: ageBucket(s.age ?? 30),
    height_cm: p.height_cm ?? null,
    shape: p.body_shape ?? null,
    shoulders: p.shoulders ?? null,
    waist: p.waist ?? null,
    hips: p.hips ?? null,
    bust: p.bust ?? null,
    body_fat: p.body_fat ?? null,
    complexion: p.complexion ?? null,
    frame: traits.includes('Strong') ? 'strong' : traits.includes('Frail') ? 'frail' : null,
    stature: traits.includes('Giant') ? 'giant' : traits.includes('Dwarf') ? 'dwarf' : null,
  };
}

function copyBake() {
  fs.rmSync(GLB, { recursive: true, force: true });
  fs.mkdirSync(GLB, { recursive: true });
  const files = fs.readdirSync(BAKE).filter((f) => /\.(glb|json)$/i.test(f));
  for (const f of files) fs.copyFileSync(path.join(BAKE, f), path.join(GLB, f));
  const souls = JSON.parse(fs.readFileSync(path.join(GLB, 'souls.json'), 'utf8'));
  const poses = JSON.parse(fs.readFileSync(path.join(GLB, 'poses.json'), 'utf8'));
  const out = [];
  const problems = [];
  for (const s of souls) {
    const dressed = `dressed_${s.cid}.glb`;
    const body = `body_${s.cid}.glb`;
    const glb = fs.existsSync(path.join(GLB, dressed)) ? dressed : fs.existsSync(path.join(GLB, body)) ? body : null;
    if (!glb) {
      problems.push(`${s.cid}: no body_ or dressed_ GLB`);
      continue;
    }
    out.push({
      cid: s.cid,
      category: s.category,
      name: s.name,
      age: s.age,
      gender: s.gender,
      glb,
      dressed: glb.startsWith('dressed_'),
      station: STATION[s.category] ?? 'commoner',
      figure: figureOf(s),
      outfit_sentence: s.outfit_sentence ?? null,
      built: s.built ?? [],
      not_built_yet: s.not_built_yet ?? [],
    });
  }
  // Multi-garment proofs (e.g. a mantle over the kirtle): every proof_*.glb,
  // by the soul it was fitted to — for the `layers` shot.
  const proofs = [];
  for (const f of fs.readdirSync(GLB)) {
    const m = /^proof_([a-z_]+?)_(.+)\.glb$/.exec(f);
    if (!m) continue;
    const soul = out.find((x) => x.cid === m[2]);
    if (soul) proofs.push({ file: f, garment: m[1], cid: m[2], category: soul.category });
  }
  // The animation spike's clips (spikes/mannequin/anim): one JSON per clip.
  let clips = 0;
  if (fs.existsSync(ANIM)) {
    fs.mkdirSync(path.join(GLB, 'anim'), { recursive: true });
    for (const f of fs.readdirSync(ANIM).filter((x) => /\.json$/i.test(x) && !x.startsWith('_'))) {
      fs.copyFileSync(path.join(ANIM, f), path.join(GLB, 'anim', f));
      clips++;
    }
  }
  const manifest = { generated: new Date().toISOString(), bake: BAKE, souls: out, poses, proofs, problems };
  fs.writeFileSync(path.join(GLB, 'manifest.json'), JSON.stringify(manifest, null, 1));
  log(`copied ${files.length} files from ${BAKE}; ${out.length} souls (${out.filter((s) => s.dressed).length} dressed); ${clips} clips from ${ANIM}`);
  for (const p of problems) log('  problem:', p);
  return manifest;
}

// ---------------------------------------------------------------------------
// 2. vite, serving this checkout's game/ on MAIN's node_modules (look_bench's recipe)
// ---------------------------------------------------------------------------

const pkgOf = (id) => (id.startsWith('@') ? id.split('/').slice(0, 2).join('/') : id.split('/')[0]);
const isInside = (p, dir) => {
  const r = path.relative(dir, p);
  return !!r && !r.startsWith('..') && !path.isAbsolute(r);
};

function dependencyNames() {
  const names = new Set();
  for (const pj of [path.join(MAIN_GAME, 'package.json'), path.join(WT_GAME, 'package.json')]) {
    try {
      const p = JSON.parse(fs.readFileSync(pj, 'utf8'));
      for (const k of ['dependencies', 'devDependencies', 'optionalDependencies']) {
        for (const n of Object.keys(p[k] ?? {})) names.add(n);
      }
    } catch {
      /* nothing from a missing package.json */
    }
  }
  return new Set([...names].filter((n) => fs.existsSync(path.join(NM, n))));
}

function mainNodeModules(deps) {
  const fakeImporter = path.join(MAIN_GAME, 'package.json');
  return {
    name: 'mq-view:main-node-modules',
    enforce: 'pre',
    async resolveId(id, importer, options) {
      if (!id || id.startsWith('\0') || id.startsWith('.') || id.startsWith('/')) return null;
      if (!deps.has(pkgOf(id))) return null;
      if (importer && isInside(importer.replace(/[?#].*$/, ''), NM)) return null;
      return this.resolve(id, fakeImporter, { ...options, skipSelf: true });
    },
  };
}

/** /mq/<file> -> out/glb/<file>: the copied GLBs and the manifest. */
function mqAssets() {
  const types = { '.json': 'application/json', '.glb': 'model/gltf-binary' };
  return {
    name: 'mq-view:assets',
    configureServer(server) {
      server.middlewares.use('/mq', (req, res) => {
        const rel = decodeURIComponent((req.url ?? '').split('?')[0]).replace(/^\/+/, '');
        const p = path.join(GLB, rel);
        if (!isInside(p, GLB) || !fs.existsSync(p)) {
          res.statusCode = 404;
          res.end(`not found: ${rel}`);
          return;
        }
        res.setHeader('Content-Type', types[path.extname(p).toLowerCase()] ?? 'application/octet-stream');
        res.setHeader('Cache-Control', 'no-store');
        fs.createReadStream(p).pipe(res);
      });
    },
  };
}

async function startVite(vite) {
  fs.mkdirSync(VITE_CACHE, { recursive: true });
  const deps = dependencyNames();
  const config = {
    configFile: false,
    root: WT_GAME,
    base: '/',
    cacheDir: VITE_CACHE,
    clearScreen: false,
    logLevel: 'warn',
    plugins: [mainNodeModules(deps), mqAssets()],
    build: { target: 'es2022' },
    server: {
      host: '127.0.0.1',
      port: PORT,
      strictPort: true,
      hmr: false,
      watch: null,
      fs: { strict: true, allow: [WT_GAME, NM, VITE_CACHE] },
    },
  };
  const server = await vite.createServer(config);
  await server.listen();
  log(`vite ${vite.version} serving ${WT_GAME} on :${PORT} (${deps.size} packages from ${NM})`);
  return server;
}

// ---------------------------------------------------------------------------
// 3. the shots
// ---------------------------------------------------------------------------

const BASE = `http://127.0.0.1:${PORT}/mannequinview.html`;

function shotList() {
  const list = [];
  if (PROBE) {
    for (const q of PROBE.split(';').map((x) => x.trim()).filter(Boolean)) {
      const query = Object.fromEntries(new URLSearchParams(q));
      const name = query.name ?? q.replace(/[^a-z0-9=_.-]+/gi, '_');
      list.push({ file: path.join('probe', `${name}.png`), abs: path.join(PROBE_DIR, `${name}.png`), style: query.style ?? 'A', engine: query.engine, query });
    }
    return list;
  }
  if (FILM) return list;
  for (const style of STYLES) {
    for (const kind of ['lineup', 'hall', 'close', 'glide_strip', 'layers', 'fabrics']) {
      if (!KINDS.has(kind)) continue;
      const file = kind === 'hall' ? 'hall_game_cam' : kind;
      list.push({ file: path.join(style, `${file}.png`), style, query: { shot: kind, style } });
    }
  }
  if (KINDS.has('hall_rig_default')) {
    list.push({ file: path.join('A', 'hall_rig_default.png'), style: 'A', query: { shot: 'hall', style: 'A', rig: 'default' } });
  }
  if (KINDS.has('ab_ghost')) list.push({ file: 'ab_ghost.png', style: 'ghost', query: { shot: 'hall', style: 'ghost' } });
  if (KINDS.has('webgpu_check')) {
    list.push({ file: 'webgpu_check.png', style: 'A', engine: 'webgpu', query: { shot: 'hall', style: 'A', engine: 'webgpu' } });
    list.push({ file: 'webgpu_check_C.png', style: 'C', engine: 'webgpu', query: { shot: 'hall', style: 'C', engine: 'webgpu' } });
  }
  return list;
}

const qs = (q) => new URLSearchParams(q).toString();

async function openPage(context, query) {
  const page = await context.newPage();
  const consoleLines = [];
  page.on('console', (m) => consoleLines.push(`[${m.type()}] ${m.text()}`));
  page.on('pageerror', (e) => consoleLines.push(`[pageerror] ${e.message}`));
  page.on('response', (r) => {
    if (r.status() >= 400) consoleLines.push(`[http ${r.status()}] ${r.url()}`);
  });
  await page.goto(`${BASE}?${qs(query)}`, { waitUntil: 'load', timeout: 120000 });
  try {
    await page.waitForFunction(() => {
      const w = window;
      return !!w.__mq && (w.__mq.ready === true || !!w.__mq.error);
    }, null, { timeout: 180000, polling: 250 });
  } catch (err) {
    consoleLines.push(`[runner] never ready: ${err.message}`);
  }
  const error = await page.evaluate(() => window.__mq?.error ?? null).catch(() => 'page gone');
  return { page, consoleLines, error };
}

async function renderShots(browser) {
  const shots = [];
  const failures = [];
  for (const s of shotList()) {
    const context = await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: Number(process.env.MQ_DPR || 1) });
    const t0 = Date.now();
    const { page, consoleLines, error } = await openPage(context, s.query);
    const out = s.abs ?? path.join(OUT, s.file);
    fs.mkdirSync(path.dirname(out), { recursive: true });
    let info = null;
    try {
      info = await page.evaluate(() => window.__mq.info());
    } catch (err) {
      consoleLines.push(`[runner] info failed: ${err.message}`);
    }
    await page.screenshot({ path: out });
    const warn = consoleLines.filter((l) => /\[(error|warning|pageerror)\]|\[runner\]/.test(l));
    const rec = {
      file: s.file.replace(/\\/g, '/'),
      path: out,
      style: s.style,
      engine: info?.engine ?? s.engine ?? 'webgl2',
      souls: info?.souls ?? [],
      caption: info?.caption ?? '',
      error: error ?? null,
      warnings: warn.slice(0, 30),
      ms: Date.now() - t0,
    };
    if (info?.extra) rec.extra = info.extra;
    // the viewer's own check of each GLB against CONTRACT.md (mqFigure.ts checkContract)
    const broken = (info?.extra?.contract ?? []).flatMap((c) => c.problems.map((p) => `${c.file}: ${p}`));
    if (broken.length) rec.contract_problems = broken;
    shots.push(rec);
    log(`${rec.file}: ${rec.engine} ${error ? `ERROR ${error}` : 'ok'} (${rec.ms} ms, ${warn.length} warnings, ${(info?.extra?.contract ?? []).length} GLBs checked, ${broken.length} contract problems)`);
    for (const b of broken.slice(0, 12)) log(`  contract: ${b}`);
    if (error) failures.push(`${rec.file}: ${error}`);
    fs.writeFileSync(path.join(OUT, 'logs', `${s.file.replace(/[\\/]/g, '__')}.log`), consoleLines.join('\n'), { flag: 'w' });
    await context.close();
  }
  return { shots, failures };
}

/** --film: one page per query, the clock stepped frame by frame. */
async function renderFilms(browser) {
  const failures = [];
  for (const q of FILM.split(';').map((x) => x.trim()).filter(Boolean)) {
    const query = Object.fromEntries(new URLSearchParams(q));
    const name = query.name ?? q.replace(/[^a-z0-9=_.-]+/gi, '_');
    const n = Number(query.film_n ?? 60);
    const fps = Number(query.film_fps ?? 30);
    const t0 = Number(query.film_t0 ?? 0);
    const dir = path.join(PROBE_DIR, name);
    fs.rmSync(dir, { recursive: true, force: true });
    fs.mkdirSync(dir, { recursive: true });
    const context = await browser.newContext({ viewport: { width: Number(query.film_w ?? 1280), height: Number(query.film_h ?? 720) }, deviceScaleFactor: 1 });
    const { page, error } = await openPage(context, query);
    if (error) failures.push(`${name}: ${error}`);
    else {
      for (let i = 0; i < n; i++) {
        await page.evaluate((t) => window.__mq.setT(t), t0 + i / fps);
        await page.screenshot({ path: path.join(dir, `f_${String(i).padStart(4, '0')}.png`) });
      }
    }
    log(`film ${name}: ${error ? `ERROR ${error}` : `${n} frames at ${fps} fps`} -> ${dir}`);
    await context.close();
  }
  return failures;
}

async function runPerf(browser) {
  const runs = [];
  const cases = [
    ...STYLES.map((style) => ({ style, engine: 'webgl2' })),
    { style: 'A', engine: 'webgpu' },
    { style: 'ghost', engine: 'webgl2' },
  ];
  for (const c of cases) {
    const context = await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: Number(process.env.MQ_DPR || 1) });
    const q = { shot: 'crowd', style: c.style, crowd: '44' };
    if (c.engine === 'webgpu') q.engine = 'webgpu';
    const { page, consoleLines, error } = await openPage(context, q);
    let perf = null;
    try {
      perf = await page.evaluate(() => window.__mq.perf(180));
    } catch (err) {
      consoleLines.push(`[runner] perf failed: ${err.message}`);
    }
    const png = path.join(OUT, 'perf', `crowd_${c.style}_${c.engine}.png`);
    fs.mkdirSync(path.dirname(png), { recursive: true });
    await page.screenshot({ path: png });
    runs.push({ ...c, png, error, perf, warnings: consoleLines.filter((l) => /\[(error|warning|pageerror)\]|\[runner\]/.test(l)).slice(0, 20) });
    log(`perf ${c.style}/${c.engine}: ${perf ? `${perf.drawCalls} draws, ${perf.totalVertices} verts, ${perf.frameMs.cpuRenderMean.toFixed(2)} ms cpu` : `FAILED ${error}`}`);
    await context.close();
  }
  return runs;
}

// ---------------------------------------------------------------------------

async function main() {
  const manifest = copyBake();
  const vite = await import(pathToFileURL(VITE_ENTRY).href);
  const server = await startVite(vite);
  if (SERVE) {
    log(`serving; open ${BASE}?shot=hall&style=A&free=1  (Ctrl+C to stop)`);
    return;
  }
  const { chromium } = await import(pathToFileURL(PW_ENTRY).href);
  // The real GPU through ANGLE D3D11, WebGPU exposed. It must be the FULL
  // Chromium build (channel 'chromium'): the headless shell ships no dxil.dll,
  // so its WebGPU requestDevice() fails and the page falls back to WebGL2.
  const browser = await chromium.launch({
    headless: true,
    channel: 'chromium',
    args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist', '--enable-unsafe-webgpu'],
  });
  fs.mkdirSync(path.join(OUT, 'logs'), { recursive: true });
  let code = 0;
  try {
    const { shots, failures } = await renderShots(browser);
    if (FILM) failures.push(...(await renderFilms(browser)));
    if (shots.length > 0 && !PROBE && !FILM) {
      // Merge with an earlier run's records for shots not re-rendered this time.
      const shotsPath = path.join(OUT, 'shots.json');
      let prev = [];
      try {
        prev = JSON.parse(fs.readFileSync(shotsPath, 'utf8')).shots ?? [];
      } catch {
        /* first run */
      }
      const byFile = new Map(prev.map((s) => [s.file, s]));
      for (const s of shots) byFile.set(s.file, s);
      fs.writeFileSync(shotsPath, JSON.stringify({
        generated: new Date().toISOString(),
        bake: manifest.bake,
        souls: manifest.souls.map((s) => ({ cid: s.cid, category: s.category, name: s.name, glb: s.glb })),
        shots: [...byFile.values()],
      }, null, 1));
    }
    if (KINDS.has('perf') && !PROBE && !FILM) {
      const runs = await runPerf(browser);
      fs.writeFileSync(path.join(OUT, 'perf.json'), JSON.stringify({
        generated: new Date().toISOString(),
        note: 'Headless Chromium on the real GPU (ANGLE D3D11 / WebGPU). Frame times are INDICATIVE only: '
          + 'headless paces rAF and presents off-screen; compare runs against each other, not against a live window.',
        crowd: 44,
        runs,
      }, null, 1));
    }
    if (failures.length) {
      code = 1;
      log('FAILURES:\n  ' + failures.join('\n  '));
    }
  } finally {
    await browser.close();
    await server.close();
  }
  process.exit(code);
}

main().catch((err) => {
  console.error('[mq-view] FAILED', err);
  process.exit(1);
});
