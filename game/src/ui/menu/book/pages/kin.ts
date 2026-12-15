/**
 * Chapter VII · The Kin — the old House step's kin builder ("Forge Your
 * Own"), in two leaves, with the family diagram on the left page.
 *
 *   Parents & siblings — Father / Mother (lives ↔ dead, an age that a dead
 *     parent "would be now"), Brothers | Sisters side by side (a count, then
 *     an age per soul, twin/triplet tags), the Twin (None · Brother · Sister;
 *     a choice that would make four born at once is dimmed).
 *   Children — a count, then per child its age AND who it is by (Fate ·
 *     Consort · Wife 2.. · Concubine 1.. · Lover; a lady: Fate · Husband ·
 *     Lover), the window of the named mother as its note; one child may be
 *     the lover's — its age is fate's ("fate, in her window") and "Known as
 *     Secret / Public / Leave to fate" appears under it.
 *
 * Every limit, grey-out and note is kinAges.ts's (R1–R10); a stale pick is
 * red with its reason and NEVER cleared (issues() refuses Next; the forge
 * re-checks). A preset other than Forge Your Own shows what it means and
 * fate's outline of the tree; forge() — not this page — clears the kin ages
 * and parents such a preset must not send.
 */
import { el } from '../../dom';
import type { Page, PageCtx, PageLeaf } from '../types';
import { kinPageIssues } from '../validation';
import {
  ageDie,
  ageFlagged,
  ageRow,
  ageStepper,
  ageTag,
  button,
  icon,
  label,
  note,
  onClick,
  pills,
  plate,
  row,
  ruleNote,
  section,
  stepper,
  tag,
  toggle,
} from '../widgets';
import {
  type KinAgeField,
  getAge,
  getChildParent,
  kinAgeIssues,
  siblingBirthSize,
  syncKinArrays,
  twinEnabled,
} from '../../kinAges';
import { childHosts, genogram } from '../genogram';
import { presetMeans, bastardTag, byButton, byFlag, byNote, eachMay, kinLedgerText, wireHighlight } from '../kinwidgets';
import type { NewWorldRequest } from '../../../../net/WorldsAPI';

type Player = NewWorldRequest['player'];
type Known = 'public' | 'secret' | null;

const isCustom = (p: Player): boolean => p.family_preset === 'custom';

/**
 * Whether the leaves show. The shell reads `page.leaves` with no ctx, and
 * always draws the left page (passage) before the right — so the passage
 * records the preset. Only Forge Your Own has leaves.
 */
let custom = false;

const BLOOD = /^(father|mother|twin|brother:|sister:)/;
const KIDS = /^(child:|by:)/;

const houseIssues = (p: Player) => kinAgeIssues(p).filter((i) => i.step === 'house');

const LEAVES: PageLeaf[] = [
  {
    id: 'blood',
    label: 'Parents & siblings',
    tally(ctx) {
      const fc = ctx.draft.player.family_custom;
      const n = [fc.father_age, fc.mother_age, ...(fc.brother_ages ?? []), ...(fc.sister_ages ?? [])]
        .filter((x) => x != null).length;
      return n ? `${n} set` : 'fate';
    },
    bad: (ctx) => houseIssues(ctx.draft.player).some((i) => i.flag.some((f) => BLOOD.test(f))),
  },
  {
    id: 'kids',
    label: 'Children',
    tally: (ctx) => (ctx.draft.player.family_custom.children ? String(ctx.draft.player.family_custom.children) : 'none'),
    bad: (ctx) => houseIssues(ctx.draft.player).some((i) => i.flag.some((f) => KIDS.test(f))),
  },
];

const KNOWN_NOTE: Record<'secret' | 'public' | 'fate', string> = {
  secret: 'Both parents keep it hidden — it is theirs to be found out.',
  public: 'The court knows; the child stands on both family trees.',
  fate: 'Fate tosses a coin: half the time it is a secret.',
};

// ---- the leaves ------------------------------------------------------------------

