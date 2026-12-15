/**
 * Chapter IV · The Consort — the old Ruler step's marriage block: Marital
 * Status (Roll of Fate · Unwed · Married · Widowed), and when married the
 * consort's name (with the per-field die) and the consort's age.
 *
 * THE CONSORT'S AGE STARTS ON FATE (user, 2026-09-30: "The consort doesn't
 * have an option for a random age, unlike the further wives and concubines
 * options. Just to be consistent, can you have it start on random like the
 * others?"). The row is the further wives' own kin-age row (widgets.ageRow):
 * `spouse.age` null = fate — the stepper reads "fate", the die is lit, and
 * forge() SENDS null, so the forge rolls her age (kin_ages E2: fitted to the
 * children she must have borne). The first press lands where a further
 * wife's does (kinAges.defaultAge: the lord's age), and the die hands the age
 * back to fate.
 *
 * The law of Earth 8 (2026-09-02; plans/kin-ages.md D4) still holds in its
 * honest form: WHAT THE READER SEES IS WHAT THE FORGE MAKES. A number shown
 * is the number forged — a consort the reader had read as 18 never walks in
 * at 20 — and "fate" shown is rolled. (D4 made the untouched stepper SHOW the
 * lord's age and forge() commit it, `spouse.age ?? P`; there is no shown
 * number now until the reader sets one.)
 *
 * The household (further wives, concubines) is The Household's; issues here
 * are only the consort's own (kinAges R6).
 */
import { el } from '../../dom';
import type { Page, PageCtx } from '../types';
import { kinPageIssues } from '../validation';
import { faithOf, householdOpen } from '../draft';
import { ageFlagged, ageRow, fateLink, pills, plate, section, textField } from '../widgets';
import { CONSORT_MAX, CONSORT_MIN, kinAgeIssues } from '../../kinAges';

/** The note under Marital status (UI narration, not a voice). */
function maritalNote(ctx: PageCtx): string | null {
  const p = ctx.draft.player;
  const m = p.marital_status;
  const widow = p.gender === 'Female' ? 'widow' : 'widower';
  // The forge's own coherence rule (world_params.validate): the Widowed, With
  // Heir family wins over any other marital choice. Say so where it is chosen.
  if (p.family_preset === 'widowed_with_heir' && m !== 'widowed') {
    return `Your family shape, Widowed, With Heir, makes you a ${widow} at the forge whatever is chosen here.`;
  }
  switch (m) {
    case 'random':
      return 'Fate will decide at the forge whether a consort waits for you.';
    case 'single':
      return 'You begin the game unwed. Courts talk; alliances wait.';
    case 'married':
      return householdOpen(ctx.draft, ctx.options)
        ? `A living spouse follows this choice; the household of further ${p.gender === 'Female' ? 'husbands' : 'wives'} follows the next page.`
        : 'A living spouse follows this choice.';
    case 'widowed':
      return `You begin the game a ${widow}: no living consort.`;
    default:
      return null;
  }
}

/** The consort's age row — the further wives' kin-age row (stepper that
 *  stands at "fate", the die in the die column, the red flag and its reason
 *  under the stepper on a stale age, never cleared). */
function consortAgeRow(ctx: PageCtx): HTMLDivElement {
  const flagMsg = kinAgeIssues(ctx.draft.player).find((i) => i.flag.includes('spouse'))?.message;
  return ageRow(ctx, 'spouse', { note: flagMsg ?? null });
}

export const consortPage: Page = {
  id: 'consort',
  chapter: 'IV',
  title: 'The Consort',
  part: 'Part II · The Ruler',
  group: 'Ruler',
  passage:
    'A marriage is the first alliance a lord makes and the first he can regret. Wed, stay unwed, or begin as a widower — the years between you and your consort will colour every quarrel and every heir.',

  margin(ctx) {
    const f = faithOf(ctx.draft, ctx.options);
    if (!f) return null;
    return { heading: 'In the margin', title: f.name, text: f.summary?.[0] ? `${f.summary[0]}.` : undefined };
  },

  ledger(ctx) {
    const p = ctx.draft.player;
    const m = p.marital_status;
    const text =
      m === 'married'
        ? `${p.spouse.first_name.trim() || 'named by fate'}, ${p.spouse.age ?? 'age by fate'}`
        : m === 'widowed'
          ? 'widowed'
          : m === 'single'
            ? 'unwed'
            : 'as fate wills';
    return { label: 'Consort', text };
  },

  right(ctx) {
    const o = ctx.options;
    const p = ctx.draft.player;
    const m = p.marital_status;
    const female = p.gender === 'Female';
    const page = el('div');

    // Marital Status — the named statuses as pills; "Roll of Fate" (the
    // server's `random`) is the die link beside the label.
    const fate = o.marital_statuses.find((s) => s.id === 'random');
    page.append(
      section({
        label: 'Marital status',
        right: fate
          ? fateLink({
              label: 'Leave to fate',
              on: m === 'random',
              tip: `${fate.label} — the forge decides whether a consort waits for you`,
              key: 'fate:marital_status',
              onClick: () => ctx.set('player.marital_status', 'random'),
            })
          : null,
        body: pills({
          key: 'player.marital_status',
          ariaLabel: 'Marital status',
          items: o.marital_statuses.filter((s) => s.id !== 'random').map((s) => ({ value: s.id, label: s.label })),
          value: m,
          onPick: (v) => ctx.set('player.marital_status', v),
        }),
        note: maritalNote(ctx),
      }),
    );

    if (m === 'married') {
      const flagged = ageFlagged(p, 'spouse');
      page.append(
        section({
          label: 'The consort’s name',
          right: fateLink({
            label: 'Let fate name them',
            tip: 'Let fate name them',
            key: 'die:spouse_name',
            onClick: () => ctx.dice.rollField('spouse_name'),
          }),
          body: textField({
            value: p.spouse.first_name,
            placeholder: 'name your consort — or let fate',
            maxLength: 30,
            key: 'spouse.first_name',
            ariaLabel: 'The consort’s name',
            onInput: (v) => {
              p.spouse.first_name = v;
              ctx.redraw('left');
            },
          }),
          note: p.spouse.first_name.trim() ? null : 'Left blank, fate names them at the forge.',
        }),
        section({
          label: 'The consort’s age',
          body: consortAgeRow(ctx),
          // A stale age speaks under its own stepper instead (the row's note).
          note: flagged
            ? null
            : p.spouse.age == null
              ? `fate rolls it at the forge unless you set it — between ${CONSORT_MIN} and ${CONSORT_MAX}`
              : `between ${CONSORT_MIN} and ${CONSORT_MAX}`,
        }),
      );
    } else if (m === 'widowed') {
      page.append(
        plate(
          'The empty chair',
          `You are a widow${female ? '' : 'er'} from the first day. Any children of that marriage are named on The Kin.`,
        ),
      );
    } else if (m === 'single') {
      page.append(
        plate('No consort', 'No marriage is pledged. Turn the marital status to Married to name a consort and set their age.'),
      );
    } else {
      page.append(
        plate('As fate wills', 'Choose Married to name your consort and set their age yourself.'),
      );
    }
    return page;
  },

  complete: () => true,

  // Only the consort's own age (R6) — the further wives and concubines are
  // The Household's.
  issues: (ctx) => kinPageIssues(ctx.draft.player, 'ruler', (f) => f === 'spouse'),
};
