/**
 * Chapter IX · The Body — the old Appearance step (plans/appearance.md M4) and
 * the Marks of Birth (moved here from the old Soul step, because they gate the
 * looks), on four leaves:
 *
 *   Build · Face · Colouring   every physique axis the server offers, one row
 *                              each on the book's row grid: label | pills (or
 *                              the height stepper) | the die ("leave to fate").
 *   Marks of birth             mockup A's capsules: the opposed groups, then the
 *                              marks that stand alone, "n of 2".
 *
 * NOTHING IS MIRRORED BY HAND. Which axes exist, their values, who they apply
 * to and every coupling or trait ban come from /api/wizard/options and are read
 * through ../../appearance.ts (READ-ONLY, the source of truth):
 *   - a value another pick (or a mark) forbids is greyed and dashed, its real
 *     reason on hover (optionBan);
 *   - a mark that decides a field outright shows it locked with its reason
 *     (lockOf) — the pick underneath is kept in the draft but never sent;
 *   - a pick a later change made illegal is RED with its reason under the row
 *     and blocks Next (looksPageIssues) — it is NEVER silently cleared.
 * Weight is never picked (derived). Every field starts at fate. The old
 * "Advanced: choose how you look" switch still gates the three look leaves
 * (closed by default; open when the draft already holds picks, and held open
 * while a pick cannot stand). The Marks leaf is always open, as the marks were.
 *
 * Roll the Dice does nothing here, as before: fate already holds every field.
 */
import { el } from '../../dom';
import type { AppearanceAxis, NewWorldRequest } from '../../../../net/WorldsAPI';
import {
  type LookCtx,
  type LookIssue,
  type LookValue,
  appearancePayload,
  axisApplies,
  isStepperAxis,
  lockOf,
  lookCtx,
  lookIssues,
  nextLookValue,
  optionBan,
  picksOf,
  sameValue,
  valueLabel,
} from '../../appearance';
import type { Page, PageCtx, PageLeaf } from '../types';
import { looksPageIssues } from '../validation';
import {
  capsule,
  fateLink,
  icon,
  pills,
  plate,
  ruleNote,
  section,
  setDisabled,
  stepper,
  tag,
  tally,
  toggle,
} from '../widgets';
import { groupCapsules, groupOf, limitMsg, togglePick } from '../soulwidgets';

type Player = NewWorldRequest['player'];
type Group = AppearanceAxis['group'];

/** The three look leaves and the server groups each holds (facial hair sits
 *  with the colouring, as in the approved mockup). */
const LOOK_LEAVES: { id: string; label: string; groups: Group[] }[] = [
  { id: 'build', label: 'Build', groups: ['build'] },
  { id: 'face', label: 'Face', groups: ['face'] },
  { id: 'colouring', label: 'Colouring', groups: ['colouring', 'facial_hair'] },
];

/** Independent marks sit three to a capsule. */
const MARKS_PER_CAPSULE = 3;

const isFate = (v: unknown): boolean =>
  v == null || (typeof v === 'string' && ['random', 'any', ''].includes(v.toLowerCase()));

// ---- page-local state (keyed by the draft, so a new wizard starts fresh) -------

interface BodyUi {
  /** The old "Advanced: choose how you look" switch. */
  lookOpen: boolean;
}
const uiOf = new WeakMap<object, BodyUi>();
function ui(ctx: PageCtx): BodyUi {
  let s = uiOf.get(ctx.draft);
  if (!s) {
    // The old step opened itself when a returned draft already held picks.
    s = { lookOpen: chosenKeys(ctx).length > 0 };
    uiOf.set(ctx.draft, s);
  }
  return s;
}

/** The mark under the pointer / focus: the margin reads it out. */
let hovered: string | null = null;
const hover = (ctx: PageCtx) => (t: string | null): void => {
  if (hovered === t) return;
  hovered = t;
  ctx.redraw('left');
};

