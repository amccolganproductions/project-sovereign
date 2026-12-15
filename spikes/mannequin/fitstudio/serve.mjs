/**
 * serve.mjs — the FIT STUDIO in one command.
 *
 *   node spikes/mannequin/fitstudio/serve.mjs            (or double-click "Fit Studio.cmd")
 *
 * starts the dresser (fitstudio/server.py, the real fit pipeline, on :5193)
 * and the page (vite on :5192, this checkout's game/fitstudio.html), opens
 * the browser, and stops both when this window is closed or Ctrl+C is
 * pressed. Options:
 *
 *   --no-open        do not open the browser
 *   --python <exe>   the Anny venv's python (default:
 *                    <Documents>/sovereign-envs/anny/Scripts/python.exe, or SOVEREIGN_ANNY_PY)
 *
 * Like view/render_all.mjs it runs WITHOUT node_modules in the worktree:
 * vite is imported from the MAIN checkout's game/node_modules by absolute
 * file URL, bare imports are re-resolved as if made from MAIN/game, and the
 * vite cache is private and outside the worktree.
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawn } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SPIKE = path.resolve(HERE, '..');
const WT = path.resolve(HERE, '..', '..', '..');
const WT_GAME = path.join(WT, 'game');
const PAGE_PORT = 5192;
const FIT_PORT = 5193;
const log = (...a) => console.log('[fit-studio]', ...a);

const argv = process.argv.slice(2);
const arg = (name, dflt) => {
  const i = argv.indexOf(name);
  return i >= 0 && i + 1 < argv.length ? argv[i + 1] : dflt;
};

function mainCheckout() {
  if (process.env.SOVEREIGN_MAIN) return process.env.SOVEREIGN_MAIN;
  const common = execFileSync('git', ['-C', WT, 'rev-parse', '--git-common-dir'], { encoding: 'utf8' }).trim();
  return path.dirname(path.resolve(WT, common));
}
const MAIN = mainCheckout();
const MAIN_GAME = path.join(MAIN, 'game');
const NM = path.join(MAIN_GAME, 'node_modules');
const VITE_ENTRY = path.join(NM, 'vite', 'dist', 'node', 'index.js');
const VITE_CACHE = path.join(os.tmpdir(), 'sovereign-fit-studio-vite');
const PY = arg('--python', process.env.SOVEREIGN_ANNY_PY
  ?? path.join(path.dirname(MAIN), 'sovereign-envs', 'anny', 'Scripts', 'python.exe'));

for (const [what, p] of [['vite', VITE_ENTRY], ['the Anny venv python', PY],
  ['the ship bake (run ship/bake_ship.py)', path.join(SPIKE, 'out', 'ship_bake', 'bodies_cache.npz')]]) {
  if (!fs.existsSync(p)) {
    console.error(`[fit-studio] ${what} not found at ${p}`);
    process.exit(2);
  }
}

// ---------------------------------------------------------------------------
// the dresser
// ---------------------------------------------------------------------------
const py = spawn(PY, ['-u', path.join(HERE, 'server.py'), '--port', String(FIT_PORT)], {
  cwd: SPIKE,
  env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUNBUFFERED: '1' },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let pyReady = false;
const onPy = (buf) => {
  for (const line of String(buf).split(/\r?\n/)) {
    if (!line.trim()) continue;
    if (line.includes('[fit] ready')) pyReady = true;
    // the dresser's own lines, and anything that looks like a failure
    if (line.startsWith('[fit]') || /Traceback|Error|error/.test(line) || line.startsWith('  File')) console.log(line);
  }
};
py.stdout.on('data', onPy);
py.stderr.on('data', onPy);
py.on('exit', (code) => {
  if (!stopping) {
    console.error(`[fit-studio] the dresser stopped (exit ${code}). Close this window and start again.`);
    process.exit(1);
  }
});

let stopping = false;
let server = null;
async function stop() {
  if (stopping) return;
  stopping = true;
  try { py.kill(); } catch { /* already gone */ }
  try { await server?.close(); } catch { /* already closed */ }
  process.exit(0);
}
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
process.on('exit', () => { try { py.kill(); } catch { /* gone */ } });

// ---------------------------------------------------------------------------
// the page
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
    name: 'fit-studio:main-node-modules',
    enforce: 'pre',
    async resolveId(id, importer, options) {
      if (!id || id.startsWith('\0') || id.startsWith('.') || id.startsWith('/')) return null;
      if (!deps.has(pkgOf(id))) return null;
      if (importer && isInside(importer.replace(/[?#].*$/, ''), NM)) return null;
      return this.resolve(id, fakeImporter, { ...options, skipSelf: true });
    },
  };
}

const vite = await import(pathToFileURL(VITE_ENTRY).href);
fs.mkdirSync(VITE_CACHE, { recursive: true });
const deps = dependencyNames();
server = await vite.createServer({
  configFile: false,
  root: WT_GAME,
  base: '/',
  cacheDir: VITE_CACHE,
  clearScreen: false,
  logLevel: 'warn',
  plugins: [mainNodeModules(deps)],
  build: { target: 'es2022' },
  server: {
    host: '127.0.0.1',
    port: PAGE_PORT,
    strictPort: true,
    hmr: false,
    watch: null,
    fs: { strict: true, allow: [WT_GAME, NM, VITE_CACHE] },
    // '^/fit/': a plain '/fit' key is a PREFIX and swallowed /fitstudio.html itself
    proxy: { '^/fit/': { target: `http://127.0.0.1:${FIT_PORT}`, changeOrigin: false } },
  },
});
await server.listen();
const URL_ = `http://127.0.0.1:${PAGE_PORT}/fitstudio.html`;
log(`page on ${URL_} (vite ${vite.version}); waiting for the dresser to load the bodies...`);

const t0 = Date.now();
while (!pyReady && Date.now() - t0 < 120000) await new Promise((r) => setTimeout(r, 250));
if (!pyReady) {
  console.error('[fit-studio] the dresser did not come up in two minutes; see the lines above.');
  await stop();
}
log(`ready: ${URL_}`);
log('leave this window open while you work; close it (or press Ctrl+C) to stop.');
if (!argv.includes('--no-open')) {
  spawn('cmd', ['/c', 'start', '', URL_], { detached: true, stdio: 'ignore' }).unref();
}
