/**
 * The gesture wheel's item builders (middle-mouse epic).
 *
 * LAW: every wedge is a THIN WRAPPER over a door that already exists —
 * the act lane (performAct), a composed token (armToken), the wardrobe —
 * and chained calls AWAIT (the acts.ts inFlight mutex). The wheel adds no
 * new resolution path.
 *
 * THE WHEEL IS YOUR BODY (action surfaces, 2026-10-04). Right-click is the
 * world and your standing with a person; the parley box is the conversation;
 * the wheel is what your own body does — postures, the cup, the clothes, a
 * bow, a turn of the shoulder, a blow without a roll. The handshakes (hug,
 * embrace, kiss, an arm, a dance) are OFFERS and live on the parley's Offer
 * tab: the person wheel keeps ONE "Offer…" wedge that opens it.
 *
 * THE COMBAT RING (Epic B, 2026-10-28) is the one way to fight: the bare
 * slap and shove, then a fight on the engine (fists or drawn steel), a
 * restraint, a challenge and — at his own seat — a seizure.
 * The talk's Attempt › Violence chip and the right-click "Draw steel" were
 * retired into it. Fight wedges call /api/fight/* directly, never a token.
 * (The ARM-WRESTLE left the ring on 2026-11-02, user: "it's not really a
 * combat". It is an OFFER now — Offer › Friendly — that the soul accepts or
 * declines in her own words, for a stake or for pride.)
 */
import type { WheelItem } from '../ui/RadialMenu';
import type { ComposedToken, VenueMenuRow, WildMenuRow } from '../net/BackendAPI';
import {
  BIND_DATA,
  shiftBy,
  shiftContextOf,
  shiftLabel,
  shiftVariant,
} from './bindRules';

/** The house's board as short wedge labels, by menu key — a wedge has about
 *  eighty pixels of arc ("Ale — 1d", "A roast — 4d"); an unknown key keeps
 *  the server's own label. */
const BOARD_SHORT: Record<string, string> = {
  ale_cup: 'Ale', wine_cup: 'Wine', mead_cup: 'Mead', dram: 'A dram',
  pottage: 'Pottage', roast: 'A roast', supper: 'Supper',
};

/** One entry of the house's board, in the shape both the wheel's WheelItem
 *  and the menu's MenuItem take. */
export interface BoardEntry {
  label: string;
  icon: string;
  hint?: string;
  /** The row's hover tooltip (the right-click menu draws it; a wheel wedge
   *  has none, so a wedge carries its why in `hint`). */
  title?: string;
  disabled?: boolean;
  action: () => void;
}

/** The toast's own entry on the board's Drink list: a round of ale for the
 *  company in his talk (the `toast` chip), paid once to the house. */
export function toastEntry(toast: () => void): BoardEntry {
  return {
    label: 'Raise a toast', icon: 'drink', hint: 'ale for the company',
    action: toast,
  };
}

/**
 * THE HOUSE'S BOARD as wedges (Living Inn H): one entry per cup or bite the
 * house sells (`kind`), labelled with its price, greyed with the reason when
 * the purse cannot meet it. `purse` null = not known yet — nothing is
 * greyed on a guess (the server's refusal is the net). `order` is the deed
 * (a chip in a parley, the act lane out of one), told the row.
 */
export function boardEntries(
  rows: VenueMenuRow[],
  kind: 'drink' | 'eat',
  purse: number | null | undefined,
  order: (row: VenueMenuRow) => void,
): BoardEntry[] {
  return rows
    .filter((r) => r.kind === kind)
    .map((r) => {
      const short = purse != null && r.price > purse;
      return {
        label: `${BOARD_SHORT[r.key] ?? r.label} — ${r.price_text}`,
        icon: kind,
        hint: short ? 'beyond your purse' : undefined,
        disabled: short,
        action: () => order(r),
      };
    });
}

