/**
 * ui_jewel.mjs - THE JEWELLER'S CLIENT (11-12) in a real client: the lord INSIDE a city's Jeweler
 *   (look_bench_states._stage_jewel / _prepare_jewel), with three rings, a chain and a circlet of
 *   his own. Shot at UI scale 1 (1920x1080) and a true 2x (scale 2 at 2560x1440):
 *     J*0  the Wares (the week's jewellery shelf, the old silver goods), J*1 a piece's hover;
 *     J*2  Made to measure: The piece;  J*3 The metal (gold chosen; barred rungs greyed, if any);
 *     J*4  The stone (optional) (a stone chosen);  J*5 The engraving: the chips;
 *     J*6  the name chip opened (the names, kin first);  J*7 a name chosen;  J*8 Confirm;
 *     W*0  the Wardrobe at its jewellery place;  W*1 two rings chosen (the second on ring_2);
 *     W*2  after Put these on: both rings worn.
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state jewel \
 *     --script game/tools/ui_jewel.mjs --out <dir> --show-ui --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'jewel.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  write();
  const jw = info.jeweler;
  if (!jw?.sid) {
    notes.error = 'no Jeweler found in the cities tried';
    write();
    return;
  }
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
    const g = await openGame(browser, { settings, tag: `s${pass.key}` });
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
    const clickRadial = async (re) => {
      const at = await page.evaluate((src) => {
        const r = new RegExp(src);
        const b = [...document.querySelectorAll('.radial-menu .radial-cell')].find((x) => r.test(x.textContent ?? ''));
        if (!b) return null;
        const q = (b.querySelector('.radial-label') ?? b).getBoundingClientRect();
        return [q.x + q.width / 2, q.y + q.height / 2];
      }, re.source);
      if (!at) return false;
      await page.mouse.click(Math.round(at[0]), Math.round(at[1]));
      return true;
    };
    const radialText = () => page.evaluate(() => {
      const m = document.querySelector('.radial-menu');
      if (!m || getComputedStyle(m).display === 'none') return null;
      return [...m.querySelectorAll('.radial-cell:not(.radial-hub-cell)')].map((x) => x.textContent.replace(/\s+/g, ' ').trim());
    });
    const panelOpen = () => waitUntil(page, () => {
      const f = document.querySelector('.tp-frame.sp');
      return !!f && getComputedStyle(f.parentElement).display !== 'none'
        && !!f.querySelector('.sp-body .sp-intro, .lw-blank');
    }, undefined, 60000);
    const panel = () => page.evaluate(() => {
      const f = document.querySelector('.tp-frame.sp');
      if (!f) return null;
      return {
        sign: f.querySelector('.sp-sign')?.textContent ?? null,
        tabs: [...f.querySelectorAll('.sp-tab')].map((x) => x.textContent.trim()),
        steps: [...f.querySelectorAll('.sp-step')].map((x) => x.textContent.trim()),
        rows: [...f.querySelectorAll('.sp-row')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()).slice(0, 30),
        opts: [...f.querySelectorAll('.sp-opt')].map((x) => `${x.disabled ? '[off] ' : ''}${x.classList.contains('on') ? '* ' : ''}${x.textContent.replace(/\s+/g, ' ').trim()}`).slice(0, 40),
        quote: f.parentElement.querySelector('.sp-quote:not([hidden])')?.textContent?.replace(/\s+/g, ' ').trim() ?? null,
        facts: f.querySelector('.sp-facts')?.textContent?.replace(/\s+/g, ' ').trim() ?? null,
        underUi: !!f.closest('#ui'),
      };
    });
    const quoted = () => waitUntil(page, () => {
      const q = document.querySelector('.tp-frame.sp .sp-quote:not([hidden])');
      return !!q && !q.querySelector('.sp-dim');
    }, undefined, 15000).catch(() => false);
    const clickSp = (sel) => page.click(`.tp-frame.sp ${sel}`).then(() => true, () => false);
    await page.waitForTimeout(1500);

    await step('enter', async () => {
      const t = await api('POST', '/api/room/travel', { room_id: jw.sid });
      await page.evaluate(([id, rid]) => window.__sovereign.goto('interior', { id, enteredRoomId: rid }), [jw.sid, t?.room_id]);
      await waitUntil(page, () => (window.__sovereign.wheelTargets()?.stations ?? []).length > 0, undefined, 60000);
      await sleep(2500);
      return { room: t?.room_id };
    });
    await step('wares', async () => {
      const t = await page.evaluate(() => window.__sovereign.wheelTargets());
      const st = (t?.stations ?? []).find((s) => /counter/i.test(s.name ?? ''))
        ?? (t?.stations ?? []).find((s) => /workbench|desk|bench/i.test(s.name ?? ''));
      if (!st) return { stations: t?.stations };
      await page.evaluate((id) => window.__sovereign.wheel('object', id), st.id);
      await sleep(600);
      const radial = await radialText();
      const clicked = await clickRadial(/See the wares/);
      const ok = clicked && await panelOpen();
      await sleep(800);
      await page.click('.tp-frame.sp .sp-tab[data-tab="wares"]').catch(() => undefined);
      await sleep(500);
      const pv = await panel();
      await snap(g, `J${K}0_wares`);
      const row = await page.$('.tp-frame.sp .sp-row[data-tip]');
      let tip = null;
      if (row) {
        await row.hover();
        await sleep(400);
        tip = await page.evaluate(() => document.querySelector('.sp-tip.on')?.textContent ?? null);
        await snap(g, `J${K}1_wares_hover`);
      }
      return { station: st, radial, clicked, ok, panel: pv, tip };
    });
    await step('make', async () => {
      await page.mouse.move(4, 4);
      if (!(await clickSp('.sp-tab[data-tab="make"]'))) return 'no Made to measure tab';
      await quoted();
      const v = await api('GET', `/api/trade/shop/${jw.sid}`);
      const cm = v?.commission ?? {};
      const kinds = cm.kinds ?? [];
      const rich = kinds.find((k) => k.g === 'plain_ring') ?? kinds.find((k) => k.trims.length) ?? kinds[0];
      const done = { menu: { jewel: cm.jewel, engravings: (cm.engravings ?? []).map((e) => e.kind), forbidden: cm.forbidden } };
      if (!rich) return done;
      await clickSp(`.sp-opt[data-ax="g"][data-v="${rich.g}"]`);
      await quoted();
      done.piece = await panel();
      await snap(g, `J${K}2_piece`);
      if (await clickSp('.sp-step[data-step="cloth"]')) {
        await sleep(300);
        const metal = rich.fabrics.includes('gold') ? 'gold' : rich.fabrics[rich.fabrics.length - 1];
        await clickSp(`.sp-opt[data-ax="fabric"][data-v="${metal}"]`);
        await quoted();
        done.metal = await panel();
        await snap(g, `J${K}3_metal`);
      }
      if (await clickSp('.sp-step[data-step="finish"]')) {
        await sleep(300);
        const stone = rich.trims.includes('sapphire') ? 'sapphire' : rich.trims[rich.trims.length - 1];
        if (stone) await clickSp(`.sp-opt[data-ax="trim"][data-v="${stone}"]`);
        await quoted();
        done.stone = await panel();
        await snap(g, `J${K}4_stone`);
      }
      if (await clickSp('.sp-step[data-step="engrave"]')) {
        await sleep(300);
        await quoted();
        done.engrave = await panel();
        await snap(g, `J${K}5_engraving_chips`);
        if (await clickSp('.sp-opt[data-ax="engr"][data-v="name"]')) {
          await sleep(400);
          done.names = await panel();
          await snap(g, `J${K}6_engraving_names`);
          const names = await page.$$('.tp-frame.sp .sp-opt[data-ax="ename"]');
          if (names.length) {
            await names[Math.min(1, names.length - 1)].click();
            await quoted();
            await sleep(300);
            done.named = await panel();
            await snap(g, `J${K}7_engraving_name_chosen`);
          }
        }
      }
      if (await clickSp('.sp-step[data-step="confirm"]')) {
        await quoted();
        await sleep(500);
        done.confirm = await panel();
        await snap(g, `J${K}8_confirm`);
      }
      return done;
    });
    await page.evaluate(() => document.querySelector('.tp-frame.sp .sp-close')?.click());
    await sleep(400);

    // ---- W: the Wardrobe, at its jewellery place ------------------------------------------
    const wd = () => page.evaluate(() => {
      const r = document.querySelector('.wardrobe-panel');
      if (!r || getComputedStyle(r).display === 'none') return null;
      return {
        places: [...r.querySelectorAll('.wd-place')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
        owned: [...r.querySelectorAll('.wd-owned > *')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()).slice(0, 30),
        see: r.querySelector('.wd-see-text')?.textContent ?? null,
        status: r.querySelector('.wd-status')?.textContent ?? null,
      };
    });
    await step('wardrobe', async () => {
      let how = 'wheel';
      await page.evaluate(() => window.__sovereign.wheel('self'));
      await sleep(600);
      const radial = await radialText();
      let opened = await clickRadial(/^\s*Dress(…|\.\.\.)?\s*$|Wardrobe/);
      await sleep(400);
      if (!opened || !(await wd())) {
        // no Dress wedge in this room: the panel itself, as the wedge opens it
        how = 'module';
        await page.keyboard.press('Escape').catch(() => undefined);
        await page.evaluate(async () => {
          try { if (window.__sovereign.menu.screen()) window.__sovereign.menu.resume(); } catch { /* none */ }
          const { wardrobePanel } = await import('/src/ui/WardrobePanel.ts');
          const { BackendAPI } = await import('/src/net/BackendAPI.ts');
          wardrobePanel().open(new BackendAPI(), { mode: 'chamber' });
        });
      }
      await waitUntil(page, () => !!document.querySelector('.wardrobe-panel .wd-card'), undefined, 30000);
      await sleep(500);
      const atJewel = await page.evaluate(() => {
        const b = [...document.querySelectorAll('.wardrobe-panel .wd-place')].find((x) => /Jewellery/.test(x.textContent ?? ''));
        if (b) b.click();
        return !!b;
      });
      await sleep(600);
      const w0 = await wd();
      await snap(g, `W${K}0_wardrobe_jewellery`);
      // two rings: the first on the free ring slot, the second on the second ring
      const picked = await page.evaluate(() => {
        const cards = [...document.querySelectorAll('.wardrobe-panel .wd-owned .wd-card:not(.wd-none)')];
        const rings = cards.filter((c) => /ring/i.test(c.querySelector('.wd-card-name')?.textContent ?? '')
          && !/brooch|arm-ring/i.test(c.querySelector('.wd-card-name')?.textContent ?? ''));
        return rings.map((c) => c.querySelector('.wd-card-name')?.textContent ?? '');
      });
      // pass 2 opens on the rings pass 1 put on (worn now): its W0 is the 2x "both worn"
      for (let i = 0; i < (K === '1' ? 2 : 0); i++) {
        // the first ring not yet chosen (two rings may share the noun "Ring")
        await page.evaluate(() => {
          const cards = [...document.querySelectorAll('.wardrobe-panel .wd-owned .wd-card:not(.wd-none):not(.chosen)')]
            .filter((c) => /^(Ring|Signet ring)$/.test(c.querySelector('.wd-card-name')?.textContent ?? ''));
          cards[0]?.click();
        });
        await sleep(500);
      }
      await sleep(600);
      const w1 = await wd();
      if (K === '1') await snap(g, `W${K}1_two_rings_chosen`);
      else {
        // at 2x the list scrolls: bring the two rings into view
        await page.evaluate(() => {
          const subs = [...document.querySelectorAll('.wardrobe-panel .wd-sub-slot')];
          const ring = subs.find((x) => /^Ring$/.test(x.textContent ?? ''));
          ring?.scrollIntoView({ block: 'start' });
        });
        await sleep(400);
        await snap(g, `W${K}1_two_rings_worn_scrolled`);
      }
      let w2 = null;
      let worn = null;
      if (K === '1') {
        await page.click('.wardrobe-panel .wd-foot:not(.wd-pack-foot) .wd-put-on').catch(() => undefined);
        await sleep(2000);
        await page.evaluate(() => {
          const b = [...document.querySelectorAll('.wardrobe-panel .wd-place')].find((x) => /Jewellery/.test(x.textContent ?? ''));
          if (b) b.click();
        });
        await sleep(600);
        w2 = await wd();
        worn = (await api('GET', '/api/wardrobe'))?.worn ?? null;
        await snap(g, `W${K}2_two_rings_worn`);
      }
      return { how, radial, atJewel, picked, w0, w1, w2, worn };
    });

    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[s${K}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[jewel] pass ${K}: ${JSON.stringify({ wares: !!out.wares?.ok, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
