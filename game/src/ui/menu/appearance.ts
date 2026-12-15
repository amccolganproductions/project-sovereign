/**
 * The wizard's Appearance step — the client half of plans/appearance.md M4
 * (the lord's own body) and M5 (his tastes).
 *
 * ONE SOURCE OF TRUTH, NOTHING MIRRORED BY HAND. Unlike kinAges.ts, whose
 * rules are written out twice, every value list and every ban here comes from
 * GET /api/wizard/options:
 *   - `appearance_axes`  — the catalogue (physique.AXES): which fields exist,
 *                          their values in order, and who they apply to
 *                          (`sexes`, `min_age`).
 *   - `appearance_rules` — the couplings and trait bans AS DATA. The server's
 *                          own allowed() evaluates the same rows, so the
 *                          greying below cannot drift from the forge's gate.
 * This file only knows how to READ a row; it holds no knowledge of which
 * body fat forbids which face.
 *
 * The row shapes read (the contract's two, plus the obvious widenings a
 * server may use for the same meaning):
 *   coupling  {if: {field, in}, ban: {field, values}, reason}
 *             While `if.field` holds a value in `in`, `ban.field` may not hold
 *             one in `values`. `if` may also carry `trait`, `sex`, `min_age`,
 *             `max_age` (all must hold).
 *   trait     {trait, locks: {field: X}, reason}
 *             X null/'random' — the trait decides the field outright (the
 *               control is locked; Homely/Hideous over the face marks).
 *             X a single value — the field is FIXED to it (Albino's hair).
 *             X a list, or {min, max} — only those values stay open.
 *             Also read on a trait row: `bans: {field: values}` and
 *             `ban: {field, values}` — those values are closed.
 * A value spec is a scalar, a list, or a numeric {min, max} range.
 *
 * A value is ENABLED for a field iff, with it in place, no rule the field
 * takes part in is broken (the kin-ages test: "the draft stays valid with
 * that value in place"). A pick a later change made illegal (a trait chosen
 * after it) is marked red and blocks Next — never silently cleared. A pick on
 * a field that no longer APPLIES (bust after the lord became a man) or that a
 * trait now locks outright is kept in the draft but never sent: the control
 * is not on the page (or shows the lock), and the trait outranks the sheet.
 */
import {
  type AppearanceAxis,
  type NewWorldRequest,
  type PlayerTastes,
  type TasteFate,
  type WizardOptions,
  TASTE_FATE,
} from '../../net/WorldsAPI';

type Player = NewWorldRequest['player'];
export type LookValue = string | number;

/** A value spec: a scalar, a list, or a numeric range. */
type Spec = LookValue | LookValue[] | { min?: number; max?: number } | null | undefined;

interface Cond {
  field?: string;
  in?: Spec;
  trait?: string;
  sex?: string | string[];
  min_age?: number;
  max_age?: number;
}

/** A rule row as READ (a superset of the contract's AppearanceRule). */
interface Rule {
  if?: Cond;
  ban?: { field: string; values?: Spec };
  trait?: string;
  locks?: Record<string, Spec>;
  bans?: Record<string, Spec>;
  reason?: string;
}

/** The step's groups, in page order. Labels only — which axis belongs where
 *  is the server's `group`. */
export const LOOK_GROUPS: { key: AppearanceAxis['group']; label: string }[] = [
  { key: 'build', label: 'Build' },
  { key: 'face', label: 'Face' },
  { key: 'colouring', label: 'Colouring' },
  { key: 'facial_hair', label: 'Facial hair' },
];

/** The tastes' age steppers run to here (the floor is the server's age_min). */
export const TASTE_AGE_CEIL = 80;

const same = (a: LookValue, b: LookValue): boolean => String(a) === String(b);
/** Value equality across the wire's two types (a restored draft may carry a
 *  height as a string). */
export const sameValue = same;
const isRandom = (v: unknown): boolean =>
  v == null || (typeof v === 'string' && ['random', 'any', ''].includes(v.toLowerCase()));