/** How long a wild deed takes, as a short span ("45 min", "1 h", "1 h 30 min"). */
export function wildSpan(minutes: number): string {
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

const WILD_ICON: Record<string, string> = {
  forage: 'hand', fish: 'eat', walk: 'go-to', sit_water: 'sit', moonlit_rite: 'pray',
};
/** A wedge has about ninety pixels to say it in: the long label gives way. */
const WILD_SHORT: Record<string, string> = { sit_water: 'Sit by water', moonlit_rite: 'Moonlit rite' };

/**
 * WHAT THE WILD OFFERS as entries (Open Country phase 6): one per deed the
 * place offers ( /api/room `wild_menu` ), labelled with its minutes
 * ("Forage (1 h)"). A shut one (full dark, for a forage or a fish) is greyed
 * and says why: the right-click menu as a grey second line AND a tooltip, the
 * wheel (`wheel`) as its caption only, since a disabled wedge takes no
 * pointer and so has no tooltip; the server's reason is longer than a wedge
 * holds, so the wheel shortens the one reason it knows and keeps any other.
 * `act` is the deed (the act lane, told the row).
 */
export function wildEntries(
  rows: WildMenuRow[],
  act: (row: WildMenuRow) => void,
  wheel = false,
): BoardEntry[] {
  return rows.map((r) => {
    const shut = !r.available;
    const why = r.reason ?? '';
    const name = wheel ? (WILD_SHORT[r.key] ?? r.label) : r.label;
    return {
      label: `${name} (${wildSpan(r.minutes)})`,
      icon: WILD_ICON[r.key] ?? 'more',
      hint: shut ? (wheel ? (/dark/i.test(why) ? 'too dark' : /dusk|daylight/i.test(why) ? 'after dusk' : /lore|simples/i.test(why) ? 'needs lore' : why) : why) || undefined
        : wheel ? undefined : r.hint || undefined,
      title: (shut ? why : r.hint) || undefined,
      disabled: shut,
      action: () => act(r),
    };
  });
}

const SHIFT_ICONS: Record<string, string> = {
  front: 'face',
  facing: 'face',
  behind: 'back',
  away: 'back',
  beside: 'hold-hands',
  sideways: 'hold-hands',
  forward: 'kneel',
  on: 'embrace',
  under: 'embrace',
};

function holdWord(verb?: string | null): string {
  switch (verb) {
    case 'embrace': return 'embrace';
    case 'kiss': return 'kiss';
    case 'dance': return 'dance';
    case 'hold_hands': return 'hands';
    case 'arm': return 'arm';
    case 'lie_beside': return 'bed';
    default: return 'hold';
  }
}

function isAlreadyThere(
  pair: { variant?: string | null; variant_by?: string | null; role?: string | null },
  context: string | null,
  d: string,
  partnerId: string,
): boolean {
  if (!context) return false;
  const targetVariant = shiftVariant(context, d);
  const currentVariant = pair.variant || null;
  if (targetVariant === null) {
    if (currentVariant !== null) return false;
    return context === 'standing';
  }
  if (currentVariant !== targetVariant) return false;

  const by = shiftBy(context, d);
  if (!by) return true;

  if (pair.variant_by != null && pair.variant_by !== '') {
    const isPartner = pair.variant_by === partnerId;
    if (by === 'partner') return isPartner;
    if (by === 'mover') return !isPartner;
  }

  if (pair.role != null && pair.role !== '') {
    const roles = (BIND_DATA.variantRoles as unknown as Record<string, readonly [string, string]>)[targetVariant];
    if (roles) {
      const expectedRole = by === 'mover' ? roles[0] : roles[1];
      return pair.role === expectedRole;
    }
  }

  const variantsInCtx = (BIND_DATA.variants as unknown as Record<string, readonly [string, string | null, string][]>)[context] ?? [];
  const matches = variantsInCtx.filter(([, v]) => v === targetVariant);
  if (matches.length > 1) {
    return false;
  }

  return true;
}

export interface PersonWheelDeps {
  /** Arm a composed token in the parley pen (opening the parley first when
   *  none is live — the cold reach). The deed rides the next Send: the
   *  target's own reply is the answer (the pose epic). */
  armToken(t: ComposedToken): void;
  /** A solo gesture aimed at them: performAct + face + emote — direct, a
   *  bow is a flourish, not a negotiation. */
  gesture(act: 'bow' | 'curtsy', cid: string): void;
  /** Open the parley's Offer tab on them (opening the talk first). */
  openOffer(): void;
  /** The lord's held pair WITH THEM, if any — Let go and Shift ride it. A
   *  coupling whose end is the man's choice is left to the state strip. */
  pair?: {
    verb?: string;
    nature?: string | null;
    finish_choice?: boolean;
    shift_dos?: string[];
    shift_ctx?: string | null;
    variant?: string | null;
    variant_by?: string | null;
    moved_by?: string | null;
    role?: string | null;
    partners?: string[];
  } | null;
  /** He stands turned away from them: the face wedge offers to face them. */
  turnedAway?: boolean;
  /** He stands turned TOWARD them (the `face` act). Unset facing is
   *  neither: both Face wedges stay open. */
  facingThem?: boolean;
  /** The bind table's mark for a change (`face_away`, `face_toward`…). */
  mark?(change: string): { disabled?: boolean; warn?: boolean; hint?: string };
  /** A party to the deed is a minor (true or undefined hides the Romantic
   *  ring; shows only when minor === false). */
  minor?: boolean;
  /** Both lie together: Pose placement labels read "Lie …" rather than "Stand …". */
  lying?: boolean;
  /** The stances (bind_gate.posture_now's words: seat | rest | kneel | stand;
   *  null on his feet) of the lord and of them, for the hold's shift context. */
  moverPosture?: string | null;
  partnerPosture?: string | null;
  /** The player's current placement with them, if any. */
  placed?: 'front' | 'behind' | 'beside' | null;
  /** The player is in any hold (disables placements with "Let go first"). */
  held?: boolean;
  /** THE COMBAT RING (Epic B). Every fight wedge calls its route DIRECTLY —
   *  never a parley token. Absent: the ring keeps its two bare blows. */
  combat?: CombatDeps;
  /** He has a wound or a sickness and THEY are the house physician: the
   *  wedge asks them to tend him (POST /api/physician/tend). The label says
   *  which (a wound or an illness). */
  tend?: { label: string; action(): void };
  /** They keep the shop he stands in (user 11-11): "See his wares" opens its counter; greyed
   *  with the why while the shop is shut or they are abed. */
  wares?: { label: string; action?: () => void; disabled?: boolean; hint?: string };
  /** "Pay homage" (AFK-1129): turn to them and kneel on one knee - the self
   *  wheel's own Homage kneel, aimed. Absent for someone not here. */
  homage?: () => void;
}

/** The Combat ring's doors (Epic B, backend/fight_api.py). */
export interface CombatDeps {
  /** A fight of his is already live: the strip holds his moves, and every
   *  wedge here stands down rather than start a second. */
  inFight: boolean;
  /** What he would draw ('sword', 'great sword', 'knife'…); null when he
   *  carries nothing; undefined when not yet known (offered: the server's
   *  refusal is the net). */
  weaponLabel?: string | null;
  /** Square up: fists, or the steel he carries. */
  fight(mode: 'fists' | 'steel'): void;
  /** A fists fight whose first move is to lay hold of them. */
  restrain(): void;
  /** A formal challenge on the named terms. */
  challenge(terms: 'first_blood' | 'yield' | 'death'): void;
  /** Offered only when the lord stands at his own seat with a guard of his
   *  in the room (the server is the authority and says why not). */
  seize?: () => void;
}

/** The Combat group (Epic B): it replaces "Mean". The two bare blows stay
 *  tokens (unchanged); everything after them is a fight on the engine. */
function combatRing(
  tok: (t: ComposedToken, label: string, icon: string, warn?: boolean) => WheelItem,
  c: CombatDeps | undefined,
): WheelItem {
  const blows: WheelItem[] = [
    tok({ verb: 'slap' }, 'Slap', 'push-away', true),
    tok({ verb: 'shove' }, 'Shove', 'push-away', true),
  ];
  if (!c) return { label: 'Combat', icon: 'violence', warn: true, sub: blows };
  const draw: WheelItem = c.weaponLabel === null
    ? { label: 'Draw steel', icon: 'swords', disabled: true, hint: 'you carry no blade' }
    : {
        label: c.weaponLabel ? `Draw ${c.weaponLabel}` : 'Draw steel', icon: 'swords', warn: true,
        hint: 'guards will not stand by', action: () => c.fight('steel'),
      };
  const ring: WheelItem[] = [
    ...blows,
    { label: 'Fight', icon: 'violence', warn: true, hint: 'with your fists', action: () => c.fight('fists') },
    draw,
    { label: 'Restrain', icon: 'overpower', warn: true, hint: 'lay hold of them', action: () => c.restrain() },
    {
      label: 'Challenge', icon: 'swords', sub: [
        { label: 'First blood', icon: 'swords', action: () => c.challenge('first_blood') },
        { label: 'To yield', icon: 'swords', action: () => c.challenge('yield') },
        { label: 'To the death', icon: 'swords', warn: true, action: () => c.challenge('death') },
      ],
    },
    ...(c.seize
      ? [{ label: 'Have them seized', icon: 'sceptre', warn: true, action: () => c.seize?.() } as WheelItem]
      : []),
  ];
  // MID-FIGHT the ring stands down (a second fight cannot start; a slap would
  // be a turn of a talk the fight has ended): the strip holds his moves.
  const sub = c.inFight
    ? ring.map((it) => ({ ...it, sub: undefined, action: undefined, disabled: true,
        hint: 'you are fighting' }))
    : ring;
  return { label: 'Combat', icon: 'violence', warn: true, sub };
}

/**
 * Middle-click a person: Friendly gestures and touches, Romantic caress (when
 * neither is a minor), Mean contempt blows, Pose turns and placements, hold
 * controls (Let go, Shift), or the parley Offer tab.
 */
export function personWheelItems(
  npc: { id: string; name: string },
  deps: PersonWheelDeps,
): WheelItem[] {
  const tok = (t: ComposedToken, label: string, icon: string, warn = false): WheelItem => ({
    label,
    icon,
    warn,
    action: () => deps.armToken({ ...t, target_cid: npc.id, label: `${label} › ${npc.name}`, warn }),
  });
  const marked = (it: WheelItem, change: string): WheelItem => {
    const m = deps.mark?.(change) ?? {};
    return m.disabled || m.warn
      ? { ...it, disabled: it.disabled || m.disabled, warn: it.warn || m.warn, hint: it.hint ?? m.hint }
      : it;
  };

  let faceAway = marked(tok({ verb: 'face', do: 'away' }, 'Face away', 'back'), 'face_away');
  let faceToward = marked(tok({ verb: 'face', do: 'toward' }, 'Face towards', 'face'), 'face_toward');
  if (deps.turnedAway) {
    faceAway = { ...faceAway, disabled: true, hint: 'your back is already to them' };
  } else if (deps.facingThem) {
    faceToward = tok({ verb: 'face', do: 'clear' }, 'Stop facing', 'face');
  }

  const placement = (
    pos: 'front' | 'behind' | 'beside',
    labelStanding: string,
    labelLying: string,
    icon: string,
  ): WheelItem => {
    const label = deps.lying ? labelLying : labelStanding;
    let item = tok({ verb: 'place', do: pos }, label, icon);
    if (deps.placed === pos) {
      item = { ...item, disabled: true, hint: 'you are there already' };
    }
    return item;
  };

  const items: WheelItem[] = [
    {
      label: 'Friendly',
      icon: 'hug',
      sub: [
        { label: 'Bow', icon: 'bow', action: () => deps.gesture('bow', npc.id) },
        { label: 'Curtsy', icon: 'curtsy', action: () => deps.gesture('curtsy', npc.id) },
        // a kneel: the bind table's mark (held: refused, or "this ends the hold") as the other
        // body wedges; its own hint only when the mark says nothing
        ...(deps.homage
          ? [(() => {
            const it = marked({ label: 'Pay homage', icon: 'bow', action: () => deps.homage?.() }, 'kneel');
            return it.hint ? it : { ...it, hint: 'on one knee' };
          })()]
          : []),
        tok({ verb: 'touch' }, 'Touch', 'hand'),
        tok({ verb: 'peck', rose: true }, 'A peck', 'peck'),
      ],
    },
  ];

  if (deps.minor === false) {
    items.push({
      label: 'Romantic',
      icon: 'heart',
      sub: [
        tok({ verb: 'caress', rose: true }, 'Caress', 'heart'),
      ],
    });
  }

  // THE COMBAT RING (Epic B; it replaces "Mean"). The bare blows are still
  // contempt without a roll (contact_engine.MEAN_VERBS) — push and shove are
  // one act (user, 2026-10-21): `shove` is the word, the server still takes
  // `push` / `push_away` as aliases. The rest is the fight engine.
  items.push(combatRing(tok, deps.combat));
  // The house physician, when the lord carries a wound or a sickness.
  if (deps.tend) {
    const t = deps.tend;
    items.push({ label: t.label, icon: 'hand', action: () => t.action() });
  }
  // The keeper of the shop he stands in shows her wares.
  if (deps.wares) {
    const w = deps.wares;
    items.push({ label: w.label, icon: 'haggle', action: w.action, disabled: w.disabled, hint: w.hint });
  }

  let poseSub: WheelItem[];
  const isHeld = !!deps.pair && deps.held !== false;
  if (isHeld && deps.pair) {
    const pair = deps.pair;
    // ONE label source with the folio (bindRules.shiftContextOf / shiftLabel):
    // the server's shift_ctx first, else the hold and BOTH bodies' stances.
    const context = shiftContextOf(pair, deps.moverPosture, deps.partnerPosture);
    const shifts = pair.shift_dos ?? [];
    const shiftDosSet = new Set(shifts);

    // a. one chip per do in pair.shift_dos
    const shiftChips: WheelItem[] = shifts.map((d) => {
      const label = shiftLabel(context, d);
      const icon = SHIFT_ICONS[d] ?? 'embrace';
      let item = tok({ verb: 'shift', do: d }, label, icon);
      if (isAlreadyThere(pair, context, d, npc.id)) {
        item = { ...item, disabled: true, hint: 'you are there already' };
      }
      return item;
    });

    // b. Face towards / Stop facing as today (marked through deps.mark exactly as today)
    // (faceToward is already prepared above)

    // c. Any of Stand in front / Stand behind / Side by side whose do is NOT among pair.shift_dos
    const remainingPlacements: WheelItem[] = [];
    const placementsData: readonly [pos: 'front' | 'behind' | 'beside', labelStanding: string, labelLying: string, icon: string][] = [
      ['front', 'Stand in front', 'Lie in front', 'face'],
      ['behind', 'Stand behind', 'Lie behind', 'back'],
      ['beside', 'Side by side', 'Lie beside', 'hold-hands'],
    ];
    for (const [pos, labelStanding, labelLying, icon] of placementsData) {
      if (shiftDosSet.has(pos)) continue;
      const label = deps.lying ? labelLying : labelStanding;
      let item = tok({ verb: 'place', do: pos }, label, icon, true);
      if (pair.nature === 'coupling') {
        item = { ...item, disabled: true, hint: 'finish first' };
      } else {
        const change = deps.lying ? 'lie' : 'stand';
        const m = (deps.mark?.(change)?.disabled ? deps.mark(change) : undefined)
          ?? (deps.mark?.(pos)?.disabled ? deps.mark(pos) : undefined);
        if (m?.disabled) {
          item = { ...item, disabled: true, hint: m.hint };
        } else {
          item = { ...item, warn: true, hint: `ends the ${holdWord(pair.verb)}` };
        }
      }
      remainingPlacements.push(item);
    }

    poseSub = [
      ...shiftChips,
      faceToward,
      ...remainingPlacements,
    ];
  } else {
    poseSub = [
      faceAway,
      faceToward,
      placement('front', 'Stand in front', 'Lie in front', 'face'),
      placement('behind', 'Stand behind', 'Lie behind', 'back'),
      placement('beside', 'Side by side', 'Lie beside', 'hold-hands'),
    ];
  }

  items.push({
    label: 'Pose',
    icon: 'stand',
    sub: poseSub,
  });

  const pair = deps.pair ?? null;
  if (pair && !(pair.nature === 'coupling' && pair.finish_choice)) {
    const intimate = pair.nature === 'intimate' || pair.nature === 'coupling';
    const lbl = intimate ? 'End' : 'Let go';
    items.push({
      label: lbl, icon: 'let-go',
      action: () => deps.armToken({ verb: 'let_go', label: lbl }),
    });
  }
  items.push({ label: 'Offer…', icon: 'offer-arm', action: () => deps.openOffer() });
  return items;
}

export interface SelfWheelDeps {
  /** A bare posture act through the act lane (no furnishing claimed); a
   *  kneel may be in homage (one knee, hand on the heart). */
  act(act: 'stand' | 'kneel', manner?: 'homage'): void;
  /** Prayer, which is the kneel act (at the room's altar when it has one):
   *  a token chip in a parley, at once out of one — exactly as the altar
   *  wheel's "Pray here" does. There is no separate `pray` executor. */
  pray(): void;
  /** A pure flourish on your own body + a quiet line for the record. */
  emote(word: string, line: string): void;
  /** Legacy hook kept optional; standalone eat/drink wedges are removed from the self-wheel. */
  consume?(verb: 'drink' | 'eat'): void;
  /** The house's board when he stands in an inn or tavern (`/api/room`
   *  venue_menu): Drink and Eat then open the priced list instead of a bare
   *  cup. Null/absent outside a venue — the wedges stay exactly as they were. */
  menu?: VenueMenuRow[] | null;
  /** His purse in pence, as last read (null = unknown): a dearer entry than
   *  this is greyed. */
  purse?: number | null;
  /** One priced cup or bite (a chip in a parley, the act lane out of one). */
  order?(row: VenueMenuRow): void;
  /** Raise a toast — offered only in a venue AND inside a parley (a toast
   *  stands the company in his talk a round): it joins the Drink list. */
  toast?(): void;
  /** What the wild offers where he stands (`/api/room` wild_menu: forage,
   *  fish, walk, sit by the water): one wedge, "The wild…", opens them with
   *  their minutes. Null/absent outside a wild place — no wedge. */
  wild?: WildMenuRow[] | null;
  /** One wild deed (the act lane; no chip, it is not a deed of the talk). */
  doWild?(row: WildMenuRow): void;
  /** Open the wardrobe (over the talk its choice arms the `dress` chip). */
  dress(): void;
  undress(): void;
  redress(): void;
  /** He carries a plain riding set he is not wearing: the wheel offers to
   *  dress in it ("Dress plainly" — a stranger reads the lord by the cloth
   *  he wears). False/absent: no wedge. */
  plain?: boolean;
  /** Put the plain set on (a chip in a parley, at once out of one). */
  dressPlain?(): void;
  /** Whether anything was taken off to put back on; null = not known yet
   *  (left open — the server's refusal is the net). */
  hasLast?: boolean | null;
  /** The company he would undress before ("Aldith and two others"), if
   *  anyone — Undress then asks first, as the parley's drawer always did. */
  company?: string | null;
  /** He carries a wound or a sickness (Epic B): send for the house
   *  physician to come to him. Absent while he is whole — no wedge. */
  summonPhysician?: () => void;
}

/** Middle-click yourself: your own body, no target. */
export function selfWheelItems(deps: SelfWheelDeps): WheelItem[] {
  const undress: WheelItem = deps.company
    ? {
        label: 'Undress', icon: 'undress',
        sub: [
          { label: 'Undress', icon: 'undress', hint: `before ${deps.company}`,
            action: () => deps.undress() },
          { label: 'Not here', icon: 'back', action: () => undefined },
        ],
      }
    : { label: 'Undress', icon: 'undress', action: () => deps.undress() };
  const noLast = deps.hasLast === false;
  // In an inn or tavern the priced house board is offered on the wheel;
  // outside a venue no standalone thin-air Drink/Eat wedge appears (Epic S1b).
  const board = (kind: 'drink' | 'eat', label: string): WheelItem | null => {
    const order = deps.order;
    const entries = deps.menu && order ? boardEntries(deps.menu, kind, deps.purse, order) : [];
    if (entries.length && kind === 'drink' && deps.toast) entries.push(toastEntry(deps.toast));
    return entries.length ? { label: `${label}…`, icon: kind, sub: entries } : null;
  };
  const drinkBoard = board('drink', 'Drink');
  const eatBoard = board('eat', 'Eat');
  // THE WILD'S FOUR, in the open country only: one wedge that opens them.
  const wild = deps.wild?.length && deps.doWild
    ? wildEntries(deps.wild, deps.doWild, true)
    : [];
  return [
    { label: 'Rise', icon: 'stand', action: () => deps.act('stand') },
    // THE THREE KNEELS under one wedge (user 11-24): one kneel, three hands.
    {
      label: 'Kneel', icon: 'kneel',
      sub: [
        { label: 'Kneel', icon: 'kneel', action: () => deps.act('kneel') },
        { label: 'Pray', icon: 'pray', action: () => deps.pray() },
        { label: 'Homage', icon: 'bow', hint: 'on one knee', action: () => deps.act('kneel', 'homage') },
      ],
    },
    { label: 'Stretch', icon: 'stretch',
      action: () => deps.emote('stretch', '(You stretch.)') },
    { label: 'Dance a step', icon: 'dance-solo',
      action: () => deps.emote('dance', '(You dance a few steps, alone.)') },
    ...(deps.summonPhysician
      ? [{ label: 'Send for the physician', icon: 'fetch',
           action: () => deps.summonPhysician?.() } as WheelItem]
      : []),
    ...(drinkBoard ? [drinkBoard] : []),
    ...(eatBoard ? [eatBoard] : []),
    ...(wild.length ? [{ label: 'The wild…', icon: 'go-to', sub: wild } as WheelItem] : []),
    { label: 'Dress…', icon: 'dress', action: () => deps.dress() },
    ...(deps.plain && deps.dressPlain
      ? [{ label: 'Dress plainly', icon: 'dress', hint: 'your riding things',
           action: () => deps.dressPlain?.() } as WheelItem]
      : []),
    undress,
    {
      label: 'Dress again', icon: 'redress',
      disabled: noLast,
      hint: noLast ? 'nothing taken off' : undefined,
      action: () => deps.redress(),
    },
  ];
}

export interface TollWheelDeps {
  /** What the toll stands at now ("8d") — the haggled price once a haggle
   *  has landed. */
  owedLabel: string;
  /** The hand-over door (POST /api/travel/toll/hand_over) — the very one
   *  the "Hand over the toll" chip opens: one charge, one credit, one beat. */
  payToll(): void;
  /** Arm an intent token on the keeper (the pen, as personWheelItems'
   *  tokens do). The player still types the words; the token only names
   *  what they attempt (the referee's type, server-side). */
  armToken(t: ComposedToken): void;
}

/** The Toll category (Atlas phase 4c): only for the keeper of the player's
 *  halted toll while it is still unsettled — the caller decides that. Pay
 *  is the hand-over door; the three intents are tokens riding the next Send
 *  (haggle / bribe / intimidate), which travel_api reads to set the
 *  attempt's type for the roll. */
export function tollWheelItem(
  keeper: { id: string; name: string },
  deps: TollWheelDeps,
): WheelItem {
  const intent = (verb: 'haggle' | 'bribe' | 'intimidate', label: string, warn = false): WheelItem => ({
    label,
    icon: verb === 'intimidate' ? 'push-away' : verb === 'bribe' ? 'offer-arm' : 'more',
    warn,
    action: () => deps.armToken({
      verb,
      target_cid: keeper.id,
      label: `[${label.replace('…', '').toLowerCase()} — ${keeper.name}]`,
      warn,
    }),
  });
  return {
    label: 'Toll', icon: 'more', sub: [
      { label: `Pay the toll (${deps.owedLabel})`, icon: 'more', action: () => deps.payToll() },
      intent('haggle', 'Haggle…'),
      intent('bribe', 'Offer a bribe…'),
      intent('intimidate', 'Lean on them…', true),
    ],
  };
}
