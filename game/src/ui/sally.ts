
/**
 * THE SALLY PORT (PLAN_SALLY S3a) - the one client door for a besieged lord leaving his walls.
 *
 * Every travel door on the server answers a sally the same way: a 423 {reason: 'sally_confirm', sally: {band,
 * line, fort_name, out_to}} asks first (nothing rolled, nothing moved), the same request re-sent with
 * sally_confirm: true makes the one roll, and a 200 carrying {caught: {line, captive}} is the watch's answer.
 * The other siege 423s (besieged, besieged_in, captive, sally_tried, scene_open, no_cart, in_fight) are plain refusals
 * with the server's own line. `withSally` wraps any such request; S3b's doors (CountyTier, SettlementTier,
 * JourneyBar, room travel) reuse it as they are.
 *
 * The odds never leave the server as a number: the band's line IS the feeling, and the card shows it as given.
 * The card is the rest-pop leaf (RestPopup's look), mounted in #ui so the UI scale zooms it; a true modal
 * question, it stands above the float band and the record veils (theme.css .sally-pop).
 */
import type { BackendAPI } from '../net/BackendAPI';

/** `out_to_name` (S3b): the back way's place, named - the card's "for <name>" when the caller cannot say. */
export interface SallyView { band: string; line: string; fort_name: string; out_to: string | null; out_to_name?: string }
export interface SallyCaught { line: string; captive: boolean }
export interface SiegeRefusal { reason: string; message: string; sally?: SallyView; afoot_replan?: boolean }

// Every siege 423 the server raises (travel_api's door, walk_door, plan and set_out; player_api.simple_trip).
// 'besieged' is walk_refused's barred gate (a castle-stage walk into a town the enemy holds: the TAKEN line). A
// non-siege 423 (a barred front door's {kind, can_knock}, not_at_seat) names none of these: its own handler.
const SIEGE_REASONS = new Set(['sally_confirm', 'besieged', 'besieged_in', 'captive', 'sally_tried', 'scene_open',
  'no_cart', 'in_fight']);

/** A siege 423 from any travel door, else null (the caller's own error path). */
export function siegeRefusal(err: unknown): SiegeRefusal | null {
  const e = err as { status?: number; detail?: unknown } | null;
  const d = e?.detail as SiegeRefusal | null | undefined;
  if (e?.status !== 423 || !d || typeof d !== 'object' || !SIEGE_REASONS.has(d.reason)) return null;
  return d;
}

let card: HTMLElement | null = null;
let settle: ((v: boolean) => void) | null = null;

