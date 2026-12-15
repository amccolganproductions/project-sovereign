import type { MenuItem } from '../ui/ContextMenu';
import type { BackendAPI, StainedGarment } from '../net/BackendAPI';
import type { Station } from '../sim/SpotManager';
import { announceTimeAdvance } from './timeBus';

/**
 * Affordance menus (The Stage): pure builders returning MenuItem[] — the
 * tiers stay the single right-click dispatch and hand in a small port of
 * callbacks. What appears on these menus IS what the world can truly do;
 * that honesty is the discoverability system's other half (the gold
 * transcript line is the first).
 *
 * M1: stations (seats, beds, hearths, windows). Doors join in M2, mats in
 * M6 — a verb only appears once its executor exists.
 */

export interface AffordancePort {
  /** Perform an act at a station: stage the walk, then the act transport. */
  actAt(station: Station, verb: string): void;
  /** Rise/release — the act lane's `stand`. */
  standUp(): void;
  /** The legacy claim-a-spot walk (work/stand stations — not a deed). */
  standAt(station: Station): void;
  /**
   * TAKE TO YOUR BED — ask the hour, then sleep to it.
   *
   * This used to be `doSomething('I lie down and rest a while')`, i.e. the
   * free-text deed window with a pastime typed into it, which is why "sleep"
   * put the player in a parley-shaped box and never advanced the night.
   */
  sleepHere(stationName?: string, station?: Station): void;
  parleyOpen(): boolean;
}

const MAT_RE = /pallet|sleeping mat|bedroll/i;

export type DoorKnownState = 'open' | 'closed' | 'barred' | 'locked' | 'unknown';

export interface DoorFacts {
  /** Whose hand holds a thrown bar, from where the player stands. */
  bolt: 'yours' | 'far_side' | null;
  /** The player stands on this door's bar side (the room it bars from within). */
  canBar: boolean;
  /** The door carries an iron lock. */
  hasLock: boolean;
  /** The player holds its key. */
  holdsKey: boolean;
  parleyOpen: boolean;
}

export interface DoorPort {
  doorAct(verb: string): void;
  walkThrough(): void;
  knock(): void;
  pickLock(): void;
}

export function doorStateTitle(state: DoorKnownState, bolt: 'yours' | 'far_side' | null): string {
  switch (state) {
    case 'open':
      return 'Open';
    case 'closed':
      return 'Shut';
    case 'barred':
      return bolt === 'yours' ? 'Barred from this side' : 'Barred from within';
    case 'locked':
      return 'Locked';
    case 'unknown':
    default:
      return '';
  }
}

/**
 * The door's verb list: shows what the door can do and, greyed with a
 * reason, what it cannot do from here — so the bar and the lock are
 * learnable, not hidden; the server's refusal stays the net for stale
 * knowledge.
 * `unknown` = a door of a room we're not standing in (state untracked).
 */
