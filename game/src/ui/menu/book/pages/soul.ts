/**
 * Chapter VIII · The Soul — the old Soul step's character, buried truths and
 * story, on three leaves:
 *
 *   Character      the soul traits as mockup A's opposed-pair CAPSULES (one
 *                  joined capsule per group, the pick gold with a check, its
 *                  opposites dimmed), the "n of 4" meter, and the Marks of Fate
 *                  capsule beneath (they count against the same four).
 *   Buried truths  the old "choose your secrets (spoils the mystery)" toggle and
 *                  the drawer of hidden traits it opens.
 *   Your story     the whispered backstory and its counter.
 *
 * The Marks of Birth moved to The Body (they gate the looks there).
 *
 * Every list, limit and description comes from /api/wizard/options — nothing
 * is invented here. The pick law is the old picker's, exactly: choosing one
 * trait of a group clears its opposites; at the limit a new pick is refused
 * with "only N may be chosen here — unpick one first." (a swap inside a group
 * still goes through, as it always did). Roll the Dice (the shell's, wired to
 * WorldWizard.rollPage) rolls three when none are chosen.
 */
import { el } from '../../dom';
import type { Page, PageCtx } from '../types';
import type { NewWorldRequest } from '../../../../net/WorldsAPI';
import {
  button,
  capsule,
  fateLink,
  icon,
  note,
  onClick,
  plate,
  ruleNote,
  section,
  tag,
  textArea,
  toggle,
  tally,
} from '../widgets';
import { groupCapsules, groupOf, inWords, limitMsg, togglePick } from '../soulwidgets';

/**
 * Never offered in the drawer: the lover's child's secret is dealt by the forge
 * (plans/wizard-book.md B2), not a hidden trait a lord may pick. The server's
 * catalogue does not carry it; this is a belt for a future one that might.
 */
const NOT_PICKABLE = new Set(['Secret Child']);

// ---- page-local state (keyed by the draft, so a new wizard starts fresh) -------

interface SoulUi {
  /** The secrets drawer is open (the old toggle). */
  secretsOpen: boolean;
}
const uiOf = new WeakMap<object, SoulUi>();
function ui(ctx: PageCtx): SoulUi {
  let s = uiOf.get(ctx.draft);
  if (!s) {
    // A returned draft that already holds secrets opens with the drawer open.
    s = { secretsOpen: ctx.draft.player.hidden_traits.length > 0 || !!ctx.draft.player.no_secrets };
    uiOf.set(ctx.draft, s);
  }
  return s;
}

/** The trait under the pointer / focus: its description fills the margin. */
let hovered: string | null = null;
const hover = (ctx: PageCtx) => (t: string | null): void => {
  if (hovered === t) return;
  hovered = t;
  ctx.redraw('left');
};

export const soulPage: Page = {
  id: 'soul',
  chapter: 'VIII',
  title: 'The Soul',
  part: 'Part IV · The Soul',
  group: 'Soul',
  passage:
    'What you are is what you do when no one is watching. Choose up to four traits, one from each opposed pair, or leave the pen to fate and it rolls three. They colour every choice that falls to you and every judgement made of you.',

  leaves: [
    {
      id: 'character',
      label: 'Character',
      tally: (ctx) => {
        const n = ctx.draft.player.traits.length;
        return n ? `${n}/${ctx.options.trait_pick_limit}` : 'fate';
      },
    },
    {
      id: 'truths',
      label: 'Buried truths',
      tally: (ctx) => {
        const n = ctx.draft.player.hidden_traits.length;
        if (ctx.draft.player.no_secrets) return 'none';
        return n ? `${n}/${ctx.options.hidden_pick_limit}` : 'fate';
      },
    },
    {
      id: 'story',
      label: 'Your story',
      tally: (ctx) => (ctx.draft.player.backstory.trim() ? 'written' : 'blank'),
    },
  ],

  margin(ctx) {
    const o = ctx.options;
    if (hovered) {
      const d = o.traits.descriptions[hovered] ?? o.hidden_traits.descriptions[hovered];
      return { heading: 'In the margin', title: hovered, text: d ?? '' };
    }
    return {
      heading: 'In the margin',
      title: 'Hover a trait',
      text:
        'Traits come in opposed pairs — a soul holds one of each at most. ' +
        `${cap(inWords(o.trait_pick_limit))} in all; leave the pen alone and fate rolls three.`,
    };
  },

  ledger(ctx) {
    const t = ctx.draft.player.traits;
    return { label: 'Soul', text: t.length ? t.join(' · ') : 'fate rolls three' };
  },

  right(ctx, leaf) {
    hovered = null;
    if (leaf === 'truths') return truthsLeaf(ctx);
    if (leaf === 'story') return storyLeaf(ctx);
    return characterLeaf(ctx);
  },

  // Nothing on this page is required: an empty soul is fate's three.
  complete: () => true,
  issues: () => [],
};

