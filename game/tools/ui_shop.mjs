/**
 * ui_shop.mjs - THE SHOP REDESIGN in a real client (user 11-11: "Do you not have to go into the
 *   shop to do some shopping?"): the lord in his county town on its market day, a Bakery and a
 *   Tailor raised, two orders at the Tailor (one ready). Shot at UI scale 1 (1920x1080) and a true
 *   2x (scale 2 at 2560x1440):
 *     S0  the town map: a shop's building menu, with no trade item;
 *     S1  a market stall: "Buy at her stall" and the stall panel;
 *     B*  inside the Bakery: the counter's wheel ("See the wares"), the keeper's card and wheel
 *         ("See his/her wares"), the Wares; a talk with the keeper (the parley window), its Asks
 *         drawer's "Show me your wares", and the counter opened over the talk;
 *     T*  inside the Tailor's: the counter opens at Your orders (Collect), the Wares, a refused
 *         piece's hover, the first step of Made to measure;
 *     E   the Economy book, for comparison, in the same session.
 * Driven by look_bench (staging shop, look_bench_states._stage_shop / _prepare_shop):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state shop \
 *     --script game/tools/ui_shop.mjs --out <dir> --show-ui --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'shop.json'), JSON.stringify(notes, null, 2));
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
    const menuText = () => page.evaluate(() => {
      const m = document.querySelector('.ctx-menu');
      if (!m || getComputedStyle(m).display === 'none') return null;
      return {
        title: m.querySelector('.ctx-title')?.textContent ?? null,
        items: [...m.querySelectorAll('.ctx-item')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
      };
    });
    const radialText = () => page.evaluate(() => {
      const m = document.querySelector('.radial-menu');
      if (!m || getComputedStyle(m).display === 'none') return null;
      return {
        title: m.querySelector('.radial-title')?.textContent ?? null,
        items: [...m.querySelectorAll('.radial-cell:not(.radial-hub-cell)')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
      };
    });
    const closeMenus = async () => {
      await page.keyboard.press('Escape').catch(() => undefined);
      await sleep(200);
      await page.mouse.click(6, Math.round(pass.size[1] / 2));
      await sleep(250);
      // Escape may have opened the pause menu: shut it again
      await page.evaluate(() => { try { if (window.__sovereign.menu.screen()) window.__sovereign.menu.resume(); } catch { /* none */ } });
      await sleep(150);
    };
    const panel = () => page.evaluate(() => {
      const f = document.querySelector('.tp-frame.sp');
      const open = !!f && getComputedStyle(f.parentElement).display !== 'none';
      const rect = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)]; };
      return open ? {
        sign: f.querySelector('.sp-sign')?.textContent ?? null,
        sub: f.querySelector('.sp-sub')?.textContent ?? null,
        tabs: [...f.querySelectorAll('.sp-tab')].map((x) => x.textContent.trim()),
        active: f.querySelector('.sp-tab.active')?.dataset.tab ?? null,
        rows: [...f.querySelectorAll('.sp-row')].map((x) => x.textContent.replace(/\s+/g, ' ').trim()).slice(0, 30),
        blank: f.querySelector('.lw-blank')?.textContent ?? null,
        frame: rect(f),
        underUi: !!f.closest('#ui'),
      } : null;
    });
    // OPEN, not merely drawn once: a closed panel keeps its last leaf in the DOM under a hidden veil.
    const panelOpen = () => waitUntil(page, () => {
      const f = document.querySelector('.tp-frame.sp');
      return !!f && getComputedStyle(f.parentElement).display !== 'none'
        && !!f.querySelector('.sp-body .sp-intro, .lw-blank');
    }, undefined, 60000);
    const closePanel = async () => {
      await page.evaluate(() => document.querySelector('.tp-frame.sp .sp-close')?.click());
      await sleep(300);
    };
    const clickMenu = (re) => page.evaluate((src) => {
      const r = new RegExp(src);
      const b = [...document.querySelectorAll('.ctx-menu .ctx-item')].find((x) => r.test(x.textContent ?? ''));
      if (b) b.click();
      return !!b;
    }, re.source);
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
    const rightClickSoul = async (cid, dist = 9) => {
      const w = await page.evaluate((id) => window.__sovereign.follow.worldOf(id), cid);
      if (!w) return null;
      await page.evaluate(([x, z, d]) => window.__sovereign.view(x, z, d), [w.x, w.z, dist]);
      await sleep(1200);
      const s = await page.evaluate((id) => window.__sovereign.follow.screenOf(id), cid);
      if (!s) return null;
      await page.mouse.click(Math.round(s.x), Math.round(s.y + 6), { button: 'right' });
      await sleep(500);
      return { screen: s, menu: await menuText() };
    };
    const enter = async (sid) => {
      const t = await api('POST', '/api/room/travel', { room_id: sid });
      await page.evaluate(([id, rid]) => window.__sovereign.goto('interior', { id, enteredRoomId: rid }), [sid, t?.room_id]);
      await waitUntil(page, () => (window.__sovereign.wheelTargets()?.stations ?? []).length > 0, undefined, 60000);
      await sleep(2500);
      return t;
    };
    await page.waitForTimeout(1500);

    // The makers first, while their shops are open (a draper keeps the holy office late in the
    // afternoon: the counter's wheel then greys See the wares, as it should).
    // ---- T: inside the Tailor's ----------------------------------------------------------
    const tai = info.shops?.tailor;
    if (tai?.sid) {
      await step('tailorEnter', () => enter(tai.sid));
      await step('tailorCounter', async () => {
        const t = await page.evaluate(() => window.__sovereign.wheelTargets());
        const st = (t?.stations ?? []).find((s) => /counter/i.test(s.name ?? ''))
          ?? (t?.stations ?? []).find((s) => /workbench|desk/i.test(s.name ?? ''));
        if (!st) return { stations: t?.stations };
        await page.evaluate((id) => window.__sovereign.wheel('object', id), st.id);
        await sleep(600);
        const r = await radialText();
        await snap(g, `T${K}0_tailor_counter_wheel`);
        const clicked = await clickRadial(/See the wares/);
        const ok = clicked && await panelOpen();
        await sleep(800);
        const pv = await panel();
        await snap(g, `T${K}1_tailor_opens_orders`);
        return { station: st, radial: r, clicked, ok, panel: pv };
      });
      await step('tailorWares', async () => {
        await page.click('.tp-frame.sp .sp-tab[data-tab="wares"]').catch(() => undefined);
        await sleep(500);
        const pv = await panel();
        await snap(g, `T${K}2_tailor_wares`);
        const off = await page.$('.tp-frame.sp .sp-row.sp-off[data-tip]') ?? await page.$('.tp-frame.sp .sp-row[data-tip]');
        let tip = null;
        if (off) {
          await off.hover();
          await sleep(400);
          tip = await page.evaluate(() => document.querySelector('.sp-tip.on')?.textContent ?? null);
          await snap(g, `T${K}3_tailor_hover`);
        }
        return { panel: pv, tip };
      });
      const quoted = () => waitUntil(page, () => {
        const q = document.querySelector('.tp-frame.sp .sp-quote:not([hidden])');
        return !!q && !q.querySelector('.sp-dim');
      }, undefined, 15000);
      const clickSp = (sel) => page.click(`.tp-frame.sp ${sel}`).then(() => true, () => false);
      await step('tailorMake', async () => {
        await page.mouse.move(4, 4);
        await clickSp('.sp-tab[data-tab="make"]');
        await quoted();
        await snap(g, `T${K}4_tailor_make_piece`);
        const v = await api('GET', `/api/trade/shop/${tai.sid}`);
        const kinds = v?.commission?.kinds ?? [];
        const rich = kinds.find((k) => k.patterns.length > 1 && k.trims.length && k.dyeable)
          ?? kinds.find((k) => k.fabrics.length > 1) ?? kinds[0];
        const done = [];
        if (rich) {
          await clickSp(`.sp-opt[data-ax="g"][data-v="${rich.g}"]`);
          await quoted();
          if (await clickSp('.sp-step[data-step="cloth"]')) {
            await sleep(300);
            const fab = rich.fabrics[rich.fabrics.length - 1];
            await clickSp(`.sp-opt[data-ax="fabric"][data-v="${fab}"]`);
            if (rich.patterns.includes('striped')) await clickSp('.sp-opt[data-ax="pattern"][data-v="striped"]');
            await quoted();
            await snap(g, `T${K}5_step_cloth`);
            done.push('cloth');
            if (await clickSp('.sp-step[data-step="colour"]')) {
              await sleep(300);
              const dyes = rich.dyes[fab] ?? [];
              if (dyes.length) await clickSp(`.sp-opt[data-ax="dye"][data-v="${dyes[Math.min(2, dyes.length - 1)]}"]`);
              await quoted();
              await snap(g, `T${K}6_step_colour`);
              done.push('colour');
            }
          }
          if (await clickSp('.sp-step[data-step="finish"]')) {
            await sleep(300);
            if (rich.trims.length) await clickSp(`.sp-opt[data-ax="trim"][data-v="${rich.trims[0]}"]`);
            await quoted();
            await snap(g, `T${K}7_step_finish`);
            if (await clickSp('.sp-barred-t')) {
              await sleep(300);
              await page.evaluate(() => { const b = document.querySelector('.tp-frame.sp .sp-body'); if (b) b.scrollTop = b.scrollHeight; });
              await sleep(200);
              await snap(g, `T${K}8_step_finish_barred`);
            }
            done.push('finish');
          }
          if (await clickSp('.sp-step[data-step="confirm"]')) {
            await quoted();
            await sleep(400);
            await snap(g, `T${K}9_step_confirm`);
            done.push('confirm');
          }
        }
        return { rich: rich?.g, done };
      });
      await step('tailorOrders', async () => {
        if (K === '1') {
          const before = (await api('GET', `/api/trade/shop/${tai.sid}`)).orders.length;
          await page.dblclick('.tp-frame.sp .sp-place').catch(() => undefined);
          await waitUntil(page, () => !!document.querySelector('.tp-frame.sp .sp-tab.active[data-tab="orders"]'), undefined, 20000);
          await sleep(700);
          const after = (await api('GET', `/api/trade/shop/${tai.sid}`)).orders.length;
          await snap(g, `T${K}a_after_place`);
          if (await page.$('.tp-frame.sp .sp-collect')) {
            await page.dblclick('.tp-frame.sp .sp-collect');
            await sleep(1500);
            await snap(g, `T${K}b_after_collect`);
          }
          return { before, after, exactlyOne: after === before + 1 };
        }
        return 'pass 2: no order placed';
      });
      await closePanel();
    }

    // ---- M / F: the mercer's showpieces and the smith's better grade, from inside ------------
    const openHere = async () => {
      const t = await page.evaluate(() => window.__sovereign.wheelTargets());
      const st = (t?.stations ?? []).find((s) => /counter/i.test(s.name ?? ''))
        ?? (t?.stations ?? []).find((s) => /workbench|desk/i.test(s.name ?? ''));
      if (!st) return false;
      await page.evaluate((id) => window.__sovereign.wheel('object', id), st.id);
      await sleep(600);
      return (await clickRadial(/See the wares/)) && panelOpen();
    };
    const mer = info.shops?.mercer;
    if (mer?.sid) {
      await step('mercer', async () => {
        await enter(mer.sid);
        const ok = await openHere();
        await sleep(600);
        await page.click('.tp-frame.sp .sp-tab[data-tab="wares"]').catch(() => undefined);
        await sleep(400);
        const off = await page.$('.tp-frame.sp .sp-row.sp-off[data-tip]');
        let tip = null;
        if (off) {
          await off.hover();
          await sleep(400);
          tip = await page.evaluate(() => document.querySelector('.sp-tip.on')?.textContent ?? null);
        }
        await snap(g, `M${K}0_mercer_refused_hover`);
        await closePanel();
        return { ok, tip, panel: await panel() };
      });
    }
    const smi = info.shops?.smith;
    if (smi?.sid) {
      await step('smith', async () => {
        await enter(smi.sid);
        const ok = await openHere();
        await sleep(600);
        if (await page.$('.tp-frame.sp .sp-tab[data-tab="make"]')) {
          await page.evaluate(() => document.querySelector('.tp-frame.sp .sp-tab[data-tab="make"]')?.click());
          await waitUntil(page, () => {
            const q = document.querySelector('.tp-frame.sp .sp-quote:not([hidden])');
            return !!q && !q.querySelector('.sp-dim');
          }, undefined, 15000);
        }
        await snap(g, `F${K}0_smith_piece`);
        await closePanel();
        return { ok };
      });
    }

    // ---- S0: the town map, a shop's building menu ------------------------------------------
    // the lord back in the street (an earlier pass left him inside the draper's)
    await api('GET', `/api/dev/teleport/${info.town}`);
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
    await waitUntil(page, () => {
      const sc = window.__sovereign?.scene?.();
      return !!sc && sc.meshes.some((m) => /^wisp:life:.*:core$/.test(m.name));
    }, undefined, 60000);
    await sleep(3000);
    await step('townMenu', async () => {
      const b = info.shops?.bakery;
      if (!b) return 'no bakery lot';
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 34), [b.x, b.z]);
      await sleep(1500);
      const cx = Math.round(pass.size[0] / 2);
      const cy = Math.round(pass.size[1] / 2);
      const hit = await page.evaluate(([x, y]) => window.__sovereign.pickAt(x, y), [cx, cy]);
      await page.mouse.click(cx, cy, { button: 'right' });
      await sleep(700);
      const m = await menuText();
      const card = await page.evaluate(() => {
        const c = document.querySelector('.place-card');
        return c && getComputedStyle(c).display !== 'none' ? c.textContent.replace(/\s+/g, ' ').trim().slice(0, 400) : null;
      });
      await snap(g, `S${K}0_town_building_menu`);
      await closeMenus();
      return { hit, menu: m, card };
    });

    // ---- S1: a market stall --------------------------------------------------------------
    await step('stall', async () => {
      const life = await api('GET', `/api/world/settlement/${info.town}/life`);
      const atMarket = (life.people ?? []).filter((p) => p.activity === 'At the market');
      const sellers = atMarket.filter((p) => p.stall);
      out.marketCounts = { people: (life.people ?? []).length, atMarket: atMarket.length, sellers: sellers.length,
        acts: [...new Set((life.people ?? []).map((p) => p.activity))].slice(0, 12) };
      for (const p of sellers.slice(0, 16)) {
        const r = await rightClickSoul(p.id, 22);
        if (!r?.menu || !r.menu.items.some((t) => /^Buy at (her|his) stall/.test(t))) {
          await closeMenus();
          continue;
        }
        await snap(g, `S${K}1_stall_menu`);
        await clickMenu(/Buy at (her|his) stall/);
        const ok = await panelOpen();
        await sleep(800);
        const pv = await panel();
        await snap(g, `S${K}2_stall_panel`);
        await closePanel();
        return { seller: p.id, menu: r.menu, ok, panel: pv };
      }
      return 'no seller with a stall menu';
    });

    // ---- B: inside the Bakery ------------------------------------------------------------
    const bak = info.shops?.bakery;
    if (bak?.sid) {
      await step('bakeryEnter', () => enter(bak.sid));
      let room = await api('GET', '/api/room');
      out.bakeryShop = room?.shop ?? null;
      const keeper = room?.shop?.keeper ?? null;
      // the keeper behind his counter for the shots (he may be in the backroom or abed upstairs)
      if (keeper && !(room?.npcs ?? []).some((n) => n.id === keeper.id)) {
        out.keeperPlaced = await api('GET', `/api/dev/place/${keeper.id}/${room.player_room}`);
        await step('bakeryReenter', () => enter(bak.sid));
        room = await api('GET', '/api/room');
        out.keeperHere = (room?.npcs ?? []).some((n) => n.id === keeper.id);
      }
      await step('counterWheel', async () => {
        const t = await page.evaluate(() => window.__sovereign.wheelTargets());
        const st = (t?.stations ?? []).find((s) => /counter/i.test(s.name ?? ''))
          ?? (t?.stations ?? []).find((s) => /workbench|desk/i.test(s.name ?? ''));
        if (!st) return { stations: t?.stations };
        await page.evaluate((id) => window.__sovereign.wheel('object', id), st.id);
        await sleep(600);
        const r = await radialText();
        await snap(g, `B${K}0_counter_wheel`);
        await closeMenus();
        return { station: st, radial: r };
      });
      if (keeper) {
        await step('keeperCard', async () => {
          const r = await rightClickSoul(keeper.id, 8);
          await snap(g, `B${K}1_keeper_card`);
          await closeMenus();
          return r;
        });
        await step('keeperWheel', async () => {
          await page.evaluate((id) => window.__sovereign.wheel('person', id), keeper.id);
          await sleep(600);
          const r = await radialText();
          await snap(g, `B${K}2_keeper_wheel`);
          await closeMenus();
          return r;
        });
        await step('bakerWares', async () => {
          const r = await rightClickSoul(keeper.id, 8);
          const clicked = await clickMenu(/^See (his|her) wares/);
          const ok = clicked && await panelOpen();
          await sleep(700);
          const pv = await panel();
          await snap(g, `B${K}3_baker_wares`);
          await closePanel();
          return { menu: r?.menu, clicked, ok, panel: pv };
        });
        await step('parley', async () => {
          await rightClickSoul(keeper.id, 8);
          await clickMenu(/^Speak with them/);
          const ok = await waitUntil(page, () => {
            const d = document.querySelector('.dialogue-panel');
            return !!d && getComputedStyle(d).display !== 'none' && d.getBoundingClientRect().height > 50;
          }, undefined, 60000);
          await sleep(2500);
          await snap(g, `B${K}4_parley_open`);
          // crime-flow G: the book docks the Matters page; the talk's asks are on it (.pmw-asks)
          await page.click('.dialogue-panel .dlg-tab-matters').catch(() => undefined);
          await waitUntil(page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
          await sleep(700);
          const tile = await page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-tile')]
            .map((x) => x.textContent.trim()));
          await snap(g, `B${K}5_parley_asks_wares`);
          const hit = await page.evaluate(() => {
            const b = [...document.querySelectorAll('.pmw-asks .dlg-tile')].find((x) => /Show me your wares/.test(x.textContent ?? ''));
            if (b) b.click();
            return !!b;
          });
          const pok = hit && await panelOpen();
          await sleep(700);
          await snap(g, `B${K}6_wares_over_talk`);
          await closePanel();
          return { ok, tiles: tile, hit, pok };
        });
      }
    }

    // ---- E: the Economy book, in the same session -----------------------------------------
    await step('economy', async () => {
      await page.keyboard.press('g');
      await sleep(2500);
      await snap(g, `E${K}0_economy_book`);
      await page.keyboard.press('Escape');
      await sleep(400);
      return true;
    });

    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[s${K}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[shop] pass ${K}: ${JSON.stringify({ town: out.townMenu?.menu, stall: !!out.stall?.ok, counter: out.counterWheel?.radial, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
