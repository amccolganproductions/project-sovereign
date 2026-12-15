/*
 * THE JOIN, THE BUBBLES, THE CHARTER WAIT (Towns fix G4) - an offline check. None of these can
 * be reached by a UI run (the pulse is off under webdriver; a city charter is a minute's build),
 * so the logic is pinned here as pure code, transpiled with the main checkout's typescript:
 *
 *   H1-H6 core/approachHolds.ts: a hail and a street Join cancel each other cleanly
 *     H1 a Join holds both speakers
 *     H2 a hail that supersedes the Join keeps the speaker it walks to (the Join's release
 *        frees only the other)
 *     H3 the superseded Join is no longer current and can hold no one
 *     H4 a hail that fails frees only its own hold, never a settled Join parley's
 *     H5 a parley's end frees settled holds but not an approach still walking up
 *     H6 a superseded hail's late release does not free the newer Join's speakers
 *   B1-B3 core/sceneTalk.ts: a parley opened between delayed lines
 *     B1 a line hung after a parley opened carries no Join
 *     B2 ...and the talk's earlier bubbles lose theirs (stripJoins on the group)
 *     B3 click-to-continue: a line hung after a parley opened has no reader's gate
 *   C1-C4 ui/charterWait.ts: the ride never ticks into a build
 *     C1 busy polls do not count as steps: 100 busy answers (50 s) then the charter -> charter
 *     C2 busy for longer than the wall-clock limit -> timeout (not ready)
 *     C3 the limit is >= 180 s
 *     C4 JourneyBar.layCharter returns false on a timeout and has no 60-step loop of its own
 *
 * Run: node game/tools/join_charter_check.cjs
 */