/** A count stepper for brothers / sisters / children (the options' limits). */
function countStepper(ctx: PageCtx, key: 'brothers' | 'sisters' | 'children', name: string): HTMLSpanElement {
  const p = ctx.draft.player;
  const [lo, hi] = ctx.options.family_custom_limits[key] ?? [0, 4];
  return stepper({
    value: p.family_custom[key],
    min: lo,
    max: hi,
    small: true,
    key: `family_custom.${key}`,
    ariaLabel: name,
    upTip: `no more than ${hi}`,
    onRefuse: (msg) => ctx.say(msg, 'err'),
    onChange: (v) => {
      p.family_custom[key] = v;
      syncKinArrays(p); // C4: shrinking trims the ages, growing pads with fate
      ctx.say(null);
      ctx.redraw();
    },
  });
}

/** Father / Mother: lives ↔ dead, and the age (a dead parent's is the age
 *  he or she would be now — the same rules bind it, D6). */
function parentRow(ctx: PageCtx, who: 'father' | 'mother'): HTMLDivElement {
  const p = ctx.draft.player;
  const fc = p.family_custom;
  const lives = fc[who];
  const age = getAge(p, who);
  const he = who === 'father' ? 'he' : 'she';
  const dead = lives
    ? null
    : tag(age != null ? `would be ${age} now` : `the age ${he}’d be now`, {
        tip: `A dead parent still obeys the same rules — this is the age ${he} would be now.`,
      });
  return ageRow(ctx, who, {
    name: who === 'father' ? 'Father' : 'Mother',
    extras: [
      toggle({
        on: lives,
        label: lives ? 'Lives' : 'Dead',
        key: `family_custom.${who}`,
        ariaLabel: `${who === 'father' ? 'Father' : 'Mother'} lives`,
        onChange: (v) => {
          fc[who] = v;
          ctx.redraw();
        },
      }),
    ],
    tag: ageTag(p, who) ?? dead,
  });
}

/** One column of the two-up Brothers | Sisters block. */
function sibColumn(ctx: PageCtx, kind: 'brother' | 'sister'): HTMLDivElement {
  const p = ctx.draft.player;
  const key = kind === 'brother' ? 'brothers' : 'sisters';
  const name = kind === 'brother' ? 'Brothers' : 'Sisters';
  const n = p.family_custom[key];
  const col = el('div');
  const head = el('div', 'bk-ql');
  head.append(label(name), countStepper(ctx, key, name));
  col.append(head, note(eachMay(p, kind, n), { lead: true }));
  for (let i = 0; i < n; i++) col.append(ageRow(ctx, `${kind}:${i}` as KinAgeField, { name: String(i + 1), two: true }));
  return col;
}

function bloodLeaf(ctx: PageCtx): HTMLElement[] {
  const p = ctx.draft.player;
  const fc = p.family_custom;
  const out: HTMLElement[] = [];
  out.push(section({ label: 'Parents', body: [parentRow(ctx, 'father'), parentRow(ctx, 'mother')] }));
  const sibs = el('div', 'bk-q');
  const cols = el('div', 'bk-kcols');
  cols.append(sibColumn(ctx, 'brother'), sibColumn(ctx, 'sister'));
  sibs.append(cols);
  out.push(sibs);

  // A twin — one womb, one hour, two souls (the lord's own age). Under R1
  // like any age (D7): a choice that would make four born at once dims.
  const twin = fc.twin ?? 'none';
  const n = siblingBirthSize(p, p.age);
  const tw = section({
    label: 'Twin',
    body: pills({
      key: 'family_custom.twin',
      ariaLabel: 'Twin',
      small: true,
      items: (
        [
          ['none', 'None'],
          ['brother', 'Brother'],
          ['sister', 'Sister'],
        ] as const
      ).map(([v, l]) => {
        const ok = twinEnabled(p, v);
        return {
          value: v,
          label: l,
          disabled: !ok,
          tip: ok ? undefined : 'three are born at your age already — one birth brings no more',
        };
      }),
      value: twin,
      onPick: (v) => {
        fc.twin = v;
        ctx.redraw(); // the siblings' twin / triplet tags and limits move with it
      },
    }),
    note: twin === 'none' ? null : `born at your own age, ${p.age}${n === 3 ? ' · triplet' : ''}`,
  });
  tw.dataset.hl = 'twin';
  out.push(tw);
  return out;
}

