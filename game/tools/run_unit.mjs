import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const files = process.argv.slice(2);
if (files.length === 0) { console.error('usage: node game/tools/run_unit.mjs <test.unit.ts> [...]'); process.exit(2); }

const common = execFileSync('git', ['rev-parse', '--git-common-dir'], { cwd: import.meta.dirname, encoding: 'utf8' }).trim();
const mainRoot = path.dirname(path.resolve(import.meta.dirname, common));
const nm = path.join(mainRoot, 'game', 'node_modules');
const { rolldown } = await import(pathToFileURL(path.join(nm, 'rolldown', 'dist', 'index.mjs')).href);

const babylonIdx = JSON.stringify(pathToFileURL(path.join(nm, '@babylonjs/core/index.js')).href);
const babylonShim = `
export * from ${babylonIdx};
export class GPUPicker {
  constructor() { if (globalThis.__mockGpuPickerFactory) return globalThis.__mockGpuPickerFactory(); }
  setPickingList() {}
  async pickAsync() { return null; }
  async multiPickAsync() { return null; }
  dispose() {}
}
`;

const fakeImporter = path.join(mainRoot, 'game', 'package.json');
const unitPlugin = {
  name: 'sovereign-unit-shim',
  resolveId(id, importer, options) {
    if (id.startsWith('node:')) return { id, external: true };
    if (id.includes('?worker') || id.includes('?raw') || id.includes('?url')) return `\0unit:empty`;
    if (id === '@babylonjs/core') return `\0unit:babylon`;
    if (!id.startsWith('.') && !id.startsWith('/') && !id.startsWith('\0') && !path.isAbsolute(id) && (!importer || !importer.startsWith(nm))) {
      return this.resolve(id, fakeImporter, { ...options, skipSelf: true });
    }
    return null;
  },
  load(id) {
    if (id === '\0unit:babylon') return babylonShim;
    if (id === '\0unit:empty') return 'export default {};';
    return null;
  },
};

const banner = 'import.meta.env ??= {}; globalThis.window ??= globalThis; window.addEventListener ??= () => {}; window.removeEventListener ??= () => {}; window.dispatchEvent ??= () => true; globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }; globalThis.document ??= { createElement: () => ({ style: {}, getContext: () => null }), documentElement: { style: { setProperty() {} } }, addEventListener() {}, removeEventListener() {} };';
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'sov-unit-'));
try {
  const outputs = [];
  for (let i = 0; i < files.length; i++) {
    const abs = path.resolve(files[i]);
    const out = path.join(tmp, `test_${i}.mjs`);
    const bundle = await rolldown({ input: abs, plugins: [unitPlugin] });
    await bundle.write({ file: out, format: 'esm', codeSplitting: false, banner });
    await bundle.close();
    outputs.push(out);
  }
  const res = spawnSync(process.execPath, ['--test', ...outputs], { stdio: 'inherit' });
  process.exitCode = res.status ?? 1;
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