function inSpec(v: LookValue, spec: Spec): boolean {
  if (spec == null) return false;
  if (Array.isArray(spec)) return spec.some((s) => same(s, v));
  if (typeof spec === 'object') {
    const n = typeof v === 'number' ? v : Number(v);
    if (!Number.isFinite(n)) return false;
    return (spec.min == null || n >= spec.min) && (spec.max == null || n <= spec.max);
  }
  return same(spec, v);
}

/** Everything the evaluator needs, built once per render. */
export interface LookCtx {
  p: Player;
  axes: AppearanceAxis[];
  rules: Rule[];
  /** The lord's CHOSEN traits (all three pickers). Traits left to fate are
   *  unknown here; the forge keeps fate from contradicting a pick. */
  traits: Set<string>;
}

export function lookCtx(p: Player, o: WizardOptions): LookCtx {
  const raw = o.appearance_rules as unknown;
  // An array per the contract; a server that groups its rows in an object of
  // arrays reads the same.
  const rules: Rule[] = Array.isArray(raw)
    ? (raw as Rule[])
    : raw && typeof raw === 'object'
      ? Object.values(raw as Record<string, unknown>).flatMap((x) => (Array.isArray(x) ? (x as Rule[]) : []))
      : [];
  return {
    p,
    axes: Array.isArray(o.appearance_axes) ? o.appearance_axes : [],
    rules: rules.filter((r) => r && typeof r === 'object'),
    traits: new Set([...(p.traits ?? []), ...(p.physical_traits ?? []), ...(p.hidden_traits ?? [])]),
  };
}

/** Does the field apply to this lord at all (sex, and the age it starts)? */
/** 'Male' / 'Female' per the contract; 'm' / 'f' read the same. */
const sexIs = (s: unknown, gender: string): boolean =>
  String(s).slice(0, 1).toLowerCase() === gender.slice(0, 1).toLowerCase();

export function axisApplies(a: AppearanceAxis, p: Player): boolean {
  const sexOk = !a.sexes?.length || a.sexes.some((s) => sexIs(s, p.gender));
  return sexOk && (a.min_age == null || p.age >= a.min_age);
}

export function picksOf(p: Player): Record<string, LookValue> {
  return (p.appearance ??= {});
}

const traitRows = (c: LookCtx): Rule[] =>
  c.rules.filter((r) => r.trait != null && !r.if && c.traits.has(r.trait));

const reasonOf = (r: Rule, fallback: string): string => (r.reason && r.reason.trim()) || fallback;

/** A trait's hold on a whole field: FIXED to one value, or decided outright
 *  (`fixed` undefined). null when no chosen trait holds it. */
export interface FieldLock {
  reason: string;
  fixed?: LookValue;
}

export function lockOf(field: string, c: LookCtx): FieldLock | null {
  for (const r of traitRows(c)) {
    if (!r.locks || !(field in r.locks)) continue;
    const spec = r.locks[field];
    const why = reasonOf(r, `${r.trait} decides this`);
    if (spec == null || (!Array.isArray(spec) && typeof spec !== 'object' && isRandom(spec))) {
      return { reason: why };
    }
    if (Array.isArray(spec) && spec.length === 1) return { reason: why, fixed: spec[0] };
    if (!Array.isArray(spec) && typeof spec !== 'object') return { reason: why, fixed: spec };
    // A list or a range is a restriction, not a lock — see optionBan.
  }
  return null;
}

/** The value every field effectively holds: a trait's fixed value first, then
 *  the lord's pick (only where the field applies and no trait holds it). */
function effective(c: LookCtx): Map<string, LookValue> {
  const m = new Map<string, LookValue>();
  for (const r of traitRows(c)) {
    for (const [field, spec] of Object.entries(r.locks ?? {})) {
      if (m.has(field) || spec == null) continue;
      if (Array.isArray(spec)) {
        if (spec.length === 1) m.set(field, spec[0]);
      } else if (typeof spec !== 'object' && !isRandom(spec)) {
        m.set(field, spec);
      }
    }
  }
  const picks = c.p.appearance ?? {};
  for (const a of c.axes) {
    if (m.has(a.key) || !axisApplies(a, c.p) || lockOf(a.key, c)) continue;
    const v = picks[a.key];
    if (!isRandom(v)) m.set(a.key, v);
  }
  return m;
}