/** The row-end tag of a child: the flag (age or "by"), else bastard / twin. */
function childTag(p: Player, i: number): HTMLSpanElement | null {
  const f = `child:${i}` as KinAgeField;
  const t = ageTag(p, f);
  if (t?.classList.contains('bk-flag')) return t;
  const byWhy = byFlag(p, i);
  if (byWhy) {
    const ft = tag('', { kind: 'flag', tip: byWhy });
    ft.append(icon('flag'));
    ft.tabIndex = 0;
    ft.setAttribute('aria-label', byWhy);
    return ft;
  }
  if (getChildParent(p, i) === 'lover') return bastardTag();
  return t;
}

function childRow(ctx: PageCtx, i: number, host: string): HTMLDivElement {
  const p = ctx.draft.player;
  const f = `child:${i}` as KinAgeField;
  const lover = getChildParent(p, i) === 'lover';
  let control: HTMLElement;
  if (lover) {
    // A lady bears her lover's child herself: the window is her own.
    const lady = p.gender === 'Female';
    control = el('span', 'bk-agefate', lady ? 'fate, in your window' : 'fate, in her window');
    control.dataset.tip = lady
      ? 'A lover’s child has no age to pick: fate draws it, inside your own window.'
      : 'A lover’s child has no age to pick: fate draws it, inside the mother’s window.';
  } else {
    control = ageStepper(ctx, f);
  }
  const r = row({
    label: `Child ${i + 1}`,
    control,
    extras: [byButton(ctx, i)],
    tag: childTag(p, i),
    die: lover ? el('span') : ageDie(ctx, f),
    note: byNote(p, i),
    bad: ageFlagged(p, f) || !!byFlag(p, i),
    hl: f,
  });
  r.dataset.mom = host;
  return r;
}

/** "Known as — Secret / Public / Leave to fate" under the lover's child. */
function knownRow(ctx: PageCtx): HTMLDivElement {
  const fc = ctx.draft.player.family_custom;
  const cur: Known = fc.lover_child_known ?? null;
  const r = el('div', 'bk-krow');
  const pl = pills<'secret' | 'public' | 'fate'>({
    key: 'family_custom.lover_child_known',
    ariaLabel: 'The lover’s child is known as',
    small: true,
    items: [
      { value: 'secret', label: 'Secret' },
      { value: 'public', label: 'Public' },
      { value: 'fate', label: 'Leave to fate' },
    ],
    value: cur ?? 'fate',
    onPick: (v) => {
      fc.lover_child_known = v === 'fate' ? null : v;
      ctx.say(null);
      ctx.redraw();
    },
  });
  pl.querySelector('[data-bk-key$=":fate"]')?.prepend(icon('die'));
  r.append(el('span', 'bk-rl', 'Known as'), pl, el('p', 'bk-rn', KNOWN_NOTE[cur ?? 'fate']));
  return r;
}

function kidsLeaf(ctx: PageCtx): HTMLElement[] {
  const p = ctx.draft.player;
  const n = p.family_custom.children;
  const hosts = childHosts(p);
  const body: Node[] = [note(eachMay(p, 'child', n), { lead: true })];
  for (let i = 0; i < n; i++) {
    body.push(childRow(ctx, i, hosts[i]));
    if (getChildParent(p, i) === 'lover') body.push(knownRow(ctx));
  }
  return [section({ label: 'Children', right: countStepper(ctx, 'children', 'Children'), body })];
}