/** The fields that will be SENT (apply, not held by a mark, on the axis). */
function chosenKeys(ctx: PageCtx, groups?: Group[]): string[] {
  const c = lookCtx(ctx.draft.player, ctx.options);
  const sent = Object.keys(appearancePayload(c) ?? {});
  if (!groups) return sent;
  return sent.filter((k) => {
    const a = c.axes.find((x) => x.key === k);
    return !!a && groups.includes(a.group);
  });
}

function leafAxes(c: LookCtx, groups: Group[]): AppearanceAxis[] {
  return c.axes.filter((a) => groups.includes(a.group) && axisApplies(a, c.p));
}

const leaves: PageLeaf[] = [
  ...LOOK_LEAVES.map((l) => ({
    id: l.id,
    label: l.label,
    tally: (ctx: PageCtx) => {
      const n = chosenKeys(ctx, l.groups).length;
      return n ? `${n} set` : 'fate';
    },
    bad: (ctx: PageCtx) => {
      const c = lookCtx(ctx.draft.player, ctx.options);
      const keys = new Set(leafAxes(c, l.groups).map((a) => a.key));
      return lookIssues(c).some((i) => keys.has(i.field));
    },
  })),
  {
    id: 'marks',
    label: 'Marks of birth',
    tally: (ctx: PageCtx) => {
      const n = ctx.draft.player.physical_traits.length;
      return n ? `${n}/${ctx.options.physical_pick_limit}` : 'fate';
    },
  },
];

export const bodyPage: Page = {
  id: 'body',
  chapter: 'IX',
  title: 'The Body',
  part: 'Part V · Appearance',
  group: 'Looks',
  passage:
    'The face in the glass. Leave it to fate and you are shaped as every soul is shaped; choose, and the forge will honour you — unless a mark of birth forbids it. A Giant cannot be small, and a Frail man is never brawny.',

  leaves,

  margin(ctx) {
    if (hovered) return markGloss(ctx, hovered);
    return { heading: 'A portrait in words', ...portrait(ctx) };
  },

  ledger(ctx) {
    const n = chosenKeys(ctx).length;
    const marks = ctx.draft.player.physical_traits;
    const bits = [
      n ? `${n} feature${n === 1 ? '' : 's'} chosen` : 'shaped by fate',
      marks.length ? `born ${marks.join(' and ')}` : null,
    ].filter(Boolean);
    return { label: 'Body', text: bits.join(' · ') };
  },

  right(ctx, leaf) {
    hovered = null;
    if (leaf === 'marks') return marksLeaf(ctx);
    const def = LOOK_LEAVES.find((l) => l.id === leaf) ?? LOOK_LEAVES[0];
    return lookLeaf(ctx, def.groups);
  },

  complete(ctx) {
    return looksPageIssues(ctx.draft.player, ctx.options).length === 0;
  },

  issues(ctx) {
    return looksPageIssues(ctx.draft.player, ctx.options);
  },
};

// ---- the margin ------------------------------------------------------------------

function pronoun(p: Player): string {
  return p.gender === 'Female' ? 'her' : 'him';
}

/** The lord as the picks describe him: the chosen (and mark-fixed) features in
 *  page order, the rest left to fate, and the marks he was born with. */
function portrait(ctx: PageCtx): { title: string; text: string } {
  const p = ctx.draft.player;
  const c = lookCtx(p, ctx.options);
  const picks = p.appearance ?? {};
  const feats: string[] = [];
  for (const l of LOOK_LEAVES) {
    for (const a of leafAxes(c, l.groups)) {
      const lock = lockOf(a.key, c);
      if (lock) {
        if (lock.fixed !== undefined) feats.push(`${a.label.toLowerCase()} ${valueLabel(a, lock.fixed)}`);
        continue;
      }
      const v = picks[a.key];
      if (!isFate(v)) feats.push(`${a.label.toLowerCase()} ${valueLabel(a, v)}`);
    }
  }
  const marks = p.physical_traits.length ? ` Born ${p.physical_traits.join(' and ')}.` : '';
  const title = `${p.first_name.trim() || 'The lord'}, ${p.age}`;
  if (feats.length === 0) {
    return { title, text: `Nothing is fixed yet. Fate will shape ${pronoun(p)} as it shapes every soul.${marks}` };
  }
  const SHOW = 6;
  const shown = feats.slice(0, SHOW).join(', ');
  const more = feats.length > SHOW ? `, and ${feats.length - SHOW} more` : '';
  const head = shown.charAt(0).toUpperCase() + shown.slice(1);
  return { title, text: `${head}${more}. The rest is left to fate.${marks}` };
}

