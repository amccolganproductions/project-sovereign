/**
 * THE KIN'S FAMILY DIAGRAM (the left page of chapter VII) — lifted from the
 * approved mockup's kinTree (plans/wizard-book/mockup-book.html).
 *
 *            Father ──●── Mother
 *                     │
 *      ┌──────○───────┴──────┬────────┐        the lord's sibship: one node
 *     You   Twin sis.     Sister 1  Brother 1   per birth, twins/triplets
 *      │                                        hang from one ring node
 *      ├────●────────●──────●┄┄┄┄┄┄○┄┄┄┄┄┄○     the household's women on a
 *   Consort  Wife 2  Mother   Concubine 1  Lover   bus beneath the lord (dotted
 *      │       │     by fate      │      by fate   for a concubine, dashed for
 *    Child 1  Child 2  Child 3  Child 4  Child 5   a ghost), each child hung
 *                                        bastard   from its mother
 *
 * Everything it knows comes from the draft through kinAges.ts (which woman
 * a child hangs from is the R9 "one birth, one mother" join; the red figures
 * are the kin law's flags). It draws; it never decides a rule.
 *
 * Crowding: the viewBox widens to hold every figure and the SVG scales to
 * its box (so the fullest household shrinks, never overflows); a tier whose
 * names collide — measured once the SVG is in the DOM — is redrawn with its
 * short forms, that tier only.
 */
import { el } from '../dom';
import type { NewWorldRequest } from '../../../net/WorldsAPI';
import { type ChildParent, childParentOptions, getAge, kinAgeIssues } from '../kinAges';

type Player = NewWorldRequest['player'];

/** Which tiers of the tree write their short forms. */
interface Abbrev {
  sib?: boolean;
  par?: boolean;
  kid?: boolean;
}

const esc = (s: string): string =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

const fitN = <T>(arr: T[] | undefined, n: number): (T | null)[] => {
  const out: (T | null)[] = (arr ?? []).slice(0, Math.max(0, n)).map((v) => (v == null ? null : v));
  while (out.length < n) out.push(null);
  return out;
};

/** The small bend-sinister baton that marks a bastard (tag and tree). */
export const BATON_SVG =
  '<svg class="bk-baton" viewBox="0 0 8 12" aria-hidden="true"><path d="M6.2 0L8 .9 1.8 12 0 11.1z"/></svg>';

const isCustom = (p: Player): boolean => p.family_preset === 'custom';

/** Does `w` name a woman (or a female lord's husband) the draft really holds? */
function exists(p: Player, w: ChildParent): boolean {
  return w != null && w !== 'lover' && childParentOptions(p).includes(w);
}

/**
 * The node each child hangs from, per child: 'spouse' | 'wife:K' |
 * 'concubine:K' | 'lover' | 'fate' | 'self'. Children who share a chosen age
 * are one birth and hang together from the first woman one of them names
 * (R9); a fate child hangs from the consort when she is the only possible
 * parent (a married female lord's husband), from the lord ALONE ('self') when
 * the lord is widowed or unwed, else from a dashed "Mother by fate".
 *
 * A widowed or unwed lord has no consort in the world: the forge sets
 * has_spouse = False for both (population_engine.py, "single or widowed: no
 * living spouse", and again for the Widowed, With Heir preset), so a fate
 * child of a widow(er) or of an unwed lord who forged his own family has no
 * second parent at all — `_pick_coparent` has nobody to pick. The tree draws
 * no consort, dead or "by fate", for one (2026-09-29 integration fixes).
 * Only a Roll-of-Fate marital status keeps the "by fate" parent: the forge
 * rolls whether he weds.
 */
export function childHosts(p: Player): string[] {
  const fc = p.family_custom;
  const n = fc.children;
  const ages = fitN(fc.child_ages, n);
  const by = fitN((fc as { child_parents?: ChildParent[] }).child_parents, n) as ChildParent[];
  const married = p.marital_status === 'married';
  const alone = p.marital_status === 'widowed' || p.marital_status === 'single';
  const fateHost = alone ? 'self' : p.gender === 'Female' && married ? 'spouse' : 'fate';
  const out: string[] = new Array(n).fill(fateHost);
  const groups: number[][] = [];
  const byAge = new Map<number, number[]>();
  ages.forEach((a, i) => {
    if (a != null && byAge.has(a)) byAge.get(a)!.push(i);
    else {
      const g = [i];
      groups.push(g);
      if (a != null) byAge.set(a, g);
    }
  });
  for (const g of groups) {
    const named = g.map((i) => by[i]).find((w) => exists(p, w));
    const host = named ?? (g.some((i) => by[i] === 'lover') ? 'lover' : fateHost);
    for (const i of g) out[i] = host as string;
  }
  return out;
}

