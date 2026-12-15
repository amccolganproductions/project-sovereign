/**
 * Chapter V · The Household — the old Ruler step's further wives and
 * concubines, each with an age (the kin-age rows, R6: 16–70, "fate" until
 * set). Shown only while the lord's OWN faith keeps more than one hearth.
 *
 * The faith's caps (`wivesMax`, `concubineCap`) bound the count steppers;
 * the shell's normalise() (draft.clampHousehold) trims a count the faith or
 * the marriage no longer allows — and with it that list's ages (C4) — but
 * never an age that stands: a stale age is red with its reason under its
 * stepper and named in the footer at Next, never cleared. Further wives
 * follow a marriage; concubines stand apart from it (any marital status may
 * keep them where the faith does), exactly as on the old Ruler step.
 *
 * The consort is wife 1, so further wives read "Wife 2, Wife 3…" here, in the
 * footer (kinAges.fieldLabel) and in the Kin's "by" menu. A lady's further
 * spouses are men (the forge mints them of the consort's sex), so for her the
 * rows read "Husband 2…". Once children name a mother (Forge Your Own), her
 * row says "mother of N" (read-only: who bore whom is set on The Kin).
 */
import { el } from '../../dom';
import type { Page, PageCtx, PageIssue } from '../types';
import { kinPageIssues } from '../validation';
import { concubineCap, faithOf, householdOpen, wivesMax } from '../draft';
import { ageRow, ageTag, label, note, plate, ruleNote, stepper, tag } from '../widgets';
import { CONSORT_MAX, CONSORT_MIN, type KinAgeField, effectiveChildParents, kinAgeIssues, syncKinArrays } from '../../kinAges';
import { eachMay } from '../kinwidgets';

type Player = PageCtx['draft']['player'];

/** "wives" / "husbands": what the lord's further spouses are. */
const spouses = (p: Player): string => (p.gender === 'Female' ? 'husbands' : 'wives');
const spouseWord = (p: Player): string => (p.gender === 'Female' ? 'Husband' : 'Wife');
/** The kin law names a further spouse "Wife N"; for a lady the row reads "Husband N". */
const named = (p: Player, s: string): string =>
  p.gender === 'Female' ? s.replace(/\bWife (\d+)/g, 'Husband $1') : s;

/** "mother of 2" — how many children (Forge Your Own) hang from this woman. */
function motherTag(ctx: PageCtx, who: string): HTMLSpanElement | null {
  const p = ctx.draft.player;
  if (p.family_preset !== 'custom' || p.gender === 'Female') return null;
  const n = effectiveChildParents(p).filter((w) => w === who).length;
  return n ? tag(`mother of ${n}`, { tip: `${n} of your children ${n === 1 ? 'is' : 'are'} hers — set on The Kin` }) : null;
}

/** One group: the label line with its count stepper, the lead note, a row per woman. */
function group(
  ctx: PageCtx,
  opts: { label: string; kind: 'wife' | 'concubine'; count: number; max: number; hint: string; set: (n: number) => void },
): HTMLDivElement {
  const p = ctx.draft.player;
  const q = el('div', 'bk-q');
  const head = el('div', 'bk-ql');
  head.append(
    label(opts.label),
    stepper({
      value: opts.count,
      min: 0,
      max: opts.max,
      small: true,
      key: `household.${opts.kind}s`,
      ariaLabel: opts.label,
      upTip: `your faith allows no more than ${opts.max}`,
      onRefuse: (msg) => ctx.say(msg, 'err'),
      onChange: (v) => {
        opts.set(v);
        syncKinArrays(p); // C4: the age rows follow the count
        ctx.say(null);
        ctx.redraw();
      },
    }),
  );
  q.append(head, note(`${opts.hint} · ${eachMay(p, opts.kind, 1)}`, { lead: true }));
  const issues = kinAgeIssues(p);
  for (let i = 0; i < opts.count; i++) {
    const f = `${opts.kind}:${i}` as KinAgeField;
    q.append(
      ageRow(ctx, f, {
        name: opts.kind === 'wife' ? `${spouseWord(p)} ${i + 2}` : `Concubine ${i + 1}`,
        tag: ageTag(p, f) ?? motherTag(ctx, `${opts.kind}:${i + 1}`),
        // A stale age says why under its own stepper (never cleared).
        note: ((m) => (m ? named(p, m) : null))(issues.find((x) => x.flag.includes(f))?.message),
      }),
    );
  }
  return q;
}

