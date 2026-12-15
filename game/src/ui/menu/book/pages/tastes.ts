/**
 * Chapter X · The Tastes — what draws the lord: his Inclination (the old
 * Ruler step's chips, "Roll of Fate" now the die link beside the label) and
 * his tastes (the old Appearance step's "Your tastes" block: Body type, Hair,
 * Age from / Age to).
 *
 * The draft holds `player.sexuality` (an id of options.sexualities, 'random'
 * = Roll of Fate) and `player.tastes` ({body_type, hair, age_min, age_max}).
 *
 * EVERY TASTE HAS THREE STATES (user, 2026-09-30: "keep the dice (so it can
 * pick something random) but also just have a no preference option ... for
 * all of them"; "if the player picks something, then that is binding, but if
 * they leave it blank, then there is no preference"):
 *  - No preference — the key ABSENT, the default: nobody is turned away for
 *    it. Body type and hair show it as the first pill; an age row as the
 *    small pill beside its stepper, which reads "any".
 *  - The die — TASTE_FATE ('random'): fate picks a real value at the forge
 *    (physique.resolve_tastes, on its own seeded stream), and it BINDS like a
 *    chosen one. The die is lit; an age stepper reads "fate".
 *  - A chosen value — binding.
 * The forge sends the tastes through appearance.tastesPayload
 * (WorldWizard.forge), which keeps 'random'. The page never refuses.
 */
import { el } from '../../dom';
import { type NewWorldRequest, type PlayerTastes, TASTE_FATE } from '../../../../net/WorldsAPI';
import { TASTE_AGE_CEIL, isTasteFate, tastesWords } from '../../appearance';
import type { Page, PageCtx } from '../types';
import { fateLink, pills, row, ruleNote, section, stepper } from '../widgets';

type Player = NewWorldRequest['player'];
type TasteChoice = 'body_type' | 'hair';
type TasteAge = 'age_min' | 'age_max';

const tastesOf = (p: Player): PlayerTastes => (p.tastes ??= {});

/** The pill value that stands for "No preference" (the key absent). */
const NO_PREF = '__none';
const NO_PREF_LABEL = 'No preference';
const NO_PREF_TIP = 'No preference — nobody is turned away for this';
const FATE_TIP = 'Fate picks one at the forge — and it binds, as if you had chosen it';

/** An age taste as a number, or undefined (no preference, or the die's). */
const ageNum = (v: number | string | undefined): number | undefined => (typeof v === 'number' ? v : undefined);

/** The server's floor for a taste age (16). */
const floorOf = (ctx: PageCtx): number => ctx.options.tastes?.age_min ?? 16;

/** Sixteen, in words, as the note reads; any other floor as a numeral. */
const floorWord = (n: number): string => (n === 16 ? 'Sixteen' : String(n));

/**
 * One age taste's limits and first landing — the old tastesBlock's rule,
 * unchanged: from runs floor..min(CEIL, to), to runs max(floor, from)..CEIL;
 * the first press from Any lands on the lord's age −10 (from) / +10 (to),
 * clamped into that window.
 */
function ageWindow(ctx: PageCtx, key: TasteAge): { lo: number; hi: number; start: number } {
  const p = ctx.draft.player;
  const t = p.tastes ?? {};
  const floor = floorOf(ctx);
  const lo = key === 'age_min' ? floor : Math.max(floor, ageNum(t.age_min) ?? floor);
  const hi = key === 'age_min' ? Math.min(TASTE_AGE_CEIL, ageNum(t.age_max) ?? TASTE_AGE_CEIL) : TASTE_AGE_CEIL;
  const start = key === 'age_min' ? Math.max(floor, p.age - 10) : p.age + 10;
  return { lo, hi, start };
}