/** A preset other than Forge Your Own: what it means, and the way back. */
function presetRight(ctx: PageCtx): HTMLElement {
  const p = ctx.draft.player;
  const pr = ctx.options.family_presets.find((x) => x.id === p.family_preset);
  const m = presetMeans(p.family_preset, p.marital_status);
  const page = el('div');
  const q1 = el('div', 'bk-q');
  q1.append(plate(pr?.label ?? p.family_preset, pr?.description ?? ''));
  const q2 = el('div', 'bk-q');
  const dl = el('dl', 'bk-means');
  dl.append(
    el('dt', undefined, 'Parents'), el('dd', undefined, m[0]),
    el('dt', undefined, 'Siblings'), el('dd', undefined, m[1]),
    el('dt', undefined, 'Children'), el('dd', undefined, m[2]),
  );
  q2.append(
    dl,
    note('Fate rolls every age, within what is possible. To name each kinsman, set his age and say which woman bore each child, forge your own.'),
  );
  const b = button('bk-pill', 'kin:forge-own');
  b.textContent = 'Forge Your Own instead';
  onClick(b, () => ctx.set('player.family_preset', 'custom'));
  const q3 = el('div');
  q3.append(b);
  page.append(q1, q2, q3);
  return page;
}

// ---- the page ------------------------------------------------------------------

export const kinPage: Page = {
  id: 'kin',
  chapter: 'VII',
  title: 'The Kin',
  part: 'Part III · The House',
  group: 'House',
  passage(ctx) {
    custom = isCustom(ctx.draft.player);
    return custom
      ? 'Set out who lives beneath your roof, how old each soul is and which woman bore each child. A mother is eighteen to forty-five years older than her child, one birth has one mother, and no birth brings more than three.'
      : 'Your kin are as fate deals them, within the shape you chose. Should you rather name every brother, sister and child yourself, turn the page back and choose Forge Your Own.';
  },

  get leaves(): PageLeaf[] | undefined {
    return custom ? LEAVES : undefined;
  },

  ledger(ctx) {
    const p = ctx.draft.player;
    if (!isCustom(p)) {
      return { label: 'Kin', text: ctx.options.family_presets.find((x) => x.id === p.family_preset)?.label ?? 'as fate deals them' };
    }
    // The Seal's House "Kin:" line prints the very same words (kinLedgerText).
    return { label: 'Kin', text: kinLedgerText(p.family_custom) };
  },

  left(ctx) {
    const p = ctx.draft.player;
    const tree = genogram(p, (key) => {
      if (key.startsWith('child:')) ctx.setLeaf('kids');
      else if (BLOOD.test(key)) ctx.setLeaf('blood');
      else if (key === 'mom:spouse') ctx.go('consort');
      else if (key.startsWith('mom:wife:') || key.startsWith('mom:concubine:')) ctx.go('household');
    });
    if (isCustom(p)) wireHighlight(tree);
    return tree;
  },

  right(ctx, leaf) {
    const p = ctx.draft.player;
    if (!isCustom(p)) return presetRight(ctx);
    const page = el('div');
    page.append(...(leaf === 'kids' ? kidsLeaf(ctx) : bloodLeaf(ctx)));
    const iss = houseIssues(p);
    if (iss.length) {
      const msg = el('div', 'bk-kmsg');
      const first = el('p');
      first.append(icon('flag'), el('span', undefined, iss[0].message));
      msg.append(first);
      if (iss.length > 1) {
        const more = el('p');
        more.append(el('span', undefined, `…and ${iss.length - 1} more marked row${iss.length > 2 ? 's' : ''}.`));
        msg.append(more);
      }
      page.append(msg);
    }
    page.append(
      ruleNote(
        leaf === 'kids'
          ? 'A mother is 18–45 years older · three to a birth · one birth, one mother.'
          : 'Mothers run 18–45 years older, fathers 18 or more · three to a birth at most.',
      ),
    );
    wireHighlight(page);
    return page;
  },

  complete: (ctx) => kinPageIssues(ctx.draft.player, 'house').length === 0,
  issues: (ctx) => kinPageIssues(ctx.draft.player, 'house'),
};
