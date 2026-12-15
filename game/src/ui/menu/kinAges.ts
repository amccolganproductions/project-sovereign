/**
 * Kin ages for the wizard's "Forge Your Own" family — the client mirror of
 * the forge's `backend/db/kin_ages.py`. ONE LAW, TWO MIRRORS: the rules
 * below are plans/kin-ages.md R1–R7 (E2, 2026-09-30: a null spouse.age is
 * fate, as a further wife's — D4's "null reads as P" is gone), written out
 * exactly — no extra constraint and no loosening. If a rule changes, it
 * changes in both files.
 *
 * P = the player's age. BROOD = {P} + every CHOSEN sibling age + P again when
 * the twin chip is brother/sister. A "Random" (null) age is not in the brood.
 *
 *   R1  no age appears more than 3 times in BROOD (the player counts); the
 *       same cap for the chosen child ages.
 *   R2  mother chosen (M): every b in BROOD has M-45 <= b <= M-16.
 *   R3  father chosen (F): every b in BROOD has b <= F-16 (no upper limit).
 *   R4  mother NOT chosen: max(BROOD) - min(BROOD) <= 29.
 *   R5  each chosen child C: 0 <= C <= P-16. Female player: also C >= P-45.
 *       Married male: some wife of KNOWN age (a chosen spouse.age or
 *       wife_ages entry) has w-45 <= C <= w-16; when none does and the
 *       consort's age is fate (null), the child is hers and joins her
 *       Random-age span (R8) — the forge fits her to it (E2).
 *       Unmarried male: only C <= P-16.
 *   R6  spouse, further wives, concubines: 16..70.
 *   R7  ages are integers; siblings 0..100; children per R5; parents per R2/R3.
 *
 * WHO EACH CHILD IS BY (the wizard book, plans/wizard-book.md, 2026-09-29).
 * `family_custom.child_parents[i]`: null (fate) | 'spouse' | 'wife:K' (the
 * K-th FURTHER wife, 1-based) | 'concubine:K' (1-based) | 'lover'. A named
 * woman must exist ('spouse' needs a married lord, wife:K K <= extra_wives,
 * concubine:K K <= concubines); a female lord names only 'spouse' (her
 * husband), 'lover' or null; at most ONE child is the lover's.
 *
 *   R8  a child by a named woman of KNOWN age A (the consort's spouse.age;
 *       wife_ages[K-1]; concubine_ages[K-1]): a chosen C needs A-45 <= C <= A-16, and a
 *       fate-age child needs some age to fit: max(0, A-45) <= min(P-16, A-16).
 *       A Random-age woman: the chosen ages of all her children span <= 29
 *       (the forge fits her age). A female lord's named husband H (E3): C <=
 *       H-16; a fate-age child needs max(0, P-45) <= min(P-16, H-16). The
 *       lord's own bounds (R5's 0..P-16, and a woman's C >= P-45) hold for
 *       every child; a named parent replaces only R5's "some wife" search.
 *   R9  children who share a chosen age share a mother: they may not name
 *       different women; a null among them joins the named one.
 *   R10 the lover's child's age is fate's: its child_ages entry is null.
 * E2 (user, 2026-09-30): the consort's age starts on fate in the wizard,
 * like a further wife's, and forge() sends null for fate — so both mirrors
 * read a null spouse.age as Random (they differed here while the wizard
 * committed `spouse.age ?? P`).
 *
 * R1–R5 and R8–R10 (and R7 on the family's own fields) only bind the "custom"
 * preset — every other preset sends no kin ages at all. R6 (and R7 on the
 * household) binds every preset: the household lives on the Ruler step for
 * all of them.
 *
 * A value is ENABLED for a field iff, with that value in place, no issue
 * names the field. Every issue lists every field that takes part in it, so on
 * an otherwise-valid draft that is exactly "the whole draft is valid with
 * that value in place" (the plan's test) — and a draft already made invalid
 * elsewhere (the player's age changed after the picks) does not freeze every
 * other stepper.
 */
import type { NewWorldRequest } from '../../net/WorldsAPI';

type Player = NewWorldRequest['player'];

/** One age-bearing field of the draft. */
export type KinAgeField =
  | 'father'
  | 'mother'
  | 'spouse'
  | `brother:${number}`
  | `sister:${number}`
  | `child:${number}`
  | `wife:${number}`
  | `concubine:${number}`;

/** Who a child is by (null = fate). K is 1-based, as sent. */
export type ChildParent = null | 'spouse' | 'lover' | `wife:${number}` | `concubine:${number}`;

