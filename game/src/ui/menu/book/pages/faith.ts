/**
 * Chapter II · Your Faith — the three faith questions the old Ruler step
 * piled together: the lord's own Faith (with its doctrine), the Realm Faith
 * (his liege's) and the World Faiths mix.
 *
 * The lord's faith gates the household (further wives, concubines): the
 * shell's normalise() trims the household to the new faith on the redraw
 * this pick causes, exactly as the old Ruler step did at render.
 */
import { el } from '../../dom';
import type { Page, PageCtx } from '../types';
import { faithOf } from '../draft';
import { fateLink, pills, section } from '../widgets';

/** A faith pill under the pointer previews its doctrine in the margin. */
let preview: string | null = null;

const hover = (ctx: PageCtx) => (id: string | null): void => {
  if (preview === id) return;
  preview = id;
  ctx.redraw('left');
};

export const faithPage: Page = {
  id: 'faith',
  chapter: 'II',
  title: 'Your Faith',
  part: 'Part II · The Ruler',
  group: 'Ruler',
  passage:
    'Faith is the law beneath the law. It says how many wives a man may keep, who may rule after him and ' +
    'what the holy men will forgive. Your own faith and that of the land you serve may differ — and the gap ' +
    'between them is where trouble grows.',

  margin(ctx) {
    const o = ctx.options;
    const r = (preview && (o.religions.find((x) => x.id === preview)
      ?? o.secret_religions?.find((x) => x.id === preview))) || faithOf(ctx.draft, o);
    if (!r) return null;
    return { heading: 'Doctrine', title: r.name, bullets: r.summary ?? [] };
  },

  ledger(ctx) {
    const o = ctx.options;
    const p = ctx.draft.player;
    const own = faithOf(ctx.draft, o)?.name ?? p.religion_id;
    const land = p.realm_religion_id !== 'random'
      ? o.realm_religions.find((r) => r.id === p.realm_religion_id)?.name
      : null;
    const hidden = p.secret_religion_id
      ? o.secret_religions?.find((r) => r.id === p.secret_religion_id)?.name
      : null;
    let text = land && land !== own ? `${own} · the land keeps ${land}` : own;
    if (hidden) text += ` · in secret, ${hidden}`;
    return { label: 'Faith', text };
  },

  right(ctx) {
    const o = ctx.options;
    const d = ctx.draft;
    const p = d.player;
    const page = el('div');
    preview = null;

    page.append(
      section({
        label: 'Your faith',
        body: pills({
          key: 'player.religion_id',
          ariaLabel: 'Your faith',
          small: true,
          items: o.religions.map((r) => ({ value: r.id, label: r.name })),
          value: p.religion_id,
          onPick: (v) => {
            // a faith cannot be both professed and kept in secret (world_params refuses it)
            if (p.secret_religion_id === v) ctx.set('player.secret_religion_id', '');
            ctx.set('player.religion_id', v);
          },
          onHover: hover(ctx),
        }),
        note: 'What you kneel to. Its law decides how many wives and concubines you may keep.',
      }),
    );

    // A faith kept in secret under the public one (marriage under strain P6):
    // offered only when the server lists such faiths; never the faith he
    // professes. Kept hidden it is a life; declared, every faith's ire.
    const secretFaiths = (o.secret_religions ?? []).filter((r) => r.id !== p.religion_id);
    if (secretFaiths.length) {
      const held = p.secret_religion_id && secretFaiths.some((r) => r.id === p.secret_religion_id)
        ? p.secret_religion_id
        : '';
      page.append(
        section({
          label: 'A faith kept in secret',
          body: pills({
            key: 'player.secret_religion_id',
            ariaLabel: 'A faith kept in secret',
            small: true,
            items: [{ value: '', label: 'None' }, ...secretFaiths.map((r) => ({ value: r.id, label: r.name }))],
            value: held,
            onPick: (v) => ctx.set('player.secret_religion_id', v),
            onHover: hover(ctx),
          }),
          note: 'What you truly believe behind the faith you profess. Kept hidden, it is your life; declared, every faith turns on you.',
        }),
      );
    }

    // The realm's faith: the named faiths as pills, "Roll of Fate" (the
    // server's `random` entry) as the die link beside the label.
    const fate = o.realm_religions.find((r) => r.id === 'random');
    page.append(
      section({
        label: 'The faith of the land you serve',
        right: fate
          ? fateLink({
              label: 'Leave to fate',
              on: p.realm_religion_id === 'random',
              tip: 'Roll of Fate — the realm’s faith is drawn at the forge',
              key: 'fate:realm_religion_id',
              onClick: () => ctx.set('player.realm_religion_id', 'random'),
            })
          : null,
        body: pills({
          key: 'player.realm_religion_id',
          ariaLabel: 'The faith of the land you serve',
          small: true,
          items: o.realm_religions.filter((r) => r.id !== 'random').map((r) => ({ value: r.id, label: r.name })),
          value: p.realm_religion_id,
          onPick: (v) => ctx.set('player.realm_religion_id', v),
          onHover: hover(ctx),
        }),
        note: 'Your liege’s faith — his court, and the realm’s altars, follow it.',
      }),
    );

    if (o.world_faith_mixes?.length) {
      const mix = d.world_faith_mix ?? 'historical';
      page.append(
        section({
          label: 'The faiths of the world',
          body: pills({
            key: 'world_faith_mix',
            ariaLabel: 'The faiths of the world',
            small: true,
            items: o.world_faith_mixes.map((m) => ({ value: m.id, label: m.label, tip: m.description })),
            value: mix,
            onPick: (v) => ctx.set('world_faith_mix', v),
          }),
          note:
            o.world_faith_mixes.find((m) => m.id === mix)?.description ??
            'How the great faiths share the wider map beyond your realm.',
        }),
      );
    }
    return page;
  },

  complete: () => true,
  issues: () => [],
};