function el(tag: string, cls: string, text?: string): HTMLElement {
  const n = document.createElement(tag);
  n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function close(v: boolean): void {
  if (card) card.style.display = 'none';
  const s = settle;
  settle = null;
  s?.(v);
}

/** Draw the card: a title, the lines, and the buttons ([label, answer, primary]). */
function showCard(title: string, lines: [string, string][], buttons: [string, boolean, boolean][]): Promise<boolean> {
  if (!card) {
    const root = el('div', 'rest-pop sally-pop');
    root.setAttribute('role', 'dialog');
    (document.getElementById('ui') ?? document.body).appendChild(root);
    document.addEventListener('keydown', (e) => {
      // MenuManager and the planner (window capture, before this) stand down while the card asks.
      if (e.key === 'Escape' && settle) {
        e.stopImmediatePropagation();
        e.preventDefault();
        close(false);
      }
    }, { capture: true });
    card = root;
  }
  close(false); // a card already standing is answered "no"
  const root = card;
  root.replaceChildren(el('div', 'rp-title', title));
  for (const [cls, text] of lines) if (text) root.appendChild(el('div', cls, text));
  const opts = el('div', 'rp-opts');
  for (const [label, answer, primary] of buttons) {
    const b = el('button', primary ? 'dlg-chip rp-go' : 'dlg-chip', label) as HTMLButtonElement;
    b.type = 'button';
    b.addEventListener('mousedown', (e) => e.preventDefault()); // Space stays "a minute"
    b.addEventListener('click', () => close(answer));
    opts.appendChild(b);
  }
  root.appendChild(opts);
  root.style.display = '';
  return new Promise((res) => { settle = res; });
}

/** A card is up, waiting on his answer (other Escape handlers stand down). */
export function sallyAsking(): boolean {
  return settle !== null;
}

/** The confirm card. `toName`: where the road goes, when the caller knows; absent -> the back way's own place;
 *  null -> unnamed (the request goes elsewhere than the back way, to a place the caller cannot name). */
export function askSally(r: SiegeRefusal, toName?: string | null): Promise<boolean> {
  const s = r.sally;
  toName = toName === null ? undefined : toName || s?.out_to_name || undefined;
  return showCard(s?.fort_name ? `The sally port of ${s.fort_name}` : 'The sally port', [
    ['rp-body', r.message || s?.line || ''],
    ['sp-where', toName ? `On foot, by the back way, for ${toName}.` : 'On foot, by the back way.'],
    // The replan answer rolls nothing (the ride is only set aside), so it carries no warning of the roll.
    ['sp-cost', r.afoot_replan ? '' : 'If the watch sees you, there is no second try today.'],
  ], [[r.afoot_replan ? 'Set the ride aside, go on foot' : 'Slip out by the sally port', true, true],
    ['Stay within the walls', false, false]]);
}

/** The caught card, and the world told he did not get away (a captive's HUD, the journey gone). */
export async function showCaught(c: SallyCaught, land?: () => unknown): Promise<void> {
  for (const ev of ['sovereign:moved', 'sovereign:pending-trip', 'sovereign:journey']) {
    window.dispatchEvent(new Event(ev));
  }
  const shown = showCard('Seen at the postern', [
    ['rp-body', c.line],
    ['sp-fate', c.captive ? 'You are a captive.' : 'You are still within the walls.'],
  ], [['So be it', true, true]]);
  if (c.captive) await land?.();
  await shown;
}

export interface SallyCtx {
  /** Where the road goes ("for Wexcombe"), for the confirm card (null: unnamed, see askSally). */
  toName?: string | null;
  /** A refusal's line, said the caller's way (the event log, the planner's error). */
  say: (text: string) => void;
  /** After a capture: land the camera where he is now held. */
  land?: () => unknown;
  /** He already said yes for this very request (ASKED ONCE): send with sally_confirm at once, no card. */
  asked?: boolean;
  /** The request went ahead (no siege, or his yes) and he was not seen: the caller's "Setting out…" line, given the
   *  reply - never before the card, never on a refusal, a "no" or a capture. */
  onGo?: (res: unknown) => void;
}

/** After a capture at the sally port: the camera lands where he is now held (his HUD's own place). HUDBar's gotoNav
 *  comes by a late import: HUDBar imports this module, and a static import back made the two a cycle. */
export function landWhereHeld(api: BackendAPI): Promise<void> {
  return Promise.all([api.playerHud(), import('./HUDBar')])
    .then(([h, hud]) => hud.gotoNav(h.location?.nav, { focusPlayer: true }), (err) => {
      console.warn('[sally] landing skipped:', err);
    });
}

/**
 * ASKED ONCE (S3a open point a): his yes at the route planner's confirm is remembered for THAT pending trip (its
 * trip_id), so its set_out - the muster panel's or the HUD chip's - sends sally_confirm without a second card; the
 * server still rolls once, at set_out. One slot, in memory only: a newer confirm overwrites it, any set_out of the
 * trip consumes it (its answer, refusal or roll, ends the yes), and a reload forgets it (the card then asks again).
 */
let sallyYesTrip: string | null = null;
export function rememberSallyYes(tripId: string | null | undefined): void {
  sallyYesTrip = tripId || null;
}
/** Was the yes given for this trip? Consumes it: the set_out about to be sent is the one roll. */
export function takeSallyYes(tripId: string | null | undefined): boolean {
  const yes = !!tripId && tripId === sallyYesTrip;
  if (yes) sallyYesTrip = null;
  return yes;
}

/**
 * Send a travel request through the sally port. `send(confirm)` makes the call (confirm -> sally_confirm: true).
 * -> the reply, or null when the siege stopped it: refused (said), declined at the card, or caught (the card).
 * Any other error is the caller's, re-thrown untouched.
 */
export async function withSally<T>(send: (confirm: boolean) => Promise<T>, ctx: SallyCtx): Promise<T | null> {
  let res: T;
  try {
    res = await send(!!ctx.asked);
  } catch (err) {
    const r = siegeRefusal(err);
    if (!r) throw err;
    if (r.reason !== 'sally_confirm') {
      ctx.say(r.message);
      return null;
    }
    if (!(await askSally(r, ctx.toName))) return null;
    try {
      res = await send(true);
    } catch (err2) {
      const r2 = siegeRefusal(err2);
      if (!r2) throw err2;
      ctx.say(r2.message);
      return null;
    }
  }
  const caught = (res as { caught?: SallyCaught } | null)?.caught;
  if (caught && typeof caught === 'object' && caught.line) {
    await showCaught(caught, ctx.land);
    return null;
  }
  ctx.onGo?.(res);
  return res;
}

/** set_out's mounted-trip answer: the plan was set aside (refunded) to be planned again on foot. */
export function replannedAfoot(r: unknown, say: (t: string) => void, dest?: string): boolean {
  if (!(r as { replan_afoot?: boolean } | null)?.replan_afoot) return false;
  say('(The ride is set aside and the fare given back; no horse goes through the sally port. Plan the road afoot.)');
  window.dispatchEvent(new Event('sovereign:pending-trip'));
  if (dest) window.dispatchEvent(new CustomEvent('sovereign:plan-journey', { detail: { destinationId: dest } }));
  return true;
}