/** `by:i` — child i's (0-based) parent choice. */
export type ChildParentField = `by:${number}`;

/** Every field an issue can name — the ages, the twin chip, each child's "by". */
export type KinField = KinAgeField | 'twin' | ChildParentField;

/** The family_custom keys the wizard book adds (the payload's; not yet on
 *  NewWorldRequest's type, so read through this view). */
type FamilyCustomBook = Player['family_custom'] & {
  child_parents?: ChildParent[];
  lover_child_known?: 'public' | 'secret' | null;
};

const fcOf = (p: Player): FamilyCustomBook => p.family_custom as FamilyCustomBook;

export interface KinIssue {
  rule: 'R1' | 'R2' | 'R3' | 'R4' | 'R5' | 'R6' | 'R7' | 'R8' | 'R9' | 'R10';
  /** Which wizard step owns it (D8): the household ages are the Ruler's. */
  step: 'ruler' | 'house';
  message: string;
  /** Every field taking part — a value is disabled if an issue names it. */
  fields: KinField[];
  /** The fields to mark red (a subset of `fields`). */
  flag: KinField[];
}

/** No age may appear more than this many times in one brood (R1). */
export const BIRTH_CAP = 3;
// The server's romance floor (wizard options `romance_min`: 18 everywhere since
// 2026-11-21) - set once the options load (setRomanceMin), live-bound here.
export let CONSORT_MIN = 18;
// A woman bears from BEAR_MIN (backend kin_ages.BEAR_MIN = the romance floor) to 45;
// a man sires from BEAR_MIN. MAX_BROOD_SPREAD = 45 - BEAR_MIN (27 at 18).
export let BEAR_MIN = 18;
export let MAX_BROOD_SPREAD = 45 - BEAR_MIN;
export const CONSORT_MAX = 70;
export const SIBLING_MIN = 0;
export const SIBLING_MAX = 100;

/** Stepper ranges (UI only — the rules above are what bind). */
export const RANGES = {
  father: [18, 100] as [number, number], // R3: no upper limit; the stepper stops at 100
  mother: [18, 115] as [number, number], // R2 caps her at minB+45 <= 70+45
  sibling: [SIBLING_MIN, SIBLING_MAX] as [number, number],
  child: [0, 100] as [number, number], // R5 bounds it by P
  consort: [CONSORT_MIN, CONSORT_MAX] as [number, number],
};

/** Adopt the server's romance floor (WorldWizard, when the options load). */
export function setRomanceMin(n: number | undefined): void {
  if (typeof n !== 'number' || !Number.isFinite(n)) return;
  CONSORT_MIN = n;
  BEAR_MIN = n;
  MAX_BROOD_SPREAD = 45 - n;
  RANGES.consort = [n, CONSORT_MAX];
}

/** Where a stepper's first +/− lands from "Random" (C1). */
export function defaultAge(p: Player, f: KinAgeField): number {
  const P = p.age;
  if (f === 'father' || f === 'mother') return P + 25;
  if (f.startsWith('child:')) return Math.max(0, P - 20);
  return P; // siblings, spouse, wives, concubines
}

export function rangeOf(f: KinAgeField): [number, number] {
  if (f === 'father') return RANGES.father;
  if (f === 'mother') return RANGES.mother;
  if (f.startsWith('brother:') || f.startsWith('sister:')) return RANGES.sibling;
  if (f.startsWith('child:')) return RANGES.child;
  return RANGES.consort;
}

export function fieldLabel(f: KinField): string {
  if (f === 'father') return 'Father';
  if (f === 'mother') return 'Mother';
  if (f === 'spouse') return 'Consort';
  if (f === 'twin') return 'Twin';
  const [kind, idx] = f.split(':');
  const n = Number(idx) + 1;
  switch (kind) {
    case 'by':
      return `Child ${n}'s parent`;
    case 'brother':
      return `Brother ${n}`;
    case 'sister':
      return `Sister ${n}`;
    case 'child':
      return `Child ${n}`;
    case 'wife':
      // The consort is wife 1 (the book's Household rows and the Kin's "by"
      // menu both say "Wife 2" for the first FURTHER wife): the footer must
      // name the row the reader sees.
      return `Wife ${n + 1}`;
    default:
      return `Concubine ${n}`;
  }
}

// ---- reading & writing the draft ------------------------------------------

/** `arr` trimmed / padded with null to exactly `n` entries (C4). */
function fit(arr: (number | null)[] | undefined, n: number): (number | null)[] {
  const out = (arr ?? []).slice(0, Math.max(0, n)).map((v) => (v == null ? null : v));
  while (out.length < n) out.push(null);
  return out;
}

