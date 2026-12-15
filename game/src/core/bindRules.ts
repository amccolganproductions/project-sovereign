/**
 * THE BIND TABLE, CLIENT SIDE — what a change of body does to a lasting
 * two-body hold (embrace, kiss, dance, hand in hand, arm in arm, lying
 * beside). The MIRROR of backend/db/bind_rules.py: the data between the
 * BEGIN/END BIND DATA markers must equal bind_rules.mirror_data(), and
 * backend/db/sync_check.py fails the build's tripwire when they drift. Change
 * both or neither (regenerate the block from the Python side).
 *
 * The client reads it to GREY OUT what the server would refuse (`blocked`)
 * and to TINT what would end the hold (`ends`), and to list the positions a
 * `shift` may take. The server is the authority: this only saves the player
 * a refused click.
 */

// BEGIN BIND DATA
export const BIND_DATA = {
  "changes": ["sit", "lie", "kneel", "stand", "face_away", "face_toward", "use_station", "walk", "strike", "leave"],
  "postureChanges": ["sit", "lie", "kneel", "stand", "face_away", "face_toward"],
  "bedBinds": ["lie_beside"],
  "actChange": {
    "sit": "sit",
    "lie": "lie",
    "kneel": "kneel",
    "stand": "stand",
    "warm": "use_station",
    "gaze": "use_station",
    "work": "use_station"
  },
  "table": {
    "embrace": {"sit": ["both", "lap_sideways"], "lie": ["both", "lying"], "kneel": ["solo", "waist"], "stand": ["both", null], "face_away": ["solo", "from_behind"], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["ends", null], "strike": ["ends", null], "leave": ["ends", null]},
    "kiss": {"sit": ["both", "beside"], "lie": ["both", "lying"], "kneel": ["both", "kneeling"], "stand": ["both", null], "face_away": ["ends", null], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["ends", null], "strike": ["ends", null], "leave": ["ends", null]},
    "dance": {"sit": ["ends", null], "lie": ["ends", null], "kneel": ["ends", null], "stand": ["solo", null], "face_away": ["solo", "spin"], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["ends", null], "strike": ["ends", null], "leave": ["ends", null]},
    "hold_hands": {"sit": ["both", "beside"], "lie": ["both", "beside"], "kneel": ["solo", null], "stand": ["solo", null], "face_away": ["solo", null], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["solo", null], "strike": ["ends", null], "leave": ["solo", null]},
    "arm": {"sit": ["ends", null], "lie": ["ends", null], "kneel": ["ends", null], "stand": ["solo", null], "face_away": ["blocked", null], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["solo", null], "strike": ["ends", null], "leave": ["solo", null]},
    "lie_beside": {"sit": ["solo", null], "lie": ["solo", null], "kneel": ["ends", null], "stand": ["ends", null], "face_away": ["solo", null], "face_toward": ["solo", null], "use_station": ["ends", null], "walk": ["ends", null], "strike": ["ends", null], "leave": ["ends", null]}
  },
  "lapTurn": [
    ["lap_away", "away", "lap_away"],
    ["lap_away", "toward", "lap_sideways"],
    ["lap_facing", "away", "lap_sideways"],
    ["lap_facing", "toward", "lap_facing"],
    ["lap_sideways", "away", "lap_away"],
    ["lap_sideways", "toward", "lap_facing"]
  ],
  "variants": {
    "lap": [["sideways", "lap_sideways", "mover"], ["facing", "lap_facing", "mover"], ["away", "lap_away", "mover"]],
    "lying": [["beside", "lying", "mover"], ["behind", "spoon", "partner"], ["front", "spoon", "mover"], ["on", "on_top", "mover"], ["under", "underneath", "mover"]],
    "standing": [["front", null, "mover"], ["behind", "from_behind", "partner"], ["away", "from_behind", "mover"], ["beside", "side", "mover"]],
    "kneeling": [["facing", "kneeling", "mover"], ["forward", "kneeling_forward", "mover"], ["behind", "kneeling_forward", "partner"]]
  },
  "pairPoses": [
    ["kneel", "rest", false, null, "mover"],
    ["kneel", "rest", true, null, "mover"],
    ["kneel", "seat", true, "kneel_before_seated", "mover"],
    ["kneel", "stand", true, "kneel_before_standing", "mover"],
    ["sit", "kneel", true, "kneel_before_seated", "partner"],
    ["sit", "rest", false, null, "mover"],
    ["sit", "rest", true, "astride", "mover"],
    ["sit", "seat_full", false, "lap_sideways", "partner"],
    ["sit", "seat_full", true, "lap_sideways", "partner"],
    ["sit", "seat_shared", false, "beside", "partner"],
    ["sit", "seat_shared", true, "beside", "partner"]
  ],
  "variantRoles": {
    "lap_sideways": ["lap_host", "on_lap"],
    "lap_facing": ["lap_host", "on_lap"],
    "lap_away": ["lap_host", "on_lap"],
    "lying": ["beside", "beside"],
    "on_top": ["on_top", "beneath"],
    "underneath": ["beneath", "on_top"],
    "astride": ["astride", "beneath"],
    "kneeling": ["kneeling", "kneeling"],
    "kneeling_forward": ["kneeling_forward", "kneeling_behind"],
    "waist": ["kneeling_at_waist", "held_at_waist"],
    "kneel_before_seated": ["kneeling_before", "seated"],
    "kneel_before_standing": ["kneeling_before", "standing"],
    "from_behind": ["held_from_behind", "holding_from_behind"],
    "spin": ["spinning", "turning"],
    "beside": ["beside", "beside"],
    "side": ["at_side", "at_side"],
    "spoon": ["spooned_front", "spooned_behind"]
  },
  "natureMin": {
    "kneel_before_standing": "intimate",
    "kneel_before_seated": "intimate",
    "kneeling_forward": "intimate",
    "on_top": "intimate",
    "underneath": "intimate",
    "astride": "intimate",
    "lap_facing": "intimate"
  }
} as const;
// END BIND DATA

