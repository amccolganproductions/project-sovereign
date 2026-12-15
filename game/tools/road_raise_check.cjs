/*
 * THE ROAD AND THE RAISE, client (Towns F3, B5/B6) - an offline check. The journey bar needs a
 * DOM and a backend, so the load-bearing pieces are pinned as: (a) the shared town-raising hold
 * run for real (transpiled), (b) source-order checks on JourneyBar / RoadTier / parley.
 *   R1 the hold is ref-counted: two holders, one release keeps the class
 *   R2 SettlementTier no longer touches body.town-raising directly
 *   R3 run() calls peopleBetweenLegs BEFORE the stop / event returns, and not on arrival
 *   R4 the charter is kicked only while j.state === 'riding'
 *   R5 the road narration is said only while running
 *   R6 no settlement prefetch survives (JourneyBar, BackendAPI, SettlementTier)
 *   R7 RoadTier holds the arrival turn's events until the gate line; parley's settle path
 *      keeps a standing chip instead of closing
 * Run: node game/tools/road_raise_check.cjs
 */
const fs = require('fs');
const path = require('path');
const MAIN_TS = 'C:/Users/afoot/Documents/Project Sovereign/game/node_modules/typescript';
const ts = require(fs.existsSync(MAIN_TS) ? MAIN_TS : path.join(__dirname, '../node_modules/typescript'));
const read = (p) => fs.readFileSync(path.join(__dirname, '../src', p), 'utf8');
let pass = 0, fail = 0;
const check = (n, c) => { c ? pass++ : fail++; console.log(`${c ? 'PASS' : 'FAIL'} ${n}`); };

const classes = new Set();
global.document = { body: { classList: { toggle: (k, on) => (on ? classes.add(k) : classes.delete(k)) } } };
const js = ts.transpileModule(read('ui/townRaising.ts'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const mod = { exports: {} };
new Function('module', 'exports', js)(mod, mod.exports);
const { holdTownRaising } = mod.exports;
holdTownRaising(true); holdTownRaising(true); holdTownRaising(false);
check('R1 one release of two holds keeps the class', classes.has('town-raising'));
holdTownRaising(false);
check('R1 the last release clears it', !classes.has('town-raising'));
holdTownRaising(false);
check('R1 an extra release never goes negative', !classes.has('town-raising'));

const st = read('tiers/SettlementTier.ts');
check('R2 no direct town-raising class edit in SettlementTier', !/classList\.(add|remove)\('town-raising'\)/.test(st));

const jb = read('ui/JourneyBar.ts');
const iPeople = jb.indexOf('await this.peopleBetweenLegs()');
const iStop = jb.indexOf("int.kind === 'stop'");
check('R3 peopleBetweenLegs runs before the stop return', iPeople > 0 && iPeople < iStop);
check('R3 and not on the arrival turn', /int\?\.kind !== 'arrival'\)\s*await this\.peopleBetweenLegs/.test(jb));
check('R3 called exactly once in run()', jb.split('await this.peopleBetweenLegs()').length === 2);
check('R4 charter kicked only while riding', /!this\.running && j\.state === 'riding'\)\s*void this\.kickCharter/.test(jb));
check('R5 narration only while running', /this\.running && said < lines\.length/.test(jb));
check('R6 no prefetch left', !/prefetch/i.test(jb) && !/prefetch/i.test(read('net/BackendAPI.ts')) && !/prefetch/i.test(st));

const rt = read('tiers/RoadTier.ts');
const pl = read('core/parley.ts');
check('R7 arrival events are held to the gate line', /lateEvents\.push/.test(rt) && /lateEvents\.splice\(0\)/.test(rt));
check('R7 parley settle keeps a standing chip', /standing\.length > 0/.test(pl));
console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