export const tastesPage: Page = {
  id: 'tastes',
  chapter: 'X',
  title: 'The Tastes',
  part: 'Part V · Appearance',
  group: 'Looks',
  passage:
    'What draws you. Your inclination and the shapes you find fair steer whom you court, who courts you, and whom you will not look at twice.',

  margin: () => ({
    heading: 'In the margin',
    title: 'Inclination and taste',
    // "you", never "his": the lord may be a lady.
    text: 'They shape whom you court, whom your court offers you, and which of them the gossips call a scandal.',
  }),

  ledger(ctx) {
    const o = ctx.options;
    const p = ctx.draft.player;
    const bits: string[] = [];
    if (p.sexuality !== 'random') bits.push(o.sexualities.find((s) => s.id === p.sexuality)?.label ?? p.sexuality);
    // A chosen taste by name, the die's as "fate's pick"; No preference is
    // left unsaid — and when nothing is set at all, that is what it reads.
    const words = tastesWords(p.tastes, o);
    if (words) bits.push(words);
    if (p.romantic_past === 'lovers') bits.push('starts with lovers');
    if (p.romantic_past === 'none') bits.push('no lovers');
    return { label: 'Tastes', text: bits.length ? bits.join(' · ') : 'no preference' };
  },

  right(ctx) {
    const o = ctx.options;
    const p = ctx.draft.player;
    const page = el('div');

    // Inclination — the server's list; its "random" entry (Roll of Fate) is
    // the die link beside the label, every other entry a pill.
    const fate = o.sexualities.find((s) => s.id === 'random');
    page.append(
      section({
        label: 'Inclination',
        right: fate
          ? fateLink({
              label: 'Leave to fate',
              on: p.sexuality === 'random',
              tip: `${fate.label} — fate decides your inclination at the forge`,
              key: 'fate:player.sexuality',
              onClick: () => ctx.set('player.sexuality', 'random'),
            })
          : null,
        body: pills({
          key: 'player.sexuality',
          ariaLabel: 'Inclination',
          items: o.sexualities.filter((s) => s.id !== 'random').map((s) => ({ value: s.id, label: s.label })),
          value: p.sexuality,
          onPick: (v) => ctx.set('player.sexuality', v),
        }),
        note: 'Whom the heart turns to. Fate rolls it if you leave it be.',
      }),
    );

    // Past loves — may the forge give the lord an old courtship or a night
    // remembered, as it does everyone else? (user, 2026-10-20: "just ask in
    // the wizard"). Absent reads as fate. "Start with lovers" also asks for a
    // living lover at the start; "No lovers" asks for none, old or new.
    const past = p.romantic_past ?? 'fate';
    page.append(
      section({
        label: 'Past loves',
        body: pills({
          key: 'player.romantic_past',
          ariaLabel: 'Past loves',
          items: [
            { value: 'fate', label: 'Leave to fate', tip: 'The chronicle may remember an old courtship of yours, or a night you shared' },
            { value: 'lovers', label: 'Start with lovers', tip: 'You begin with at least one lover, found wherever anyone could be' },
            { value: 'none', label: 'No lovers', tip: 'No romantic past is forged and no lover waits for you; you write your own in play' },
          ],
          value: past,
          onPick: (v) => ctx.set('player.romantic_past', v),
        }),
        note: past === 'none'
          ? 'You begin with no lovers and no old loves on the record, save any a secret or a child you chose must have.'
          : past === 'lovers'
            ? p.sexuality === 'Asexual'
              ? 'You are drawn to no one, so no lover will be forced on you.'
              : p.marital_status === 'married'
                ? 'You begin with at least one lover. You are married, so it is an affair, and a secret to keep.'
                : 'You begin with at least one lover, found wherever anyone could be.'
            : 'Fate may leave you an old courtship or a night you remember.',
      }),
    );

    // The tastes — only when the server offers them (the old step showed the
    // block only then; a server from before M5 sends none).
    const opts = o.tastes;
    if (opts) {
      // Body type / Hair: "No preference" is the first pill (lit while the
      // key is absent: the default); the die beside the label is fate's pick.
      const choice = (label: string, items: { key: string; label: string }[], key: TasteChoice): HTMLElement => {
        const cur = p.tastes?.[key];
        const offered = items.filter((it) => it.key.toLowerCase() !== 'any'); // No preference stands for Any
        const fated = isTasteFate(cur);
        const known = cur != null && offered.some((it) => it.key === cur);
        return section({
          label,
          right: fateLink({
            label: 'Leave to fate',
            on: fated,
            tip: FATE_TIP,
            key: `fate:tastes.${key}`,
            onClick: () => {
              tastesOf(p)[key] = TASTE_FATE;
              ctx.redraw();
            },
          }),
          body: pills({
            key: `tastes.${key}`,
            ariaLabel: label,
            items: [
              { value: NO_PREF, label: NO_PREF_LABEL, tip: NO_PREF_TIP },
              ...offered.map((it) => ({ value: it.key, label: it.label })),
            ],
            value: fated ? null : known ? cur : NO_PREF,
            onPick: (v) => {
              // No preference, or a second press on the chosen pill, clears
              // the key (the old chip's toggle).
              const t = tastesOf(p);
              if (v === NO_PREF || t[key] === v) delete t[key];
              else t[key] = v;
              ctx.redraw();
            },
          }),
          note: fated ? 'Fate picks one at the forge, and it binds.' : null,
        });
      };
      page.append(choice('Body type', opts.body_types, 'body_type'), choice('Hair', opts.hair, 'hair'));

      // Age from / Age to: two steppers that stand at "any" (No preference,
      // its small pill lit) or "fate" (the die lit). From never exceeds to,
      // and to never falls below from; the first press from either lands as
      // it always did.
      const floor = floorOf(ctx);
      const ageRow = (label: string, key: TasteAge): HTMLElement => {
        const raw = p.tastes?.[key];
        const fated = isTasteFate(raw);
        const cur = ageNum(raw) ?? null;
        const { lo, hi, start } = ageWindow(ctx, key);
        const clampTo = (v: number): number => Math.min(hi, Math.max(lo, v));
        const land = (dir: 1 | -1): number | null => {
          if (lo > hi) return null;
          if (cur == null) return clampTo(start);
          const to = cur + dir;
          return to < lo || to > hi ? null : to;
        };
        const down = land(-1);
        const up = land(1);
        const other = ageNum(key === 'age_min' ? p.tastes?.age_max : p.tastes?.age_min);
        const downTip = key === 'age_max' && other != null && cur != null && cur <= other
          ? 'The second age may never fall below the first.'
          : `${floorWord(floor)} at the least.`;
        const upTip = key === 'age_min' && other != null && cur != null && cur >= other
          ? 'The first age may never pass the second.'
          : `No older than ${TASTE_AGE_CEIL}.`;
        return row({
          label,
          control: stepper({
            value: cur,
            // Typing is held to the whole range; the order rule speaks in
            // its own words (the same ones the greyed buttons carry).
            min: floor,
            max: TASTE_AGE_CEIL,
            accept: (v) => (v < lo
              ? 'The second age may never fall below the first.'
              : v > hi
                ? 'The first age may never pass the second.'
                : null),
            placeholder: fated ? 'fate' : 'any',
            key: `tastes.${key}`,
            ariaLabel: label,
            small: true,
            down,
            up,
            downTip: down == null ? downTip : undefined,
            upTip: up == null ? upTip : undefined,
            onRefuse: (msg) => ctx.say(msg, 'err'),
            onChange: (v) => {
              tastesOf(p)[key] = v;
              ctx.say(null);
              ctx.redraw();
            },
          }),
          // "No preference" beside the stepper: the same pill the body and
          // hair rows lead with, lit while the key is absent.
          extras: [
            pills({
              key: `tastes.${key}.pref`,
              ariaLabel: `${label}: no preference`,
              small: true,
              items: [{ value: NO_PREF, label: NO_PREF_LABEL, tip: NO_PREF_TIP }],
              value: raw == null ? NO_PREF : null,
              onPick: () => {
                delete tastesOf(p)[key];
                ctx.say(null);
                ctx.redraw();
              },
            }),
          ],
          die: fateLink({
            on: fated,
            tip: FATE_TIP,
            ariaLabel: `Leave ${label} to fate`,
            key: `fate:tastes.${key}`,
            onClick: () => {
              tastesOf(p)[key] = TASTE_FATE;
              ctx.say(null);
              ctx.redraw();
            },
          }),
        });
      };
      page.append(
        section({
          label: 'Ages you find fair',
          body: [ageRow('Age from', 'age_min'), ageRow('Age to', 'age_max')],
          note: `${floorWord(floor)} at the least; the first age may never pass the second.`,
        }),
      );
      // The old block's explainer, pinned to the page foot.
      page.append(
        ruleNote('Your tastes steer who catches your eye when the forge finds you a lover, a wife or a concubine.'),
      );
    }
    return page;
  },

  complete: () => true,
  issues: () => [],
};