export type BindEffect = 'both' | 'solo' | 'ends' | 'blocked';
export interface BindRule {
  effect: BindEffect;
  variant: string | null;
  /** A pair pose may belong to the PARTNER (she knelt; he sat). */
  by?: 'mover' | 'partner';
}

type Row = Record<string, readonly [string, string | null]>;
const TABLE = BIND_DATA.table as unknown as Record<string, Row>;
const VARIANTS = BIND_DATA.variants as unknown as Record<string, readonly (readonly [string, string | null, 'mover' | 'partner'])[]>;
const NATURE_MIN = BIND_DATA.natureMin as unknown as Record<string, string>;
const LAP_TURN = new Map<string, string>(
  (BIND_DATA.lapTurn as unknown as readonly (readonly [string, string, string])[])
    .map(([v, d, n]) => [`${v}|${d}`, n]));
const PAIR_POSES = new Map<string, readonly [string | null, 'mover' | 'partner']>(
  (BIND_DATA.pairPoses as unknown as readonly (readonly [string, string, boolean, string | null, 'mover' | 'partner'])[])
    .map(([c, pp, it, v, by]) => [`${c}|${pp}|${it}`, [v, by] as const]));
const POSTURE_CHANGES = new Set<string>(BIND_DATA.postureChanges as unknown as string[]);
const BED_BINDS = new Set<string>(BIND_DATA.bedBinds as unknown as string[]);

export const LAP_VARIANTS = new Set((VARIANTS.lap ?? []).map(([, v]) => v));
export const LYING_VARIANTS = new Set((VARIANTS.lying ?? []).map(([, v]) => v));
export const KNEELING_VARIANTS = new Set((VARIANTS.kneeling ?? []).map(([, v]) => v));

/** Does the table govern this hold at all? (A hug has no row.) */
export function isBind(verb: string | null | undefined): boolean {
  return !!verb && verb in TABLE;
}

/** intimate | coupling carry the intimacy rule (a posture change never ends
 *  the hold). */
export function isIntimate(nature: string | null | undefined): boolean {
  return nature === 'intimate' || nature === 'coupling';
}

/** The change an act verb makes (sit/lie/kneel/stand; warm/gaze/work ->
 *  use_station), or null. */
export function changeForAct(act: string): string | null {
  return (BIND_DATA.actChange as Record<string, string>)[act] ?? null;
}

/** bind_rules.change_for, restated: the change a posture act makes. For a BED
 *  bind, a sit / lie / kneel on any furnishing other than the shared bed (bare
 *  asset ids) is leaving the bed: `walk`. */
export function changeFor(
  act: string,
  opts: { targetId?: string | null; bedId?: string | null; bindVerb?: string | null } = {},
): string | null {
  const ch = changeForAct(act);
  if (ch == null) return null;
  if (opts.bindVerb && BED_BINDS.has(opts.bindVerb) && (ch === 'sit' || ch === 'lie' || ch === 'kneel')
      && opts.targetId != null && opts.bedId != null && opts.targetId !== opts.bedId) return 'walk';
  return ch;
}