export function doorMenuItems(
  state: DoorKnownState,
  facts: DoorFacts,
  port: DoorPort,
): MenuItem[] {
  const items: MenuItem[] = [];
  const ear: MenuItem = {
    label: 'Listen at the door', icon: 'voice-whisper',
    hint: 'quietly — if your luck holds',
    action: () => port.doorAct('listen_door'),
  };
  if (facts.parleyOpen) {
    ear.disabled = true;
    ear.hint = 'not with company watching';
  }

  switch (state) {
    case 'open': {
      items.push({ label: 'Walk through', icon: 'go-to', action: () => port.walkThrough() });
      items.push({ label: 'Draw it shut', icon: 'door', action: () => port.doorAct('close_door') });
      const barItem: MenuItem = {
        label: 'Bar the door', icon: 'door',
        action: () => port.doorAct('bolt_door'),
      };
      if (!facts.canBar) {
        barItem.disabled = true;
        barItem.hint = 'the bar is on the other side';
      }
      items.push(barItem);
      break;
    }
    case 'closed': {
      items.push({ label: 'Walk through', icon: 'go-to', action: () => port.walkThrough() });
      items.push({ label: 'Open the door', icon: 'door', action: () => port.doorAct('open_door') });
      const barItem: MenuItem = {
        label: 'Bar the door', icon: 'door',
        action: () => port.doorAct('bolt_door'),
      };
      if (!facts.canBar) {
        barItem.disabled = true;
        barItem.hint = 'the bar is on the other side';
      }
      items.push(barItem);
      if (facts.hasLock) {
        const lockItem: MenuItem = {
          label: 'Lock the door', icon: 'door',
          action: () => port.doorAct('lock_door'),
        };
        if (!facts.holdsKey) {
          lockItem.disabled = true;
          lockItem.hint = 'you hold no key';
        }
        items.push(lockItem);
      }
      items.push(ear);
      items.push({ label: 'Knock', icon: 'hand', action: () => port.knock() });
      break;
    }
    case 'barred': {
      if (facts.bolt === 'yours') {
        items.push({ label: 'Unbar the door', icon: 'door', action: () => port.doorAct('unbolt_door') });
        items.push({
          label: 'Walk through', icon: 'go-to',
          hint: 'drawing the bar as you go',
          action: () => port.walkThrough(),
        });
        items.push(ear);
      } else {
        items.push({ label: 'Knock', icon: 'hand', action: () => port.knock() });
        items.push(ear);
      }
      break;
    }
    case 'locked': {
      const unlockItem: MenuItem = {
        label: 'Unlock the door', icon: 'door',
        action: () => port.doorAct('unlock_door'),
      };
      if (!facts.holdsKey) {
        unlockItem.disabled = true;
        unlockItem.hint = 'you hold no key';
      }
      items.push(unlockItem);
      if (facts.holdsKey) {
        items.push({
          label: 'Walk through', icon: 'go-to',
          hint: 'your key turns in it',
          action: () => port.walkThrough(),
        });
      } else {
        items.push({
          label: 'Pick the lock', icon: 'sneak',
          action: () => port.pickLock(),
        });
      }
      items.push({ label: 'Knock', icon: 'hand', action: () => port.knock() });
      items.push(ear);
      break;
    }
    case 'unknown':
    default: {
      items.push({ label: 'Walk through', icon: 'go-to', action: () => port.walkThrough() });
      items.push(ear);
      items.push({ label: 'Knock', icon: 'hand', action: () => port.knock() });
      break;
    }
  }

  return items;
}

export function stationMenuItems(
  st: Station,
  opts: {
    heldByYou: boolean;
    matRolled?: boolean | null;
    lit?: boolean | null;
    /** An inn's guest chamber or loft the player has not rented (the room
     *  payload's room_lodging): sleep is refused until he takes a room. The
     *  server's /api/end-scene refusal is the authority; this is its mirror. */
    needsRoom?: boolean;
    /** The room(s) he DOES hold at this house when this bed is not his
     *  (bug inbox 11-12): the hint names it instead of "Take a room first". */
    yourRoom?: string | null;
  },
  port: AffordancePort,
): MenuItem[] {
  const items: MenuItem[] = [];
  switch (st.kind) {
    case 'seat':
      items.push({ label: 'Sit here', action: () => port.actAt(st, 'sit') });
      break;
    case 'rest': {
      // The honest split the whole epic was asked for: lying down is a
      // posture the parley survives; sleep opens a new scene (the solo
      // handoff), and the ellipsis marks it as such.
      const isMat = MAT_RE.test(st.name ?? '');
      const sit: MenuItem = { label: 'Sit here', action: () => port.actAt(st, 'sit') };
      const lie: MenuItem = { label: 'Lie down a while', action: () => port.actAt(st, 'lie') };
      if (isMat && opts.matRolled === true) {
        sit.disabled = true;
        sit.hint = 'rolled and corded — spread it first';
        lie.disabled = true;
        lie.hint = 'rolled and corded — spread it first';
      }
      items.push(sit);
      items.push(lie);
      if (isMat) {
        // The mat's own verbs (M6): state-aware from the room payload.
        if (opts.matRolled === true) {
          items.push({ label: 'Roll out the pallet', action: () => port.actAt(st, 'lay_mat') });
        } else if (opts.matRolled === false) {
          items.push({
            label: 'Roll it up and stow it',
            action: () => port.actAt(st, 'roll_mat'),
          });
        }
      }
      const asleep: MenuItem = {
        label: isMat
          ? 'Sleep on it — give the night its hours…'
          : 'Sleep — give the night its hours…',
        // the BED rides too: the lord goes to it before the night is given (bug inbox 11-03)
        action: () => port.sleepHere(st.name ?? undefined, st),
      };
      if (opts.needsRoom) {
        // "Lie down a while" stays: resting your eyes is not taking the bed
        // for the night — only the night's sleep is the house's to sell.
        asleep.disabled = true;
        asleep.hint = opts.yourRoom ? `Not your room — yours is ${opts.yourRoom}` : 'Take a room first';
      } else if (port.parleyOpen()) {
        asleep.disabled = true;
        asleep.hint = 'sleep cannot follow you into a conversation';
      }
      items.push(asleep);
      break;
    }
    case 'warm':
      items.push({ label: 'Warm yourself', action: () => port.actAt(st, 'warm') });
      break;
    case 'gaze':
      items.push({ label: 'Gaze out', action: () => port.actAt(st, 'gaze') });
      break;
    case 'light':
      // State-aware, the same shape the bed mat's verbs take: the room
      // payload says whether it is burning and the menu offers the other one.
      if (opts.lit === true) {
        items.push({ label: 'Pinch it out', action: () => port.actAt(st, 'snuff') });
      } else {
        items.push({ label: 'Set a flame to it', action: () => port.actAt(st, 'light') });
      }
      break;
    case 'work':
      // A labour surface offered "Stand here" until now, because `work` was a
      // stance you could BE in and never a thing you could DO.
      items.push({
        label: st.name ? `Set to work at the ${st.name.toLowerCase()}` : 'Set to work',
        action: () => port.actAt(st, 'work'),
      });
      break;
    case 'cradle':
      // NO VERBS OF ITS OWN. A cradle is not a place a grown body may take:
      // falling through to the default below would have offered "Stand here"
      // and then CLAIMED the station, standing the lord in the crib and
      // holding it against the babe. What a cradle offers is offered from
      // the infant occupying it — InteriorTier's furnishingItems returns
      // those before this list is ever reached.
      break;
    default:
      items.push({ label: 'Stand here', action: () => port.standAt(st) });
      break;
  }
  if (opts.heldByYou) {
    items.push({ label: 'Stand', action: () => port.standUp() });
  }
  return items;
}

