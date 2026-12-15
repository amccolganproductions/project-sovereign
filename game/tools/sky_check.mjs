#!/usr/bin/env node
/**
 * sky_check — a pure check of core/sun.ts and render/skyWarp.ts, no browser.
 *
 *   node game/tools/sky_check.mjs
 *
 * Run from any checkout (a worktree has no node_modules: the TypeScript
 * compiler is borrowed from the MAIN checkout's game/node_modules, found by
 * walking out of .claude/worktrees). The two modules and the one they import
 * (core/timeBus.ts) are transpiled to CommonJS in a temp dir and required.
 *
 * Prints the midwinter / equinox / midsummer tables the room-lighting design
 * (section 1) quotes, the sky warp at the look bench's hours, and asserts:
 *   - the design's rough numbers (sunrise/sunset/civil dusk within 10 min);
 *   - rising/bedtime clamps; household night;
 *   - the warp is CONTINUOUS over every real minute of a day (canonical minute
 *     and key-light azimuth), 12:00 maps to 720 exactly, the night holds 1320;
 *   - moon illumination is 0..1 and cycles.
 * Exit 1 on any failure.
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const GAME = path.resolve(HERE, '..');
const require = createRequire(import.meta.url);

function findTypescript() {
  const cands = [path.join(GAME, 'node_modules', 'typescript')];
  const norm = GAME.replace(/\\/g, '/');
  const i = norm.indexOf('/.claude/worktrees/');
  if (i >= 0) cands.push(path.join(norm.slice(0, i), 'game', 'node_modules', 'typescript'));
  for (const c of cands) if (fs.existsSync(c)) return require(c);
  throw new Error(`typescript not found in: ${cands.join(', ')}`);
}

const ts = findTypescript();
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'sky-check-'));
for (const rel of ['src/core/timeBus.ts', 'src/core/sun.ts', 'src/render/skyWarp.ts', 'src/sim/palletStow.ts']) {
  const src = fs.readFileSync(path.join(GAME, rel), 'utf8');
  const js = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const dst = path.join(out, rel.replace(/\.ts$/, '.js'));
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  fs.writeFileSync(dst, js);
}
const sun = require(path.join(out, 'src/core/sun.js'));
const warp = require(path.join(out, 'src/render/skyWarp.js'));
const pallet = require(path.join(out, 'src/sim/palletStow.js'));

let failures = 0;
const check = (ok, msg) => {
  if (!ok) {
    failures++;
    console.log(`  FAIL ${msg}`);
  }
};
const hhmm = (m) => {
  const mm = ((Math.round(m) % 1440) + 1440) % 1440;
  return `${String(Math.floor(mm / 60)).padStart(2, '0')}:${String(mm % 60).padStart(2, '0')}`;
};

// The DAY[] table's dawn, dusk and night azimuths (render/atmosphere.ts keys 300, 1170, 1320).
const DAWN_AZ = 95;
const DUSK_AZ = 262;
const NIGHT_AZ = 40;

const DAYS = [
  { name: 'midwinter', key: '1066-12-21', want: { sunrise: 485, sunset: 955, civil_dusk: 995 } },
  { name: 'equinox', key: '1066-03-20', want: { sunrise: 360, sunset: 1080, civil_dusk: 1115 } },
  { name: 'midsummer', key: '1066-06-21', want: { sunrise: 225, sunset: 1215, civil_dusk: 1265 } },
];

console.log('== sun.ts: section 1 tables (51.5 N, local solar minutes) ==');
for (const d of DAYS) {
  const t = sun.sunTimes(d.key);
  console.log(
    `${d.name.padEnd(9)} ${d.key}  naut_dawn ${hhmm(t.naut_dawn)}  civil_dawn ${hhmm(t.civil_dawn)}  ` +
      `sunrise ${hhmm(t.sunrise)}  sunset ${hhmm(t.sunset)}  civil_dusk ${hhmm(t.civil_dusk)}  ` +
      `naut_dusk ${hhmm(t.naut_dusk)}  | rising ${hhmm(sun.rising(d.key))}  bedtime ${hhmm(sun.bedtime(d.key))}  ` +
      `moon ${sun.moonIllum(d.key).toFixed(2)}`,
  );
  for (const [k, v] of Object.entries(d.want)) {
    check(Math.abs(t[k] - v) <= 10, `${d.name} ${k} ${hhmm(t[k])} vs design ~${hhmm(v)}`);
  }
}

console.log('\n== hour by hour: isDark / daylight / householdNight ==');
const HOURS = [0, 3, 5, 6, 7, 8, 9, 12, 15, 16, 17, 18, 19, 20, 21, 22, 23];
console.log(`${'hour'.padEnd(9)} ${HOURS.map((h) => String(h).padStart(5)).join('')}`);
for (const d of DAYS) {
  const row = (f) => HOURS.map((h) => String(f(h * 60)).padStart(5)).join('');
  console.log(`${d.name.padEnd(9)} dark  ${row((m) => (sun.isDark(d.key, m) ? 'D' : '.'))}`);
  console.log(`${''.padEnd(9)} day   ${row((m) => sun.daylight(d.key, m).toFixed(1))}`);
  console.log(`${''.padEnd(9)} night${row((m) => (sun.householdNight(d.key, m) ? 'N' : '.'))}`);
}

// Design section 1: midwinter up 07:00, abed ~20:05; midsummer up 05:00, abed 22:00.
check(sun.rising('1066-12-21') === 420, 'midwinter rising 07:00');
check(Math.abs(sun.bedtime('1066-12-21') - 1205) <= 10, 'midwinter bedtime ~20:05');
check(sun.rising('1066-06-21') === 300, 'midsummer rising 05:00');
check(sun.bedtime('1066-06-21') === 1320, 'midsummer bedtime 22:00');

// A minute of 1440 or more (or below 0) wraps into the day, as the backend's
// `int(minute) % 1440` does: noon of the next day (2160) is noon, not night.
for (const d of DAYS) {
  for (const m of [0, 180, 420, 720, 1000, 1200, 1300, 1439]) {
    for (const off of [1440, 2880, -1440]) {
      check(sun.isDark(d.key, m + off) === sun.isDark(d.key, m), `${d.name} isDark(${m}${off > 0 ? '+' : ''}${off}) wraps`);
      check(sun.daylight(d.key, m + off) === sun.daylight(d.key, m), `${d.name} daylight(${m}${off > 0 ? '+' : ''}${off}) wraps`);
      check(sun.householdNight(d.key, m + off) === sun.householdNight(d.key, m), `${d.name} householdNight(${m}${off > 0 ? '+' : ''}${off}) wraps`);
    }
  }
}
check(
  !sun.isDark('1066-06-21', 2160) && sun.daylight('1066-06-21', 2160) === 1 && !sun.householdNight('1066-06-21', 2160),
  'noon of the next day (2160) reads as noon',
);
check(sun.isDark('1066-12-21', -60) && sun.householdNight('1066-12-21', -60), '-60 is 23:00 the night before');

console.log('\n== the sky warp at the bench hours: canonical minute (DAY[] key) / key azimuth ==');
const BENCH = [8, 12, 15, 16, 17, 19, 21, 22];
console.log(`${'hour'.padEnd(9)} ${BENCH.map((h) => String(h).padStart(13)).join('')}`);
for (const d of DAYS) {
  const cells = BENCH.map((h) => {
    const s = warp.skyClock(d.key, h * 60, DAWN_AZ, DUSK_AZ, NIGHT_AZ);
    return `${hhmm(s.canon)}${s.az === null ? '      ' : ` a${String(Math.round(s.az)).padStart(3)} `}`.padStart(13);
  });
  console.log(`${d.name.padEnd(9)} ${cells.join('')}`);
}

console.log('\n== continuity over every real minute (S2: no swing, no jump) ==');
// The table's azimuth by canonical minute — a straight lerp between keys, as
// dressForMinute does it; used where the warp leaves the table's own (az null).
const KEYS = [
  [300, 95], [480, 118], [720, 170], [960, 222], [1170, 262], [1320, 40],
];
const tableAz = (c) => {
  let lo = KEYS[KEYS.length - 1];
  let hi = KEYS[0];
  for (let i = 0; i < KEYS.length; i++) {
    if (c >= KEYS[i][0]) {
      lo = KEYS[i];
      hi = KEYS[(i + 1) % KEYS.length];
    }
  }
  const span = (hi[0] - lo[0] + 1440) % 1440 || 1440;
  const t = ((c - lo[0] + 1440) % 1440) / span;
  return lo[1] + (hi[1] - lo[1]) * t;
};
const angDiff = (a, b) => Math.abs(((b - a + 540) % 360) - 180);
for (const d of DAYS) {
  let maxCanon = 0;
  let maxAz = 0;
  let maxAzAt = 0;
  let prev = null;
  for (let m = 0; m <= 1440; m++) {
    const s = warp.skyClock(d.key, m, DAWN_AZ, DUSK_AZ, NIGHT_AZ);
    const az = s.az === null ? tableAz(s.canon) : s.az;
    if (prev) {
      const dc = Math.abs(((s.canon - prev.canon + 720 + 1440) % 1440) - 720);
      maxCanon = Math.max(maxCanon, dc);
      const da = angDiff(prev.az, az);
      if (da > maxAz) {
        maxAz = da;
        maxAzAt = m;
      }
    }
    prev = { canon: s.canon, az };
  }
  console.log(
    `${d.name.padEnd(9)} largest step per real minute: canonical ${maxCanon.toFixed(2)} min, ` +
      `azimuth ${maxAz.toFixed(2)} deg (at ${hhmm(maxAzAt)})`,
  );
  check(maxCanon < 6, `${d.name} canonical minute continuous (max step ${maxCanon.toFixed(2)})`);
  check(maxAz < 2.5, `${d.name} azimuth continuous (max step ${maxAz.toFixed(2)} deg)`);
  check(warp.skyClock(d.key, 720, DAWN_AZ, DUSK_AZ, NIGHT_AZ).canon === 720, `${d.name} noon maps to 720`);
  const t = sun.sunTimes(d.key);
  const hold = warp.skyClock(d.key, (t.naut_dusk + 30) % 1440, DAWN_AZ, DUSK_AZ, NIGHT_AZ);
  check(hold.canon === 1320, `${d.name} the night holds 1320`);
  // The night key's own bearing where the night key happens, the dawn key's at sunrise.
  check(Math.abs(warp.skyClock(d.key, t.naut_dusk, DAWN_AZ, DUSK_AZ, NIGHT_AZ).az - NIGHT_AZ) < 1e-6, `${d.name} night key bearing at nautical dusk`);
  const preRise = warp.skyClock(d.key, t.sunrise - 1, DAWN_AZ, DUSK_AZ, NIGHT_AZ);
  check(Math.abs(preRise.az - DAWN_AZ) < 1, `${d.name} dawn key bearing at sunrise (${preRise.az.toFixed(2)})`);
}

console.log('\n== moon ==');
const moons = [];
for (let day = 1; day <= 30; day++) moons.push(sun.moonIllum(`1066-01-${String(day).padStart(2, '0')}`));
console.log(`Jan 1066 illum: ${moons.map((v) => v.toFixed(2)).join(' ')}`);
check(moons.every((v) => v >= 0 && v <= 1), 'moon in 0..1');
check(Math.max(...moons) > 0.95 && Math.min(...moons) < 0.05, 'a month holds a full and a new moon');
check(Math.abs(sun.moonIllum('2000-01-06')) < 1e-9, '2000-01-06 is new');

console.log('\n== fallbacks (never throw; unknown = 1 March) ==');
const march = sun.sunTimes('1066-03-01');
for (const bad of [null, undefined, '', 'Midsummer Eve', '1066-13-40']) {
  const t = sun.sunTimes(bad);
  check(t.sunrise === march.sunrise && t.sunset === march.sunset, `fallback for ${JSON.stringify(bad)}`);
}
check(sun.sunTimes('21 Dec, 1066').sunrise === sun.sunTimes('1066-12-21').sunrise, "'21 Dec, 1066' parses");
console.log(`1 March: sunrise ${hhmm(march.sunrise)} sunset ${hhmm(march.sunset)}`);

console.log('\n== scheduledLit (midwinter) ==');
const W = '1066-12-21';
const SAMPLE = [120, 430, 470, 600, 1000, 1150, 1260];
console.log(`${'cls/idx'.padEnd(16)}${SAMPLE.map((m) => hhmm(m).padStart(7)).join('')}`);
const rowsLit = [
  ['hall', 0], ['hall', 1], ['common', 0], ['chamber', 0], ['nursery', 0], ['nursery', 1],
  ['sacred', 0, 'Sanctuary Lamp'], ['sacred', 1, 'Altar Candles'], ['watch', 0], ['passage', 1],
  ['none', 0], ['common', 0, null, 0.3], ['mystery', 0],
];
for (const [cls, idx, name, ap] of rowsLit) {
  const label = `${cls}/${idx}${name ? ` ${name.split(' ')[0]}` : ''}${ap !== undefined ? ` ap${ap}` : ''}`;
  console.log(
    `${label.padEnd(16)}${SAMPLE.map((m) => (sun.scheduledLit(cls, idx, W, m, name, ap) ? 'lit' : '-').padStart(7)).join('')}`,
  );
}
check(sun.scheduledLit('sacred', 3, W, 720, 'Sanctuary Lamp'), 'sanctuary lamp burns at noon');
check(!sun.scheduledLit('none', 0, W, 1000), 'a store is never lit');
check(sun.scheduledLit('hall', 0, W, 120) && !sun.scheduledLit('hall', 1, W, 120), 'hall keeps one light all night');
check(sun.scheduledLit('common', 0, W, 1000) && !sun.scheduledLit('common', 0, W, 1260), 'common: evening, not abed');
check(sun.scheduledLit('common', 0, W, 720, null, 0.3), 'a windowless common room is lit by day');
check(sun.scheduledLit('mystery', 0, W, 1000) === sun.scheduledLit('common', 0, W, 1000), 'unknown class reads as common');

// The town's two classes (WP-TOWNLIGHTS). MIRROR: backend/db/season_probe.py
// S5m-S5o assert the same table against light_state — change both or neither.
console.log('\n== the town\'s classes: late (an alehouse), early (a bakehouse) ==');
const S = '1066-06-21';
const town = (key) =>
  ['late', 'early', 'common'].map((cls) => {
    const row = [];
    for (let m = 0; m < 1440; m += 30) row.push(sun.scheduledLit(cls, 0, key, m) ? '#' : '.');
    return `${key} ${cls.padEnd(6)} ${row.join('')}`;
  });
for (const key of [W, S]) for (const line of town(key)) console.log(line);
console.log(`lateClose: midwinter ${hhmm(sun.lateClose(W))}, midsummer ${hhmm(sun.lateClose(S))} (${sun.lateClose(S)})`);
check(sun.lateClose(W) === 23 * 60 + 30, 'midwinter: the alehouse closes at 23:30');
check(
  sun.scheduledLit('late', 0, W, 17 * 60) && sun.scheduledLit('late', 0, W, 22 * 60) && !sun.scheduledLit('common', 0, W, 22 * 60),
  'late: lit in the evening and past bedtime, where common is out',
);
check(sun.scheduledLit('late', 0, W, 23 * 60 + 29) && !sun.scheduledLit('late', 0, W, 23 * 60 + 45), 'late: out at the close');
check(!sun.scheduledLit('late', 0, W, 3 * 60) && !sun.scheduledLit('late', 0, W, 12 * 60), 'late: not at 03:00, not at noon');
check(sun.lateClose(S) === 22 * 60 + 150, 'midsummer: bedtime 22:00 closes at 00:30');
check(sun.scheduledLit('late', 0, S, 23 * 60 + 50) && sun.scheduledLit('late', 0, S, 15) && !sun.scheduledLit('late', 0, S, 45), 'late: a close past midnight');
check(sun.scheduledLit('late', 0, W, 7 * 60 + 10) && !sun.scheduledLit('late', 0, W, 6 * 60 + 30), "late: a winter morning before sunrise is common's");
check(sun.scheduledLit('early', 0, W, 5 * 60) && sun.scheduledLit('early', 0, W, 7 * 60 + 10) && !sun.scheduledLit('early', 0, W, 4 * 60 + 59), 'early: from two hours before rising');
check(!sun.scheduledLit('early', 0, W, 12 * 60) && !sun.scheduledLit('early', 0, W, 18 * 60), 'early: never by day or in the evening');
{
  let any = false;
  for (let m = 0; m < 1440; m += 15) any = any || sun.scheduledLit('early', 0, S, m);
  check(!any, "early: the midsummer night is too short for the baker's glow");
}

console.log('\n== wake hours (RestPopup presets) ==');
for (const d of DAYS) {
  const w = sun.wakeHours(d.key);
  console.log(
    `${d.name.padEnd(9)} Before light ${hhmm(w.beforeLight)}  At dawn ${hhmm(w.dawn)}  ` +
      `In the morning ${hhmm(w.morning)}  dusk ${hhmm(w.dusk)}`,
  );
  check(w.beforeLight < w.dawn && w.dawn < w.morning && w.morning < 600, `${d.name} presets ascend below 10:00`);
}

console.log('\n== pallets (sim/palletStow) ==');
// No date: the old fixed valet hours, exactly as test/pallet-stow.spec.ts pins.
for (const [h, want] of [[6, true], [13, true], [20, true], [21, false], [0, false], [5, false], [null, true]]) {
  check(/\(rolled\)$/.test(pallet.palletPropName('Straw Pallet', h)) === want, `legacy pallet hour ${h}`);
}
check(pallet.palletPropName('Hearth', 2) === 'Hearth', 'a non-pallet passes through');
const palRow = (key) =>
  [300, 420, 450, 1200, 1210, 1290, 1330]
    .map((m) => `${hhmm(m)} ${/\(rolled\)$/.test(pallet.palletPropName('Straw Pallet', Math.floor(m / 60), key, m)) ? 'stowed' : 'laid'}`)
    .join('  ');
for (const d of DAYS) console.log(`${d.name.padEnd(9)} ${palRow(d.key)}`);
check(!/\(rolled\)$/.test(pallet.palletPropName('Straw Pallet', 20, '1066-12-21', 1210)), 'midwinter 20:10 pallets laid');
check(/\(rolled\)$/.test(pallet.palletPropName('Straw Pallet', 21, '1066-06-21', 1290)), 'midsummer 21:30 pallets still stowed');

fs.rmSync(out, { recursive: true, force: true });
console.log(failures ? `\n${failures} FAILURE(S)` : '\nall checks passed');
process.exit(failures ? 1 : 0);
