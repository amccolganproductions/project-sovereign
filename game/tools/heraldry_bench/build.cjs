// Heraldry bench, step 1: transpile this checkout's real heraldry module
// (game/src/ui/heraldry) into one browser script:
//   window.Heraldry = { shieldSvg, sealSvg, CHARGES, TINCTURE_RGB }
// TypeScript comes from the MAIN checkout's node_modules (a worktree has none;
// never junction one in). Override with SOVEREIGN_MAIN_NODE_MODULES.
//
// The whole bench, from the checkout root (worktree or main):
//   python game/tools/heraldry_bench/arm_world.py <world.kuzu copy> backend
//   python game/tools/heraldry_bench/export_arms.py <world.kuzu copy> backend game/test/out/heraldry-bench/arms.json
//   node game/tools/heraldry_bench/build.cjs
//   node game/tools/heraldry_bench/assemble.cjs   -> game/test/out/heraldry-bench/heraldry-bench.html
// Always on a COPY of a world: opening Kuzu read-write mutates it.
const fs = require('fs');
const path = require('path');
const NM = process.env.SOVEREIGN_MAIN_NODE_MODULES ||
  'C:/Users/afoot/Documents/Project Sovereign/game/node_modules';
const ts = require(path.join(NM, 'typescript'));
const SRC = path.resolve(__dirname, '../../src/ui/heraldry');
const OUT = path.resolve(__dirname, '../../test/out/heraldry-bench');
fs.mkdirSync(OUT, { recursive: true });
const js = (f) => ts.transpileModule(fs.readFileSync(path.join(SRC, f), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ES2020 },
}).outputText
  .replace(/^import .*$/gm, '')
  .replace(/^export (const|function|let|type|interface)/gm, '$1');
const out = '(function(){\n' + js('charges.ts') + '\n' + js('geom.ts') + '\n' + js('index.ts') +
  '\nwindow.Heraldry = { shieldSvg, sealSvg, chargeSvg, CHARGES, TINCTURE_RGB };\n})();\n';
fs.writeFileSync(path.join(OUT, 'heraldry.js'), out);
console.log('built', path.join(OUT, 'heraldry.js'), out.length, 'bytes');
