/**
 * Chapter I · The Realm — the world's name, its capital, its size, its
 * country style and how much it has to confess.
 *
 * Holds the old Step I (Name of the World, Counties / Duchies / Kingdoms)
 * plus three controls the approved book moved here: the Capital (from the
 * old House step), Country Style and Scandal (from the old Ruler step).
 */
import { el } from '../../dom';
import type { Page, PageCtx } from '../types';
import { MORE_INK, NEEDS_NAME } from '../validation';
import { fateLink, numberKnob, pills, section, textField } from '../widgets';

type MapKey = 'num_counties' | 'num_duchies' | 'num_kingdoms';

const mapValue = (ctx: PageCtx, key: MapKey): number =>
  ctx.draft.map?.[key] ?? ctx.options.map_defaults[key];

const errorOf = (ctx: PageCtx, field: string): string | null =>
  ctx.issues().find((i) => i.fieldId === field)?.message ?? null;

export const realmPage: Page = {
  id: 'realm',
  chapter: 'I',
  title: 'The Realm',
  part: 'Part I · The World',
  group: 'World',
  passage:
    'Before there is a lord there is a land. Name it, seat it in a capital, and say how wide it runs. ' +
    'More counties mean more neighbours, more quarrels and a longer road home; and a sleepy realm keeps ' +
    'its secrets where a lurid one has none.',

  margin(ctx) {
    const c = mapValue(ctx, 'num_counties');
    const d = mapValue(ctx, 'num_duchies');
    const k = mapValue(ctx, 'num_kingdoms');
    return {
      heading: 'In the margin',
      title: 'Scale',
      text:
        `${c} counties under ${d} duchies and ${k} kingdom${k === 1 ? '' : 's'}` +
        ` — about ${Math.max(1, Math.round(c / Math.max(1, d)))} counties to a duchy.`,
    };
  },

  ledger(ctx) {
    const d = ctx.draft;
    return { label: 'Realm', text: `${d.world_name.trim() || '—'}, ${d.player.capital_name.trim() || '—'}` };
  },

  right(ctx) {
    const d = ctx.draft;
    const p = d.player;
    const o = ctx.options;
    const page = el('div');

    // Name of the World — required; the die rerolls it even when filled.
    const worldErr = errorOf(ctx, 'world_name');
    page.append(
      section({
        label: 'Name of the world',
        right: fateLink({
          label: 'Let fate name it',
          tip: 'Let fate name it',
          key: 'die:world_name',
          onClick: () => ctx.dice.rollField('world_name'),
        }),
        body: textField({
          value: d.world_name,
          placeholder: 'name the realm',
          maxLength: 40,
          key: 'world_name',
          ariaLabel: 'Name of the world',
          bad: !!worldErr,
          onInput: (v) => {
            d.world_name = v;
            ctx.redraw('left');
          },
        }),
        error: worldErr,
      }),
    );

    // The Capital — required; moved here from the old House step.
    const capErr = errorOf(ctx, 'capital_name');
    page.append(
      section({
        label: 'The capital',
        right: fateLink({
          label: 'Let fate name it',
          tip: 'Let fate name it',
          key: 'die:capital_name',
          onClick: () => ctx.dice.rollField('capital_name'),
        }),
        body: textField({
          value: p.capital_name,
          placeholder: 'name your seat',
          maxLength: 40,
          key: 'capital_name',
          ariaLabel: 'The capital',
          bad: !!capErr,
          onInput: (v) => {
            p.capital_name = v;
            ctx.redraw('left');
          },
        }),
        error: capErr,
        note: 'The seat of your house. The dynasty takes its name from it unless you choose another.',
      }),
    );

    // The size of the realm — the server's own limits and defaults.
    const knob = (label: string, key: MapKey, step: number): HTMLElement => {
      const [lo, hi] = o.map_limits[key] ?? [1, 999];
      return numberKnob({
        label,
        value: mapValue(ctx, key),
        min: lo,
        max: hi,
        step,
        key: `map.${key}`,
        onRefuse: (msg) => ctx.say(msg, 'err'),
        onChange: (v) => {
          ctx.say(null);
          ctx.set(`map.${key}`, v);
        },
      });
    };
    const trio = el('div', 'bk-trio');
    trio.append(knob('Counties', 'num_counties', 5), knob('Duchies', 'num_duchies', 1), knob('Kingdoms', 'num_kingdoms', 1));
    page.append(section({ label: 'The size of the realm', body: trio }));

    // Country Style — only the default is forged today.
    if (o.country_styles.length) {
      page.append(
        section({
          label: 'Country style',
          body: pills({
            key: 'player.country_style',
            ariaLabel: 'Country style',
            items: o.country_styles.map((c) => ({
              value: c.id,
              label: c.label,
              disabled: !c.enabled,
              tip: c.enabled ? undefined : 'a future epic',
            })),
            value: p.country_style,
            onPick: (v) => ctx.set('player.country_style', v),
          }),
          note: 'Only the default is forged today; the rest await a future epic.',
        }),
      );
    }

    // Scandal — guarded on the payload, never defaulted into existence: if
    // the server stops sending scandal_levels the question is absent, not an
    // empty row that looks like a choice nobody made.
    if (o.scandal_levels?.length) {
      const cur = o.scandal_levels.find((s) => s.id === p.scandal_level);
      page.append(
        section({
          label: 'How much the realm has to confess',
          body: pills({
            key: 'player.scandal_level',
            ariaLabel: 'Scandal',
            items: o.scandal_levels.map((s) => ({ value: s.id, label: s.label, tip: s.description })),
            value: p.scandal_level,
            onPick: (v) => ctx.set('player.scandal_level', v),
          }),
          note: cur?.description ?? null,
        }),
      );
    }
    return page;
  },

  complete(ctx) {
    return !!ctx.draft.world_name.trim() && !!ctx.draft.player.capital_name.trim();
  },

  issues(ctx) {
    const out = [];
    if (!ctx.draft.world_name.trim()) out.push({ message: NEEDS_NAME.world, fieldId: 'world_name', footer: MORE_INK });
    if (!ctx.draft.player.capital_name.trim()) {
      out.push({ message: NEEDS_NAME.capital, fieldId: 'capital_name', footer: MORE_INK });
    }
    return out;
  },
};