const WASH_RE = /wash ?tub|quench ?tub|laundry|well|washbasin|cistern|stream|brook|river/i;
const HEARTH_RE = /hearth|fireplace|fire ?pit|brazier|oven|furnace/i;
const WITCH_STATION_RE = /cauldron|still|alembic|mortar|herb ?table/i;
export const isWashStation = (name: string | null | undefined): boolean => WASH_RE.test(name ?? '');
export const isHearthStation = (st: Pick<Station, 'kind' | 'name'>): boolean =>
  st.kind === 'warm' || HEARTH_RE.test(st.name ?? '');
export const isWitchStationProp = (name: string | null | undefined): boolean => WITCH_STATION_RE.test(name ?? '');

/** Shared wash-stained-clothes affordance for washtubs, wells, and streams. */
export function washStainsItem(
  stains: readonly StainedGarment[], api: BackendAPI, push: (m: string) => void,
  onDone?: () => void, setClock?: (date: string, time: string) => void,
): MenuItem | null {
  if (!stains.length) return null;
  return {
    label: 'Wash stained clothes (10m/item)', icon: 'hand',
    action: () => void api.washGarments().then((r) => {
      if (!r.ok) { push(`(${r.reason ?? 'The stains will not wash out here'}.)`); return; }
      push(`(${r.narration ?? 'You scrub the stains from your garments in cold water.'})`);
      if (r.date && r.time) { setClock?.(r.date, r.time); announceTimeAdvance({ date: r.date, time: r.time }); }
      window.dispatchEvent(new Event('sovereign:tick'));
      onDone?.();
    }).catch(() => push('(You cannot wash your garments just now.)')),
  };
}

/** Shared burn-stained-garment affordance for hearths and fires. */
export function burnStainItem(
  stains: readonly StainedGarment[], api: BackendAPI, push: (m: string) => void,
  onDone?: () => void, setClock?: (date: string, time: string) => void,
): MenuItem | null {
  if (!stains.length) return null;
  const burn = (g: StainedGarment): void => void api.burnGarment(g.item_id).then((r) => {
    if (!r.ok) { push(`(${r.reason ?? 'You cannot burn that garment here'}.)`); return; }
    push(`(${r.narration ?? `You cast ${r.name ?? g.name ?? 'the stained garment'} into the hearth.`})`);
    if (r.date && r.time) { setClock?.(r.date, r.time); announceTimeAdvance({ date: r.date, time: r.time }); }
    window.dispatchEvent(new Event('sovereign:tick'));
    onDone?.();
  }).catch(() => push('(The fire takes nothing just now.)'));
  if (stains.length === 1) {
    const g = stains[0];
    return {
      label: `Burn stained ${g.name ? g.name.toLowerCase() : 'garment'} (2m)`, icon: 'warm',
      warn: 'Destroys the garment in the fire.', action: () => burn(g),
    };
  }
  return {
    label: 'Burn stained garment (2m)…', icon: 'warm',
    sub: stains.map((g) => ({
      label: g.name || g.slot || 'Stained garment', icon: 'warm',
      warn: 'Destroys the garment in the fire.', action: () => burn(g),
    })),
  };
}
