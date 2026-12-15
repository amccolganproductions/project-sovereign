/**
 * Chapter XI · The Seal — the old Review.
 *
 * LEFT page: the charter — the old Review's five blocks (World, Ruler, House,
 * Soul, Looks) in its own words (../seal-summary.ts), each with Amend links to
 * the pages that now hold those answers. A page that hides (the Household
 * under a one-wife faith) loses its link.
 *
 * RIGHT page: the two world switches the old Review held (Painted portraits,
 * Kin married at the start — draft.portraits / draft.kin_marriages, absent =
 * On), whether every page still stands for the forge (a refusing page is
 * named, with a link), and the old closing line pinned to the foot.
 *
 * "Forge the World" is the shell's Next on this page; Roll the Dice is
 * disabled here (the shell's rule for the last page). The forge's own
 * answers (409, 422, "The forge did not answer — …") and the "page wants more
 * ink" bounce are the controller's and the shell's.
 */
import { el } from '../../dom';
import type { Page, PageCtx, PageId } from '../types';
import { charterBlocks } from '../seal-summary';
import { button, icon, link, note, onClick, ruleNote, section, setDisabled, toggleRow } from '../widgets';
import { PAGES } from './index';

const isVisible = (ctx: PageCtx, id: PageId): boolean => {
  const pg = PAGES.find((x) => x.id === id);
  return !!pg && (pg.visible ? pg.visible(ctx) : true);
};

/** "The Consort" → "Consort", "Your Faith" → "Faith". */
const shortTitle = (id: PageId): string =>
  (PAGES.find((x) => x.id === id)?.title ?? id).replace(/^(The|Your) /, '');

