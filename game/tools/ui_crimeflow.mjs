/**
 * ui_crimeflow.mjs - the crime-flow epic's pages, SEEN (Phase G2): Before You with a brought crime,
 * its deed page, the case page in the Deeds book, a talk with a soul in the case (the docked page,
 * the dossier's Orders), the council chamber with the case before it. Driven by look_bench through
 * --script on the `crimeflow` staging (look_bench_states._stage_crimeflow: the lord is TOLD of a
 * crime in his lands, the world's own deed):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state crimeflow --script game/tools/ui_crimeflow.mjs \
 *     --world foxhollowmoor-328fdc --label crimeflow --backend-port 8011 --vite-port 5175
 * Every shot at UI scale 1x (1920x1080) and 2x (2560x1440); the talk's docked page also at its
 * narrowest (1280x720). The case is opened by the deed page's own "Open a case" button.
 * Writes crimeflow.json (what each step found) beside the PNGs.
 * CF_DISCOVER=1 only dumps what the world holds (matters, cases, deeds).
 */
import fs from 'node:fs';
import path from 'node:path';

const SCALES = [['1x', 1, 1920, 1080], ['2x', 2, 2560, 1440]];

export async function run(ctx) {
  const { browser, openGame, snap, api, waitUntil, keepHome, info, job, log } = ctx;
  const out = { info, steps: {} };
  const save = () => fs.writeFileSync(path.join(job.outDir, 'crimeflow.json'), JSON.stringify(out, null, 1));
  const tryApi = async (m, p, b) => { try { return await api(m, p, b); } catch (e) { return { error: String(e?.message ?? e).slice(0, 400) }; } };
  const note = (k, v) => { out.steps[k] = v; save(); };
  const step = async (k, fn) => {
    try { note(k, (await fn()) ?? 'ok'); } catch (e) { note(k, `FAILED: ${String(e?.message ?? e).slice(0, 400)}`); log(`[crimeflow] ${k} failed: ${e}`); }
  };

  if (process.env.CF_DISCOVER === '1') {
    const g = await openGame(browser, { tag: 'disc' });
    await keepHome(g, info, 'disc');
    out.matters = await tryApi('GET', '/api/matters');
    out.known = await tryApi('GET', '/api/cases/known');
    out.room = await tryApi('GET', '/api/room');
    await snap(g, 'disc_hall');
    save();
    await g.context.close();
    return;
  }

  const crime = info.crime ?? null;
  const did = crime?.deed_id ?? '';
  const doer = crime?.doer_id ?? '';
  // the talk is with the doer, a soul of the keep he can name (the staging picks one): the case is
  // theirs, so "With <name>" lists it and "About them" holds the deed
  const talkTo = doer || crime?.teller;
  note('staged', crime ?? info.why ?? 'no crime staged');

  const open = async (scale, ui, w, h, tag) => {
    const keep = [job.width, job.height];
    job.width = w; job.height = h;
    const g = await openGame(browser, { settings: { ...job.settings, uiScale: ui }, tag });
    [job.width, job.height] = keep;
    await keepHome(g, info, tag);
    // the HUD's own hover tips off the shot
    await g.page.mouse.move(3, 3);
    return g;
  };
  const pause = (g, ms = 700) => g.page.waitForTimeout(ms);
  const shot = async (g, name) => { await g.page.mouse.move(3, 3); await pause(g, 400); await snap(g, name); };
  const reveal = (g, sel, block = 'start') => g.page.evaluate(({ sel, block }) => {
    const el = document.querySelector(sel);
    if (!el) return false;
    el.scrollIntoView({ block });
    return true;
  }, { sel, block });
  const revealText = (g, root, re, block = 'start') => g.page.evaluate(({ root, re, block }) => {
    const rx = new RegExp(re);
    const el = [...document.querySelectorAll(`${root} *`)].find((e) => rx.test(e.textContent ?? '') && (e.textContent ?? '').length < 80);
    if (!el) return false;
    el.scrollIntoView({ block });
    return true;
  }, { root, re, block });
  const text = (g, sel, n = 1500) => g.page.evaluate(({ sel, n }) => (document.querySelector(sel)?.innerText ?? '').slice(0, n), { sel, n });
  const escape = async (g, times = 1) => { for (let i = 0; i < times; i++) { await g.page.keyboard.press('Escape'); await pause(g, 350); } };
  const unpause = async (g) => {
    if (await g.page.evaluate(() => document.body.classList.contains('menu-open'))) await escape(g);
  };

  // ---- PASS A: Before You (the brought crime) and its deed page, before any case is opened ----
  for (const [scale, ui, w, h] of SCALES) {
    const g = await open(scale, ui, w, h, `cfa${scale}`);
    await step(`a_${scale}`, async () => {
      await g.page.evaluate(() => window.__mattersOpen?.());
      await waitUntil(g.page, () => document.querySelectorAll('[data-act="pick"]').length > 0, undefined, 20000);
      await pause(g, 900);
      await shot(g, `a1_before_you_${scale}`);
      const rows = await g.page.evaluate(() => [...document.querySelectorAll('[data-act="pick"]')].map((b) => b.dataset.id));
      const target = rows.find((r) => r === `deed:${did}`) ?? rows.find((r) => r?.startsWith('deed:'));
      if (!target) return { rows, brought: false };
      await g.page.evaluate((id) => document.querySelector(`[data-act="pick"][data-id="${id}"]`)?.click(), target);
      await pause(g, 1200);
      await shot(g, `a2_brought_crime_${scale}`);
      // the acts' plain lines under them (below the fold at 2x): the right page scrolled to its foot
      await g.page.evaluate(() => {
        for (const e of document.querySelectorAll('.pmw-panel *')) {
          if (e.scrollHeight > e.clientHeight + 20 && /auto|scroll/.test(getComputedStyle(e).overflowY)
            && e.getBoundingClientRect().left > 500) e.scrollTop = 99999;
        }
      });
      await pause(g, 500);
      await shot(g, `a2b_brought_crime_hints_${scale}`);
      const works = rows.find((r) => r === 'opening:works');
      if (works) {
        await g.page.evaluate(() => document.querySelector('[data-act="pick"][data-id="opening:works"]')?.click());
        await pause(g, 1000);
        await shot(g, `a3_day1_works_${scale}`);
      }
      return { rows, target, works: !!works, page: await text(g, '.pmw-panel, .matters-window', 1200) };
    });
    await escape(g, 2);
    await unpause(g);
    await step(`b_${scale}`, async () => {
      if (!did) return 'no deed';
      await g.page.evaluate((d) => window.__sovereignOpenDeeds?.(undefined, d), did);
      await waitUntil(g.page, () => !!document.querySelector('.deeds-panel'), undefined, 20000);
      await pause(g, 1500);
      await shot(g, `b1_deed_page_${scale}`);
      const belief = await reveal(g, '.deeds-panel .dw-belief', 'center');
      await pause(g, 400);
      await shot(g, `b2_deed_belief_${scale}`);
      return { belief, page: await text(g, '.deeds-panel', 2000) };
    });
    if (scale === SCALES[SCALES.length - 1][0]) {
      // the deed page's own "Open a case" button opens the case (cases_api.open_case)
      await step('open_case', async () => {
        const hit = await g.page.evaluate(() => {
          const b = document.querySelector('.deeds-panel [data-act="open-case"]');
          if (!b) return false;
          b.click();
          return true;
        });
        await pause(g, 2500);
        const known = await tryApi('GET', '/api/cases/known');
        out.caseId = ((known?.cases ?? []).find((c) => c.deed_id === did) ?? (known?.cases ?? [])[0])?.case_id ?? '';
        if (!out.caseId && did) {
          const r = await tryApi('POST', '/api/cases/open', { deed_id: did });
          out.caseId = r?.case_id ?? '';
          return { clicked: hit, viaApi: r };
        }
        return { clicked: hit, caseId: out.caseId };
      });
    }
    await g.context.close();
  }

  // ---- PASS B: the case page, the talk, the chamber ----
  const passB = [...SCALES, ['narrow', 1, 1280, 720]];
  for (const [scale, ui, w, h] of passB) {
    // before the page loads, so the room's roster has them
    if (talkTo) await tryApi('GET', `/api/dev/place/${talkTo}/${info.hall}?pin_minutes=600`);
    const narrow = scale === 'narrow';
    const g = await open(scale, ui, w, h, `cfb${scale}`);
    if (!narrow) {
      await step(`c_${scale}`, async () => {
        await g.page.evaluate((d) => window.__sovereignOpenDeeds?.(undefined, d), did);
        await waitUntil(g.page, () => !!document.querySelector('.deeds-panel .cf-what'), undefined, 20000);
        await pause(g, 1500);
        await reveal(g, '.deeds-panel .cf-what', 'start');
        await shot(g, `c1_case_intro_${scale}`);
        const ppl = await revealText(g, '.deeds-panel', '^People in it$');
        await pause(g, 300);
        await shot(g, `c2_case_people_${scale}`);
        await reveal(g, '.deeds-panel .cf-acts', 'start');
        await pause(g, 300);
        await shot(g, `c3_case_acts_${scale}`);
        const inq = await g.page.evaluate(() => {
          const b = document.querySelector('.deeds-panel [data-act="cf-pick"][data-v="inquire"]');
          if (!b || b.disabled) return b ? 'disabled' : false;
          b.click();
          return true;
        });
        await waitUntil(g.page, () => !!document.querySelector('.deeds-panel .cf-choose, .deeds-panel .cf-acts .pmw-hint'), undefined, 8000);
        await pause(g, 1200);
        await reveal(g, '.deeds-panel [data-act="cf-pick"][data-v="inquire"]', 'center');
        await shot(g, `c4_case_inquire_${scale}`);
        // FR3: "Question someone…" - a soul elsewhere (where he believes them, Show me where, his
        // page's fetch within the walls or the summons beyond), then the one here (Speak with them now)
        const q = await g.page.evaluate(() => {
          const b = document.querySelector('.deeds-panel [data-act="cf-pick"][data-v="question"]');
          if (!b || b.disabled) return false;
          b.click();
          return true;
        });
        await pause(g, 600);
        const aim = (cid, away) => g.page.evaluate(({ cid, away }) => {
          const bs = [...document.querySelectorAll('.deeds-panel .cf-choose [data-act="cf-aim"]')];
          const b = away ? bs.find((x) => x.dataset.key !== cid) : bs.find((x) => x.dataset.key === cid);
          b?.click();
          return b?.textContent ?? null;
        }, { cid, away });
        const elsewhere = await aim(talkTo, true);
        await pause(g, 2500);
        await reveal(g, '.deeds-panel .cf-aim', 'center');
        await shot(g, `c5_case_question_away_${scale}`);
        const awayText = await text(g, '.deeds-panel .cf-aim', 400);
        const hereWho = await aim(talkTo, false);
        await pause(g, 1500);
        await reveal(g, '.deeds-panel .cf-aim', 'center');
        await shot(g, `c6_case_question_here_${scale}`);
        return { people: ppl, inquire: inq, question: q, elsewhere, awayText, hereWho,
          hereText: await text(g, '.deeds-panel .cf-aim', 400), page: await text(g, '.deeds-panel', 2500) };
      });
      await escape(g, 2);
      await unpause(g);
      // FR3: Before You on the case - the same case page, "What you can do" and all, and the card's
      // own verbs below it with nothing twice
      await step(`f_${scale}`, async () => {
        if (!out.caseId) return 'no case';
        await g.page.evaluate((id) => window.__mattersOpen?.({ id: `case:${id}` }), out.caseId);
        await waitUntil(g.page, () => !!document.querySelector('.pmw-panel .cf-acts'), undefined, 20000);
        await pause(g, 1200);
        await reveal(g, '.pmw-panel .cf-acts', 'start');
        await shot(g, `f1_before_you_case_${scale}`);
        await revealText(g, '.pmw-panel', '^What you may do$');
        await pause(g, 400);
        await shot(g, `f2_before_you_case_verbs_${scale}`);
        return { page: await text(g, '.pmw-panel', 3000) };
      });
      await escape(g, 2);
      await unpause(g);
    }
    // d. a talk with the soul the case names, brought into the hall
    await step(`d_${scale}`, async () => {
      if (!talkTo) return 'no one to talk to';
      const placed = await tryApi('GET', `/api/dev/place/${talkTo}/${info.hall}?pin_minutes=600`);
      await pause(g, 500);
      const talked = await g.page.evaluate((cid) => window.__sovereignTalk?.(cid), talkTo);
      await waitUntil(g.page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 30000);
      await pause(g, 2500);
      await g.page.evaluate((cid) => window.__sovereign.dialogue().openAsks?.(cid), talkTo);
      await waitUntil(g.page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
      await pause(g, 1500);
      await reveal(g, '.pmw-with', 'start');
      await shot(g, `d1_talk_with_${scale}`);
      const deeds = await reveal(g, '.pmw-tbar', 'start');
      await pause(g, 600);
      await shot(g, `d2_talk_deeds_${scale}`);
      const pill = await g.page.evaluate(() => document.querySelector('.pmw-tbar [data-act="tpill"].active, .pmw-tbar .tp-chip.active')?.textContent?.trim() ?? null);
      // the dossier from the talk's portrait (G2)
      await g.page.evaluate(() => document.querySelector('.parley-rail .pr-card .pr-ring')?.click());
      const dossier = await waitUntil(g.page, () => !!document.querySelector('.dossier-order-btn'), undefined, 20000);
      await pause(g, 1200);
      await shot(g, `d3_dossier_${scale}`);
      await reveal(g, '.dossier-order-btn', 'start');
      await pause(g, 400);
      await shot(g, `d4_dossier_orders_${scale}`);
      const orders = await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order')].map((r) => r.innerText.replace(/\s+/g, ' ').trim()));
      await escape(g);
      return { placed, talked, deeds, pill, dossier, orders, docked: await text(g, '.pmw-panel', 2500) };
    });
    // G2 item 1: "Appoint as justice" for one of his court NOT before him - the order travels (the
    // travel line under it); at 1x it is given (the page carries it, or the composer opens), and the
    // later scales show it riding
    if (!narrow) {
      await step(`d5_${scale}`, async () => {
        await tryApi('POST', '/api/parley/leave', {});
        await escape(g, 2);
        await unpause(g);
        const invs = out.caseId ? await tryApi('GET', `/api/cases/${out.caseId}/investigators`) : null;
        const list = invs?.investigators ?? invs?.officers ?? (Array.isArray(invs) ? invs : []);
        const pick = out.awayCid ? { cid: out.awayCid } : list.find((i) => i.reach && i.reach !== 'here' && i.cid !== talkTo);
        if (!pick) return { none: true, invs: JSON.stringify(invs).slice(0, 400) };
        out.awayCid = pick.cid;
        await g.page.evaluate((c) => window.__sovereign.dossier(c), pick.cid);
        await waitUntil(g.page, () => !!document.querySelector('.dossier-order-btn'), undefined, 20000);
        await pause(g, 1000);
        await reveal(g, '.dossier-order-btn', 'start');
        await pause(g, 400);
        await shot(g, `d5_dossier_away_${scale}`);
        const before = await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order')].map((r) => r.innerText.replace(/\s+/g, ' ').trim()));
        let after = null;
        if (scale === '1x') {
          await g.page.evaluate(() => [...document.querySelectorAll('.dossier-order-btn')].find((b) => /justice/i.test(b.textContent ?? '') && !b.disabled)?.click());
          await pause(g, 2500);
          await shot(g, `d6_appoint_sent_${scale}`);
          after = await g.page.evaluate(() => ({
            said: document.querySelector('.dossier-order-said')?.textContent ?? null,
            composer: !!document.querySelector('.letter-panel, .lp-compose, [class*="compose"]'),
          }));
        }
        await escape(g, 2);
        return { pick, before, after };
      });
    }
    await g.context.close();
  }

  // ---- PASS C: the council chamber with the case before it (one sitting, both scales) ----
  if (process.env.CF_SKIP_COUNCIL !== '1') await councilPass();
  save();

  async function councilPass() {
    const hud = async () => tryApi('GET', '/api/player/hud');
    const clock = (h) => {
      const m = /(\d+):(\d+)\s*(AM|PM)/i.exec(h?.time ?? '');
      if (!m) return -1;
      let hh = Number(m[1]) % 12;
      if (/PM/i.test(m[3])) hh += 12;
      return hh * 60 + Number(m[2]);
    };
    const pulse = async () => { await tryApi('POST', '/api/idle/pulse', {}); await new Promise((r) => setTimeout(r, 5300)); };
    await step('e_stage', async () => {
      const caseId = out.caseId;
      await tryApi('POST', '/api/parley/leave', {});      // pass B's talk is over
      // the case put to the council (its card's "Put to the council", with the first motion it offers)
      const m0 = await tryApi('GET', '/api/matters');
      const card = (m0?.matters ?? []).find((m) => caseId && String(m.id).includes(caseId));
      const tv = (card?.verbs ?? []).find((v) => v.id === 'table');
      const choice = (tv?.choices ?? []).find((c) => c.enabled !== false)?.id;
      const tabled = card ? await tryApi('POST', '/api/matters/act', { matter_id: card.id, verb: 'table', args: choice ? { choice } : {} })
        : `no card for ${caseId}: ${(m0?.matters ?? []).map((m) => m.id).join(', ')}`;
      const sit = m0?.council ?? {};
      // spend the day to the sitting's hour: ticks with a pulse - awake through the night, since the
      // night's sleep hands the world to the portrait painters (503 maintenance) on the bench
      const log2 = [];
      for (let i = 0; i < 60; i++) {
        const h = await hud();
        const t = clock(h);
        const r = await tryApi('GET', '/api/room');
        const c = r?.council;
        log2.push(`${h?.date} ${h?.time} council=${c ? `${c.open ? 'open' : 'gathering'} ${c.at_board}/${c.expected}` : '-'}`);
        if (c && c.open && c.room_id) break;
        if (c && c.room_id && !c.here) await tryApi('GET', `/api/dev/teleport/${c.room_id}`);
        const mins = c ? 10 : (t >= 8 * 60 && t < 9 * 60 ? 15 : 60);
        await tryApi('POST', '/api/tick', { minutes: mins });
        await pulse();
      }
      // the table files in: pulses, a few game minutes
      for (let i = 0; i < 6; i++) {
        const c = (await tryApi('GET', '/api/room'))?.council;
        log2.push(`at board ${c?.at_board}/${c?.expected} here=${c?.here}`);
        if (!c || (c.at_board ?? 0) >= Math.min(3, c.expected ?? 3)) break;
        await tryApi('POST', '/api/tick', { minutes: 2 });
        await pulse();
      }
      return { tabled, sitting: sit, log: log2.slice(-14), agenda: (await tryApi('GET', '/api/matters'))?.agenda };
    });
    const g = await open('1x', 1, 1920, 1080, 'cfe');
    const setScale = async (ui, w, h) => {
      await g.page.setViewportSize({ width: w, height: h });
      await g.page.evaluate(async (s) => { const m = await import('/src/core/settings.ts'); m.saveSettings({ uiScale: s }); }, ui);
      await pause(g, 1500);
    };
    await step('e_seat', async () => {
      // the hall's own card: "Take your seat" / "Open the sitting early" (force)
      const card = await waitUntil(g.page, () => [...document.querySelectorAll('button')].some((b) => /Take your seat|Open the sitting early|Rejoin the sitting/.test(b.textContent ?? '')), undefined, 30000);
      await g.page.evaluate(() => [...document.querySelectorAll('button')].find((b) => /Take your seat|Open the sitting early|Rejoin the sitting/.test(b.textContent ?? ''))?.click());
      const up = await waitUntil(g.page, () => !!document.querySelector('.ccw-panel') && getComputedStyle(document.querySelector('.ccw-panel')).display !== 'none', undefined, 60000);
      await pause(g, 4000);
      return { card, up, hall: await text(g, '.ccw-panel', 1500) };
    });
    for (const [scale, ui, w, h] of SCALES) {
      if (scale !== '1x') await setScale(ui, w, h);
      await step(`e_${scale}`, async () => {
        // folded (a stray Escape, a resize)? its own strip's "Open" lifts it again
        if (await g.page.evaluate(() => { const c = document.querySelector('.ccw-chip'); return !!c && getComputedStyle(c).display !== 'none'; })) {
          await g.page.evaluate(() => document.querySelector('.ccw-chip')?.click());
          await pause(g, 1500);
        }
        await shot(g, `e1_chamber_${scale}`);
        // the case to the floor: the agenda's own pick, when it is not there yet
        const before = await g.page.evaluate(() => !!document.querySelector('.ccw-panel .cf-acts'));
        if (!before) {
          await g.page.evaluate(() => [...document.querySelectorAll('.ccw-panel [data-act="next"]')].find((b) => /case|theft|assault|wrong/i.test(b.closest('.ccw-ag')?.textContent ?? ''))?.click());
          await pause(g, 1500);
          await shot(g, `e2_chamber_pick_${scale}`);
        }
        await reveal(g, '.ccw-panel .cf-acts', 'start');
        await pause(g, 500);
        await shot(g, `e3_chamber_case_${scale}`);
        const acts = await g.page.evaluate(() => [...document.querySelectorAll('.ccw-panel .cf-acts button')].map((b) => `${b.textContent?.trim()}${b.disabled ? ' (off)' : ''}`));
        const clicked = await g.page.evaluate(() => {
          const b = [...document.querySelectorAll('.ccw-panel .cf-acts button')].find((x) => !x.disabled);
          if (!b) return null;
          b.click();
          return b.textContent?.trim() ?? '';
        });
        await pause(g, 1500);
        await shot(g, `e4_chamber_chooser_${scale}`);
        const strip = await text(g, '.dialogue-panel', 1500);
        // back to the courses (the chooser's own "Another course"), never Escape: that folds the chamber
        await g.page.evaluate(() => document.querySelector('.council-course-back')?.click());
        await pause(g, 800);
        return { before, acts, clicked, strip, hall: await text(g, '.ccw-panel', 1500) };
      });
    }
    await g.context.close();
  }
}