/** bind_rules.rule, restated. */
export function rule(
  bindVerb: string, change: string,
  opts: { nature?: string | null; variant?: string | null; partnerPosture?: string | null } = {},
): BindRule {
  const intimate = isIntimate(opts.nature);
  const variant = opts.variant ?? null;
  if (change === 'face_away' || change === 'face_toward') {
    const toward = change === 'face_toward';
    // A turn never takes the hold above its nature (lap_facing, kneeling_forward
    // are for an intimate hold): the body stays as it was.
    if (variant && LAP_VARIANTS.has(variant)) {
      const nxt = LAP_TURN.get(`${variant}|${toward ? 'toward' : 'away'}`) ?? variant;
      return { effect: 'solo', variant: natureAllows(nxt, opts.nature) ? nxt : variant };
    }
    if (variant && KNEELING_VARIANTS.has(variant)) {
      const row = (VARIANTS.kneeling ?? []).find(([d]) => d === (toward ? 'facing' : 'forward'));
      const nxt = row ? row[1] : variant;
      return { effect: 'solo', variant: natureAllows(nxt, opts.nature) ? nxt : variant };
    }
    // A turn while lying (bed-council B2.7): out of the arms into the spoon
    // (the mover in front), and back.
    if (variant === 'lying' && !toward) return { effect: 'solo', variant: 'spoon', by: 'mover' };
    if (variant === 'spoon' && toward) return { effect: 'solo', variant: 'lying', by: 'mover' };
    if (variant && (LYING_VARIANTS.has(variant) || variant === 'astride')) {
      return { effect: 'solo', variant };
    }
  }
  // Sitting onto HER OWN seat is a shape only for a close hold (bind_rules.py
  // mirror): her lap for a kiss / embrace / intimate hold, beside her on a
  // bench for those and hand in hand too.
  let pp = opts.partnerPosture;
  if (pp === 'seat_full' && !(intimate || bindVerb === 'kiss' || bindVerb === 'embrace')) pp = null;
  else if (pp === 'seat_shared'
    && !(intimate || bindVerb === 'kiss' || bindVerb === 'embrace' || bindVerb === 'hold_hands')) pp = null;
  if (bindVerb in TABLE && pp != null) {
    const hit = PAIR_POSES.get(`${change}|${pp}|${intimate}`);
    if (hit) return { effect: 'solo', variant: hit[0], by: hit[1] };
  }
  const cell = TABLE[bindVerb]?.[change];
  let effect = (cell?.[0] ?? 'solo') as BindEffect;
  let v = cell?.[1] ?? null;
  // Intimacy is a layer a WALK still ends (bind_rules.py): the walking hold's
  // solo walk is for the tender hand-in-hand only.
  if (bindVerb === 'hold_hands' && (change === 'walk' || change === 'leave') && intimate) {
    effect = 'ends';
    v = null;
  }
  if (intimate && effect === 'ends' && POSTURE_CHANGES.has(change)) {
    effect = 'solo';
    v = null;
  }
  return { effect, variant: v };
}

/** bind_rules.shift_context, restated: the VARIANTS key or null. */
export function shiftContext(
  bindVerb: string, variant: string | null,
  moverPosture?: string | null, partnerPosture?: string | null,
): string | null {
  if (variant && LAP_VARIANTS.has(variant)) return 'lap';
  if ((variant && LYING_VARIANTS.has(variant)) || (BED_BINDS.has(bindVerb) && variant == null)) return 'lying';
  // Both at rest, no shape yet: a kiss/embrace begun lying (bug inbox 20261120-224858).
  if ((bindVerb === 'embrace' || bindVerb === 'kiss') && variant == null
      && moverPosture === 'rest' && partnerPosture === 'rest') return 'lying';
  // Hand in hand abed (B2.6): a lying hold too.
  if (bindVerb === 'hold_hands' && (variant == null || variant === 'beside')
      && moverPosture === 'rest' && partnerPosture === 'rest') return 'lying';
  if ((variant && KNEELING_VARIANTS.has(variant))
      || (variant == null && moverPosture === 'kneel' && partnerPosture === 'kneel')) return 'kneeling';
  if (bindVerb === 'embrace' && (variant == null || variant === 'from_behind' || variant === 'side')
      && (moverPosture == null || moverPosture === 'stand')) return 'standing';
  return null;
}

/** bind_rules.allowed, restated: may a hold of this nature take this shape?
 *  A shape with no natureMin entry (and null) is open to any hold; intimate
 *  and coupling both satisfy 'intimate'; an unknown nature counts as tender. */
export function natureAllows(variant: string | null | undefined, nature?: string | null): boolean {
  const need = variant ? NATURE_MIN[variant] : undefined;
  if (!need) return true;
  const rank = (n: string | null | undefined): number => (n === 'coupling' ? 2 : n === 'intimate' ? 1 : 0);
  return rank(nature) >= rank(need);
}