/** A trait row of appearance_rules as read here (the contract's shape plus the
 *  `bans` map the server sends). */
interface TraitRule {
  trait?: string;
  if?: unknown;
  locks?: Record<string, LookValue | LookValue[] | null>;
  bans?: Record<string, LookValue[]>;
  reason?: string;
}

/** A hovered mark: its description, and what it does to the looks — read from
 *  the server's own rule rows. */
function markGloss(ctx: PageCtx, t: string): { heading: string; title: string; text: string; bullets: string[] } {
  const o = ctx.options;
  const axes = o.appearance_axes ?? [];
  const labelOf = (k: string): string => axes.find((a) => a.key === k)?.label ?? k;
  const bullets: string[] = [];
  const rules = (Array.isArray(o.appearance_rules) ? o.appearance_rules : []) as TraitRule[];
  for (const r of rules) {
    if (r.trait !== t || r.if) continue;
    for (const [k, v] of Object.entries(r.locks ?? {})) {
      if (v == null || (typeof v === 'string' && isFate(v))) bullets.push(`${labelOf(k)} — the mark decides it`);
      else if (Array.isArray(v)) bullets.push(v.length === 1 ? `${labelOf(k)} — ${v[0]}` : `${labelOf(k)} — only ${v.join(', ')}`);
      else bullets.push(`${labelOf(k)} — ${String(v)}`);
    }
    for (const [k, v] of Object.entries(r.bans ?? {})) {
      if (Array.isArray(v) && v.length) bullets.push(`${labelOf(k)} — never ${v.join(', ')}`);
    }
  }
  return {
    heading: 'Mark of birth',
    title: t,
    text: o.physical_traits.descriptions[t] ?? '',
    bullets,
  };
}

// ---- the look leaves ---------------------------------------------------------------

function lookLeaf(ctx: PageCtx, groups: Group[]): HTMLElement {
  const p = ctx.draft.player;
  const o = ctx.options;
  const s = ui(ctx);
  const page = el('div', 'bk-bodypg');
  const c = lookCtx(p, o);
  const issues = lookIssues(c);
  // A pick that cannot stand holds the rows open: Next would refuse over rows
  // the reader could not see (the old step force-opened for the same reason).
  const open = s.lookOpen || issues.length > 0;
  const total = chosenKeys(ctx).length;

  const head = el('div', 'bk-tally');
  const sw = toggle({
    on: open,
    label: 'Advanced: choose how you look',
    key: 'body.advanced',
    ariaLabel: 'Advanced: choose how you look',
    onChange: (v) => {
      s.lookOpen = v;
      ctx.redraw();
    },
  });
  if (issues.length > 0) {
    setDisabled(sw, true);
    sw.dataset.tip = 'A chosen look cannot stand — mend or free it first.';
  }
  head.append(sw);
  if (open) {
    head.append(
      fateLink({
        label: 'All to fate',
        on: total === 0,
        tip: 'Set every feature back to fate',
        key: 'fate:appearance',
        onClick: () => {
          p.appearance = {};
          ctx.say(null);
          ctx.redraw();
        },
      }),
    );
  }
  page.append(head);

  if (!open) {
    page.append(
      plate(
        'Left to fate',
        'Leave it closed and fate shapes you, as it shapes every soul — any feature left to fate is fate’s too.' +
          (total > 0 ? ` ${total} chosen still stand${total === 1 ? 's' : ''}.` : ''),
      ),
    );
    page.append(ruleNote('Open it to choose; weight is never chosen — it follows height, build and body fat.'));
    return page;
  }

  if (c.axes.length === 0) {
    page.append(plate('Left to fate', 'this forge offers no choice of looks — fate decides them all'));
    return page;
  }

  const rows = el('div', 'bk-brows');
  let greyed = false;
  for (const a of leafAxes(c, groups)) {
    const r = lookRow(ctx, a, c, issues);
    rows.append(r.row);
    greyed ||= r.greyed;
  }
  // Weight is never picked: the forge derives it from height, build and body
  // fat, so it can never contradict them.
  if (groups.includes('build')) {
    const w = el('div', 'bk-row bk-brow');
    w.append(el('span', 'bk-rl', 'Weight'), el('span', 'bk-bnote', 'derived — from your height, build and body fat'), el('span'));
    rows.append(w);
  }
  page.append(rows);
  page.append(
    ruleNote(
      greyed
        ? 'Dashed ones break a rule with another pick or a mark — hover to read why.'
        : 'A feature left to fate is dealt at the forge to sit with the rest.',
    ),
  );
  return page;
}

