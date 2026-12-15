/*
 * PROMOTED WALK (Towns M1, F6) - an offline check of render/promoteWalk.ts: a
 * far figure promoted to a street pawn keeps the rest of her far walk instead
 * of a fresh road route (RoadRouter snaps a mid-segment start to the node
 * behind her, so she turned about).
 *
 *   P1 her far route ending at the target is kept, minus the destination
 *   P2 a far route ending elsewhere is not kept; a long way goes to the router (null)
 *   P3 no far route and a short step: a straight drift ([]), never the router
 *   P4 the kept list is a copy (the far layer's own route is not mutated)
 *
 * Run: node game/tools/promote_walk_check.cjs [path/to/promoteWalk.ts]
 */
const fs = require('fs');
const path = require('path');

const MAIN_TS = 'C:/Users/afoot/Documents/Project Sovereign/game/node_modules/typescript';
const ts = require(fs.existsSync(MAIN_TS) ? MAIN_TS : path.join(__dirname, '../node_modules/typescript'));
const src = process.argv[2] || path.join(__dirname, '../src/render/promoteWalk.ts');
const js = ts.transpileModule(fs.readFileSync(src, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const mod = { exports: {} };
new Function('module', 'exports', 'require', js)(mod, mod.exports, require);
const { promotedWaypoints } = mod.exports;

let pass = 0;
let fail = 0;
const check = (name, cond, detail = '') => {
  if (cond) pass += 1; else fail += 1;
  console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${!cond && detail ? ` - ${detail}` : ''}`);
};

const from = { x: 5, z: 0 };
const route = [{ x: 20, z: 0 }, { x: 20, z: 30 }, { x: 40, z: 30 }];
const to = { x: 40.2, z: 30 };
const kept = promotedWaypoints(from, route, to);
check('P1 her far route is kept minus the destination',
  JSON.stringify(kept) === JSON.stringify(route.slice(0, 2)), JSON.stringify(kept));
check('P2 a route to elsewhere, a long way: the router', promotedWaypoints(from, route, { x: 80, z: 80 }) === null);
check('P2 no route, a long way: the router', promotedWaypoints(from, null, to) === null);
check('P3 no route, a short step: a straight drift',
  JSON.stringify(promotedWaypoints(from, null, { x: 9, z: 3 })) === '[]');
kept && kept.push({ x: 0, z: 0 });
check('P4 the far route is not mutated', route.length === 3);

console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
