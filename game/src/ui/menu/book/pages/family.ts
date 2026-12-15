/**
 * Chapter VI · The Family — the old House step's Family Situation (the six
 * presets from /api/wizard/options: Roll of Fate is the die link, the other
 * five are pills with their description as the note; hovering one previews
 * what it means in the margin) and the Dynasty (free text, the per-field die,
 * and the rolls a link away). Forge Your Own opens every kinsman on The Kin.
 *
 * The rolls are a block whose `hidden` attribute IS the toggle — the old
 * wizard's live defect (`.wz-chips{display:flex}` beat `rolls.hidden`) cannot
 * recur: the book's CSS pins `.bk-root [hidden]` to display:none.
 *
 * A preset other than Forge Your Own sends no kin ages and no "who each child
 * is by": forge() clears both (clearFamilyAges, clearChildParents) — this page
 * leaves the draft's kin untouched, so turning back to Forge Your Own finds
 * the reader's work where it was.
 */
import { el } from '../../dom';
import type { Page, PageCtx } from '../types';
import { houseName } from '../draft';
import { button, fateLink, label, link, note, onClick, pills, ruleNote, textField } from '../widgets';
import { PRESET_MEANS, presetMeans } from '../kinwidgets';

/** The page's own view state (never draft state): the preset under the
 *  pointer, and the rolls of old houses — open, and the handful on show (kept
 *  between redraws so a click does not reshuffle them). Keyed by the draft so a
 *  new wizard starts closed. */
interface View {
  preview: string | null;
  rollsOpen: boolean;
  handful: string[];
}
const views = new WeakMap<object, View>();
const viewOf = (ctx: PageCtx): View => {
  let v = views.get(ctx.draft);
  if (!v) {
    v = { preview: null, rollsOpen: false, handful: [] };
    views.set(ctx.draft, v);
  }
  return v;
};

const HANDFUL = 8;

function drawHandful(all: readonly string[]): string[] {
  return [...all].sort(() => Math.random() - 0.5).slice(0, HANDFUL);
}

const presetKey = (id: string): string => `player.family_preset:${id}`;

/** A preset pill under the pointer previews its meaning in the margin. */
const hover = (ctx: PageCtx) => (id: string | null): void => {
  const v = viewOf(ctx);
  if (v.preview === id) return;
  v.preview = id;
  ctx.redraw('left');
};

/** The preview, only while its pill is really under the pointer (a pill
 *  removed by a click or a page turn never sends its mouseleave). */
function livePreview(ctx: PageCtx): string | null {
  const id = viewOf(ctx).preview;
  if (!id) return null;
  const pill = document.querySelector(`.bk-rpage [data-bk-key="${CSS.escape(presetKey(id))}"]`);
  return pill?.matches(':hover, :focus-visible') ? id : null;
}