/** `arr` trimmed / padded with null to exactly `n` parent entries. */
function fitParents(arr: ChildParent[] | undefined, n: number): ChildParent[] {
  const out = (arr ?? []).slice(0, Math.max(0, n)).map((v) => (v == null ? null : v));
  while (out.length < n) out.push(null);
  return out;
}

/** Trim or pad every kin-age array to its count (C4), and the children's
 *  parent list with them. A parent entry naming a woman the household no
 *  longer holds (or one a female lord may not name) is KEPT: it is a stale
 *  pick, flagged red by kinAgeIssues (R8's "named … but you have …") and
 *  refused at Next and at the forge — never silently turned to fate (the
 *  kin-age law, C5; the wizard book's "stale mothers turn red, never clear").
 *  Mutates the draft. */
export function syncKinArrays(p: Player): void {
  const fc = p.family_custom;
  fc.father_age ??= null;
  fc.mother_age ??= null;
  fc.brother_ages = fit(fc.brother_ages, fc.brothers);
  fc.sister_ages = fit(fc.sister_ages, fc.sisters);
  fc.child_ages = fit(fc.child_ages, fc.children);
  const hh = p.household;
  hh.wife_ages = fit(hh.wife_ages, hh.extra_wives);
  hh.concubine_ages = fit(hh.concubine_ages, hh.concubines);
  const fcb = fcOf(p);
  fcb.child_parents = fitParents(fcb.child_parents, fc.children);
}

/** Every child back to fate (null), length kept. Mutates the draft. */
export function clearChildParents(p: Player): void {
  const fcb = fcOf(p);
  fcb.child_parents = fitParents(undefined, p.family_custom.children);
  fcb.lover_child_known = null;
}

/** The "by" choices this draft offers, fate (null) first: the consort (a
 *  married lord), each further wife and each concubine (a male lord), the
 *  lover. Whether a choice is ENABLED for one child is `parentEnabled`. */
export function childParentOptions(p: Player): ChildParent[] {
  const hh = p.household ?? { extra_wives: 0, concubines: 0 };
  const out: ChildParent[] = [null];
  if (p.marital_status === 'married') out.push('spouse');
  if (p.gender !== 'Female') {
    for (let k = 1; k <= (hh.extra_wives ?? 0); k++) out.push(`wife:${k}`);
    for (let k = 1; k <= (hh.concubines ?? 0); k++) out.push(`concubine:${k}`);
  }
  out.push('lover');
  return out;
}

/** "Fate" / "Consort" / "Wife 2" / "Concubine 1" / "Lover" (a female lord's
 *  consort is her husband). */
export function childParentLabel(p: Player, w: ChildParent): string {
  if (w == null) return 'Fate';
  if (w === 'lover') return 'Lover';
  if (w === 'spouse') return p.gender === 'Female' ? 'Husband' : 'Consort';
  const [kind, k] = w.split(':');
  return kind === 'wife' ? `Wife ${Number(k) + 1}` : `Concubine ${k}`;
}

export function getChildParent(p: Player, i: number): ChildParent {
  return fcOf(p).child_parents?.[i] ?? null;
}

/**
 * Set child `i`'s parent in place. Naming the lover also returns the child's
 * age to "Random" (R10: the lover's child's age is fate's), so the choice is
 * never refused only because an age was set first.
 */
export function setChildParent(p: Player, i: number, w: ChildParent): void {
  const fcb = fcOf(p);
  const out = fitParents(fcb.child_parents, Math.max(p.family_custom.children, i + 1));
  out[i] = w;
  fcb.child_parents = out;
  if (w === 'lover') setAge(p, `child:${i}`, null);
}

/** The field holding a named woman's age (0-based like every KinAgeField). */
function parentAgeField(w: Exclude<ChildParent, null | 'lover'>): KinAgeField {
  if (w === 'spouse') return 'spouse';
  const [kind, k] = w.split(':');
  return (kind === 'wife' ? `wife:${Number(k) - 1}` : `concubine:${Number(k) - 1}`) as KinAgeField;
}

/**
 * R9 — who each child is by once twins are joined: a fate child who shares a
 * chosen age with a named one takes that one's parent (the genogram hangs it
 * from her). Where one birth names two different parents the entries stay as
 * named (that draft carries an R9 issue).
 */