export const householdPage: Page = {
  id: 'household',
  chapter: 'V',
  title: 'The Household',
  part: 'Part II · The Ruler',
  group: 'Ruler',
  passage:
    'Some faiths keep more than one hearth. Further wives and concubines are people with ages, tempers and sons; each adds a claim to the succession and a whisper to the hall.',

  // Hidden while the lord's faith keeps one wife and no concubines.
  visible: (ctx) => householdOpen(ctx.draft, ctx.options),

  margin(ctx) {
    const f = faithOf(ctx.draft, ctx.options);
    if (!f) return null;
    const wm = wivesMax(f);
    const cc = concubineCap(f);
    const sp = spouses(ctx.draft.player);
    return {
      heading: 'The law of your faith',
      title: f.name,
      text: `${wm ? `Up to ${wm} further ${sp}` : `One ${sp === 'wives' ? 'wife' : 'husband'} only`}, ${cc ? `and up to ${cc} concubine${cc === 1 ? '' : 's'}` : 'and no concubines'}.`,
      bullets: f.summary?.[0] ? [f.summary[0]] : [],
    };
  },

  ledger(ctx) {
    const p = ctx.draft.player;
    const hh = p.household;
    const w = p.marital_status === 'married' ? hh.extra_wives : 0;
    const one = p.gender === 'Female' ? 'husband' : 'wife';
    const bits: string[] = [];
    if (w) bits.push(`${w} further ${w > 1 ? spouses(p) : one}`);
    if (hh.concubines) bits.push(`${hh.concubines} concubine${hh.concubines > 1 ? 's' : ''}`);
    return { label: 'Household', text: bits.length ? bits.join(' · ') : 'a single hearth' };
  },

  right(ctx) {
    const p = ctx.draft.player;
    const hh = p.household;
    const f = faithOf(ctx.draft, ctx.options);
    const page = el('div');
    if (!householdOpen(ctx.draft, ctx.options)) {
      page.append(plate('One hearth', `Under ${f?.name ?? 'your faith'} a lord keeps a single wife and no concubines.`));
      return page;
    }
    const wm = wivesMax(f);
    const cc = concubineCap(f);
    const sp = spouses(p);
    const Label = `Further ${sp}`;
    if (wm > 0) {
      if (p.marital_status === 'married') {
        page.append(
          group(ctx, {
            label: Label,
            kind: 'wife',
            count: hh.extra_wives,
            max: wm,
            // The old Ruler step's hint, word for word, for a lord.
            hint: sp === 'wives'
              ? wm >= 7 ? 'your faith allows many wives' : 'your faith allows more than one wife'
              : wm >= 7 ? 'your faith allows many husbands' : 'your faith allows more than one husband',
            set: (n) => (hh.extra_wives = n),
          }),
        );
      } else {
        const q = el('div', 'bk-q');
        const head = el('div', 'bk-ql');
        head.append(label(Label));
        q.append(head, note(`Further ${sp} follow a first marriage — see The Consort.`, { lead: true }));
        page.append(q);
      }
    }
    if (cc > 0) {
      page.append(
        group(ctx, {
          label: 'Concubines',
          kind: 'concubine',
          count: hh.concubines,
          max: cc,
          hint: `your faith allows up to ${cc}`,
          set: (n) => (hh.concubines = n),
        }),
      );
    }
    const custom = p.family_preset === 'custom' && p.gender !== 'Female';
    page.append(
      ruleNote(
        `Ages run ${CONSORT_MIN} to ${CONSORT_MAX} · ${custom ? 'a woman’s age sets her children’s window' : 'every one is left to fate unless you set it'}.`,
      ),
    );
    return page;
  },

  complete: () => true,

  // The further wives' and concubines' ages (R6) — the consort's is The
  // Consort's. A lady's further spouses are husbands on this page, and so in
  // its footer.
  issues: (ctx): PageIssue[] => {
    const p = ctx.draft.player;
    return kinPageIssues(p, 'ruler', (f) => f !== 'spouse').map((x) => ({
      ...x,
      message: named(p, x.message),
      footer: x.footer && named(p, x.footer),
    }));
  },
};