// ---- drawing ------------------------------------------------------------------

type Sex = 'M' | 'F' | 'U';
type Sec = 'secret' | 'maybe' | null;

interface Fig {
  key: string;
  sex: Sex;
  cx: number;
  cy: number;
  l1: string;
  l2: string;
  tg?: string;
  you?: boolean;
  ghost?: boolean;
  dead?: boolean;
  flag?: boolean;
  sec?: Sec;
  bastard?: boolean;
  tier?: 'sib' | 'par' | 'kid';
  act?: boolean;
}

function figure(o: Fig): string {
  const { key, sex, cx, cy, l1, l2, tg, you, ghost, dead, flag, sec, bastard, tier, act } = o;
  const ring = you
    ? sex === 'F'
      ? `<circle class="bk-tring" cx="${cx}" cy="${cy}" r="19"/>`
      : `<rect class="bk-tring" x="${cx - 18}" y="${cy - 18}" width="36" height="36" rx="5"/>`
    : '';
  const shape =
    sex === 'F'
      ? `<circle class="bk-shape" cx="${cx}" cy="${cy}" r="14"/>`
      : sex === 'M'
        ? `<rect class="bk-shape" x="${cx - 13}" y="${cy - 13}" width="26" height="26" rx="3"/>`
        : `<path class="bk-shape" d="M${cx} ${cy - 17}L${cx + 17} ${cy}L${cx} ${cy + 17}L${cx - 17} ${cy}Z"/>`;
  const slash = dead
    ? `<line class="bk-slash" x1="${cx - 19}" y1="${cy + 19}" x2="${cx + 19}" y2="${cy - 19}"/>`
    : '';
  const keyg = sec
    ? `<g class="bk-keyg${sec === 'maybe' ? ' bk-maybe' : ''}" transform="translate(${cx + 15},${cy - 27})">` +
      '<circle cx="0" cy="3.2" r="3"/><path d="M0 6.2v8.8M0 10.6h3.2M0 13.6h2.3"/></g>'
    : '';
  const baton = bastard ? `<path class="bk-baton" d="M${cx - 31} ${cy + 63} l5.5 -10 l2.2 1.2 l-5.5 10z"/>` : '';
  const text =
    `<text class="bk-l1" x="${cx}" y="${cy + 34}" text-anchor="middle">${esc(l1)}</text>` +
    `<text class="bk-l2" x="${cx}" y="${cy + 49}" text-anchor="middle">${esc(l2)}</text>` +
    (tg ? `<text class="bk-l3" x="${cx}" y="${cy + 63}" text-anchor="middle">${esc(tg)}</text>` : '');
  const say =
    `${l1} · ${l2}${tg ? ` · ${tg}` : ''}` +
    (sec === 'secret' ? ' · a secret' : sec === 'maybe' ? ' · secret or public, by fate' : '');
  const cls = `bk-fg${you ? ' bk-you' : ''}${ghost ? ' bk-ghost' : ''}${dead ? ' bk-dead' : ''}${flag ? ' bk-flag' : ''}${act ? ' bk-act' : ''}`;
  return (
    `<g class="${cls}" data-hl="${esc(key)}"${tier ? ` data-tier="${tier}"` : ''}` +
    `${act ? ' tabindex="0" role="button"' : ''} aria-label="${esc(say)}" data-tip="${esc(say)}">` +
    `${ring}${shape}${slash}${keyg}${baton}${text}</g>`
  );
}

interface RowItem {
  key: string;
  sex: Sex;
  age: number | null;
  l1: string;
  ab: string;
  you?: boolean;
  ghost?: boolean;
  sec?: Sec;
}

interface RowNode {
  age: number | null;
  items: RowItem[];
  x: number;
  figs: { it: RowItem; x: number }[];
}

const SIB_SPC_MIN = 44;
const SIB_GAP = 12;
const SIB_MARGIN = 26;

/** Lay one sibship out: a node per birth (a shared age is one birth), the
 *  known ages eldest first, then fate's. */
