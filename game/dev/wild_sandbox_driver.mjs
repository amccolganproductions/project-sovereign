/**
 * wild_sandbox_driver.mjs — the browser half of game/tools/wild_sandbox.py.
 *
 *   node game/dev/wild_sandbox_driver.mjs <job.json>
 *
 * Serves THIS checkout's game/ with vite (its own port; 5173/5174 belong to
 * the live game and the look bench) on the MAIN checkout's node_modules —
 * imported by absolute path, never linked into a worktree — and drives the
 * full headless Chromium through the Playwright library, exactly as
 * game/tools/look_bench.mjs does (that file runs its own main() on import,
 * so its vite plumbing is repeated here in miniature rather than imported).
 *
 * For each shot (a place at a date, time and snow) it loads
 * /dev/wild-sandbox.html, waits for the scene to be ready, then for each pose
 * sets the camera, lets the frame settle and writes <out>/<shot>__<pose>.png
 * and a .json of the perf numbers.
 */
import fs from 'node:fs';
import path from 'node:path';
import { builtinModules, createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const MAIN_GAME = job.mainGame;
const WT_GAME = job.wtGame;
const NM = path.join(MAIN_GAME, 'node_modules');
const VITE_ENTRY = path.join(NM, 'vite', 'dist', 'node', 'index.js');
const PW_ENTRY = path.join(NM, 'playwright', 'index.mjs');
const log = (...a) => console.log('[wild-sandbox]', ...a);

for (const [what, p] of [['vite', VITE_ENTRY], ['playwright', PW_ENTRY]]) {
  if (!fs.existsSync(p)) {
    console.error(`[wild-sandbox] ${what} not found at ${p} — the MAIN checkout's game/node_modules is required`);
    process.exit(2);
  }
}
const vite = await import(pathToFileURL(VITE_ENTRY).href);
const { chromium } = await import(pathToFileURL(PW_ENTRY).href);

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
      for (const k of ['dependencies', 'devDependencies', 'optionalDependencies']) for (const n of Object.keys(p[k] ?? {})) names.add(n);
    } catch {
      /* none */
    }
  }
  return new Set([...names].filter((n) => fs.existsSync(path.join(NM, n))));
}