function condHolds(cond: Cond, eff: Map<string, LookValue>, c: LookCtx): boolean {
  if (cond.trait != null && !c.traits.has(cond.trait)) return false;
  if (cond.sex != null) {
    const ss = Array.isArray(cond.sex) ? cond.sex : [cond.sex];
    if (!ss.some((s) => sexIs(s, c.p.gender))) return false;
  }
  if (cond.min_age != null && c.p.age < cond.min_age) return false;
  if (cond.max_age != null && c.p.age > cond.max_age) return false;
  if (cond.field != null) {
    const v = eff.get(cond.field);
    if (v === undefined || !inSpec(v, cond.in)) return false;
  }
  return true;
}

/**
 * Why `field` may not hold `v` on this draft, or null when it may. Trait
 * restrictions first, then every coupling the field takes part in — on
 * EITHER side of it, so a gaunt face greys the soft body fat just as the
 * soft body fat greys the gaunt face.
 */
export function optionBan(field: string, v: LookValue, c: LookCtx): string | null {
  const traitWhy = traitBan(field, v, c);
  if (traitWhy) return traitWhy;
  const eff = effective(c);
  eff.set(field, v);
  const coupleWhy = couplingBan(field, eff, c);
  if (coupleWhy) return coupleWhy;
  return strandsPartner(field, eff, c);
}

/** A chosen trait's own restriction on `field` (a ranged lock or a ban). */
function traitBan(field: string, v: LookValue, c: LookCtx): string | null {
  for (const r of traitRows(c)) {
    const lockSpec = r.locks?.[field];
    if (Array.isArray(lockSpec) ? lockSpec.length > 1 : lockSpec != null && typeof lockSpec === 'object') {
      if (!inSpec(v, lockSpec)) return reasonOf(r, `${r.trait} forbids it`);
    }
    if (r.bans && field in r.bans && inSpec(v, r.bans[field])) return reasonOf(r, `${r.trait} forbids it`);
    if (r.ban && r.ban.field === field && inSpec(v, r.ban.values)) return reasonOf(r, `${r.trait} forbids it`);
  }
  return null;
}

/**
 * Would this pick leave some OTHER, still-unpicked field with no value its
 * traits and the couplings allow? physique.allowed()'s `_strands_partner`,
 * mirrored so the greying and the forge's gate cannot drift: a Strong lord's
 * trait bars the slight and lean frames, and gaunt flesh bars every frame
 * left, so gaunt is greyed rather than accepted and quietly broken by the
 * forge (appearance_probe, 10-20).
 */
function strandsPartner(field: string, eff: Map<string, LookValue>, c: LookCtx): string | null {
  const partners = new Set<string>();
  for (const r of c.rules) {
    if (!r.if || !r.ban || r.if.field == null) continue;
    if (r.ban.field === field && r.if.field !== field) partners.add(r.if.field);
    else if (r.if.field === field && r.ban.field !== field) partners.add(r.ban.field);
  }
  for (const g of partners) {
    if (g === 'height_cm' || eff.has(g) || lockOf(g, c)) continue;
    const axis = c.axes.find((a) => a.key === g);
    if (!axis || !axisApplies(axis, c.p)) continue;
    const free = axis.values.filter((x) => !traitBan(g, x, c));
    if (!free.length) continue;
    const anyLeft = free.some((x) => {
      const trial = new Map(eff);
      trial.set(g, x);
      return !couplingBan(g, trial, c);
    });
    if (!anyLeft) return `leaves no ${axis.label.toLowerCase()} that suits it`;
  }
  return null;
}