function layoutRow(items: RowItem[], W: number): RowNode[] {
  const by = new Map<number, RowItem[]>();
  const unknown: RowItem[] = [];
  for (const it of items) {
    if (it.age == null) unknown.push(it);
    else by.set(it.age, [...(by.get(it.age) ?? []), it]);
  }
  const nodes: RowNode[] = [
    ...[...by.keys()].sort((a, b) => b - a).map((a) => ({ age: a, items: by.get(a)!, x: 0, figs: [] })),
    ...unknown.map((it) => ({ age: null, items: [it], x: 0, figs: [] })),
  ];
  const n = items.length;
  const spc = Math.max(SIB_SPC_MIN, Math.min(60, (W - 2 * SIB_MARGIN - (nodes.length - 1) * SIB_GAP) / n));
  const total = n * spc + (nodes.length - 1) * SIB_GAP;
  let x = (W - total) / 2;
  for (const nd of nodes) {
    nd.figs = nd.items.map((it, j) => ({ it, x: x + spc * (j + 0.5) }));
    nd.x = x + (spc * nd.items.length) / 2;
    x += spc * nd.items.length + SIB_GAP;
  }
  return nodes;
}

/** The width one sibship needs at its tightest. */
function sibWidth(items: RowItem[]): number {
  const births = new Set(items.filter((i) => i.age != null).map((i) => i.age)).size +
    items.filter((i) => i.age == null).length;
  return items.length * SIB_SPC_MIN + Math.max(0, births - 1) * SIB_GAP + 2 * SIB_MARGIN;
}

interface Kid {
  i: number;
  key: string;
  age: number | null;
  l1: string;
  ab: string;
  ghost?: boolean;
  by: ChildParent;
  x: number;
}

interface Birth {
  age: number | null;
  kids: Kid[];
  host: string;
  x: number;
}

interface Part {
  key: string;
  sex: Sex;
  l1: string;
  ab: string;
  l2: string;
  ghost?: boolean;
  dead?: boolean;
  flag?: boolean;
  sty: 'solid' | 'dot' | 'dash';
  sec?: Sec;
  kids: Birth[];
  gw: number;
  cw: number;
  x: number;
}

/**
 * The tree as SVG markup. `ghost` draws fate's outline (a preset other than
 * Forge Your Own): the shape only, every figure dashed.
 */