function cap(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// ---- Character -------------------------------------------------------------------

function characterLeaf(ctx: PageCtx): HTMLElement {
  const o = ctx.options;
  const p = ctx.draft.player;
  const limit = o.trait_pick_limit;
  const page = el('div', 'bk-soulpg');
  const n = p.traits.length;

  const pick = (t: string): void => {
    const next = togglePick(p.traits, t, groupOf(o.traits, t), limit);
    if (!next) {
      ctx.say(limitMsg(limit), 'err');
      return;
    }
    p.traits = next;
    ctx.say(null);
    ctx.redraw();
  };

  page.append(
    tally({
      n,
      of: limit,
      text: `${n} of ${limit} chosen — leave empty and fate rolls three.`,
      right: fateLink({
        label: 'Leave to fate',
        on: n === 0,
        tip: n === 0 ? 'Left to fate — it rolls three' : 'Hand every trait back to fate',
        key: 'fate:traits',
        onClick: () => {
          p.traits = [];
          ctx.say(null);
          ctx.redraw();
        },
      }),
    }),
    groupCapsules({ groups: o.traits.groups, picked: p.traits, limit, key: 'trait', onToggle: pick, onHover: hover(ctx), halvesFirst: true }),
  );

  if (o.traits.independent.length) {
    page.append(
      section({
        label: 'Marks of fate',
        body: capsule({
          options: o.traits.independent,
          picked: p.traits,
          limit,
          key: 'trait',
          opposed: false,
          onToggle: pick,
          onHover: hover(ctx),
        }),
        note: `Oddities of the mind — they count against the same ${inWords(limit)}.`,
      }),
    );
  }
  return page;
}

// ---- Buried truths ---------------------------------------------------------------

function truthsLeaf(ctx: PageCtx): HTMLElement {
  const o = ctx.options;
  const p = ctx.draft.player;
  const s = ui(ctx);
  const limit = o.hidden_pick_limit;
  const page = el('div', 'bk-soulpg');
  const open = s.secretsOpen || p.hidden_traits.length > 0 || !!p.no_secrets;

  // The old toggle: opening the drawer is the consent to spoil the mystery.
  // Closing it hands the picks back to fate (the switch says so): a closed
  // drawer never forges secrets the reader can no longer see.
  const sw = el('div', 'bk-swrow bk-f');
  sw.append(
    el('span', 'bk-lab', 'Choose my secrets'),
    toggle({
      on: open,
      key: 'soul.secrets',
      ariaLabel: 'Choose my secrets — this spoils the mystery',
      onChange: (v) => {
        s.secretsOpen = v;
        if (!v) {
          p.hidden_traits = [];
          p.no_secrets = false;
        }
        ctx.say(null);
        ctx.redraw();
      },
    }),
    el('p', undefined, 'This spoils the mystery. Left off, fate buries one.'),
  );
  page.append(sw);

  if (!open) {
    page.append(plate('Left to fate', 'Leave empty and fate buries one — you will not read it here.'));
    page.append(truthsRule(limit));
    return page;
  }

  const hidden = p.hidden_traits;
  const n = hidden.length;
  const pick = (t: string): void => {
    const next = togglePick(hidden, t, groupOf(o.hidden_traits, t), limit);
    if (!next) {
      ctx.say(limitMsg(limit), 'err');
      return;
    }
    p.hidden_traits = next;
    p.no_secrets = false; // picking a secret ends "None"
    ctx.say(null);
    ctx.redraw();
  };

  const none = !!p.no_secrets;
  const q = el('div', 'bk-q bk-truths');
  // Two choices beside the meter: fate buries one, or "None" — no secret at
  // all (the forge's no_secret: no hidden trait, no secret written for him).
  const choices = el('span', 'bk-truths-choices');
  choices.style.display = 'inline-flex';
  choices.style.gap = '12px';
  choices.append(
    fateLink({
      label: 'Leave to fate',
      on: n === 0 && !none,
      tip: n === 0 && !none ? 'Left to fate — it buries one' : 'Hand the secrets back to fate',
      key: 'fate:hidden',
      onClick: () => {
        p.hidden_traits = [];
        p.no_secrets = false;
        ctx.say(null);
        ctx.redraw();
      },
    }),
    noneLink(none, () => {
      p.hidden_traits = [];
      p.no_secrets = true;
      ctx.say(null);
      ctx.redraw();
    }),
  );
  q.append(
    tally({
      n,
      of: limit,
      text: none
        ? 'None — you carry no secret at all.'
        : `${n} of ${limit} chosen — leave empty and fate buries one.`,
      right: choices,
    }),
  );
  // Opposed groups (none today) as capsules, the rest as a cloud of pills.
  const groups = o.hidden_traits.groups
    .map((g) => g.filter((t) => !NOT_PICKABLE.has(t)))
    .filter((g) => g.length > 0);
  if (groups.length) {
    q.append(groupCapsules({ groups, picked: hidden, limit, key: 'hidden', onToggle: pick, onHover: hover(ctx) }));
  }
  const loose = o.hidden_traits.independent.filter((t) => !NOT_PICKABLE.has(t));
  if (loose.length) q.append(cloud(ctx, loose, hidden, limit, pick));
  // A note under the picks when the other pages' choices (kin, inclination)
  // make a two-way secret impossible or uncertain. Advice only: it never
  // blocks the forge, and it is recomputed on every draw, so it comes and goes
  // as the reader changes those pages and returns.
  for (const t of hidden) {
    const why = secretCaveat(p, t);
    if (why) q.append(note(`${t} — ${why}`));
  }
  page.append(q, truthsRule(limit));
  return page;
}

/** "None" beside "Leave to fate": the fate link's look, without the die. */
function noneLink(on: boolean, fn: () => void): HTMLButtonElement {
  const b = button(`bk-fate${on ? ' bk-on' : ''}`, 'none:hidden');
  b.append(el('span', undefined, 'None'));
  b.title = on ? 'No secret at all — nothing is buried' : 'Choose no secret at all';
  onClick(b, fn);
  return b;
}

function truthsRule(limit: number): HTMLElement {
  return ruleNote(
    `At most ${inWords(limit)}. Left to fate, a secret is buried at the forge. One you choose is kept wherever the realm allows — a note beneath it says when it cannot be.`,
  );
}

type Player = NewWorldRequest['player'];
type Sex = 'Male' | 'Female';

/** The sexes the lord is drawn to; null while the inclination is fate's. */
function drawnTo(p: Player): Sex[] | null {
  const other: Sex = p.gender === 'Male' ? 'Female' : 'Male';
  switch (p.sexuality) {
    case 'Heterosexual': return [other];
    case 'Homosexual': return [p.gender];
    case 'Bisexual': return ['Male', 'Female'];
    case 'Asexual': return [];
    default: return null;
  }
}

/** Could a custom family hold a living, grown (18+) kinsman of a drawn sex?
 *  An unset age is fate's: a sibling may be grown, a child only when the lord
 *  is old enough (36) to have one of eighteen. 'sure' when a parent, sibling
 *  or twin of a drawn sex qualifies; 'chance' when only children could (the
 *  forge deals a child's sex by the dice); 'none' otherwise. */
function grownKin(p: Player, sexes: Sex[]): 'sure' | 'chance' | 'none' {
  const fc = p.family_custom;
  const grown = (a: number | null | undefined, unsetOk: boolean): boolean => (a == null ? unsetOk : a >= 18);
  // A sibling counts as SURE only with a set age of 18+; an unset age is fate's.
  const sibs = (sex: Sex, n: number, ages: (number | null)[] | undefined, unsetOk: boolean): boolean =>
    sexes.includes(sex) && Array.from({ length: n }, (_, i) => ages?.[i]).some((a) => grown(a, unsetOk));
  const sure =
    (fc.father && sexes.includes('Male')) ||
    (fc.mother && sexes.includes('Female')) ||
    sibs('Male', fc.brothers, fc.brother_ages, false) ||
    sibs('Female', fc.sisters, fc.sister_ages, false) ||
    // A twin is the lord's own age.
    (p.age >= 18 && ((fc.twin === 'brother' && sexes.includes('Male')) || (fc.twin === 'sister' && sexes.includes('Female'))));
  if (sure) return 'sure';
  if (sibs('Male', fc.brothers, fc.brother_ages, true) || sibs('Female', fc.sisters, fc.sister_ages, true)) return 'chance';
  const child = sexes.length > 0 && Array.from({ length: fc.children }, (_, i) => fc.child_ages?.[i]).some((a) => grown(a, p.age >= 36));
  if (!child) return 'none';
  return sexes.length === 2 ? 'sure' : 'chance';
}

const FATE_FAMILY = 'whether this one can be kept depends on the family fate deals you.';
const FATE_HEART = 'whether this one can be kept depends on the inclination fate deals you.';

/** Why a picked two-way secret may not hold, in plain words — or null. */
function secretCaveat(p: Player, t: string): string | null {
  if (t !== 'Incestuous' && t !== 'Adulterer' && t !== 'Against Nature') return null;
  const sexes = drawnTo(p);
  if (sexes && sexes.length === 0) return 'you are drawn to no one, so no one can share this secret with you, and it will not be kept.';
  // Fate may deal an inclination toward no one, which no secret survives.
  if (t === 'Adulterer') return sexes ? null : FATE_HEART;
  if (t === 'Against Nature') {
    if (!sexes) return FATE_HEART;
    return sexes.includes(p.gender) ? null : 'you are drawn only to the other sex, so this secret cannot be kept.';
  }
  // Incestuous: a grown kinsman or kinswoman the lord is drawn to.
  if (p.family_preset === 'orphan') {
    const grownChild = p.age >= 36 && p.marital_status !== 'single';
    if (!grownChild) return 'an orphan with no grown child has no kin to share this secret, so it will not be kept.';
    return FATE_FAMILY;
  }
  if (p.family_preset === 'custom') {
    const kin = grownKin(p, sexes ?? ['Male', 'Female']);
    if (kin === 'none') {
      return 'none of your living kin is grown and of a sex you are drawn to, so this secret cannot be kept.';
    }
    if (!sexes) return FATE_HEART;
    return kin === 'chance' ? FATE_FAMILY : null;
  }
  // Full Hearth and Large Family keep both parents living.
  if (sexes && (p.family_preset === 'both_parents_alive' || p.family_preset === 'large_family')) return null;
  return sexes ? FATE_FAMILY : FATE_HEART;
}

/** A cloud of independent multi-pick pills (the secrets drawer). */
function cloud(
  ctx: PageCtx,
  items: string[],
  picked: readonly string[],
  limit: number,
  onToggle: (t: string) => void,
): HTMLDivElement {
  const box = el('div', 'bk-cloud');
  box.setAttribute('role', 'group');
  const onHover = hover(ctx);
  for (const t of items) {
    const on = picked.includes(t);
    const full = !on && picked.length >= limit;
    const b = button(`bk-pill${on ? ' bk-on' : ''}${full ? ' bk-soft' : ''}`, `hidden:${t}`);
    b.setAttribute('role', 'checkbox');
    b.setAttribute('aria-checked', String(on));
    if (on) b.append(icon('check'));
    b.append(el('span', undefined, t));
    if (full) b.dataset.tip = limitMsg(limit);
    onClick(b, () => onToggle(t));
    b.addEventListener('mouseenter', () => onHover(t));
    b.addEventListener('mouseleave', () => onHover(null));
    b.addEventListener('focus', () => onHover(t));
    b.addEventListener('blur', () => onHover(null));
    box.append(b);
  }
  return box;
}

// ---- Your story ------------------------------------------------------------------

function storyLeaf(ctx: PageCtx): HTMLElement {
  const o = ctx.options;
  const p = ctx.draft.player;
  const max = o.backstory_max_len;
  const page = el('div', 'bk-soulpg');
  const count = tag(`${p.backstory.length} of ${max}`);
  const area = textArea({
    value: p.backstory,
    // The old wizard's words, unchanged.
    placeholder:
      'whispered to the chroniclers — e.g. "an exiled second son, returned from crusade with a dead brother’s ring"',
    maxLength: max,
    rows: 7,
    key: 'player.backstory',
    ariaLabel: 'Your story',
    onInput: (v) => {
      const was = !!p.backstory.trim();
      p.backstory = v;
      count.textContent = `${v.length} of ${max}`;
      // The leaf tab reads "written" / "blank": redraw (focus and caret are
      // kept by the key) only when that changes.
      if (was !== !!v.trim()) ctx.redraw();
    },
  });
  page.append(
    section({
      label: 'Your story',
      right: count,
      body: area,
      note: 'shapes your generated secret, goals and first memories — leave blank for pure dice',
    }),
    ruleNote(`At most ${max} characters. Nothing here is required.`),
  );
  return page;
}
