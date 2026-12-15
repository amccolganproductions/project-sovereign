/**
 * ui_shots.mjs - screenshots of the scarcity UI (Economy book tabs, Rulers intel leaf,
 * match form with dowry row, Economy map mode). Driven by look_bench through --script:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_shots.mjs \
 *     --out game/test/out/ui-shots --size 1600x1000 --show-ui --engine webgl2 --backend-port 8016 --vite-port 5180
 * Writes <n>_<name>.png (+ look_bench's .json beside each) and index.md in the out dir.
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, waitUntil, keepHome, info, job, consoleLines, log } = ctx;
  const notes = [];
  let n = 0;
  const g = await openGame(browser, { tag: 'ui' });
  const shot = async (name, what, ms = 800) => {
    await g.page.waitForTimeout(ms);
    n += 1;
    const base = `${String(n).padStart(2, '0')}_${name}`;
    await snap(g, base);
    notes.push({ file: `${base}.png`, what });
  };
  const fail = (what, why) => notes.push({ file: '(none)', what: `NOT SHOT: ${what} - ${why}` });
  const step = async (what, fn) => {
    try { await fn(); } catch (e) { fail(what, String(e?.message ?? e).slice(0, 300)); }
  };
  const scrollTo = (sel) => g.page.evaluate((s) => {
    const el = document.querySelector(s);
    if (!el) return false;
    el.scrollIntoView({ block: 'start' });
    return true;
  }, sel);
  const scrollText = (sel, re) => g.page.evaluate(({ sel, re }) => {
    const rx = new RegExp(re);
    const el = [...document.querySelectorAll(sel)].find((e) => rx.test(e.textContent) && e.children.length < 6);
    if (!el) return false;
    el.scrollIntoView({ block: 'start' });
    return true;
  }, { sel, re });
  const scrollHead = (root, re) => g.page.evaluate(({ root, re }) => {
    const rx = new RegExp(re);
    const el = [...document.querySelectorAll(`${root} *`)].find((e) => rx.test(e.textContent) && e.textContent.length < 90);
    if (!el) return false;
    el.scrollIntoView({ block: 'start' });
    return true;
  }, { root, re });
  const rulersText = () => g.page.evaluate(() => (document.querySelector('.rulers-panel .rw-leaf')?.innerText ?? '').slice(0, 600));
  try {
    await keepHome(g, info, 'ui');

    // ---- 1. Economy book ----
    await step('open Economy book', async () => {
      const how = await g.page.evaluate(() => {
        const all = [...document.querySelectorAll('[data-tab="coffers"]')];
        const b = all.find((x) => !x.classList.contains('fo-tab')) ?? all[0];
        if (!b) return `no [data-tab=coffers] element; buttons: ${[...document.querySelectorAll('button')].slice(0, 30).map((x) => x.className).join('|')}`;
        b.click();
        return `clicked ${b.className} visible=${b.getBoundingClientRect().width}x${b.getBoundingClientRect().height}`;
      });
      notes.push({ file: '(info)', what: `Economy open: ${how}` });
      await g.page.waitForTimeout(1500);
      if (!(await g.page.evaluate(() => !!document.querySelector('.economy-panel .ew-tab')))) {
        await g.page.keyboard.press('g');
        notes.push({ file: '(info)', what: 'click did not open it; pressed G' });
      }
      const ok = await waitUntil(g.page, () => !!document.querySelector('.economy-panel .ew-tab'), undefined, 20000);
      if (!ok) throw new Error('.economy-panel .ew-tab never appeared after clicking the HUD Economy tab');
      await g.page.waitForTimeout(2500);
    });
    const tab = async (id) => {
      await g.page.evaluate((t) => document.querySelector(`.economy-panel .ew-tab[data-tab="${t}"]`).click(), id);
      await g.page.waitForTimeout(1800);
    };
    await step('coffers', async () => { await tab('coffers'); await shot('economy_coffers', 'Economy book, Coffers tab'); });
    await step('demesne', async () => {
      await tab('demesne');
      await shot('economy_demesne_top', 'Demesne tab, top');
      const ok = await scrollText('.economy-panel .ew-subh', 'Works you might begin');
      await shot('economy_demesne_works', `Demesne: county card meters / "Works you might begin" (found: ${ok})`);
      const clicked = await g.page.evaluate(() => {
        const b = document.querySelector('.economy-panel [data-act="work-borrow"]');
        if (!b) return false;
        b.scrollIntoView({ block: 'center' });
        b.click();
        return true;
      });
      if (!clicked) { fail('Borrow for it chip', 'no work-borrow button (no work with cost >= 2000d that is ok/short_coin)'); return; }
      const rows = await waitUntil(g.page, () => !!document.querySelector('.economy-panel .ew-loanrows, .economy-panel .ew-work .ew-fine'), undefined, 20000);
      await g.page.evaluate(() => document.querySelector('.economy-panel .ew-loanrows, .economy-panel .ew-work .ew-fine')?.scrollIntoView({ block: 'center' }));
      await shot('economy_demesne_borrow', `Demesne: after "Borrow for it" (lender rows appeared: ${rows})`, 1200);
    });
    await step('stores', async () => {
      await tab('stores');
      await shot('economy_stores_top', 'Stores tab, top');
      const asks = await scrollHead('.economy-panel', 'The steward asks');
      await shot('economy_stores_steward_asks', `Stores: "The steward asks" lifeline offer (found: ${asks}; staged: ${JSON.stringify(info.extras?.offer ?? null)})`);
      const w = await scrollTo('.economy-panel .ew-wants');
      await shot('economy_stores_wants', `Stores: wants block (.ew-wants found: ${w})`);
      const u = await scrollText('.economy-panel .ew-subh', 'Untapped');
      await shot('economy_stores_untapped', `Stores: Untapped line (found: ${u})`);
      const fk = await scrollText('.economy-panel .ew-subh', 'The common folk');
      await shot('economy_stores_folk', `Stores: the common folk (found: ${fk})`);
    });
    for (const id of ['trade', 'roads']) {
      await step(id, async () => { await tab(id); await shot(`economy_${id}`, `${id} tab`); });
    }
    await step('trade market', async () => {
      await tab('trade');
      await tab('demesne');
      const wk = await scrollText('.economy-panel .ew-subh', 'Works you might begin');
      await shot('economy_demesne_vignettes', `Demesne: works with their vignettes (found: ${wk})`);
      await tab('trade');
      const m = await scrollHead('.economy-panel', '^The market');
      await shot('economy_trade_market', `Trade: the market this month (found: ${m})`);
    });
    await step('household', async () => {
      await tab('household');
      await shot('economy_household_top', 'Household tab, top');
      const wp = await scrollText('.economy-panel .ew-subh', 'Who was paid');
      await shot('economy_household_paid', `Household: who was paid (found: ${wp})`);
      const kn = await scrollHead('.economy-panel', '^Kin of the house');
      await shot('economy_household_kin', `Household: kin of the house (found: ${kn})`);
      await g.page.evaluate(() => document.querySelector('.economy-panel .ew-kin')?.scrollIntoView({ block: 'center' }));
      await shot('economy_household_kin_card', 'Household: a kinsman card');
      const cs = await scrollHead('.economy-panel', '^Your other castles');
      await shot('economy_household_castles', `Household: your other castles (found: ${cs})`);
      const f = await scrollText('.economy-panel .lw-h', 'Feasts, weddings and gifts');
      await shot('economy_household_feasts', `Household: Feasts, weddings and gifts (found: ${f})`);
    });
    await step('debts', async () => { await tab('debts'); await shot('economy_debts', 'Debts tab'); });
    // ---- A councillor's dossier: their concerns (scarcity P5) ----
    await step('dossier concerns', async () => {
      const who = await g.page.evaluate(async () => {
        const r = await fetch('http://127.0.0.1:8016/api/finance/ledger');
        const j = await r.json();
        const p = (j.wages?.paid ?? []).find((x) => x.kind === 'council') ?? (j.wages?.paid ?? [])[0];
        return p ? { cid: p.cid, name: p.name } : null;
      });
      if (!who) throw new Error('no paid soul in the wage book');
      await g.page.click('.economy-panel .lw-close').catch(() => {});
      await g.page.waitForTimeout(500);
      await g.page.evaluate((cid) => window.__sovereign?.dossier?.(cid), who.cid);
      await g.page.waitForTimeout(1500);
      const txt = await g.page.evaluate(() => [...document.querySelectorAll('.dossier-fact')].map((e) => e.textContent).filter((t) => /Saving for|Laying by|Going without/.test(t)).join(' | '));
      await shot('dossier_concerns', `Dossier of ${who.name}: concerns (${txt || 'none drawn'})`);
      await g.page.keyboard.press('Escape').catch(() => {});
      await g.page.waitForTimeout(400);
    });
    // ---- The parley window's Offer drawer: Gifts + Invite (chips 10-25) ----
    await step('parley offer chips', async () => {
      await g.page.click('.economy-panel .lw-close').catch(() => {});
      const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
      if (!target) throw new Error('nobody in the hall to talk to');
      await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel .dlg-tab-offer'), undefined, 20000);
      await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tab-offer')?.click());
      await g.page.waitForTimeout(1200);
      await shot('parley_offer_gifts', `Parley with ${target.name}: Offer drawer (Gifts, Invite)`);
      // crime-flow G: the book docks the Matters page; "What you owe" is among the talk's asks on it
      await g.page.evaluate(() => document.querySelector('.dialogue-panel .dlg-tab-matters')?.click());
      await waitUntil(g.page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
      await g.page.waitForTimeout(1200);
      await shot('parley_matters', `Parley with ${target.name}: the book's docked page (What you owe, if any)`);
    });
    await g.page.click('.economy-panel .lw-close').catch(() => {});
    await g.page.waitForTimeout(500);

    // ---- 2. Rulers window, intel leaf ----
    const ally = (info.allied ?? [])[0] ?? info.B;
    await step('rulers intel', async () => {
      await g.page.evaluate((id) => window.__rulersOpen?.(id, 'intel'), ally);
      const ok = await waitUntil(g.page, () => !!document.querySelector('.rulers-panel .rw-leaf'), undefined, 20000);
      if (!ok) throw new Error('.rulers-panel never showed a leaf');
      await g.page.waitForTimeout(1500);
      await shot('rulers_intel_allied', `Rulers window, Intelligence leaf of ${ally} (allied house). Text: ${(await rulersText()).replace(/\s+/g, ' ').slice(0, 300)}`);
    });
    const staged = info.extras?.realm;
    if (staged) {
      await step('rulers intel staged', async () => {
        await g.page.evaluate((id) => window.__rulersOpen?.(id, 'intel'), staged);
        await g.page.waitForTimeout(3000);
        await shot('rulers_intel_staged_top', `Rulers Intelligence leaf of ${staged} (spy report + embassy staged). Text: ${(await rulersText()).replace(/\s+/g, ' ').slice(0, 300)}`);
        for (const [key, re] of [['report', 'What the report counts|From their own rolls'], ['trade', 'Their trade, as the embassy saw it'], ['spymaster', 'What the spymaster found']]) {
          const f = await scrollHead('.rulers-panel .rw-leaf', re);
          await shot(`rulers_intel_staged_${key}`, `Rulers Intelligence leaf of ${staged} scrolled to "${re}" (found: ${f})`, 600);
        }
      });
    } else notes.push({ file: '(none)', what: `NOT SHOT staged intel: extras ${JSON.stringify(info.extras ?? null)}` });
    const other = info.D ?? info.E;
    if (other && other !== ally) {
      await step('rulers intel 2', async () => {
        await g.page.evaluate((id) => window.__rulersOpen?.(id, 'intel'), other);
        await g.page.waitForTimeout(2500);
        await shot('rulers_intel_other', `Rulers window, Intelligence leaf of ${other}. Text: ${(await rulersText()).replace(/\s+/g, ' ').slice(0, 300)}`);
      });
    }

    // ---- 3. Match form with dowry ----
    await step('match form', async () => {
      await g.page.evaluate((id) => window.__rulersDiplomacy?.({ form: 'match', tid: id }), ally);
      await waitUntil(g.page, () => document.querySelectorAll('.rulers-panel .rw-form .rw-soul').length > 0
        || !!document.querySelector('.rulers-panel .rw-form .lw-quiet'), undefined, 20000);
      const nOurs = await g.page.evaluate(() => document.querySelectorAll('.rulers-panel .rw-form [data-act="form-ours"]').length);
      for (let i = 0; i < Math.max(1, nOurs); i++) {
        await g.page.locator('.rulers-panel .rw-form [data-act="form-ours"]').nth(i).click({ timeout: 5000 }).catch(() => {});
        await g.page.waitForTimeout(700);
        let ok = false;
        const nT = await g.page.locator('.rulers-panel .rw-form [data-act="form-theirs"]').count();
        for (let j = 0; j < nT && !ok; j++) {
          await g.page.locator('.rulers-panel .rw-form [data-act="form-theirs"]').nth(j).click({ timeout: 3000 }).catch(() => {});
          await g.page.waitForTimeout(700);
          ok = await g.page.evaluate(() => !!document.querySelector('.rulers-panel .rw-dowry'));
        }
        await g.page.waitForTimeout(1200);
        if (ok && await g.page.evaluate(() => !!document.querySelector('.rulers-panel .rw-dowry'))) break;
      }
      const d = await scrollTo('.rulers-panel .rw-dowry');
      await shot('rulers_match_dowry', `Match form with souls chosen, dowry row (found: ${d})`);
      await g.page.click('.rulers-panel .rw-dowry [data-dowry="generous"]:not([disabled])').catch(() => {});
      await scrollTo('.rulers-panel .rw-dowry');
      await shot('rulers_match_dowry_generous', 'Match form, dowry set to Generous');
    });
    await g.page.click('.rulers-panel .lw-close').catch(() => {});
    await g.page.waitForTimeout(500);

    // ---- 4. Economy map mode ----
    await step('economy map mode', async () => {
      await g.page.evaluate(() => window.__sovereign.goto('overworld', {}));
      await g.page.waitForTimeout(6000);
      await g.quiet(800, 20000);
      await g.page.keyboard.press('5');
      let mode = await g.page.evaluate(() => window.__sovereign.mapMode());
      if (mode !== 'economy') mode = await g.page.evaluate(() => window.__sovereign.mapMode('economy'));
      await g.page.waitForTimeout(3500);
      await shot('map_economy', `Overworld in Economy map mode (mode now: ${mode})`, 1500);
    });
  } finally {
    const errs = consoleLines.filter((l) => /\[(pageerror|error)\]/.test(l));
    let md = '# UI shots\n\n';
    for (const x of notes) md += `- \`${x.file}\` - ${x.what}\n`;
    md += `\n## Console errors (pageerror / console.error): ${errs.length}\n\n`;
    for (const e of errs) md += `- ${e.slice(0, 400)}\n`;
    fs.writeFileSync(path.join(job.outDir, 'index.md'), md);
    log(`ui_shots: ${notes.length} entries, ${errs.length} console errors`);
    await g.context.close();
  }
}