export const familyPage: Page = {
  id: 'family',
  chapter: 'VI',
  title: 'The Family',
  part: 'Part III · The House',
  group: 'House',
  passage:
    'Blood comes before you do. Choose the shape of your kin — or forge every relative yourself on the next page — and the name the court will call your house.',

  margin(ctx) {
    const o = ctx.options;
    const id = livePreview(ctx) ?? ctx.draft.player.family_preset;
    const pr = o.family_presets.find((x) => x.id === id);
    if (!pr) return null;
    const m = PRESET_MEANS[pr.id] ? presetMeans(pr.id, ctx.draft.player.marital_status) : undefined;
    return {
      heading: 'What this shape means',
      title: pr.label,
      text: pr.description,
      bullets: m ? [`Parents — ${m[0]}`, `Siblings — ${m[1]}`, `Children — ${m[2]}`] : [],
    };
  },

  ledger(ctx) {
    const d = ctx.draft;
    const pr = ctx.options.family_presets.find((x) => x.id === d.player.family_preset);
    return { label: 'Family', text: `${pr?.label ?? d.player.family_preset} · House ${houseName(d)}` };
  },

  right(ctx) {
    const o = ctx.options;
    const d = ctx.draft;
    const p = d.player;
    const view = viewOf(ctx);
    const page = el('div');

    // The forge's coherence rule (world_params.validate): Widowed, With Heir
    // makes the lord a widow(er) whatever The Consort said. The book says so
    // at once, as the approved design did, instead of letting the forge
    // overrule a page the reader has already turned.
    const pick = (v: string): void => {
      if (v === 'widowed_with_heir' && p.marital_status !== 'widowed') {
        p.family_preset = v;
        p.marital_status = 'widowed';
        ctx.redraw();
        ctx.say(`Widowed, With Heir: your consort is gone — The Consort now reads Widowed.`, 'ok');
        return;
      }
      ctx.say(null);
      ctx.set('player.family_preset', v);
    };

    // Family situation — the presets as pills, Roll of Fate as the die link.
    const fate = o.family_presets.find((x) => x.id === 'random');
    const cur = o.family_presets.find((x) => x.id === p.family_preset);
    const q1 = el('div', 'bk-q');
    const h1 = el('div', 'bk-ql');
    h1.append(label('Family situation'));
    if (fate) {
      h1.append(
        fateLink({
          label: 'Leave to fate',
          on: p.family_preset === 'random',
          tip: `${fate.label} — ${fate.description}`,
          key: 'fate:family_preset',
          onClick: () => pick('random'),
        }),
      );
    }
    q1.append(
      h1,
      pills({
        key: 'player.family_preset',
        ariaLabel: 'Family situation',
        // No tooltip: hovering (or focusing) a preset previews its meaning in
        // the margin, and the chosen one's description is the note below.
        items: o.family_presets.filter((x) => x.id !== 'random').map((x) => ({ value: x.id, label: x.label })),
        value: p.family_preset,
        onPick: pick,
        onHover: hover(ctx),
      }),
    );
    if (cur) q1.append(note(cur.description));
    page.append(q1);

    // Dynasty — free text (blank = the capital's name), the die, the rolls.
    const q = el('div', 'bk-q');
    const head = el('div', 'bk-ql');
    head.append(
      label('Dynasty'),
      fateLink({
        label: 'Let fate name it',
        tip: 'Let fate name it',
        key: 'die:dynasty',
        onClick: () => ctx.dice.rollField('dynasty'),
      }),
    );
    const capital = p.capital_name.trim();
    q.append(
      head,
      textField({
        value: p.dynasty,
        placeholder: `House of ${capital || '…'} — the capital’s name`,
        maxLength: 40,
        key: 'player.dynasty',
        ariaLabel: 'Dynasty',
        onInput: (v) => {
          p.dynasty = v;
          ctx.redraw('left');
        },
      }),
      // The house-name gloss: what a blank field forges (draft.houseName's rule).
      note(`Left blank, the house takes the capital’s name${capital ? ` — House ${capital}` : ''}.`),
    );
    const toggleRow = el('div', 'bk-rl-gap');
    const toggle = link(view.rollsOpen ? 'Close the rolls' : 'Pick from the rolls', () => {
      view.rollsOpen = !view.rollsOpen;
      if (view.rollsOpen) view.handful = drawHandful(o.dynasties);
      ctx.redraw();
    }, 'dynasty:rolls');
    toggle.setAttribute('aria-expanded', String(view.rollsOpen));
    toggle.setAttribute('aria-controls', 'bk-dynasty-rolls');
    toggleRow.append(toggle);
    q.append(toggleRow);
    const rolls = el('div', 'bk-rolls');
    rolls.id = 'bk-dynasty-rolls';
    rolls.hidden = !view.rollsOpen;
    if (view.rollsOpen && view.handful.length === 0) view.handful = drawHandful(o.dynasties);
    for (const name of view.rollsOpen ? view.handful : []) {
      const on = name === p.dynasty.trim();
      const b = button(`bk-pill${on ? ' bk-on' : ''}`, `dynasty:roll:${name}`);
      b.textContent = name;
      b.setAttribute('aria-pressed', String(on));
      onClick(b, () => {
        // A pick fills the field and closes the rolls (the approved design).
        p.dynasty = name;
        view.rollsOpen = false;
        ctx.redraw();
      });
      rolls.append(b);
    }
    if (view.rollsOpen) {
      rolls.append(
        link('another handful', () => {
          view.handful = drawHandful(o.dynasties);
          ctx.redraw();
        }, 'dynasty:more'),
      );
    }
    q.append(rolls);
    page.append(q);

    // The old House step's hint under the presets, as the page's closing rule.
    page.append(ruleNote('A living spouse follows your marital choice on The Consort — presets shape only your kin.'));
    return page;
  },

  complete: () => true,
  issues: () => [],
};
