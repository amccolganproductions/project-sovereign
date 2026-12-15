/**
 * ui_market_stall.mjs - Living Towns WP-M2 (M1), buying at a stall in a real client (11-11):
 *   the lord in his county's town on its market day at 13:30; a seller stood behind a stall is
 *   right-clicked (the menu with "Buy at her stall"), a shopper at the market is right-clicked
 *   (no such row), and "Buy at her stall" walks him over and opens the stall panel - at UI scale
 *   1 (1920x1080) and a true 2x (scale 2 at 2560x1440).
 * Driven by look_bench (staging stall, look_bench_states._stage_stall):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state stall \
 *     --script game/tools/ui_market_stall.mjs --out <dir> --show-ui \
 *     --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'market_stall.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const out = { pass };
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `s${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(1500);
    // the lord stands in the town (prepare teleported him); the client opens on the atlas
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
    out.street = await waitUntil(page, () => {
      const sc = window.__sovereign?.scene?.();
      return !!sc && sc.meshes.some((m) => /^wisp:life:.*:core$/.test(m.name));
    }, undefined, 60000);
    await page.waitForTimeout(3000);
    const life = await api('GET', `/api/world/settlement/${info.town}/life`);
    const atMarket = (life.people ?? []).filter((p) => p.activity === 'At the market');
    out.atMarket = atMarket.length;
    out.withStall = atMarket.filter((p) => p.stall).length;

    const menuText = () => page.evaluate(() => {
      const m = document.querySelector('.ctx-menu');
      if (!m || getComputedStyle(m).display === 'none') return null;
      return {
        title: m.querySelector('.ctx-title')?.textContent ?? null,
        items: [...m.querySelectorAll('.ctx-item')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
        underUi: !!m.closest('#ui'),
        zoom: getComputedStyle(m).zoom,
        rect: (() => { const b = m.getBoundingClientRect(); return [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)]; })(),
      };
    });
    const closeMenu = async () => {
      await page.mouse.click(8, Math.round(pass.size[1] / 2));
      await sleep(250);
    };
    const rightClickSoul = async (cid) => {
      const w = await page.evaluate((id) => window.__sovereign.follow.worldOf(id), cid);
      if (!w) return null;
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 22), [w.x, w.z]);
      await sleep(1200);
      const s = await page.evaluate((id) => window.__sovereign.follow.screenOf(id), cid);
      if (!s) return null;
      // the core sits at the wisp's chest: click a little below it, on the body
      const hit = await page.evaluate(([x, y]) => window.__sovereign.pickAt(x, y), [s.x, s.y + 6]);
      await page.mouse.click(Math.round(s.x), Math.round(s.y + 6), { button: 'right' });
      await sleep(500);
      return { screen: s, hit, menu: await menuText() };
    };

    // 1. a seller behind a stall: the menu with "Buy at her stall"
    let sellerShot = null;
    let shopperShot = null;
    for (const p of atMarket) {
      const r = await rightClickSoul(p.id);
      if (!r?.menu) {
        await closeMenu();
        continue;
      }
      const buy = r.menu.items.find((t) => /^Buy at (her|his) stall/.test(t));
      if (buy && !sellerShot) {
        sellerShot = { id: p.id, ...r };
        await snap(g, `S${pass.key}0_seller_menu`);
        // 2. Buy at her stall: the walk, then the stall panel
        await page.evaluate(() => {
          const b = [...document.querySelectorAll('.ctx-menu .ctx-item')]
            .find((x) => /Buy at (her|his) stall/.test(x.textContent ?? ''));
          b?.click();
        });
        out.panelOpen = await waitUntil(page, () => !!document.querySelector('.trade-panel .tc-counter'), undefined, 90000);
        await sleep(800);
        out.panel = await page.evaluate(() => {
          const r = document.querySelector('.trade-panel:not(.dice-panel):not(.room-booking)');
          const f = r?.querySelector('.tp-frame');
          const rect = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)]; };
          return {
            underUi: !!r?.closest('#ui'),
            title: f?.querySelector('.tp-title')?.textContent ?? null,
            frame: rect(f),
            labels: [...(f?.querySelectorAll('.tp-label') ?? [])].map((x) => x.textContent),
            rows: [...(f?.querySelectorAll('.tp-body > div > span:first-child, .tp-body div[style*="space-between"] > span:first-child') ?? [])].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
            note: f?.querySelector('.tr-note')?.textContent ?? null,
            text: f?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 600) ?? null,
          };
        });
        await snap(g, `S${pass.key}1_stall_panel`);
        await page.evaluate(() => document.querySelector('.trade-panel .tp-close')?.click());
        await sleep(400);
      } else if (!buy && !shopperShot) {
        shopperShot = { id: p.id, ...r };
        await snap(g, `S${pass.key}2_shopper_menu`);
        await closeMenu();
      } else {
        await closeMenu();
      }
      if (sellerShot && shopperShot) break;
    }
    out.seller = sellerShot;
    out.shopper = shopperShot;
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[s${pass.key}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`pass${pass.key}`] = out;
    write();
    log(`[stall] pass ${pass.key}: ${JSON.stringify({ atMarket: out.atMarket, seller: !!sellerShot, shopper: !!shopperShot, panel: out.panel?.title, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