/** One axis on the row grid: label | pills or the height stepper | die. A mark
 *  that holds the field shows its value and the lock instead. */
function lookRow(
  ctx: PageCtx,
  a: AppearanceAxis,
  c: LookCtx,
  issues: LookIssue[],
): { row: HTMLElement; greyed: boolean } {
  const p = ctx.draft.player;
  const picks = picksOf(p);
  const row = el('div', 'bk-row bk-brow');
  row.append(el('span', 'bk-rl', a.label));

  const lock = lockOf(a.key, c);
  if (lock) {
    const lr = el('div', 'bk-lockrow');
    lr.append(
      el('b', undefined, lock.fixed !== undefined ? valueLabel(a, lock.fixed) : 'by birth'),
      el('span', undefined, `locked — ${lock.reason}`),
    );
    const lk = el('span', 'bk-lk');
    lk.append(icon('lock'));
    lk.dataset.tip = `Locked — ${lock.reason}`;
    lk.tabIndex = 0;
    lk.setAttribute('aria-label', `${a.label} locked — ${lock.reason}`);
    row.append(lr, lk);
    return { row, greyed: false };
  }

  const cur = picks[a.key];
  const fate = isFate(cur);
  const mine = issues.filter((i) => i.field === a.key);
  const stale = mine.length > 0;
  const set = (v: LookValue | null): void => {
    if (v == null) delete picks[a.key];
    else picks[a.key] = v;
    ctx.say(null);
    ctx.redraw();
  };
  let greyed = false;

  const bc = el('div', 'bk-bc');
  if (isStepperAxis(a)) {
    bc.classList.add('bk-h');
    const vals = a.values.map(Number);
    const lo = vals[0];
    const hi = vals[vals.length - 1];
    const stepBy = vals.length > 1 ? vals[1] - vals[0] : 1;
    const at = fate ? -1 : vals.findIndex((x) => sameValue(x, cur!));
    const whyNot = (dir: 1 | -1): string => {
      const i = at < 0 ? Math.floor((vals.length - 1) / 2) : at + dir;
      const v = vals[i];
      if (v === undefined) {
        return dir < 0 ? `${a.label} cannot be less than ${valueLabel(a, lo)}.` : `${a.label} cannot be more than ${valueLabel(a, hi)}.`;
      }
      return optionBan(a.key, v, c) ?? `${a.label}: no value that way is open.`;
    };
    const down = nextLookValue(a, -1, c);
    const up = nextLookValue(a, 1, c);
    greyed = vals.some((v) => optionBan(a.key, v, c) != null);
    bc.append(
      stepper({
        value: fate ? null : Number(cur),
        min: lo,
        max: hi,
        step: stepBy,
        placeholder: 'fate',
        key: `look.${a.key}`,
        ariaLabel: a.label,
        small: true,
        bad: stale,
        down: down == null ? null : Number(down),
        up: up == null ? null : Number(up),
        downTip: down == null ? whyNot(-1) : undefined,
        upTip: up == null ? whyNot(1) : undefined,
        accept: (v) =>
          vals.some((x) => x === v)
            ? optionBan(a.key, v, c)
            : `Between ${valueLabel(a, lo)} and ${valueLabel(a, hi)}, in steps of ${stepBy}.`,
        onRefuse: (msg) => ctx.say(msg, 'err'),
        onChange: (v) => set(v),
      }),
      tag(fate ? 'left to fate' : 'centimetres'),
    );
  } else {
    const items = a.values.map((v) => {
      const on = !fate && sameValue(v, cur!);
      const why = optionBan(a.key, v, c);
      if (why && !on) greyed = true;
      return {
        value: String(v),
        label: valueLabel(a, v),
        disabled: !!why && !on,
        bad: on && stale,
        tip: why ? `${on ? 'Stale' : 'Greyed'} — ${why}` : undefined,
      };
    });
    bc.append(
      pills({
        key: `look.${a.key}`,
        ariaLabel: a.label,
        small: true,
        items,
        value: fate ? null : String(cur),
        onPick: (v) => {
          const val = a.values.find((x) => String(x) === v);
          if (val === undefined) return;
          // A second press on the pick hands the field back to fate.
          set(!fate && sameValue(val, cur!) ? null : val);
        },
      }),
    );
  }
  row.append(
    bc,
    fateLink({
      on: fate,
      tip: fate ? 'Left to fate' : 'Leave to fate',
      ariaLabel: `Leave ${a.label} to fate`,
      key: `lookfate:${a.key}`,
      onClick: () => set(null),
    }),
  );
  if (stale) {
    row.classList.add('bk-bad');
    row.append(el('p', 'bk-rn', mine.map((i) => i.message).join(' · ')));
  }
  return { row, greyed };
}

