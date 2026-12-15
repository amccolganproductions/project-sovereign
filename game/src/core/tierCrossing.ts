/**
 * THROUGH A BUILDING'S DOOR, EITHER WAY - the ONE tier-switching crossing (on-foot P1.3,
 * swarm S6.2 / S6.6 / S1.5, review R12).
 *
 * The keep's glowing threshold (stepOutside), Backspace and the breadcrumb (surfaceToTown, and
 * standInTown for a castle the town draws) and the street's Enter (enterBuilding) each crossed
 * their own way: only the first settled the walk meter and stood the lord at the building's
 * door; Backspace dropped the travel's events and left him at the town gate; none of them read
 * `parley_kept`, and SceneManager shut the box behind the server's back. Room to room inside a
 * building already did it right (InteriorTier's walk: the threshold beat, or "You part ways
 * mid-word"); a tier's door now does the same, through here.
 *
 * Order, as stepOutside had it: the last metres billed under the OLD ground's ref (settle),
 * the travel (through the sally port when a siege makes it one: null = he stays), the talk
 * handed off, the lord's pose in the new ground's metres, the HUD and the clock told, and the
 * switch - carrying the talk when the travel kept it.
 *
 * Not through here: a walk on his own feet (/api/player/travel: the sally port's postern, the
 * planner's "Simply travel there", the HUD's and the county map's travel - afterFootTravel below,
 * the same hand-off of the talk) and a wild host's own open
 * ground (stepIntoWild walks room to room inside one scene, so the room walk's own hand-off
 * runs). Out of a wild place onto its point or the county map (InteriorTier.leaveWild) is
 * through here since on-foot P1.4c: its lead and company carried as out into a town.
 */
import type { BackendAPI, PlayerTravelResult } from '../net/BackendAPI';
import type { UIOverlay } from '../ui/UIOverlay';
import { gotoNav } from '../ui/HUDBar';
import { landWhereHeld, withSally } from '../ui/sally';
import { closeActiveParley } from './parley';
import { announceTimeAdvance } from './timeBus';
import type { TierContext, TierName, TierParams, TierTransition } from './SceneManager';

export type Travelled = Awaited<ReturnType<BackendAPI['travel']>>;

/**
 * The talk at the door, after the travel answered: its events shown, and the open talk either
 * walks on (true: the switch carries it) or ends here - the farewell in the transcript, the
 * close the server already made (travel's move hook ended it).
 */
export function handOffTalk(ui: Pick<UIOverlay, 'pushEvent' | 'dialogue'>,
                            t: Pick<Travelled, 'events' | 'parley_kept'>): boolean {
  for (const line of t.events ?? []) ui.pushEvent(line);
  if (!ui.dialogue.isOpen || !ui.dialogue.inParley) return false;
  if (t.parley_kept && !ui.dialogue.isEnded) {
    // The same words the keep's own doorways write (InteriorTier's room walk).
    ui.dialogue.addNarration('*You walk on together, the talk unbroken.*');
    return true;
  }
  if (!ui.dialogue.isEnded) {
    // The farewell lands IN the transcript before the box is torn down.
    ui.dialogue.addNarration('*You part ways mid-word; the conversation ends.*');
    ui.pushEvent('(You part ways mid-word; the conversation ends.)');
  }
  if (!closeActiveParley({ serverKnows: true })) ui.dialogue.close();
  return false;
}

export interface Crossing {
  /** The move itself (api.travel), sent with the sally port's yes when asked. */
  travel(sallyConfirm: boolean): Promise<Travelled>;
  /** The place he goes to, for the sally card. */
  toName?: string | null;
  /** Bill the last metres under the ground he leaves (WalkMeter.settle). */
  settle?(): Promise<void>;
  /** Where he stands on the far side, in its metres (ref: its node). */
  pose?: { x: number; z: number; ref: string } | null;
  to: TierName;
  params: TierParams | ((t: Travelled) => TierParams);
  transition?: TierTransition;
  /** After the travel, before the switch (the street learns the place he entered). */
  onTravelled?(t: Travelled): void;
  /** False when the far tier holds no talk (the county map, the overworld: on-foot P1.4c): a talk
   *  the travel KEPT is left for the switch to close, the server told (SceneManager R4), its
   *  events said - never "you walk on together" over a box about to shut. Default true. */
  talks?: boolean;
}

/**
 * Cross into another tier. Resolves true once switched, null when the siege kept him in (its
 * line already said). A refusal of the move itself (a barred door's 423, a journey's 409)
 * is THROWN for the caller, which knows that door.
 */