export function effectiveChildParents(p: Player): ChildParent[] {
  const fc = p.family_custom;
  const kids = fit(fc.child_ages, fc.children);
  const parents = fitParents(fcOf(p).child_parents, fc.children);
  const eff = [...parents];
  const groups = new Map<number, number[]>();
  kids.forEach((c, i) => {
    if (c != null) groups.set(c, [...(groups.get(c) ?? []), i]);
  });
  for (const idx of groups.values()) {
    const named = [...new Set(idx.map((i) => parents[i]).filter((w) => w != null))];
    if (named.length === 1) idx.forEach((i) => (eff[i] = named[0]));
  }
  return eff;
}

/** Every family_custom age back to "Random" (null), lengths kept. A
 *  non-custom preset sends no kin ages. Mutates the draft. */
export function clearFamilyAges(p: Player): void {
  const fc = p.family_custom;
  fc.father_age = null;
  fc.mother_age = null;
  fc.brother_ages = fit(undefined, fc.brothers);
  fc.sister_ages = fit(undefined, fc.sisters);
  fc.child_ages = fit(undefined, fc.children);
}

function splitField(f: KinAgeField): [string, number] {
  const [kind, idx] = f.split(':');
  return [kind, Number(idx ?? 0)];
}

export function getAge(p: Player, f: KinAgeField): number | null {
  const fc = p.family_custom;
  const hh = p.household;
  if (f === 'father') return fc.father_age ?? null;
  if (f === 'mother') return fc.mother_age ?? null;
  if (f === 'spouse') return p.spouse?.age ?? null;
  const [kind, i] = splitField(f);
  const arr =
    kind === 'brother' ? fc.brother_ages
      : kind === 'sister' ? fc.sister_ages
        : kind === 'child' ? fc.child_ages
          : kind === 'wife' ? hh?.wife_ages
            : hh?.concubine_ages;
  return arr?.[i] ?? null;
}

/** Set one age in place (the draft is mutated). */
export function setAge(p: Player, f: KinAgeField, v: number | null): void {
  const fc = p.family_custom;
  const hh = p.household;
  if (f === 'father') {
    fc.father_age = v;
    return;
  }
  if (f === 'mother') {
    fc.mother_age = v;
    return;
  }
  if (f === 'spouse') {
    p.spouse.age = v;
    return;
  }
  const [kind, i] = splitField(f);
  const put = (arr: (number | null)[] | undefined, n: number): (number | null)[] => {
    const out = fit(arr, Math.max(n, i + 1));
    out[i] = v;
    return out;
  };
  if (kind === 'brother') fc.brother_ages = put(fc.brother_ages, fc.brothers);
  else if (kind === 'sister') fc.sister_ages = put(fc.sister_ages, fc.sisters);
  else if (kind === 'child') fc.child_ages = put(fc.child_ages, fc.children);
  else if (kind === 'wife') hh.wife_ages = put(hh.wife_ages, hh.extra_wives);
  else hh.concubine_ages = put(hh.concubine_ages, hh.concubines);
}

/** A copy deep enough that setAge / the twin chip on it never touch `p`. */
function cloneForCheck(p: Player): Player {
  const fc = fcOf(p);
  const hh = p.household ?? { extra_wives: 0, concubines: 0 };
  const family: FamilyCustomBook = {
    ...fc,
    brother_ages: [...(fc.brother_ages ?? [])],
    sister_ages: [...(fc.sister_ages ?? [])],
    child_ages: [...(fc.child_ages ?? [])],
    child_parents: [...(fc.child_parents ?? [])],
  };
  return {
    ...p,
    spouse: { ...p.spouse },
    family_custom: family,
    household: {
      ...hh,
      wife_ages: [...(hh.wife_ages ?? [])],
      concubine_ages: [...(hh.concubine_ages ?? [])],
    },
  };
}

// ---- the rules --------------------------------------------------------------

interface Member {
  age: number;
  /** The field that chose it — null for the player (P lives on the Ruler step). */
  field: KinField | null;
  label: string;
}

const isInt = (v: number): boolean => Number.isInteger(v);

/** "you, Brother 1 …" opens a sentence in the UI. */
const capFirst = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);

/** The brood (custom preset): the player, the twin chip, the chosen siblings. */
function broodOf(p: Player): Member[] {
  const fc = p.family_custom;
  const P = p.age;
  const out: Member[] = [{ age: P, field: null, label: 'you' }];
  if (fc.twin === 'brother' || fc.twin === 'sister') {
    out.push({ age: P, field: 'twin', label: `your twin ${fc.twin}` });
  }
  fit(fc.brother_ages, fc.brothers).forEach((a, i) => {
    if (a != null) out.push({ age: a, field: `brother:${i}`, label: `Brother ${i + 1}` });
  });
  fit(fc.sister_ages, fc.sisters).forEach((a, i) => {
    if (a != null) out.push({ age: a, field: `sister:${i}`, label: `Sister ${i + 1}` });
  });
  return out;
}