/** Every coupling `field` takes part in, on either side, against `eff`. */
function couplingBan(field: string, eff: Map<string, LookValue>, c: LookCtx): string | null {
  // SHORN HAIR HAS NO WAVE (user, 2026-10-19: "shorn wavy hair" is a
  // contradiction). The wizard's word only: a rolled sheet may still carry a
  // texture under a shorn head, and physique.py's description drops it there,
  // so this is not a coupling row (a rolled body must never break one).
  if (field === 'hair_texture' || field === 'hair_length') {
    const len = eff.get('hair_length');
    const tex = eff.get('hair_texture');
    if (len === 'shorn' && (tex === 'wavy' || tex === 'curling' || tex === 'tightly-curled')) {
      return field === 'hair_texture' ? 'shorn hair is too short to wave or curl' : 'too short for the wave or curl chosen';
    }
  }
  for (const r of c.rules) {
    if (!r.if || !r.ban) continue;
    if (r.ban.field !== field && r.if.field !== field) continue;
    if (!condHolds(r.if, eff, c)) continue;
    const held = eff.get(r.ban.field);
    if (held !== undefined && inSpec(held, r.ban.values)) {
      return reasonOf(r, `does not sit with ${r.if.field ?? 'that'}`);
    }
  }
  return null;
}

/** A pick the draft can no longer hold (named red on the page, blocks Next). */
export interface LookIssue {
  field: string;
  message: string;
}

export function lookIssues(c: LookCtx): LookIssue[] {
  const out: LookIssue[] = [];
  const picks = c.p.appearance ?? {};
  for (const a of c.axes) {
    const v = picks[a.key];
    if (isRandom(v) || !axisApplies(a, c.p) || lockOf(a.key, c)) continue;
    if (!a.values.some((x) => same(x, v))) {
      out.push({ field: a.key, message: `${valueLabel(a, v)} is no longer offered` });
      continue;
    }
    const why = optionBan(a.key, v, c);
    if (why) out.push({ field: a.key, message: why });
  }
  return out;
}

/** Numeric axes (height, in cm) are too many values for chips: a stepper. */
export function isStepperAxis(a: AppearanceAxis): boolean {
  return a.values.length > 12 && a.values.every((v) => typeof v === 'number');
}

export function valueLabel(a: AppearanceAxis, v: LookValue): string {
  if (typeof v === 'number' && /height|_cm$/.test(a.key)) return `${v} cm`;
  return String(v);
}

/**
 * The stepper's next value from the current pick, skipping every value the
 * draft could not hold. From Random, + finds the lowest enabled value at or
 * above the middle of the scale and − the highest at or below it (kin-ages
 * C1). null when there is nowhere left to go.
 */
export function nextLookValue(a: AppearanceAxis, dir: 1 | -1, c: LookCtx): LookValue | null {
  const cur = (c.p.appearance ?? {})[a.key];
  const vals = a.values;
  let i: number;
  if (isRandom(cur)) {
    i = Math.floor((vals.length - 1) / 2);
  } else {
    const at = vals.findIndex((x) => same(x, cur));
    if (at < 0) return null;
    i = at + dir;
  }
  for (; i >= 0 && i < vals.length; i += dir) {
    if (!optionBan(a.key, vals[i], c)) return vals[i];
  }
  return null;
}

/** The appearance as sent: only fields that apply, that no trait holds, and
 *  whose value is on the axis. undefined when nothing is picked. */