export const sealPage: Page = {
  id: 'seal',
  chapter: 'XI',
  title: 'The Seal',
  part: 'Part VI · The Review',
  group: 'Seal',
  // The old closing line ("When the hammer falls the forge begins — it takes
  // a while.") is the right page's rule note, so the passage does not repeat
  // it — the charter needs the room.
  passage: 'Read the charter over once more. Every line can be amended; nothing is yet written in stone.',

  left(ctx) {
    const box = el('div', 'bk-sc');
    box.append(el('h4', undefined, 'The charter'));
    const dl = el('dl');
    for (const b of charterBlocks(ctx.draft, ctx.options)) {
      const pages = b.pages.filter((id) => isVisible(ctx, id));
      if (pages.length === 0) continue;
      const dt = el('dt');
      dt.append(el('span', 'bk-sc-l', b.label));
      const am = el('span', 'bk-sc-am');
      for (const id of pages) {
        const a = button('bk-amend', `amend:${id}`);
        a.textContent = pages.length === 1 ? 'Amend' : shortTitle(id);
        a.dataset.tip = `Amend — turn back to ${PAGES.find((x) => x.id === id)?.title ?? id}`;
        onClick(a, () => ctx.go(id));
        am.append(a);
      }
      dt.append(am);
      const dd = el('dd');
      for (const line of b.lines) dd.append(el('span', 'bk-scl', line));
      dl.append(dt, dd);
    }
    box.append(dl);
    // Each of the old Review's lines on a line of its own when the page has
    // the room (a tall window); run on, parted by the lozenge, when it has not.
    // A charter cut at the fold even so (a small window, a crowded house)
    // fades out at its foot until the reader scrolls to its end — the shell's
    // cue for the right page, kept here for the left.
    const mark = (): void => {
      box.classList.toggle('bk-more', box.scrollTop + box.clientHeight < box.scrollHeight - 2);
    };
    const fit = (): void => {
      if (!box.isConnected) {
        ro?.disconnect();
        return;
      }
      box.classList.add('bk-sc-lines');
      if (box.scrollHeight > box.clientHeight + 1) box.classList.remove('bk-sc-lines');
      mark();
    };
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => fit()) : null;
    box.addEventListener('scroll', mark, { passive: true });
    requestAnimationFrame(() => {
      fit();
      ro?.observe(box);
    });
    void document.fonts?.ready.then(fit); // the bundled faces set taller than the fallback
    return box;
  },

  right(ctx) {
    const d = ctx.draft;
    const page = el('div', 'bk-seal-r');

    // Painted faces. A world flag, decided once and for all at the forge: the
    // kin and council are painted there, before the chronicle is ever read, so
    // it cannot be a thing you turn on later and retro-fit to a world that has
    // already begun. (Settings has the machine-wide half of the switch.)
    // On the Vulkan build (Settings → Graphics card) the painter cannot run at
    // all, so the switch is greyed off and the forge sends no faces.
    const blocked = !!ctx.options.portraits_blocked;
    // Vulkan: no painter will ever run here, so the world is forged without
    // faces. A cloud model with no local painter ('api') is different: the
    // player may switch to NanoGPT later and have them painted then, so the
    // world keeps portraits on (the backend no longer bakes them off either).
    if (blocked && ctx.options.portraits_blocked_by !== 'api') d.portraits = false;
    const portraits = d.portraits !== false;
    page.append(
      toggleRow({
        label: 'Painted portraits',
        on: portraits,
        disabled: blocked,
        text: blocked
          ? ctx.options.portraits_blocked_by === 'api'
            ? 'No portraits are painted with this model on this machine: every soul keeps their initials until NanoGPT (Settings › Model) paints them.'
            : 'Painted portraits need an NVIDIA graphics card. This machine runs on Vulkan (Settings → Graphics card), so every soul keeps their initials.'
          : portraits
            ? 'Souls you meet are painted — while you sleep, and only once you have met them.'
            : 'No faces are painted; every soul keeps their initials.',
        key: 'portraits',
        onChange: (v) => {
          d.portraits = v;
          ctx.redraw();
        },
      }),
    );

    // Kin married off at the start. The noble matches run once, at first
    // boot, and marry the lord's grown siblings and children into other houses.
    const kin = d.kin_marriages !== false;
    page.append(
      toggleRow({
        label: 'Kin married at the start',
        on: kin,
        text: kin
          ? 'Your grown brothers, sisters and children may already be wed into other houses — some leave for a spouse’s seat, some bring one home.'
          : 'Your kin all begin unwed and under your roof; the realm’s matchmakers may still find them a match in time.',
        key: 'kin_marriages',
        onChange: (v) => {
          d.kin_marriages = v;
          ctx.redraw();
        },
      }),
    );

    // Forge-readiness: every chapter before this one, as the forge will check
    // it (the shell's checkAll reads the same issues()).
    const pips = el('div', 'bk-rd');
    pips.setAttribute('role', 'list');
    const refusing: PageId[] = [];
    for (const pg of PAGES) {
      if (pg.id === 'seal') continue;
      const shown = pg.visible ? pg.visible(ctx) : true;
      const bad = shown && pg.issues(ctx).length > 0;
      if (bad) refusing.push(pg.id);
      const st = !shown ? 'skip' : bad ? 'bad' : 'ok';
      const b = button(`bk-rdp bk-${st}`, `ready:${pg.id}`);
      b.setAttribute('role', 'listitem');
      b.append(el('span', undefined, pg.chapter), el('i'));
      b.setAttribute('aria-label', `Chapter ${pg.chapter}, ${pg.title}: ${
        st === 'skip' ? 'nothing to settle under your faith' : st === 'bad' ? 'needs attention' : 'stands'}`);
      b.dataset.tip = `${pg.title} — ${
        st === 'skip' ? 'nothing to settle under your faith' : st === 'bad' ? 'needs attention' : 'stands'}`;
      setDisabled(b, st === 'skip');
      const id = pg.id;
      onClick(b, () => ctx.go(id));
      pips.append(b);
    }
    let status: HTMLElement;
    if (refusing.length === 0) {
      status = note('Every page stands — nothing stops the forge.');
    } else {
      status = el('div', 'bk-err bk-rd-err');
      const words = el('span', undefined, refusing.length === 1 ? 'This page needs attention: ' : 'These pages need attention: ');
      refusing.forEach((id, i) => {
        if (i > 0) words.append(', ');
        words.append(link(PAGES.find((x) => x.id === id)?.title ?? id, () => ctx.go(id), `attend:${id}`));
      });
      status.append(icon('flag'), words);
    }
    page.append(section({ label: 'Ready for the forge', body: [pips, status] }));

    page.append(ruleNote('When the hammer falls the forge begins — it takes a while.'));
    return page;
  },

  complete: () => true,
  issues: () => [],
};