/** How many share one birth at `age` in the brood (the player counts) —
 *  the "twin" / "triplet" tag. 0 when not the custom preset. */
export function siblingBirthSize(p: Player, age: number): number {
  if (p.family_preset !== 'custom') return 0;
  return broodOf(p).filter((m) => m.age === age).length;
}

/** How many chosen children share `age`. */
export function childBirthSize(p: Player, age: number): number {
  return fit(p.family_custom.child_ages, p.family_custom.children).filter((a) => a === age).length;
}

const fieldsOf = (ms: Member[]): KinField[] =>
  ms.map((m) => m.field).filter((f): f is KinField => f != null);

/** Every rule the draft breaks, each naming the fields that take part. */
export function kinAgeIssues(p: Player): KinIssue[] {
  const out: KinIssue[] = [];
  const P = p.age;
  const hh = p.household ?? { extra_wives: 0, concubines: 0 };
  const married = p.marital_status === 'married';

  // R6 / R7 — the household (every preset; the Ruler step's).
  const consort = (f: KinAgeField, v: number): void => {
    if (!isInt(v)) {
      out.push({ rule: 'R7', step: 'ruler', message: `${fieldLabel(f)}: an age must be a whole number`, fields: [f], flag: [f] });
    } else if (v < CONSORT_MIN || v > CONSORT_MAX) {
      out.push({
        rule: 'R6', step: 'ruler',
        message: `${fieldLabel(f)} (${v}) must be ${CONSORT_MIN} to ${CONSORT_MAX}`,
        fields: [f], flag: [f],
      });
    }
  };
  if (p.spouse?.age != null) consort('spouse', p.spouse.age);
  const wives = fit(hh.wife_ages, hh.extra_wives);
  wives.forEach((w, i) => {
    if (w != null) consort(`wife:${i}`, w);
  });
  fit(hh.concubine_ages, hh.concubines).forEach((c, i) => {
    if (c != null) consort(`concubine:${i}`, c);
  });

  if (p.family_preset !== 'custom') return out;
  const fc = p.family_custom;

  // R7 — whole numbers; siblings 0..100.
  const brood = broodOf(p);
  for (const m of brood) {
    if (m.field == null || m.field === 'twin') continue;
    if (!isInt(m.age)) {
      out.push({ rule: 'R7', step: 'house', message: `${m.label}: an age must be a whole number`, fields: [m.field], flag: [m.field] });
    } else if (m.age < SIBLING_MIN || m.age > SIBLING_MAX) {
      out.push({
        rule: 'R7', step: 'house',
        message: `${m.label} (${m.age}) must be ${SIBLING_MIN} to ${SIBLING_MAX}`,
        fields: [m.field], flag: [m.field],
      });
    }
  }

  // R1 — at most three to a birth (the player counts).
  const byAge = new Map<number, Member[]>();
  for (const m of brood) byAge.set(m.age, [...(byAge.get(m.age) ?? []), m]);
  for (const [age, ms] of byAge) {
    if (ms.length > BIRTH_CAP) {
      const f = fieldsOf(ms);
      out.push({
        rule: 'R1', step: 'house',
        message: `${ms.map((m) => m.label).join(', ')} would be ${ms.length} born at once (aged ${age}) — three is the most one birth may bring`,
        fields: f, flag: f,
      });
    }
  }

  // R2 / R3 — the parents. The twin chip is the player's own age, so the
  // player's line already speaks for it (listing the chip would dim it for a
  // fault that is not its own).
  const M = fc.mother_age ?? null;
  const F = fc.father_age ?? null;
  const parentCheck = (
    rule: 'R2' | 'R3',
    who: 'mother' | 'father',
    age: number,
    ok: (b: number) => boolean,
    why: string,
  ): void => {
    const Who = fieldLabel(who);
    const verb = who === 'mother' ? 'borne' : 'fathered';
    if (!isInt(age)) {
      out.push({ rule: 'R7', step: 'house', message: `${Who}: an age must be a whole number`, fields: [who], flag: [who] });
      return;
    }
    for (const m of brood) {
      if (m.field === 'twin' || ok(m.age)) continue;
      const f: KinField[] = m.field ? [who, m.field] : [who];
      out.push({
        rule, step: 'house',
        message: m.field
          ? `${Who} (${age}) could not have ${verb} ${m.label} (${m.age}) — ${why}`
          : `${Who} (${age}) could not have ${verb} you at ${P} — ${why}`,
        fields: f, flag: f,
      });
    }
  };
  if (M != null) {
    parentCheck('R2', 'mother', M, (b) => M - 45 <= b && b <= M - BEAR_MIN,
      `a mother is ${BEAR_MIN} to 45 years older than her child`);
  }
  if (F != null) {
    parentCheck('R3', 'father', F, (b) => b <= F - BEAR_MIN,
      `a father is at least ${BEAR_MIN} years older than his child`);
  }

  // R4 — no chosen mother: some mother must have borne them all.
  if (M == null) {
    const ages = brood.map((m) => m.age);
    const hi = Math.max(...ages);
    const lo = Math.min(...ages);
    if (hi - lo > MAX_BROOD_SPREAD) {
      const ends = brood.filter((m) => m.field !== 'twin' && (m.age === hi || m.age === lo));
      const f = fieldsOf(ends);
      out.push({
        rule: 'R4', step: 'house',
        message: `${ends.map((m) => `${m.label} (${m.age})`).join(' and ')} are ${hi - lo} years apart — no mother bears children more than ${MAX_BROOD_SPREAD} years apart`,
        fields: f, flag: f,
      });
    }
  }

  // Who each child is by — the named parent exists; one lover; R10.
  const kids = fit(fc.child_ages, fc.children);
  const female = p.gender === 'Female';
  const concs = fit(hh.concubine_ages, hh.concubines);
  const parents = fitParents(fcOf(p).child_parents, fc.children);
  const by = (i: number): ChildParentField => `by:${i}`;
  const lovers = parents.flatMap((w, i) => (w === 'lover' ? [i] : []));
  if (lovers.length > 1) {
    const f = lovers.map(by);
    out.push({
      rule: 'R10', step: 'house',
      message: `${lovers.map((i) => `Child ${i + 1}`).join(', ')} are all named your lover's — only one child may be`,
      fields: f, flag: f,
    });
  }
  parents.forEach((w, i) => {
    if (w == null) return;
    const label = `Child ${i + 1}`;
    const [kind, kStr] = w.split(':');
    const k = Number(kStr ?? 0);
    let bad: string | null = null;
    if (female && w !== 'spouse' && w !== 'lover') {
      bad = `${label} cannot be by a wife or a concubine — your children are by your husband, your lover, or fate`;
    } else if (w === 'spouse' && !married) {
      bad = `${label} is named your consort's, but you have no living consort`;
    } else if (kind === 'wife' && !(isInt(k) && k >= 1 && k <= wives.length)) {
      bad = `${label} is named Wife ${k + 1}'s, but you have ${wives.length} further ${wives.length === 1 ? 'wife' : 'wives'}`;
    } else if (kind === 'concubine' && !(isInt(k) && k >= 1 && k <= concs.length)) {
      bad = `${label} is named Concubine ${k}'s, but you keep ${concs.length} concubine${concs.length === 1 ? '' : 's'}`;
    }
    if (bad) {
      out.push({ rule: 'R8', step: 'house', message: bad, fields: [by(i)], flag: [by(i)] });
      parents[i] = null; // judged below as a fate-parent child
    } else if (w === 'lover' && kids[i] != null) {
      const f: KinField[] = [`child:${i}`, by(i)];
      out.push({
        rule: 'R10', step: 'house',
        message: `${label} is your lover's child — fate sets that age, in her window`,
        fields: f, flag: f,
      });
    }
  });

  // R9 — one womb: children born together name one mother; a fate child
  // among them joins the named one.
  const eff: ChildParent[] = [...parents];
  const kidsByAge = new Map<number, number[]>();
  kids.forEach((C, i) => {
    if (C != null) kidsByAge.set(C, [...(kidsByAge.get(C) ?? []), i]);
  });
  for (const [age, idx] of [...kidsByAge].sort((a, b) => a[0] - b[0])) {
    const namedIdx = idx.filter((i) => parents[i] != null);
    const named = [...new Set(namedIdx.map((i) => parents[i]))];
    if (named.length > 1) {
      const f: KinField[] = namedIdx.flatMap((i): KinField[] => [`child:${i}`, by(i)]);
      out.push({
        rule: 'R9', step: 'house',
        message: `${namedIdx.map((i) => `Child ${i + 1}`).join(', ')} share one birth (aged ${age}) but name different mothers — children born together have one mother`,
        fields: f, flag: f,
      });
    } else if (named.length === 1) {
      idx.forEach((i) => (eff[i] = named[0]));
    }
  }

  /** A named parent's label, age (null = Random) and age field. */
  const parentOf = (w: Exclude<ChildParent, null | 'lover'>): { who: string; age: number | null; field: KinAgeField } => {
    const field = parentAgeField(w);
    if (w === 'spouse') {
      // E2: the consort's age as sent — null is fate (the forge fits her).
      return { who: female ? 'your husband' : 'your consort', age: p.spouse?.age ?? null, field };
    }
    return { who: childParentLabel(p, w), age: getAge(p, field), field };
  };

  // R5 / R7 / R8 — the children's ages.
  // The wives of KNOWN age: a chosen consort age and the chosen further
  // wives. A fate consort (null) is not among them — E2, below.
  const consortFate = married && p.spouse?.age == null;
  const knownWives: { age: number; field: KinAgeField }[] = married
    ? [
        ...(p.spouse?.age != null ? [{ age: p.spouse.age, field: 'spouse' as KinAgeField }] : []),
        ...wives.flatMap((w, i) => (w != null ? [{ age: w, field: `wife:${i}` as KinAgeField }] : [])),
      ]
    : [];
  const randomWomb = new Map<string, number[]>(); // a Random-age woman -> her chosen children
  kids.forEach((C, i) => {
    if (C == null) return;
    const f: KinAgeField = `child:${i}`;
    const label = fieldLabel(f);
    const w = eff[i];
    if (!isInt(C)) {
      out.push({ rule: 'R7', step: 'house', message: `${label}: an age must be a whole number`, fields: [f], flag: [f] });
    } else if (C < 0 || C > P - BEAR_MIN) {
      out.push({
        rule: 'R5', step: 'house',
        message: `${label} (${C}) must be 0 to ${P - BEAR_MIN} — you are ${P}, and a parent is at least ${BEAR_MIN} years older`,
        fields: [f], flag: [f],
      });
    } else if (female && C < P - 45) {
      out.push({
        rule: 'R5', step: 'house',
        message: `${label} (${C}) is too young — you could not have borne a child after 45`,
        fields: [f], flag: [f],
      });
    } else if (w == null || w === 'lover') {
      // R5 — a fate-parent child: some wife of known age could have borne it
      // — or, E2, a fate consort does (the forge fits her to it).
      if (!female && married && !knownWives.some((k) => k.age - 45 <= C && C <= k.age - BEAR_MIN)) {
        if (consortFate) {
          randomWomb.set('spouse', [...(randomWomb.get('spouse') ?? []), i]);
          return;
        }
        out.push({
          rule: 'R5', step: 'house',
          message: `${label} (${C}) could have been borne by none of your wives (${knownWives.map((k) => k.age).join(', ')})`,
          fields: [f, ...knownWives.map((k) => k.field)], flag: [f],
        });
      }
    } else {
      // R8 — a child by a named parent.
      const { who, age: A, field } = parentOf(w);
      if (A == null) {
        if (!female) randomWomb.set(w, [...(randomWomb.get(w) ?? []), i]);
      } else if (female ? C > A - BEAR_MIN : !(A - 45 <= C && C <= A - BEAR_MIN)) {
        out.push({
          rule: 'R8', step: 'house',
          message: female
            ? `${label} (${C}) could not have been sired by ${who} (${A}) — a father is at least ${BEAR_MIN} years older than his child`
            : `${label} (${C}) could not have been borne by ${who} (${A}) — a mother is ${BEAR_MIN} to 45 years older than her child`,
          fields: [f, by(i), field], flag: [f],
        });
      }
    }
  });
  // R8 — a Random-age woman: her children fit one fertile span.
  for (const [w, idx] of randomWomb) {
    const ages = idx.map((i) => kids[i] as number);
    const hi = Math.max(...ages);
    const lo = Math.min(...ages);
    if (hi - lo > MAX_BROOD_SPREAD) {
      const ends = idx.filter((i) => kids[i] === hi || kids[i] === lo);
      const f: KinField[] = ends.flatMap((i): KinField[] => [`child:${i}`, by(i)]);
      const who = parentOf(w as Exclude<ChildParent, null | 'lover'>).who;
      out.push({
        rule: 'R8', step: 'house',
        message: `${who}'s children ${ends.map((i) => `Child ${i + 1} (${kids[i]})`).join(' and ')} are ${hi - lo} years apart — no mother bears children more than ${MAX_BROOD_SPREAD} years apart`,
        fields: f, flag: ends.map((i) => `child:${i}` as KinField),
      });
    }
  }
  // R8 — a fate-age child by a named parent of known age: some age must fit.
  parents.forEach((w, i) => {
    if (w == null || w === 'lover' || kids[i] != null) return;
    const { who, age: A, field } = parentOf(w);
    if (A == null) return; // the forge fits her (or him)
    const [lo, hi] = childWindow(P, p.gender, A);
    if (lo > hi) {
      out.push({
        rule: 'R8', step: 'house',
        message: `Child ${i + 1} cannot be by ${who} (${A}) — no age fits both ${female ? 'his' : 'her'} years and yours`,
        fields: [by(i), field], flag: [by(i)],
      });
    }
  });

  // R1 — at most three children to a birth (kidsByAge: built for R9 above).
  for (const [age, idx] of kidsByAge) {
    if (idx.length > BIRTH_CAP) {
      const f: KinField[] = idx.map((i) => `child:${i}` as KinField);
      out.push({
        rule: 'R1', step: 'house',
        message: `${idx.map((i) => `Child ${i + 1}`).join(', ')} would be ${idx.length} born at once (aged ${age}) — three is the most one birth may bring`,
        fields: f, flag: f,
      });
    }
  }
  return out.map((i) => ({ ...i, message: capFirst(i.message) }));
}