export function appearancePayload(c: LookCtx): Record<string, LookValue> | undefined {
  const picks = c.p.appearance ?? {};
  const out: Record<string, LookValue> = {};
  for (const a of c.axes) {
    const v = picks[a.key];
    if (isRandom(v) || !axisApplies(a, c.p) || lockOf(a.key, c)) continue;
    const onAxis = a.values.find((x) => same(x, v));
    if (onAxis === undefined) continue;
    out[a.key] = onAxis; // the axis's own type: height goes as a number
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

/** Is this taste left to the die ('random': fate picks at the forge)? */
export const isTasteFate = (v: unknown): v is TasteFate => v === TASTE_FATE;

/**
 * The tastes as sent: No preference (absent / Any / blank) omitted, the die's
 * TASTE_FATE ('random') kept as it is — the server resolves it at the forge
 * and the value it picks binds (user, 2026-09-30) — and undefined when
 * nothing is set.
 */
export function tastesPayload(t: PlayerTastes | undefined, o: WizardOptions): PlayerTastes | undefined {
  if (!t) return undefined;
  const floor = o.tastes?.age_min ?? 16;
  const out: PlayerTastes = {};
  if (isTasteFate(t.body_type)) out.body_type = TASTE_FATE;
  else if (!isRandom(t.body_type) && o.tastes?.body_types.some((b) => b.key === t.body_type)) {
    out.body_type = t.body_type;
  }
  if (isTasteFate(t.hair)) out.hair = TASTE_FATE;
  else if (!isRandom(t.hair) && o.tastes?.hair.some((h) => h.key === t.hair)) out.hair = t.hair;
  const minV = t.age_min;
  const maxV = t.age_max;
  if (isTasteFate(minV)) out.age_min = TASTE_FATE;
  else if (minV != null) out.age_min = Math.max(floor, Math.round(minV));
  if (isTasteFate(maxV)) out.age_max = TASTE_FATE;
  else if (maxV != null) {
    const lo = typeof out.age_min === 'number' ? out.age_min : floor;
    out.age_max = Math.max(lo, Math.round(maxV));
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

/**
 * The tastes in words for the ledger and the Seal: a chosen value as its
 * label, the die as "fate's pick", No preference left unsaid. null when
 * nothing is set at all.
 */
export function tastesWords(t: PlayerTastes | undefined, o: WizardOptions): string | null {
  const s = tastesPayload(t, o);
  if (!s) return null;
  const bits: string[] = [];
  const fate = "fate's pick";
  if (s.body_type != null) {
    bits.push(isTasteFate(s.body_type)
      ? `build: ${fate}`
      : (o.tastes?.body_types.find((b) => b.key === s.body_type)?.label ?? s.body_type).toLowerCase());
  }
  if (s.hair != null) {
    bits.push(isTasteFate(s.hair)
      ? `hair: ${fate}`
      : `${(o.tastes?.hair.find((h) => h.key === s.hair)?.label ?? s.hair).toLowerCase()} hair`);
  }
  if (s.age_min != null || s.age_max != null) {
    const word = (v: number | TasteFate | undefined, none: string): string =>
      v == null ? none : isTasteFate(v) ? fate : String(v);
    bits.push(`aged ${word(s.age_min, String(o.tastes?.age_min ?? 16))}–${word(s.age_max, 'any')}`);
  }
  return bits.join(' · ');
}

/** Review lines: one per group that holds a pick, then the tastes. */
export function lookSummary(c: LookCtx, o: WizardOptions): string[] {
  const picks = c.p.appearance ?? {};
  const lines: string[] = [];
  for (const g of LOOK_GROUPS) {
    const bits: string[] = [];
    for (const a of c.axes) {
      if (a.group !== g.key || !axisApplies(a, c.p)) continue;
      // "Facial hair: short beard", not "Facial hair: facial hair short beard".
      const name = a.label.toLowerCase() === g.label.toLowerCase() ? '' : `${a.label.toLowerCase()} `;
      const lock = lockOf(a.key, c);
      if (lock) {
        if (lock.fixed !== undefined) bits.push(`${name}${valueLabel(a, lock.fixed)} (by trait)`);
        continue;
      }
      const v = picks[a.key];
      if (!isRandom(v)) bits.push(`${name}${valueLabel(a, v)}`);
    }
    if (bits.length > 0) lines.push(`${g.label}: ${bits.join(' · ')}`);
  }
  if (lines.length === 0) lines.push('appearance — fate decides');
  // The tastes: chosen values by name, the die as "fate's pick", and "no
  // preference" when none is set (a blank taste is no preference, not fate).
  if (o.tastes) lines.push(`Tastes: ${tastesWords(c.p.tastes, o) ?? 'no preference'}`);
  return lines;
}
