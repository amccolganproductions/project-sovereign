/**
 * ui_town_services.mjs - TOWN SERVICES II in a real client (Living Towns, 11-12): the post house's
 *   "Hire a rider" window (one of the lord's letters lying in the nook, with a road to ride), the
 *   stables' "Stable a horse" window (one horse his own, one kept three nights), and the talk's
 *   "Ask for a loan" tiles (a Market Warden and a rich miser in his hall, each with its sums and the
 *   monthly rate their regard sets). Shot at UI scale 1 (1920x1080) and scale 2 (1280x720).
 *   The lord's SERVER location is moved to the post house / the stables (the windows read where he
 *   stands, and the server gates on it); the client scene stays in his hall - the look bench's hook
 *   (window.__sovereignServices, InteriorTier) opens the windows.
 * Driven by look_bench (staging services, look_bench_states._stage_services / _prepare_services):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state services \
 *     --script game/tools/ui_town_services.mjs --out <dir> --show-ui --backend-port 8014 --vite-port 5178
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'town_services.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  write();
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [1280, 720] },
  ];
  for (const pass of passes) {
    const out = { pass };
    notes[`pass${pass.key}`] = out;
    const K = pass.key;
    const settings = { ...job.settings, uiScale: pass.scale };
    const open = async (tag) => {
      const [w0, h0] = [job.width, job.height];
      [job.width, job.height] = pass.size;
      const g = await openGame(browser, { settings, tag });
      [job.width, job.height] = [w0, h0];
      await g.page.waitForTimeout(2500);
      return g;
    };
    const step = async (name, fn) => {
      try {
        out[name] = await fn();
      } catch (e) {
        out[name] = { error: String(e).slice(0, 400) };
      }
      write();
    };

    // A. the talk, the lord standing in his hall as the staging left him: scale 1 asks the Market
    //    Warden, scale 2 the miser; the Matters drawer shows the loan tiles, one is armed.
    {
      const g = await open(`tl${K}`);
      const page = g.page;
      await ctx.keepHome(g, info, `tl${K}`);
      const key = K === '1' ? 'warden' : 'miser';
      const cid = K === '1' ? info.warden : info.miser;
      await step(`loan_${key}`, async () => {
        const talked = await page.evaluate((c) => window.__sovereignTalk?.(c), cid);
        await waitUntil(page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
        await page.waitForTimeout(1800);
        await g.quiet(600, 10000);
        // crime-flow G: the book docks the Matters page; the talk's asks (the loans) are on it
        const opened = await page.evaluate(() => {
          const b = document.querySelector('.dialogue-panel .dlg-tab-matters');
          if (b) b.click();
          return !!b;
        });
        await waitUntil(page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
        await sleep(1200);
        // The bench's talk has no turn behind it (no model), so the server's circle is still empty and
        // /api/parley/chip_menu lists nobody; the panel is shown through the fixture door with the
        // payload loan_in_person_probe 6a pins (the server's own numbers for a stranger's regard).
        await page.evaluate(({ c, name, kind, rate }) => {
          const d = window.__sovereign.dialogue();
          d.chipMenu = { ...(d.chipMenu ?? { invitable: [], debts_to: {} }),
            loan_from: { [c]: { name, kind, ok: true, why: '', rate_pct: rate, ceiling_d: 2400, sums: [240, 1200, 2400] } } };
          d.renderDrawer();
        }, { c: cid, name: key === 'warden' ? 'A market warden' : 'Miles Hoarder', kind: key === 'warden' ? 'burgess' : 'moneylender', rate: key === 'warden' ? 1.5 : 3 });
        await sleep(600);
        const tiles = await page.evaluate(() => [...document.querySelectorAll('.pmw-asks .dlg-tile')]
          .map((t) => (t.textContent || '').replace(/\s+/g, ' ').trim()));
        await snap(g, `P${K}1_loan_${key}`);
        const chipMenu = await page.evaluate(async () => {
          const base = new URL(location.href).searchParams.get('backend') ?? '';
          const r = await fetch(`${base}/api/parley/chip_menu`);
          const j = r.ok ? await r.json() : null;
          return j ? { loan_from: j.loan_from, invitable: (j.invitable ?? []).length } : null;
        });
        out[`chip_menu_${key}`] = chipMenu;
        const armed = await page.evaluate(() => {
          const t = [...document.querySelectorAll('.pmw-asks .dlg-tile')].find((x) => /a month/.test(x.textContent || ''));
          if (!t) return null;
          t.click();
          return (t.textContent || '').trim();
        });
        await sleep(600);
        await snap(g, `P${K}2_loan_armed`);
        return { talked, opened, tiles, armed };
      });
      await g.context.close();
    }

    // B. the post house and the stables: the lord's SERVER location moved there (the windows read where
    //    he stands, and the server gates on it); the client's hook opens each window.
    await api('GET', `/api/dev/teleport/${info.post_room}`);
    await sleep(500);
    {
      const g = await open(`ts${K}`);
      const page = g.page;
      const windowState = () => page.evaluate(() => {
        const f = document.querySelector('.town-service .tp-frame');
        const rect = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }; };
        return {
          open: !!f && getComputedStyle(f.parentElement).display !== 'none',
          underUi: !!f?.closest('#ui'),
          zoom: getComputedStyle(document.querySelector('#ui')).zoom,
          viewport: [window.innerWidth, window.innerHeight],
          frame: rect(f),
          title: f?.querySelector('.tp-title')?.textContent ?? null,
          rows: [...(f?.querySelectorAll('.ts-row') ?? [])].map((x) => x.textContent.replace(/\s+/g, ' ').trim()),
          foot: f?.querySelector('.ts-note')?.textContent ?? null,
        };
      });
      const openService = async (what) => {
        await page.evaluate((w) => { window.__sovereign.townService(w); }, what);
        await waitUntil(page, () => !!document.querySelector('.town-service .ts-row'), undefined, 15000);
        await sleep(900);
      };
      await step('post', async () => {
        await openService('post');
        const st = await windowState();
        await snap(g, `P${K}3_hire_a_rider`);
        return st;
      });
      await page.evaluate(() => document.querySelector('.town-service .ts-close')?.click());
      await sleep(300);
      await api('GET', `/api/dev/teleport/${info.stables_room}`);
      await sleep(500);
      await step('stables', async () => {
        await openService('stables');
        const st = await windowState();
        await snap(g, `P${K}4_stable_a_horse`);
        return st;
      });
      out.errors = ctx.consoleLines.filter((l) => /\[pageerror\]|\[error\]/.test(l) && !/Outdated Optimize/.test(l)).slice(-12);
      await g.context.close();
    }
    // back to the hall for the next pass
    await api('GET', `/api/dev/teleport/${info.hall}`);
    await sleep(500);
  }
  write();
  log(`[town-services] ${JSON.stringify(notes).slice(0, 800)}`);
}