// ---- marks of birth ------------------------------------------------------------------

function marksLeaf(ctx: PageCtx): HTMLElement {
  const o = ctx.options;
  const p = ctx.draft.player;
  const cat = o.physical_traits;
  const limit = o.physical_pick_limit;
  const n = p.physical_traits.length;
  const page = el('div', 'bk-bodypg');

  const pick = (t: string): void => {
    const next = togglePick(p.physical_traits, t, groupOf(cat, t), limit);
    if (!next) {
      ctx.say(limitMsg(limit), 'err');
      return;
    }
    p.physical_traits = next;
    ctx.say(null);
    ctx.redraw();
  };

  page.append(
    tally({
      n,
      of: limit,
      text: `${n} of ${limit} chosen — leave empty and fate decides.`,
      right: fateLink({
        label: 'Leave to fate',
        on: n === 0,
        tip: n === 0 ? 'Left to fate' : 'Hand the marks back to fate',
        key: 'fate:physical_traits',
        onClick: () => {
          p.physical_traits = [];
          ctx.say(null);
          ctx.redraw();
        },
      }),
    }),
    groupCapsules({ groups: cat.groups, picked: p.physical_traits, limit, key: 'mark', onToggle: pick, onHover: hover(ctx) }),
  );

  if (cat.independent.length) {
    const col = el('div', 'bk-capcol');
    for (let i = 0; i < cat.independent.length; i += MARKS_PER_CAPSULE) {
      col.append(
        capsule({
          options: cat.independent.slice(i, i + MARKS_PER_CAPSULE),
          picked: p.physical_traits,
          limit,
          key: 'mark',
          opposed: false,
          onToggle: pick,
          onHover: hover(ctx),
        }),
      );
    }
    page.append(section({ label: 'Marks that stand alone', body: col }));
  }
  page.append(ruleNote('A mark can fix a feature or rule some out — hover one to read which.'));
  return page;
}