function mainNodeModules(deps) {
  const fakeImporter = path.join(MAIN_GAME, 'package.json');
  return {
    name: 'wild-sandbox:main-node-modules',
    enforce: 'pre',
    async resolveId(id, importer, options) {
      if (!id || id.startsWith('\0') || id.startsWith('.') || id.startsWith('/')) return null;
      if (!deps.has(pkgOf(id))) return null;
      if (importer && isInside(importer.replace(/[?#].*$/, ''), NM)) return null;
      return this.resolve(id, fakeImporter, { ...options, skipSelf: true });
    },
  };
}

async function worktreeViteConfig(scratch) {
  const file = ['vite.config.ts', 'vite.config.mts', 'vite.config.js', 'vite.config.mjs'].map((n) => path.join(WT_GAME, n)).find((p) => fs.existsSync(p));
  if (!file) return {};
  const src = fs.readFileSync(file, 'utf8');
  const { code } = await vite.transformWithOxc(src, file, { lang: /\.m?ts$/.test(file) ? 'ts' : 'js' });
  const req = createRequire(path.join(MAIN_GAME, 'package.json'));
  const rewritten = code.replace(/(\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)(['"])([^'"]+)\2/g, (m, pre, q, spec) => {
    if (spec.startsWith('node:') || builtinModules.includes(spec)) return m;
    if (spec.startsWith('.')) return pre + q + pathToFileURL(path.resolve(path.dirname(file), spec)).href + q;
    if (spec === 'vite') return pre + q + pathToFileURL(VITE_ENTRY).href + q;
    return pre + q + pathToFileURL(req.resolve(spec)).href + q;
  });
  const out = path.join(scratch, 'vite.config.worktree.mjs');
  fs.writeFileSync(out, rewritten);
  const mod = await import(`${pathToFileURL(out).href}?t=${Date.now()}`);
  let config = mod.default ?? {};
  if (typeof config === 'function') config = await config({ command: 'serve', mode: 'development', isSsrBuild: false, isPreview: false });
  return config;
}

async function startVite() {
  fs.mkdirSync(job.viteCacheDir, { recursive: true });
  const deps = dependencyNames();
  const user = await worktreeViteConfig(job.viteCacheDir);
  const merged = vite.mergeConfig(user, {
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
  });
  merged.server.watch = null;
  merged.configFile = false;
  const server = await vite.createServer(merged);
  await server.listen();
  log(`vite ${vite.version} serving ${WT_GAME} on :${job.vitePort}`);
  return server;
}

async function main() {
  fs.mkdirSync(job.outDir, { recursive: true });
  const server = await startVite();
  const browser = await chromium.launch({
    headless: true,
    channel: 'chromium',
    args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist', '--enable-unsafe-webgpu'],
  });
  const consoleLines = [];
  const results = [];
  let failures = 0;
  try {
    for (const shot of job.shots) {
      const page = await browser.newPage({ viewport: { width: job.width, height: job.height } });
      page.on('console', (m) => consoleLines.push(`[${shot.name}] ${m.type()}: ${m.text()}`));
      page.on('pageerror', (e) => consoleLines.push(`[${shot.name}] PAGEERROR: ${e.message}`));
      const qs = new URLSearchParams({
        place: shot.place,
        date: shot.date,
        time: shot.time,
        snow: String(shot.snow ?? 0),
        quality: job.quality,
        gfx: job.gfx,
      });
      if (job.engine === 'webgl2') qs.set('gl', '1');
      const url = `http://127.0.0.1:${job.vitePort}/dev/wild-sandbox.html?${qs}`;
      log(`shot ${shot.name}: ${url}`);
      const t0 = Date.now();
      await page.goto(url, { waitUntil: 'load' });
      try {
        await page.waitForFunction(() => window.__wild && (window.__wild.ready || window.__wild.error), undefined, { timeout: 180000, polling: 200 });
      } catch {
        consoleLines.push(`[${shot.name}] TIMEOUT waiting for ready`);
      }
      const err = await page.evaluate(() => window.__wild?.error ?? null);
      if (err) {
        log(`shot ${shot.name} FAILED: ${err}`);
        failures++;
        await page.screenshot({ path: path.join(job.outDir, `${shot.name}__FAILED.png`) });
        await page.close();
        continue;
      }
      const readyMs = Date.now() - t0;
      const poses = shot.poses?.length ? shot.poses : await page.evaluate(() => window.__wild.poses);
      for (const pose of poses) {
        const ok = await page.evaluate((p) => window.__wild.pose(p), pose);
        if (!ok) continue;
        await page.waitForTimeout(job.settleMs);
        const file = path.join(job.outDir, `${shot.name}__${pose}.png`);
        await page.locator('#renderCanvas').screenshot({ path: file });
        const stats = await page.evaluate(() => window.__wild.stats());
        fs.writeFileSync(file.replace(/\.png$/, '.json'), JSON.stringify({ shot, pose, readyMs, stats }, null, 2));
        results.push({ shot: shot.name, pose, file, stats });
        log(`  ${pose}: draw ${stats.drawCalls}, tris ${stats.triangles}, gpu ${stats.gpuVramMB} MB, geom ${stats.geometryMB} MB`);
      }
      await page.close();
    }
  } finally {
    fs.writeFileSync(path.join(job.outDir, 'console.log'), consoleLines.join('\n'));
    fs.writeFileSync(path.join(job.outDir, 'results.json'), JSON.stringify(results, null, 2));
    await browser.close();
    await server.close();
  }
  return failures;
}

const failures = await main();
process.exit(failures ? 1 : 0);