const fs = require('fs');
const path = require('path');
const MAIN_TS = 'C:/Users/afoot/Documents/Project Sovereign/game/node_modules/typescript';
const ts = require(fs.existsSync(MAIN_TS) ? MAIN_TS : path.join(__dirname, '../node_modules/typescript'));
const SRC = path.join(__dirname, '../src');
const load = (rel) => {
  const js = ts.transpileModule(fs.readFileSync(path.join(SRC, rel), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const mod = { exports: {} };
  new Function('module', 'exports', 'require', js)(mod, mod.exports, require);
  return mod.exports;
};

let pass = 0;
let fail = 0;
const check = (name, cond, detail = '') => {
  if (cond) pass += 1; else fail += 1;
  console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${!cond && detail ? ` - ${detail}` : ''}`);
};

(async () => {
  // ---- H: the holds -------------------------------------------------------------------------
  const { ApproachHolds } = load('core/approachHolds.ts');
  {
    const h = new ApproachHolds();
    const join = h.begin();
    h.hold(join, 'ann'); h.hold(join, 'bea');
    check('H1 a Join holds both speakers', h.has('ann') && h.has('bea'));
    // He clicks Ann and picks Parley while strolling over: the hail begins and holds her.
    const hail = h.begin();
    h.hold(hail, 'ann');
    // The Join's stroll comes back false; its finally releases its own holds.
    h.release(join);
    check('H2 the hail keeps the speaker it walks to', h.has('ann'));
    check('H2 ...and the Join\'s other speaker goes back to the street', !h.has('bea'));
    check('H3 the superseded Join is not current', !h.current(join) && h.current(hail));
    check('H3 ...and holds no one', h.hold(join, 'cat') === false && !h.has('cat'));
  }
  {
    const h = new ApproachHolds();
    const join = h.begin();
    h.hold(join, 'ann'); h.hold(join, 'bea');
    h.settle(join); // the Join's parley opened
    const hail = h.begin();
    h.hold(hail, 'dan');
    h.release(hail); // she begged off
    check('H4 a failed hail frees only its own hold', !h.has('dan') && h.has('ann') && h.has('bea'));
  }
  {
    const h = new ApproachHolds();
    const a = h.begin();
    h.hold(a, 'ann');
    h.settle(a); // a parley with Ann
    const b = h.begin();
    h.hold(b, 'eve'); // walking up to Eve
    h.endParley(); // the parley with Ann ends
    check('H5 a parley\'s end frees its settled holds', !h.has('ann'));
    check('H5 ...but not an approach still walking up', h.has('eve'));
  }
  {
    const h = new ApproachHolds();
    const hail = h.begin();
    h.hold(hail, 'ann');
    const join = h.begin(); // Join pressed while the hail's sheet is being written
    h.hold(join, 'ann'); h.hold(join, 'bea');
    h.release(hail); // the hail wakes, sees it is superseded, stands down
    check('H6 a superseded hail\'s release keeps the Join\'s speakers', h.has('ann') && h.has('bea'));
  }

  // ---- B: the delayed bubbles ----------------------------------------------------------------
  const timers = [];
  global.window = { setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; } };
  global.performance = global.performance || { now: () => Date.now() };
  const { createTalkVoice } = load('core/sceneTalk.ts');
  const street = (clickToContinue) => {
    const said = [];
    const stripped = [];
    let token = 0;
    const ui = {
      dialogue: { isOpen: false },
      bubbles: {
        say: (b) => { said.push(b); return Promise.resolve(); },
        retire: () => {},
        stripJoins: (g) => { stripped.push(g); },
      },
    };
    const voice = createTalkVoice(ui, {
      hears: () => true,
      hasBody: () => true,
      anchorOf: (cid) => () => cid,
      lordAnchor: () => 'LORD',
      onJoin: () => {},
      disposed: () => false,
      nextToken: () => ++token,
      token: () => token,
      clickToContinue: () => clickToContinue,
    });
    return { ui, voice, said, stripped };
  };
  const ln = (cid, text) => ({ cid, name: cid, text, whisper: false });
  {
    const st = street(false);
    timers.length = 0;
    st.voice.voiceSceneTalk({ key: 'a|b', joinable: true, lines: [ln('a', 'one'), ln('b', 'two'), ln('a', 'three')] });
    timers.shift().fn(); // line 1 at t=0
    st.ui.dialogue.isOpen = true; // he hails someone 1 s later
    while (timers.length) timers.shift().fn();
    check('B1 the first line (before the parley) had Join', !!(st.said[0] && st.said[0].join));
    check('B1 lines hung after the parley opened carry no Join',
      st.said.length === 3 && !st.said[1].join && !st.said[2].join,
      JSON.stringify(st.said.map((b) => !!b.join)));
    check('B2 the talk\'s earlier bubbles lose theirs', st.stripped.includes('a|b'));
  }
  {
    const st = street(true);
    // The reader holds each line until he clicks: say() resolves only when released.
    const gates = [];
    st.ui.bubbles.say = (b) => { st.said.push(b); return new Promise((r) => gates.push(r)); };
    st.voice.voiceSceneTalk({ key: 'a|b', joinable: true, lines: [ln('a', 'one'), ln('b', 'two')] });
    await new Promise((r) => setImmediate(r));
    const first = st.said[0];
    st.ui.dialogue.isOpen = true; // a parley opens while line 1 is being read
    gates.shift()();
    await new Promise((r) => setImmediate(r));
    await new Promise((r) => setImmediate(r));
    check('B3 click-to-continue: before the parley, gated with Join', !!first && first.gateLast === true && !!first.join);
    check('B3 ...after it opened, no gate and no Join',
      st.said.length === 2 && !st.said[1].gateLast && !st.said[1].join,
      JSON.stringify(st.said.map((b) => [!!b.gateLast, !!b.join])));
  }

  // ---- C: the charter wait -------------------------------------------------------------------
  const { awaitCharter, CHARTER_WAIT_MS } = load('ui/charterWait.ts');
  const fakeClock = () => {
    let t = 0;
    return { now: () => t, sleep: async (ms) => { t += ms; } };
  };
  {
    const clk = fakeClock();
    let calls = 0;
    const out = await awaitCharter(async () => {
      calls += 1;
      return calls <= 100 ? { ok: true, busy: true } : { ok: true, charter: true, left: 9 };
    }, clk);
    check('C1 100 busy polls (50 s of another build) then the charter -> charter',
      out.kind === 'charter', `${out.kind} after ${calls} calls`);
  }
  {
    const clk = fakeClock();
    let calls = 0;
    const out = await awaitCharter(async () => { calls += 1; return { ok: true, busy: true }; }, clk);
    check('C2 a build busy past the limit -> timeout (not ready)', out.kind === 'timeout', out.kind);
    check('C2 ...and only after the limit', clk.now() >= CHARTER_WAIT_MS, String(clk.now()));
  }
  check('C3 the wall-clock limit is >= 180 s', CHARTER_WAIT_MS >= 180_000, String(CHARTER_WAIT_MS));
  {
    const jb = fs.readFileSync(path.join(SRC, 'ui/JourneyBar.ts'), 'utf8');
    const i = jb.indexOf('private async layCharter(');
    const body = jb.slice(i, jb.indexOf('\n  }\n', i));
    check('C4 layCharter waits through awaitCharter', /awaitCharter\(/.test(body));
    check('C4 ...returns false when neither the charter nor done was reached',
      /out\.kind === 'charter'[\s\S]*?return true;[\s\S]*?\}\s*[\s\S]*?return false;/.test(body));
    check('C4 ...and keeps no 60-step loop of its own', !/for \(let i = 0; i < 60/.test(body));
  }

  console.log(`\n  ${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
