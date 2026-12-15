/**
 * ui_rites.mjs - Living Towns, the town's rites in a real client (11-12):
 *   1. the CALENDAR with a rite the lord has been asked to (the 'rite' kind: its mark, its list row,
 *      its legend) - a bench payload served over the real /api/calendar route (page.route), since
 *      the world copy holds no rite;
 *   2. the TALK with a parent at a baptism: the top-row chip "Stand godfather to <child>", then armed
 *      over the pen - a bench payload over the real chip-menu route (the server half is
 *      town_rites_probe).
 *   At UI scale 1 and 2 (a true 2x needs a 2560-wide window).
 * Driven by look_bench (staging keep, the Great Hall at 10:15):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state parley-open \
 *     --script game/tools/ui_rites.mjs --out <dir> --show-ui --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info, keepHome } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'rites.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
  if (!target) throw new Error(`nobody shares the Great Hall: ${JSON.stringify(info.npcs)}`);
  notes.target = target;

  for (const scale of [1, 2]) {
    const settings = { ...job.settings, uiScale: scale };
    const [w0, h0] = [job.width, job.height];
    if (scale === 2) [job.width, job.height] = [2560, 1440];
    const g = await openGame(browser, { settings, tag: `r${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    const out = {};

    // the bench payloads, over the real routes
    await page.route('**/api/calendar?*', async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      const days = body.days ?? [];
      const day = days[Math.min(5, days.length - 1)];
      if (day) {
        day.entries = [...(day.entries ?? []), {
          kind: 'rite', title: 'The baptism of Baby Bertramson in Ritesby', minute: 600, until: 660,
          place: 'The Church of Saint Michael', mine: true,
          who: [{ cid: 'x1', name: 'Bertram of Ritesby' }],
        }];
        out.railDay = day.iso;
      }
      await route.fulfill({ response: res, json: body });
    });
    await page.route('**/api/parley/chip_menu*', async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      body.rite_asks = { [target.id]: { rite_id: 'rite:baptism:bench', child_name: 'Baby Bertramson', rite: 'baptism' } };
      await route.fulfill({ response: res, json: body });
    });
    await page.waitForTimeout(2500);

    // 1. the calendar
    await page.keyboard.press('h');
    await page.waitForTimeout(1800);
    out.calendar = await page.evaluate(() => ({
      open: !!document.querySelector('.cal-cell'),
      rites: [...document.querySelectorAll('.cal-cell .k-rite')].length,
      legend: [...document.querySelectorAll('.cal-legend *')].map((e) => e.textContent?.trim()).filter(Boolean).join(' | '),
      zoom: getComputedStyle(document.querySelector('#ui')).zoom,
    }));
    await snap(g, `R${scale}0_calendar_month`);
    // the day, with its list row
    await page.evaluate((iso) => {
      const cells = [...document.querySelectorAll('.cal-cell')];
      const hit = cells.find((c) => c.querySelector('.k-rite')) ?? null;
      hit?.click();
    }, out.railDay);
    await page.waitForTimeout(900);
    out.dayRows = await page.evaluate(() => [...document.querySelectorAll('.cal-list *, .cal-day *')]
      .map((e) => e.textContent?.trim()).filter((t) => t && /baptism/i.test(t)).slice(0, 3));
    await snap(g, `R${scale}1_calendar_day`);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);

    // 2. the talk and the chip: in the keep's Great Hall, the way the parley-open state stands the lord
    await keepHome(g, info, `r${scale}`);
    out.talked = await page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
    out.up = await waitUntil(page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
    await page.waitForTimeout(2500);
    out.chip = await waitUntil(page, () => [...document.querySelectorAll('.dlg-chip')].some((b) => /godfather/i.test(b.textContent ?? '')), undefined, 20000);
    await snap(g, `R${scale}2_chip_on_the_row`);
    out.chipText = await page.evaluate(() => [...document.querySelectorAll('.dlg-chip')].map((b) => b.textContent?.trim()));
    await page.evaluate(() => [...document.querySelectorAll('.dlg-chip')].find((b) => /godfather/i.test(b.textContent ?? ''))?.click());
    await page.waitForTimeout(900);
    out.armed = await page.evaluate(() => (document.querySelector('.dialogue-panel')?.textContent ?? '').includes('Stand godfather'));
    await snap(g, `R${scale}3_chip_armed`);
    notes[`scale${scale}`] = out;
    write();
    await g.context.close();
  }
  write();
}