export async function crossToTier(ctx: TierContext, c: Crossing): Promise<true | null> {
  await c.settle?.();
  const t = await withSally((confirm) => c.travel(confirm), {
    toName: c.toName || null, say: (m) => ctx.ui.pushEvent(`(${m})`), land: () => landWhereHeld(ctx.api) });
  if (!t) return null;
  // THE PARTING BLOW KILLED HIM (w2+3 review carbon-C05): out of a fight through a door, the fight's
  // abandon struck as he went, and the Player is his heir now (main's room travel: `player_died`, no
  // move made). Nothing of the crossing is his heir's - no pose at the door, no switch: the talk
  // ends with him (the server knows), and the HUD's read takes the screen into the succession.
  if ((t as { player_died?: boolean }).player_died) {
    if (!closeActiveParley({ serverKnows: true }) && ctx.ui.dialogue.isOpen) ctx.ui.dialogue.close();
    void ctx.ui.fight.sync();
    void ctx.ui.hud.refresh();
    return null;
  }
  c.onTravelled?.(t);
  // He is there: a walk the talk agreed to this place is over (core/parley's walkingTo; w1
  // review U12 - stepping out never said so, and a later [Go together] back was swallowed).
  if (t.room_id) window.dispatchEvent(new CustomEvent('sovereign:room-entered', { detail: { room_id: t.room_id } }));
  // (a talk the travel ended is closed here either way, the server knowing it: handOffTalk)
  let keepParley = false;
  if (c.talks === false && t.parley_kept) for (const line of t.events ?? []) ctx.ui.pushEvent(line);
  else keepParley = handOffTalk(ctx.ui, t);
  // The door stands in the far scene's coordinates — name it, so the new tier restores him
  // at the door and not at its gate.
  if (c.pose) await ctx.api.setPose(c.pose.x, c.pose.z, undefined, 0, c.pose.ref).catch(() => undefined);
  window.dispatchEvent(new Event('sovereign:moved'));
  announceTimeAdvance();
  const params = typeof c.params === 'function' ? c.params(t) : c.params;
  await ctx.goto(c.to, keepParley ? { ...params, keepParley: true } : params, c.transition);
  return true;
}

/**
 * AFTER A WALK ON HIS OWN FEET (on-foot P3.8, G#13): THE post-walk handler for /api/player/travel,
 * whoever asked for it (the postern, the planner's "Simply travel there", the HUD, the county
 * map). Each did its own half: the events dropped, the clock told or not, `parley_kept` never
 * read - so a talk the server carried shut behind its back at the next switch - and the planner
 * always went to the settlement tier, whatever the place (an inn, a keep). Here: the events said,
 * the clock and the HUD told, the talk handed off as at a door (handOffTalk), then - unless the
 * caller stays where it is (`navigate: false`, the county map's walk) - the new place's own scene,
 * the talk carried into it when the walk kept it. The callers hold no TierContext (R-W3 #13):
 * `say` is their event line; the box is `ui`'s, else the app's own (window.__sovereign.dialogue).
 * True when the talk walked on.
 */
export function afterFootTravel(r: PlayerTravelResult,
                                opts: { say: (t: string) => void; ui?: UIOverlay; navigate?: boolean }): boolean {
  for (const line of r.events ?? []) opts.say(line);
  announceTimeAdvance({ date: r.date, time: r.time });
  window.dispatchEvent(new Event('sovereign:moved'));
  const dialogue = opts.ui?.dialogue
    ?? (window.__sovereign?.dialogue?.() as UIOverlay['dialogue'] | null | undefined) ?? null;
  let keepParley = false;
  // A walk that lands on a scene that holds no talk (the county map, the overworld: the nav names
  // no interior, point or town) never says "you walk on together" first: the talk is closed
  // properly here, the server told (it had kept it for a scene that talks).
  const nav = r.arrived?.nav;
  const talks = opts.navigate === false || !r.arrived
    || !!(nav && (nav.interior || nav.poi || nav.settlement || nav.fort));
  if (r.parley_kept && !talks) closeActiveParley();
  else if (dialogue) keepParley = handOffTalk({ pushEvent: opts.say, dialogue }, { events: [], parley_kept: r.parley_kept });
  // (no box to hand off: a talk the walk ended is still closed here, the server knowing it)
  else if (!r.parley_kept) closeActiveParley({ serverKnows: true });
  if (opts.navigate !== false && r.arrived) gotoNav(r.arrived.nav, { focusPlayer: true, keepParley });
  return keepParley;
}

/**
 * A DEPARTURE THAT ENDED THE TALK (on-foot P3.8, G#9): set out, ride on, take ship. The server tore
 * the scene down BEFORE the party moved (P3.7, db/departure: the talk closed there, Law 7's
 * releases with it) and says so in `parley_closed`; the box is closed here, before any switch,
 * the server knowing it - never a second /api/parley/leave on a party already on the road. A box
 * that is no parley (the halt's evening choices) shuts as it did.
 */
export function departScene(r: { parley_closed?: boolean } | null | undefined,
                            opts?: { ui?: Pick<UIOverlay, 'dialogue'> }): void {
  if (r?.parley_closed) closeActiveParley({ serverKnows: true });
  const d = opts?.ui?.dialogue;
  if (d?.isOpen && !d.inParley) d.close();
}