/** The plan's mirror: every rule broken, as plain error strings. */
export function checkKinAges(p: Player): string[] {
  return kinAgeIssues(p).map((i) => i.message);
}

export function isValid(p: Player): boolean {
  return kinAgeIssues(p).length === 0;
}

// ---- what the steppers may offer --------------------------------------------

/** May field `f` take the age `v` (null = Random, always offered)? */
export function ageEnabled(p: Player, f: KinAgeField, v: number | null): boolean {
  if (v == null) return true;
  const q = cloneForCheck(p);
  setAge(q, f, v);
  return !kinAgeIssues(q).some((i) => i.fields.includes(f));
}

/** May the twin chip be set to `choice`? (D7 — dim when it would make four.) */
export function twinEnabled(p: Player, choice: 'none' | 'brother' | 'sister'): boolean {
  if (choice === 'none') return true;
  const q = cloneForCheck(p);
  q.family_custom.twin = choice;
  return !kinAgeIssues(q).some((i) => i.fields.includes('twin'));
}

/**
 * The ages a child of a lord aged P may have by a named parent aged A: a male
 * lord's child by a woman A is max(0, A-45)..min(P-16, A-16); a female lord's
 * child by her husband A is max(0, P-45)..min(P-16, A-16). Empty when lo > hi.
 */