export function treeSVG(p: Player, ghost: boolean, ab: Abbrev = {}): string {
  const fc = p.family_custom;
  const P = p.age;
  const MG = 26;
  const flag = new Set<string>(ghost ? [] : kinAgeIssues(p).flatMap((i) => i.flag as string[]));
  const parentY = 24;
  const sibY = 92;
  const figY = 128;
  const busY = 214;
  const pY = 250;
  const kbusY = 338;
  const kidY = 370;
  const fem = p.gender === 'Female';
  const sexL: Sex = fem ? 'F' : 'M';
  const sexO: Sex = fem ? 'M' : 'F';
  const married = !ghost && p.marital_status === 'married';
  // A widowed lord — or fate's outline of Widowed, With Heir, which the forge
  // makes a widow(er) whatever The Consort says — has NO consort: the forge
  // mints none (has_spouse = False), so the tree draws none, dead or alive,
  // and fate's children hang from the lord alone.
  const late = ghost && (p.family_preset === 'widowed_with_heir' || p.marital_status === 'widowed');
  // An UNWED lord in fate's outline (any preset but Widowed, With Heir, which
  // the forge turns widowed and gives an heir): no consort AND no children —
  // the forge makes none ("the unwed have no heirs": num_children = 0 for
  // single unless the family is Forge Your Own). His parents and siblings
  // are drawn as the preset makes them.
  const unwed = ghost && !late && p.marital_status === 'single';
  const hh = p.household ?? { extra_wives: 0, concubines: 0 };
  const cpA = ghost ? [] : (fitN((fc as { child_parents?: ChildParent[] }).child_parents, fc.children) as ChildParent[]);
  const known = ghost ? null : (fc as { lover_child_known?: 'public' | 'secret' | null }).lover_child_known ?? null;
  const hasLover = cpA.includes('lover');
  const secL: Sec = hasLover && known !== 'public' ? (known === 'secret' ? 'secret' : 'maybe') : null;
  const act = !ghost;

  // The children, and the node each hangs from.
  const kids: Kid[] = ghost
    ? (unwed ? [] : [0, 1]).map((i) => ({ i, key: `gk${i}`, age: null, l1: 'Child', ab: 'Child', ghost: true, by: null, x: 0 }))
    : fitN(fc.child_ages, fc.children).map((a, i) => ({
        i, key: `child:${i}`, age: a, l1: `Child ${i + 1}`, ab: `Ch. ${i + 1}`, by: cpA[i] ?? null, x: 0,
      }));
  const hosts = ghost ? (late ? ['self', 'self'] : ['spouse', 'spouse']) : childHosts(p);
  const births: Birth[] = [];
  const byAge = new Map<number, Birth>();
  for (const k of kids) {
    if (k.age != null && byAge.has(k.age)) byAge.get(k.age)!.kids.push(k);
    else {
      const b: Birth = { age: k.age, kids: [k], host: hosts[k.i], x: 0 };
      births.push(b);
      if (k.age != null) byAge.set(k.age, b);
    }
  }

  // The partners along the bus: [the lord alone], consort, further wives,
  // [fate's mother], concubines, [the lover]. 'self' is no figure: the
  // children of a widowed or unwed lord that no woman bore hang straight from
  // his own line (a single-parent link).
  const parts: Part[] = [];
  const add = (o: Omit<Part, 'kids' | 'gw' | 'cw' | 'x'>): void => {
    parts.push({ ...o, kids: [], gw: 0, cw: 0, x: 0 });
  };
  if (births.some((b) => b.host === 'self')) {
    add({ key: 'self', sex: sexL, l1: '', ab: '', l2: '', sty: ghost ? 'dash' : 'solid' });
  }
  if (ghost) {
    if (!late && !unwed) {
      add({
        key: 'spouse', sex: sexO, l1: fem ? 'Husband' : 'Consort', ab: fem ? 'Husb.' : 'Cons.',
        l2: 'by fate', ghost: true, sty: 'dash',
      });
    }
  } else {
    if (married) {
      add({
        key: 'spouse', sex: sexO, l1: fem ? 'Husband' : 'Consort', ab: fem ? 'Husb.' : 'Cons.',
        l2: p.spouse?.age == null ? 'age by fate' : String(p.spouse.age), flag: flag.has('spouse'), sty: 'solid',
      });
    }
    if (!fem && married) {
      for (let K = 1; K <= hh.extra_wives; K++) {
        const a = getAge(p, `wife:${K - 1}`);
        add({
          key: `wife:${K}`, sex: 'F', l1: `Wife ${K + 1}`, ab: `W${K + 1}`, l2: a == null ? 'age by fate' : String(a),
          flag: flag.has(`wife:${K - 1}`), sty: 'solid',
        });
      }
    }
    if (births.some((b) => b.host === 'fate')) {
      add({ key: 'fate', sex: sexO, l1: fem ? 'Father' : 'Mother', ab: fem ? 'Fa.' : 'Mo.', l2: 'by fate', ghost: true, sty: 'dash' });
    }
    if (!fem) {
      for (let K = 1; K <= hh.concubines; K++) {
        const a = getAge(p, `concubine:${K - 1}`);
        add({
          key: `concubine:${K}`, sex: 'F', l1: `Concubine ${K}`, ab: `C${K}`, l2: a == null ? 'age by fate' : String(a),
          flag: flag.has(`concubine:${K - 1}`), sty: 'dot',
        });
      }
    }
    if (hasLover) add({ key: 'lover', sex: sexO, l1: 'Lover', ab: 'Lover', l2: 'by fate', ghost: true, sty: 'dash', sec: secL });
  }
  for (const b of births) (parts.find((x) => x.key === b.host) ?? parts[0])?.kids.push(b);

  // A crowded bus (a polygynous faith: up to 7 further wives and 4
  // concubines) packs its women closer so the whole tree prints larger; the
  // names that then collide take their short forms (measured, genogram()).
  const tight = parts.length > 6;
  const SLOT = tight ? 44 : 80;
  const SPK = 52;
  const GK = 12;
  const CG = tight ? 4 : 6;
  for (const pt of parts) {
    const nk = pt.kids.reduce((a, g) => a + g.kids.length, 0);
    pt.gw = nk ? nk * SPK + (pt.kids.length - 1) * GK : 0;
    pt.cw = Math.max(SLOT, pt.gw);
  }
  const partsW = parts.reduce((a, pt) => a + pt.cw, 0) + Math.max(0, parts.length - 1) * CG;

  // The lord's sibship.
  const sibs: RowItem[] = [{ key: 'you', sex: sexL, age: P, l1: 'You', ab: 'You', you: true, sec: secL }];
  if (ghost) {
    (['M', 'F', 'F'] as Sex[]).forEach((s, i) => sibs.push({ key: `g${i}`, sex: s, age: null, l1: 'Sibling', ab: 'Sib.', ghost: true }));
  } else {
    if (fc.twin === 'brother' || fc.twin === 'sister') {
      sibs.push({
        key: 'twin', sex: fc.twin === 'brother' ? 'M' : 'F', age: P, l1: `Twin ${fc.twin}`,
        ab: fc.twin === 'brother' ? 'Twin bro.' : 'Twin sis.',
      });
    }
    fitN(fc.brother_ages, fc.brothers).forEach((a, i) =>
      sibs.push({ key: `brother:${i}`, sex: 'M', age: a, l1: `Brother ${i + 1}`, ab: `Bro. ${i + 1}` }));
    fitN(fc.sister_ages, fc.sisters).forEach((a, i) =>
      sibs.push({ key: `sister:${i}`, sex: 'F', age: a, l1: `Sister ${i + 1}`, ab: `Sis. ${i + 1}` }));
  }

  const W = Math.max(526, Math.ceil(partsW + 2 * MG), Math.ceil(sibWidth(sibs)));
  const cx = W / 2;
  /** Put a partner's slot at `x` and hang her births beneath it. */
  const place = (pt: Part, x: number): void => {
    pt.x = x;
    let kx = pt.x - pt.gw / 2;
    for (const g of pt.kids) {
      g.x = kx + (g.kids.length * SPK) / 2;
      g.kids.forEach((k, j) => (k.x = kx + SPK * (j + 0.5)));
      kx += g.kids.length * SPK + GK;
    }
  };
  {
    let x = (W - partsW) / 2;
    for (const pt of parts) {
      place(pt, x + pt.cw / 2);
      x += pt.cw + CG;
    }
  }

  let links = '';
  let marks = '';
  let figs = '';
  const dim = ghost ? ' bk-dim' : '';

  // The parents.
  const fx = cx - 72;
  const mx = cx + 72;
  // An orphan's parents are dead in fate's outline too.
  const orphan = ghost && p.family_preset === 'orphan';
  const fDead = ghost ? orphan : !fc.father;
  const mDead = ghost ? orphan : !fc.mother;
  const pl = (age: number | null | undefined, dead: boolean): string =>
    dead ? (age == null ? 'dead' : `dead · would be ${age}`) : age == null ? 'age by fate' : String(age);
  links += `<line class="bk-lnk${dim}" x1="${fx + 15}" y1="${parentY}" x2="${mx - 15}" y2="${parentY}"/>`;
  links += `<line class="bk-lnk${dim}" x1="${cx}" y1="${parentY}" x2="${cx}" y2="${sibY}"/>`;
  marks += `<circle class="bk-node bk-mid" cx="${cx}" cy="${parentY}" r="3.5"/>`;
  figs += figure({
    key: 'father', sex: 'M', cx: fx, cy: parentY, l1: 'Father',
    l2: ghost ? (fDead ? 'dead' : 'by fate') : pl(fc.father_age, fDead),
    dead: fDead, ghost, flag: flag.has('father'), act,
  });
  figs += figure({
    key: 'mother', sex: 'F', cx: mx, cy: parentY, l1: 'Mother',
    l2: ghost ? (mDead ? 'dead' : 'by fate') : pl(fc.mother_age, mDead),
    dead: mDead, ghost, flag: flag.has('mother'), act,
  });

  // The sibship: birth nodes on one line, twins and triplets from one node.
  const row = layoutRow(sibs, W);
  const xs = row.map((n) => n.x);
  const lo = Math.min(cx, ...xs);
  const hi = Math.max(cx, ...xs);
  if (hi > lo) links += `<line class="bk-lnk" x1="${lo}" y1="${sibY}" x2="${hi}" y2="${sibY}"/>`;
  for (const n of row) {
    for (const f of n.figs) {
      links += `<line class="bk-lnk${n.age == null ? ' bk-dim' : ''}" x1="${n.x}" y1="${sibY}" x2="${f.x}" y2="${figY - (f.it.you ? 20 : 15)}"/>`;
    }
    marks += n.figs.length > 1
      ? `<circle class="bk-node bk-multi" cx="${n.x}" cy="${sibY}" r="5.5"/>`
      : `<circle class="bk-node" cx="${n.x}" cy="${sibY}" r="3"/>`;
    const tg = n.age != null && n.figs.length > 1 ? (n.figs.length === 2 ? 'twin' : 'triplet') : '';
    for (const f of n.figs) {
      const it = f.it;
      figs += figure({
        key: it.key, sex: it.sex, cx: f.x, cy: figY, l1: ab.sib ? it.ab : it.l1, tier: 'sib',
        l2: it.age == null ? (ghost ? 'by fate' : 'fate') : String(it.age), tg, you: it.you, sec: it.sec,
        ghost: it.ghost || it.age == null, flag: flag.has(it.key), act,
      });
    }
  }

  // The lord's own line.
  const xL = row.flatMap((n) => n.figs).find((f) => f.it.you)!.x;
  // The lord alone with his children (widowed or unwed, no concubine or lover):
  // they hang straight down his own line, kept inside the page.
  const solo = parts.length === 1 && parts[0].key === 'self';
  if (solo) place(parts[0], Math.min(Math.max(xL, MG + parts[0].gw / 2), W - MG - parts[0].gw / 2));
  const hasKids = kids.length > 0;
  // Tight to the last line drawn: a kid's tag sits at kidY+63, the "no
  // children yet" caption at pY+92.
  // (fate's outline adds its caption a line below the last figure).
  const H = (hasKids ? 440 : parts.length ? 350 : 240) + (ghost ? 22 : 0);
  const sty = (s: Part['sty']): string => (s === 'dot' ? ' bk-dot' : s === 'dash' ? ' bk-dash' : '');
  if (parts.length) {
    links += `<line class="bk-lnk" x1="${xL}" y1="${figY + 67}" x2="${xL}" y2="${busY}"/>`;
    // Each stretch of the bus takes the style of the partner it leads to.
    const left = parts.filter((pt) => pt.x < xL - 0.5).sort((a, b) => b.x - a.x);
    const right = parts.filter((pt) => pt.x > xL + 0.5).sort((a, b) => a.x - b.x);
    for (const side of [left, right]) {
      let prev = xL;
      for (const pt of side) {
        links += `<line class="bk-lnk${sty(pt.sty)}" x1="${prev}" y1="${busY}" x2="${pt.x}" y2="${busY}"/>`;
        prev = pt.x;
      }
    }
    for (const pt of parts) {
      const self = pt.key === 'self';
      const hc = pt.sty === 'dash' ? ' bk-dash' : '';
      if (self) {
        // No second parent: one unbroken line from the bus to the children
        // (from the lord himself when he stands alone).
        if (!solo) marks += `<circle class="bk-node bk-mid" cx="${pt.x}" cy="${busY}" r="3"/>`;
        links += `<line class="bk-lnk${hc}" x1="${pt.x}" y1="${busY}" x2="${pt.x}" y2="${kbusY}"/>`;
      } else {
        links += `<line class="bk-lnk${sty(pt.sty)}" x1="${pt.x}" y1="${busY}" x2="${pt.x}" y2="${pY - 15}"/>`;
        marks += `<circle class="bk-node ${pt.sty === 'solid' ? 'bk-mid' : 'bk-dimmid'}" cx="${pt.x}" cy="${busY}" r="${pt.sty === 'solid' ? 3.5 : 3.2}"/>`;
        figs += figure({
          key: `mom:${pt.key}`, sex: pt.sex, cx: pt.x, cy: pY, l1: ab.par ? pt.ab : pt.l1,
          l2: ab.par && pt.l2 === 'age by fate' ? 'fate' : pt.l2,
          dead: pt.dead, ghost: pt.ghost, sec: pt.sec, flag: pt.flag, tier: 'par',
          act: act && (pt.key === 'spouse' || pt.key.startsWith('wife:') || pt.key.startsWith('concubine:')),
        });
      }
      if (!pt.kids.length) continue;
      const gx = pt.kids.map((g) => g.x);
      const kl = Math.min(pt.x, ...gx);
      const kh = Math.max(pt.x, ...gx);
      if (!self) links += `<line class="bk-lnk${hc}" x1="${pt.x}" y1="${pY + 70}" x2="${pt.x}" y2="${kbusY}"/>`;
      if (kh > kl) links += `<line class="bk-lnk${hc}" x1="${kl}" y1="${kbusY}" x2="${kh}" y2="${kbusY}"/>`;
      for (const g of pt.kids) {
        for (const k of g.kids) {
          links += `<line class="bk-lnk${k.age == null ? ' bk-dash' : ''}" x1="${g.x}" y1="${kbusY}" x2="${k.x}" y2="${kidY - 18}"/>`;
        }
        marks += g.kids.length > 1
          ? `<circle class="bk-node bk-multi" cx="${g.x}" cy="${kbusY}" r="5.5"/>`
          : `<circle class="bk-node" cx="${g.x}" cy="${kbusY}" r="3"/>`;
        const tg = g.age != null && g.kids.length > 1 ? (g.kids.length === 2 ? 'twin' : 'triplet') : '';
        for (const k of g.kids) {
          const lv = k.by === 'lover';
          figs += figure({
            key: k.key, sex: 'U', cx: k.x, cy: kidY, l1: ab.kid ? k.ab : k.l1, tier: 'kid',
            l2: k.age == null ? (ghost ? 'by fate' : 'fate') : String(k.age), tg: lv ? 'bastard' : tg, bastard: lv,
            sec: lv ? secL : null, ghost: k.ghost || k.age == null,
            flag: flag.has(k.key) || flag.has(`by:${k.i}`), act,
          });
        }
      }
    }
    if (!hasKids) figs += `<text class="bk-tcap" x="${parts[0].x}" y="${pY + 92}" text-anchor="middle">no children yet</text>`;
  }
  const cap = ghost
    ? `<text class="bk-tcap" x="${W / 2}" y="${H - 6}" text-anchor="middle">fate draws this tree — the shape is only a guide</text>`
    : '';
  return (
    `<svg class="bk-tree" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMin meet" role="img" ` +
    'aria-label="Family tree: parents above, the lord and his siblings on the line below, the women of his household ' +
    `beneath him and each child hung from its mother, or from the lord alone">${links}${marks}${figs}${cap}</svg>`
  );
}

