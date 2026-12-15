/**
 * ui_street_talk.mjs - Towns B4, STREET TALK OVERHEARD in a real client: the lord standing in a
 *   town street, a talk handed to the street exactly as the idle pulse hands it (`scene_talk`),
 *   through SettlementTier's bench door (window.__streetTalkFixture) - under webdriver no pulse ever
 *   runs. Two pawns in earshot speak (bubbles over their heads, Join on them); one pawn out of
 *   earshot and one unknown cid speak too, and must hang nothing. The lines are BENCH TEXT only
 *   (a real line is always model-written). Stills at UI scale 1 (1920x1080).
 * Driven by look_bench (staging `fair`: any chartered town; the lord is teleported into it):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state fair \
 *     --script game/tools/ui_street_talk.mjs --out <dir> --show-ui --backend-port 8017 --vite-port 5181
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'street_talk.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  try {
    notes.teleport = await api('GET', `/api/dev/teleport/${info.town}`);
  } catch (err) {
    notes.teleport = String(err);
  }
  const settings = { ...job.settings, uiScale: 1, clickToContinue: false };
  const [w0, h0] = [job.width, job.height];
  [job.width, job.height] = [1920, 1080];
  const g = await openGame(browser, { settings, tag: 's1' });
  [job.width, job.height] = [w0, h0];
  const page = g.page;
  await page.waitForTimeout(1500);
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
  notes.street = await waitUntil(page, () => {
    const sc = window.__sovereign?.scene?.();
    return !!sc && sc.meshes.some((m) => /^wisp:life:.*:core$/.test(m.name)) && !!window.__streetTalkFixture;
  }, undefined, 60000);
  await page.waitForTimeout(3000);

  let cast = await page.evaluate(() => window.__streetTalkFixture?.());
  if (cast && cast.pawns.length && cast.pawns.filter((p) => p.d <= 22).length < 2) {
    // The gate is far from the street's folk: stand the lord among them and come back in.
    const near = cast.pawns[0];
    notes.posed = await api('POST', '/api/pose',
      { x: near.x + 4, z: near.z + 3, station: null, walked: 0, ref: info.town });
    await page.evaluate(() => window.__sovereign.goto('overworld', {}));
    await sleep(2500);
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
    await waitUntil(page, () => {
      const sc = window.__sovereign?.scene?.();
      return !!sc && sc.meshes.some((m) => /^wisp:life:.*:core$/.test(m.name)) && !!window.__streetTalkFixture;
    }, undefined, 60000);
    await page.waitForTimeout(3000);
    cast = await page.evaluate(() => window.__streetTalkFixture?.());
  }
  notes.cast = cast ? { lord: cast.lord, n: cast.pawns.length, first: cast.pawns.slice(0, 6) } : null;
  write();
  if (!cast || cast.pawns.length < 2) {
    notes.error = 'fewer than two pawns in the street';
    write();
    return;
  }
  const inEar = cast.pawns.filter((p) => p.d <= 22);
  const outEar = cast.pawns.find((p) => p.d > 26);
  notes.inEar = inEar.length;
  notes.outEar = outEar ?? null;
  if (inEar.length < 2) {
    notes.error = 'fewer than two pawns in earshot';
    write();
  }
  const a = inEar[0] ?? cast.pawns[0];
  const b = inEar[1] ?? cast.pawns[1];
  const mid = [(a.x + b.x + cast.lord.x) / 3, (a.z + b.z + cast.lord.z) / 3];
  await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 16), mid);
  await sleep(1500);
  await snap(g, 'street_talk_before');

  const lines = [
    { cid: a.cid, name: 'A townswoman', text: '[bench text] The bridge toll went up again.', whisper: false },
    ...(outEar ? [{ cid: outEar.cid, name: 'Far off', text: '[bench text] OUT OF EARSHOT - must not show', whisper: false }] : []),
    { cid: 'ch_nobody', name: 'Nobody', text: '[bench text] UNPLACED - must not show', whisper: false },
    { cid: b.cid, name: 'A carter', text: '[bench text] Aye, and the ferry with it.', whisper: false },
  ];
  await page.evaluate((talk) => window.__streetTalkFixture?.(talk),
    { sceneTalk: { key: `${a.cid}|${b.cid}`, joinable: true, lines } });
  await sleep(700);
  await snap(g, 'street_talk_first');
  await sleep(3300);
  await snap(g, 'street_talk_second');
  notes.bubbles = await page.evaluate(() => [...document.querySelectorAll('.speech-bubble, [class*="speech"]')]
    .map((el) => ({ cls: el.className, text: (el.textContent || '').slice(0, 120) }))
    .filter((x) => x.text));
  write();
}
