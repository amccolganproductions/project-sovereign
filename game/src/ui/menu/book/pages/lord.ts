/**
 * Chapter III · The Lord — who you are: First Name, Gender, Age, Station
 * and Starting Wealth (the identity half of the old Ruler step; its faith
 * questions moved to Your Faith, marriage to The Consort, the household to
 * The Household, Inclination to The Tastes, Country Style and Scandal to
 * The Realm).
 */
import { el } from '../../dom';
import type { NewWorldRequest } from '../../../../net/WorldsAPI';
import type { Page, PageCtx } from '../types';
import { MORE_INK, NEEDS_NAME } from '../validation';
import { titleOf } from '../draft';
import { fateLink, label, note, pills, section, stepper, textField } from '../widgets';

const AGE_MIN = 16;
const AGE_MAX = 70;

const errorOf = (ctx: PageCtx, field: string): string | null =>
  ctx.issues().find((i) => i.fieldId === field)?.message ?? null;

export const lordPage: Page = {
  id: 'lord',
  chapter: 'III',
  title: 'The Lord',
  part: 'Part II · The Ruler',
  group: 'Ruler',
  passage:
    'Here you become someone. A name, an age, a rank. Youth inherits quickly and is believed slowly; a crown ' +
    'sits heavier than a county and draws sharper knives. Wealth is what the hall can spend before the first harvest.',

  margin(ctx) {
    const d = ctx.draft;
    const p = d.player;
    const name = [titleOf(d, ctx.options), p.first_name.trim() || '…', p.dynasty.trim()].filter(Boolean).join(' ');
    return {
      heading: 'How you will be styled',
      title: name,
      text: `of ${p.capital_name.trim() || '…'}, in a realm called ${d.world_name.trim() || '…'}.`,
    };
  },

  ledger(ctx) {
    const d = ctx.draft;
    const p = d.player;
    return { label: 'Lord', text: `${p.first_name.trim() || '—'}, ${titleOf(d, ctx.options)}, ${p.age}` };
  },

  right(ctx) {
    const o = ctx.options;
    const p = ctx.draft.player;
    const page = el('div');

    // First Name — required; the die draws from the pool of the lord's sex.
    const nameErr = errorOf(ctx, 'first_name');
    page.append(
      section({
        label: 'First name',
        right: fateLink({
          label: 'Let fate name them',
          tip: 'Let fate name them',
          key: 'die:first_name',
          onClick: () => ctx.dice.rollField('first_name'),
        }),
        body: textField({
          value: p.first_name,
          placeholder: 'name your sovereign',
          maxLength: 30,
          key: 'first_name',
          ariaLabel: 'First name',
          bad: !!nameErr,
          onInput: (v) => {
            p.first_name = v;
            ctx.redraw('left');
          },
        }),
        error: nameErr,
      }),
    );

    // Gender | Age, side by side. Gender flips the name pool and the
    // station titles; the age moves every kin and household window, so both
    // redraw the book (the consort's shown age follows the lord's until set).
    const two = el('div', 'bk-two');
    const genderQ = el('div', 'bk-q');
    const gHead = el('div', 'bk-ql');
    gHead.append(label('Gender'));
    genderQ.append(
      gHead,
      pills({
        key: 'player.gender',
        ariaLabel: 'Gender',
        items: [
          { value: 'Male', label: 'Male' },
          { value: 'Female', label: 'Female' },
        ],
        value: p.gender,
        onPick: (v) => ctx.set('player.gender', v as NewWorldRequest['player']['gender']),
      }),
    );
    const ageQ = el('div', 'bk-q');
    const aHead = el('div', 'bk-ql');
    aHead.append(label('Age'));
    ageQ.append(
      aHead,
      stepper({
        value: p.age,
        min: Math.max(AGE_MIN, ctx.options.romance_min ?? AGE_MIN),
        max: AGE_MAX,
        key: 'player.age',
        ariaLabel: 'Age',
        onRefuse: (msg) => ctx.say(msg, 'err'),
        onChange: (v) => {
          ctx.say(null);
          ctx.set('player.age', v);
        },
      }),
      note(`between ${Math.max(AGE_MIN, ctx.options.romance_min ?? AGE_MIN)} and ${AGE_MAX}`),
    );
    two.append(genderQ, ageQ);
    page.append(two);

    // Station — the tiers' titles follow the lord's sex.
    const tier = o.ruler_tiers.find((t) => t.id === p.ruler_tier);
    page.append(
      section({
        label: 'Station',
        body: pills({
          key: 'player.ruler_tier',
          ariaLabel: 'Station',
          items: o.ruler_tiers.map((t) => ({
            value: t.id,
            label: p.gender === 'Female' ? t.female_title : t.male_title,
            tip: t.description,
          })),
          value: p.ruler_tier,
          onPick: (v) => ctx.set('player.ruler_tier', v),
        }),
        note: tier?.description ?? null,
      }),
    );

    // Starting Wealth.
    const wealth = o.wealth_levels.find((w) => w.id === p.starting_wealth);
    page.append(
      section({
        label: 'Starting wealth',
        body: pills({
          key: 'player.starting_wealth',
          ariaLabel: 'Starting wealth',
          items: o.wealth_levels.map((w) => ({ value: w.id, label: w.label, tip: w.description })),
          value: p.starting_wealth,
          onPick: (v) => ctx.set('player.starting_wealth', v),
        }),
        note: wealth?.description ?? null,
      }),
    );
    return page;
  },

  complete(ctx) {
    return !!ctx.draft.player.first_name.trim();
  },

  issues(ctx) {
    return ctx.draft.player.first_name.trim()
      ? []
      : [{ message: NEEDS_NAME.first, fieldId: 'first_name', footer: MORE_INK }];
  },
};
