/**
 * ui_gift_wear.mjs - GIFT AND WEAR in a real client (user 11-12: "if I buy something to give
 *   someone later, can I, and can they wear it?"). The staged lord carries a bought piece and
 *   wears another; the soul he gave a third to (his wife, else a household soul) stands in his
 *   Great Hall wearing it. Shot at UI scale 1 (1920x1080) and a true 2x (scale 2 at 2560x1440):
 *     G*0  a talk with her, the Offer drawer's "Give a thing": the picker, satchel things first,
 *          then his Clothes (the worn piece marked), the whole phrase on each pill's hover;
 *     G*1  her dossier's Look leaf: the Attire line names the garment she was given.
 * Driven by look_bench (staging giftwear, look_bench_states._stage_giftwear):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state giftwear \
 *     --script game/tools/ui_gift_wear.mjs --out <dir> --show-ui --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'gift_wear.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  write();
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const out = { pass };
    notes[`pass${pass.key}`] = out;
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `g${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    const K = pass.key;
    const step = async (name, fn) => {
      try {
        out[name] = await fn();
      } catch (e) {
        out[name] = { error: String(e).slice(0, 400) };
      }
      write();
    };
    await page.waitForTimeout(2500);
    const target = info.target;
    // Into the keep's Great Hall (the client opens on the map), with her stood there.
    await step('enter', async () => {
      await api('GET', `/api/dev/teleport/${info.hall}`);
      await api('GET', `/api/dev/place/${target}/${info.hall}`);
      await page.evaluate(([id, rid]) => window.__sovereign.goto('interior', { id, enteredRoomId: rid }),
        [info.keep, info.hall]);
      const ok = await waitUntil(page, () => (window.__sovereign.wheelTargets()?.npcs ?? []).length > 0
        || (window.__sovereign.wheelTargets()?.stations ?? []).length > 0, undefined, 60000);
      await sleep(3000);
      return { ok };
    });

    await step('picker', async () => {
      const talked = await page.evaluate((cid) => window.__sovereignTalk?.(cid), target);
      await waitUntil(page, () => !!document.querySelector('.dialogue-panel .dlg-tab-offer'), undefined, 30000);
      await sleep(2500);
      await page.click('.dialogue-panel .dlg-tab-offer').catch(async () => {
        await page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tab-offer')?.click());
      });
      await sleep(700);
      const hit = await page.evaluate(() => {
        const b = [...document.querySelectorAll('.dialogue-panel .dlg-tile')]
          .find((x) => /Give a thing/.test(x.textContent ?? ''));
        if (b) b.click();
        return !!b;
      });
      await sleep(700);
      // Offer to whom? (more than one in earshot): her.
      const who = await page.evaluate(() => {
        const cap = [...document.querySelectorAll('.dialogue-panel .dlg-drawer-caption')].map((c) => c.textContent);
        return cap;
      });
      if (who.some((c) => /whom/i.test(c ?? ''))) {
        await page.evaluate(() => document.querySelector('.dialogue-panel .dlg-drawer-ask .dlg-pill')?.click());
        await sleep(700);
      }
      const ok = await waitUntil(page, () => [...document.querySelectorAll('.dialogue-panel .dlg-drawer-caption')]
        .some((c) => /What will you hold out/.test(c.textContent ?? '')), undefined, 30000);
      await sleep(500);
      const pills = await page.evaluate(() => [...document.querySelectorAll('.dialogue-panel .dlg-drawer-ask .dlg-pill')]
        .map((b) => ({ label: b.textContent, title: b.title || null })));
      const subs = await page.evaluate(() => [...document.querySelectorAll('.dialogue-panel .dlg-drawer-sub')]
        .map((s) => s.textContent));
      const cloth = await page.$('.dialogue-panel .dlg-drawer-ask .dlg-pill[title]');
      if (cloth) {
        await cloth.scrollIntoViewIfNeeded().catch(() => undefined);
        await cloth.hover().catch(() => undefined);
      }
      await sleep(400);
      await snap(g, `G${K}0_give_a_thing_picker`);
      const zoomed = await page.evaluate(() => {
        const d = document.querySelector('.dialogue-panel');
        return d ? getComputedStyle(d.closest('#ui') ?? d).zoom : null;
      });
      return { talked, hit, ok, who, pills, subs, zoomed };
    });

    await step('attire', async () => {
      await page.keyboard.press('Escape').catch(() => undefined);
      await sleep(500);
      await page.evaluate(() => { try { if (window.__sovereign.menu.screen()) window.__sovereign.menu.resume(); } catch { /* none */ } });
      await page.evaluate((id) => window.__sovereign.dossier(id), target);
      await waitUntil(page, () => !!document.querySelector('.char-card-veil .dossier-tab'), undefined, 15000);
      await page.click('.char-card-veil .dossier-tab:has-text("Look")').catch(() => undefined);
      await sleep(800);
      const attire = await page.evaluate(() => {
        const t = [...document.querySelectorAll('.char-card-veil .cc-section-title')].find((x) => x.textContent === 'Attire');
        if (!t) return null;
        t.scrollIntoView({ block: 'center' });
        return t.parentElement?.querySelector('.dossier-prose')?.textContent ?? null;
      });
      await sleep(500);
      await snap(g, `G${K}1_her_attire`);
      return { attire };
    });

    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[g${K}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[giftwear] pass ${K}: ${JSON.stringify({ picker: out.picker?.pills, attire: out.attire, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
