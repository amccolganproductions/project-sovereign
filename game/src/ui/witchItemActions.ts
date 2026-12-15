import type { EntryEvent, InventoryItem, WitchActionResult } from '../net/BackendAPI';
import { DARK_FIGURE_LABEL, isUnidentified } from '../core/darkSight';
import { fmtLSD } from '../core/money';

export const WITCH_ITEM_CRAFTS = new Set<string>([
  'herbal_remedy',
  'sleep_draught',
  'moon_tea',
  'ward_charm',
  'slow_poison',
  'hex_poppet',
  'loose_tongue_cordial',
]);
export const SELF_USE_CRAFTS = new Set<string>(['herbal_remedy', 'sleep_draught', 'moon_tea']);
export const DELIVER_CRAFTS = new Set<string>([
  'herbal_remedy',
  'sleep_draught',
  'moon_tea',
  'ward_charm',
  'slow_poison',
  'loose_tongue_cordial',
]);
export const COVERT_SLIP_CRAFTS = new Set<string>(['sleep_draught', 'slow_poison', 'loose_tongue_cordial']);
export const PLACE_CRAFTS = new Set<string>(['hex_poppet', 'ward_charm']);

export interface ParsedWitchItem {
  craft: string;
  placed: boolean;
  inStation: boolean;
  activeWard: boolean;
  sympathetic: boolean;
  fullMoon: boolean;
  boundTo: string;
}

export interface VisibleRoomSoul {
  id: string;
  label: string;
  unidentified: boolean;
}

interface RawWitchBlob {
  kind?: string;
  craft?: string;
  placed?: unknown;
  in_station?: unknown;
  active_ward?: unknown;
  sympathetic?: unknown;
  full_moon?: unknown;
  bound_to?: unknown;
}

/** Parse a satchel item's blob to identify crafted witch_items cleanly. */
export function parseWitchItem(item: InventoryItem): ParsedWitchItem | null {
  let b: RawWitchBlob = {};
  if (typeof item.blob === 'string' && item.blob.trim()) {
    try {
      const parsed = JSON.parse(item.blob) as unknown;
      if (parsed && typeof parsed === 'object') b = parsed as RawWitchBlob;
    } catch {
      b = {};
    }
  }
  const craft = String(b.craft || (WITCH_ITEM_CRAFTS.has(item.bonus) ? item.bonus : '')).trim();
  if (b.kind !== 'witch_item' && !WITCH_ITEM_CRAFTS.has(craft)) return null;
  return {
    craft,
    placed: !!b.placed,
    inStation: !!b.in_station,
    activeWard: !!b.active_ward,
    sympathetic: !!b.sympathetic,
    fullMoon: !!b.full_moon,
    boundTo: typeof b.bound_to === 'string' ? b.bound_to : '',
  };
}

/** Concise satchel metadata string for a carried witch_item. */
export function witchItemDetail(item: InventoryItem, w: ParsedWitchItem): string {
  const tags: string[] = [];
  if (w.activeWard) tags.push('worn');
  if (w.sympathetic) tags.push('sympathetically bound');
  else if (w.boundTo) tags.push('bound');
  if (w.fullMoon) tags.push('full moon');
  tags.push(`worth ${fmtLSD(item.value)}`);
  return tags.join(' · ');
}

/** Visible label for a room presence row — never leaks unknown names in the dark. */
export function visibleRoomLabel(n: {
  id: string;
  name?: string | null;
  display_name?: string | null;
  unidentified?: boolean;
}): string {
  if (n.unidentified === true || isUnidentified(n.id)) return DARK_FIGURE_LABEL;
  return n.display_name || n.name || 'A stranger';
}

/** Extract an EntryEvent confrontation from either `catch_event` or `caught` (never boolean true). */
export function extractCatchEvent(r: WitchActionResult | null | undefined): EntryEvent | null {
  if (!r) return null;
  if (r.catch_event && typeof r.catch_event === 'object') return r.catch_event;
  if (r.caught && typeof r.caught === 'object') return r.caught;
  return null;
}

/** Build player-facing narration for a completed deliver/place/destroy witch action. */
export function witchDeliverNarration(
  itemName: string,
  craft: string,
  r: WitchActionResult,
  targetLabel: string | null,
  covert: boolean,
): string {
  if (r.narration) return r.narration;
  if (!r.ok) {
    if (r.caught || r.catch_event) return `You are caught trying to slip ${itemName}!`;
    return `You cannot use ${itemName} (${(r.reason ?? 'not just now').replace(/_/g, ' ')}).`;
  }
  if (craft === 'ward_charm') {
    return targetLabel
      ? `You give ${itemName} to ${targetLabel} to keep close against ill fortune.`
      : `You tuck ${itemName} upon your person as a ward.`;
  }
  if (!targetLabel) {
    if (craft === 'herbal_remedy') return `You drink the ${itemName}; its bitter warmth settles in your chest.`;
    if (craft === 'sleep_draught') return `You take a measured sip of ${itemName}; your taut nerves slacken.`;
    if (craft === 'moon_tea') {
      return r.effect === 'ended_early_pregnancy'
        ? `You drink the bitter ${itemName}; a heavy cramp passes and leaves you spent.`
        : `You drink the bitter ${itemName}.`;
    }
    return `You use ${itemName}.`;
  }
  if (covert) {
    if (craft === 'slow_poison') return `Unseen, you slip the ${itemName} into ${targetLabel}'s cup.`;
    if (craft === 'sleep_draught') return `Unseen, you slip the ${itemName} into ${targetLabel}'s cup.`;
    if (craft === 'loose_tongue_cordial') return `Unseen, you slip the ${itemName} into ${targetLabel}'s drink.`;
    return `You slip ${itemName} to ${targetLabel} unseen.`;
  }
  return `You offer ${itemName} to ${targetLabel}.`;
}

export function witchPlaceNarration(itemName: string, spot: string, r: WitchActionResult): string {
  if (r.narration) return r.narration;
  if (!r.ok) return `You cannot place ${itemName} here (${(r.reason ?? 'not just now').replace(/_/g, ' ')}).`;
  const where = spot === 'bedside' ? 'beside the bed' : 'upon the floor';
  return r.seen
    ? `You tuck ${itemName} ${where}, though watchful eyes caught your hand.`
    : `You set ${itemName} ${where}.`;
}

export function witchDestroyNarration(itemName: string, r: WitchActionResult): string {
  if (r.narration) return r.narration;
  if (!r.ok) return `You cannot destroy ${itemName} (${(r.reason ?? 'it resists your hand').replace(/_/g, ' ')}).`;
  return `You destroy ${itemName}.${r.hex_cleared ? ' The hex lifts at once.' : ''}`;
}