/**
 * The tree in its box on the left page. `onPick(key)` is told when a figure
 * is clicked (or Enter/Space on a focused one): the Kin turns to the leaf
 * that holds its row. The hover highlight is `highlight` in kinwidgets.ts,
 * wired by the page.
 */
export function genogram(p: Player, onPick: (key: string) => void): HTMLDivElement {
  const ghost = !isCustom(p);
  const wrap = el('div', 'bk-gwrap');
  wrap.innerHTML = treeSVG(p, ghost);
  const pick = (t: EventTarget | null): void => {
    const g = (t as Element | null)?.closest?.('.bk-fg.bk-act');
    const k = g?.getAttribute('data-hl');
    if (k) onPick(k);
  };
  wrap.addEventListener('click', (e) => pick(e.target));
  wrap.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      pick(e.target);
    }
  });
  if (!ghost) {
    // Short forms, tier by tier, only where the names collide — measured
    // once the SVG is laid out (before the frame paints).
    requestAnimationFrame(() => {
      const ab: Abbrev = {};
      for (let pass = 0; pass < 3 && wrap.isConnected; pass++) {
        // A figure's name and the line under it (its age) as one span.
        const rows = new Map<string, { tier: keyof Abbrev; bb: { x: number; width: number }[] }>();
        wrap.querySelectorAll<SVGGElement>('.bk-fg[data-tier]').forEach((g) => {
          const t = g.querySelector<SVGTextElement>('.bk-l1');
          if (!t) return;
          const b = t.getBBox();
          const u = g.querySelector<SVGTextElement>('.bk-l2')?.getBBox();
          const x0 = u ? Math.min(b.x, u.x) : b.x;
          const x1 = u ? Math.max(b.x + b.width, u.x + u.width) : b.x + b.width;
          const tier = g.getAttribute('data-tier') as keyof Abbrev;
          const k = `${tier}${Math.round(b.y)}`;
          if (!rows.has(k)) rows.set(k, { tier, bb: [] });
          rows.get(k)!.bb.push({ x: x0, width: x1 - x0 });
        });
        let changed = false;
        for (const r of rows.values()) {
          r.bb.sort((a, b) => a.x - b.x);
          if (!ab[r.tier] && r.bb.some((b, i) => i > 0 && r.bb[i - 1].x + r.bb[i - 1].width > b.x - 5)) {
            ab[r.tier] = true;
            changed = true;
          }
        }
        if (!changed) break;
        wrap.innerHTML = treeSVG(p, ghost, ab);
      }
    });
  }
  return wrap;
}