export function childWindow(P: number, gender: string, A: number): [number, number] {
  if (gender === 'Female') return [Math.max(0, P - 45), Math.min(P - BEAR_MIN, A - BEAR_MIN)];
  return [Math.max(0, A - 45), Math.min(P - BEAR_MIN, A - BEAR_MIN)];
}

/**
 * May child `i` be named `w`'s (null = fate, always offered)? The "by"
 * control's grey-out: the choice is set on a copy (naming the lover also
 * clears the age, as `setChildParent` does) and refused when any issue then
 * names `by:i` — a woman who does not exist, a second lover, a woman whose
 * years cannot hold this child's age (R8), or a twin already named another
 * mother's (R9).
 */
export function parentEnabled(p: Player, i: number, w: ChildParent): boolean {
  if (w == null) return true;
  if (!childParentOptions(p).includes(w)) return false;
  const q = cloneForCheck(p);
  setChildParent(q, i, w);
  const f: ChildParentField = `by:${i}`;
  return !kinAgeIssues(q).some((iss) => iss.fields.includes(f));
}

/** May child `i`'s age be chosen at all? No for the lover's child (R10). */
export function childAgeChoosable(p: Player, i: number): boolean {
  return getChildParent(p, i) !== 'lover';
}

/**
 * Where a +/− press on field `f` lands (C1): from a value, the nearest
 * enabled value beyond it; from Random, the lowest enabled value >= the
 * default (+) or the highest enabled value <= the default (−). null = there
 * is nothing that way (the button dims).
 */
export function nextEnabled(p: Player, f: KinAgeField, dir: 1 | -1): number | null {
  const [lo, hi] = rangeOf(f);
  const cur = getAge(p, f);
  let start: number;
  if (cur == null) {
    const d = defaultAge(p, f);
    start = dir > 0 ? Math.max(lo, d) : Math.min(hi, d);
  } else {
    // A flagged value may sit outside the range (the player's age moved
    // under it) — step back in from the nearer end.
    start = dir > 0 ? Math.max(lo, cur + 1) : Math.min(hi, cur - 1);
  }
  for (let v = start; v >= lo && v <= hi; v += dir) {
    if (ageEnabled(p, f, v)) return v;
  }
  return null;
}
