/*
 * STREET TALK OVERHEARD (Towns B4) - an offline check of core/sceneTalk.ts, the
 * one voice the interior and the town street share. The idle pulse cannot run
 * under automation (navigator.webdriver), so the voicing rules are checked here
 * as pure code against a fake bubble layer:
 *
 *   E1 earshot is ground distance <= STREET_EARSHOT_M (22 m); an unplaced
 *      speaker is never in earshot
 *   E2 a line from a speaker out of earshot is dropped; one in earshot hangs
 *      over that speaker
 *   E3 a speaker the tier cannot place gets NO bubble - never one over the lord
 *   E4 the herald is excepted: over his body when the tier has it, else the lord
 *   E5 Join only when the talk is joinable and no parley of his own is open; it
 *      calls the tier's join with the speaker's cid
 *   E6 a herald line already hung is not hung again from heard_cries
 *   E7 `over` retires the exchange's bubbles
 *
 * Run from anywhere (no npm; the main checkout's typescript transpiles it):
 *   node game/tools/street_talk_check.cjs [path/to/sceneTalk.ts]
 */
const fs = require('fs');
const path = require('path');

const MAIN_TS = 'C:/Users/afoot/Documents/Project Sovereign/game/node_modules/typescript';
const ts = require(fs.existsSync(MAIN_TS) ? MAIN_TS : path.join(__dirname, '../node_modules/typescript'));
const src = process.argv[2] || path.join(__dirname, '../src/core/sceneTalk.ts');
const js = ts.transpileModule(fs.readFileSync(src, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;

// Timers run at once: the voice's pacing is not under test.
global.window = { setTimeout: (fn) => { fn(); return 0; } };
const mod = { exports: {} };
new Function('module', 'exports', 'require', js)(mod, mod.exports, require);
const { inEarshot, createTalkVoice, STREET_EARSHOT_M } = mod.exports;

let pass = 0;
let fail = 0;
const check = (name, cond, detail = '') => {
  if (cond) pass += 1; else fail += 1;
  console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${!cond && detail ? ` - ${detail}` : ''}`);
};

// ---- E1 -------------------------------------------------------------------
const lord = { x: 0, z: 0 };
check('E1 the earshot is 22 m', STREET_EARSHOT_M === 22, String(STREET_EARSHOT_M));
check('E1 21.9 m is in earshot', inEarshot({ x: 21.9, z: 0 }, lord) === true);
check('E1 22.1 m is out of earshot', inEarshot({ x: 15.7, z: 15.7 }, lord) === false);
check('E1 an unplaced speaker is never in earshot',
  inEarshot(null, lord) === false && inEarshot(undefined, lord) === false);

// ---- a fake street -----------------------------------------------------------
const LORD_ANCHOR = () => 'LORD';
const makeStreet = (bodies, opts = {}) => {
  const said = [];
  const retired = [];
  const joined = [];
  let token = 0;
  const ui = {
    dialogue: { isOpen: !!opts.parleyOpen },
    bubbles: {
      say: (b) => { said.push(b); return Promise.resolve(); },
      retire: (k) => { retired.push(k); },
    },
  };
  const voice = createTalkVoice(ui, {
    hears: (cid) => !!bodies[cid] && inEarshot(bodies[cid], lord),
    hasBody: (cid) => !!bodies[cid],
    anchorOf: (cid) => () => `BODY:${cid}`,
    lordAnchor: LORD_ANCHOR,
    onJoin: (cid) => { joined.push(cid); },
    disposed: () => false,
    nextToken: () => ++token,
    token: () => token,
    clickToContinue: () => false,
  });
  return { voice, said, retired, joined };
};
const line = (cid, text) => ({ cid, name: cid, text, whisper: false });

// ---- E2 / E3 ------------------------------------------------------------------
{
  const st = makeStreet({ near: { x: 10, z: 0 }, far: { x: 40, z: 0 } });
  st.voice.voiceSceneTalk({ key: 'near|far', joinable: true,
    lines: [line('near', 'one'), line('far', 'two'), line('ghost', 'three')] });
  check('E2 only the speaker in earshot is voiced',
    st.said.length === 1 && st.said[0].id === 'near', JSON.stringify(st.said.map((b) => b.id)));
  check('E2 ...over her own head', st.said[0] && st.said[0].anchor() === 'BODY:near');
  check('E3 no bubble ever hangs over the lord for an unknown speaker',
    st.said.every((b) => b.anchor() !== 'LORD'));
  check('E2 ...flagged ambient and grouped by the exchange',
    st.said[0] && st.said[0].ambient === true && st.said[0].group === 'near|far');
}
{
  const st = makeStreet({});
  st.voice.voiceSceneTalk({ key: 'a|b', joinable: true, lines: [line('a', 'x'), line('b', 'y')] });
  check('E3 a talk of nobody the street holds hangs nothing', st.said.length === 0,
    String(st.said.length));
}

// ---- E4 -----------------------------------------------------------------------
{
  const st = makeStreet({});
  st.voice.voiceSceneTalk({ key: 'herald', joinable: false, lines: [line('crier', 'Make way!')] });
  check('E4 the herald unseen is heard over the lord',
    st.said.length === 1 && st.said[0].anchor() === 'LORD');
}
{
  const st = makeStreet({ crier: { x: 80, z: 0 } });
  st.voice.voiceSceneTalk({ key: 'herald', joinable: false, lines: [line('crier', 'Make way!')] });
  check('E4 the herald with a body (even past earshot) is voiced over it',
    st.said.length === 1 && st.said[0].anchor() === 'BODY:crier');
}

// ---- E5 -----------------------------------------------------------------------
{
  const st = makeStreet({ a: { x: 3, z: 0 } });
  st.voice.voiceSceneTalk({ key: 'a|b', joinable: true, lines: [line('a', 'x')] });
  const j = st.said[0] && st.said[0].join;
  check('E5 a joinable talk carries Join', !!j && j.label === 'Join');
  if (j) j.onJoin();
  check('E5 ...which joins by the speaker', st.joined.length === 1 && st.joined[0] === 'a');
}
{
  const st = makeStreet({ a: { x: 3, z: 0 } }, { parleyOpen: true });
  st.voice.voiceSceneTalk({ key: 'a|b', joinable: true, lines: [line('a', 'x')] });
  check('E5 his own parley open: a bubble, no Join',
    st.said.length === 1 && !st.said[0].join);
}
{
  const st = makeStreet({ a: { x: 3, z: 0 } });
  st.voice.voiceSceneTalk({ key: 'a|b', joinable: false, lines: [line('a', 'x')] });
  check('E5 not joinable: no Join', st.said.length === 1 && !st.said[0].join);
}

// ---- E6 / E7 --------------------------------------------------------------------
{
  const st = makeStreet({});
  st.voice.voiceSceneTalk({ key: 'herald', joinable: false, lines: [line('crier', 'Sir Hugh!')] });
  st.voice.voiceHeardCries([{ fort_id: 'f', crier_cid: 'crier', crier_name: 'the herald',
    text: 'Sir Hugh!', minute: 1 }, { fort_id: 'f', crier_cid: 'crier', crier_name: 'the herald',
    text: 'Lady Ann!', minute: 2 }], 0);
  check('E6 a cry already hung is not hung twice; a new one is',
    st.said.length === 2 && st.said[1].text === 'Lady Ann!', JSON.stringify(st.said.map((b) => b.text)));
}
{
  const st = makeStreet({});
  st.voice.voiceSceneTalk({ key: null, joinable: false, lines: [], over: ['a|b'] });
  check('E7 a talk over retires its bubbles', st.retired.length === 1 && st.retired[0] === 'a|b');
}

console.log(`\n  ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