/** The `shift` dos a context allows, in the table's order (first = default),
 *  less any whose shape is above the hold's nature. `nature` defaults to
 *  tender: a caller that cannot tell fails closed. */
export function shiftDosFor(context: string | null, nature: string | null = 'tender'): string[] {
  return context
    ? (VARIANTS[context] ?? []).filter(([, v]) => natureAllows(v, nature)).map(([d]) => d)
    : [];
}

/** The shape a shift `do` takes in a context (null for the face-to-face default
 *  and for an unknown do alike — shiftDosFor says which dos exist). */
export function shiftVariant(context: string | null, shiftDo: string): string | null {
  const row = context ? (VARIANTS[context] ?? []).find(([d]) => d === shiftDo) : undefined;
  return row ? row[1] : null;
}

/** Who becomes `variant_by` (the body in the shape's role 0) when the MOVER
 *  makes this shift: 'mover' | 'partner', or null for an unknown do. */
export function shiftBy(context: string | null, shiftDo: string): 'mover' | 'partner' | null {
  const row = context ? (VARIANTS[context] ?? []).find(([d]) => d === shiftDo) : undefined;
  return row ? row[2] : null;
}

/** The drawer's words for each `shift` do (UI only; not mirrored). Neutral
 *  position words — the do alone is ambiguous across contexts, see shiftLabel. */
export const SHIFT_LABELS: Record<string, string> = {
  sideways: 'Sideways', facing: 'Facing', away: 'Turn your back',
  beside: 'Beside', on: 'On top', under: 'Underneath',
  behind: 'Behind', forward: 'Bent forward', front: 'Face to face',
};

/** The words for each shift `do` by context, the player its subject (UI only;
 *  not mirrored). THE ONE SOURCE for the right-click wheel's Pose ring and the
 *  folio's Shift row (G#24: the two kept their own copies and drifted). */
const SHIFT_LABELS_BY_CONTEXT: Record<string, Record<string, string>> = {
  standing: { front: 'Face to face', behind: 'Hold from behind', away: 'Turn your back', beside: 'Side by side' },
  lying: { beside: 'Lie beside', behind: 'Lie behind', front: 'Lie in front', on: 'On top', under: 'Underneath' },
  lap: { sideways: 'Sit sideways', facing: 'Face them', away: 'Face away' },
  kneeling: { facing: 'Kneel facing', forward: 'On all fours', behind: 'Kneel behind' },
};

/** The word for a shift `do` in its context (UI only; not mirrored). */
export function shiftLabel(context: string | null, shiftDo: string): string {
  return (context && SHIFT_LABELS_BY_CONTEXT[context]?.[shiftDo]) ?? SHIFT_LABELS[shiftDo] ?? shiftDo;
}

/** The context a server list of shift dos can only belong to, or null. Each
 *  context's dos, less those above a tender nature (and the minor fence's
 *  lying cut, which leaves `beside`), stay distinct: `sideways` is only a
 *  lap's, `facing` (without it) only kneeling's, `away` (without it) only
 *  standing's, and what remains of beside / behind / front / on / under is
 *  lying. */
export function inferShiftContext(dos: readonly string[]): string | null {
  if (dos.includes('sideways')) return 'lap';
  if (dos.includes('facing')) return 'kneeling';
  if (dos.includes('away')) return 'standing';
  if (dos.some((d) => d === 'beside' || d === 'behind' || d === 'front' || d === 'on' || d === 'under')) return 'lying';
  return null;
}

/** The context of the lord's hold for the shift labels: the server's own
 *  `shift_ctx` when the payload carries it; else shiftContext from the hold
 *  and both bodies' stances, kept only while every offered do belongs to it;
 *  else what the offered dos can only be (inferShiftContext). */
export function shiftContextOf(
  pair: { verb?: string | null; variant?: string | null; shift_ctx?: string | null; shift_dos?: readonly string[] | null },
  moverPosture?: string | null, partnerPosture?: string | null,
): string | null {
  if (pair.shift_ctx) return pair.shift_ctx;
  const dos = pair.shift_dos ?? [];
  const ctx = pair.verb ? shiftContext(pair.verb, pair.variant ?? null, moverPosture, partnerPosture) : null;
  if (ctx && dos.every((d) => (VARIANTS[ctx] ?? []).some(([x]) => x === d))) return ctx;
  return inferShiftContext(dos) ?? ctx;
}

/** bind_rules.role_of, restated. */
export function roleOf(variant: string | null, variantBy: string | null, cid: string): string | null {
  if (!variant) return null;
  const r = (BIND_DATA.variantRoles as unknown as Record<string, readonly [string, string]>)[variant];
  if (!r) return null;
  return cid === variantBy ? r[0] : r[1];
}
