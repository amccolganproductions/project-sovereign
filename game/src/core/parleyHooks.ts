/**
 * A TIER'S HAND IN A TALK - the ONE ParleyHooks factory (on-foot P1.3; swarm S2.2).
 *
 * core/parley owns the conversation; a tier lends it bodies. The keep passed every hook, the
 * street a stripped literal of its own (playerName 'You', a cidByName that knew only the first
 * partner, no nameOf, no walkingHoldCids...) and a front-door knock a third. Now each tier hands
 * this factory a small adapter - its anchors, its live (masked) rows, the lord's own block -
 * and its STAGING, and the rules that are not staging live here once:
 *
 *   playerName      the lord's name as the tier knows it, else "You";
 *   nameOf          a bystander outside the talk, by the tier's LIVE (masked) rows - never a
 *                   cache that outlives the room and names a dark-room shape (fix round, L4102);
 *   walkingHoldCids the souls on his arm or hand right now (presenceFeed.walkingHoldCidsOf);
 *   inParley        the SERVER already staged this talk (a scene join, an approach, a knock):
 *                   no greeting line, and openParley must not close the parley it picks up;
 *   noGreeting      a talk that opens ON a deed (V9: the right-click Feed): the deed opens it.
 *
 * STAGING IS PASS-THROUGH (review R3): onPoseEngaged / onPoseBroken / onContact / onVerdict and
 * the rest are the tier's own callbacks, unchanged - the keep's body staging stays in
 * InteriorTier (a parallel epic is rewriting it). Its property DESCRIPTORS are copied, so a
 * getter (the keep's standingChips, read at each use) stays a getter. A staging key overrides
 * the factory's rule of the same name (the door-talk knock floats its words: null anchors).
 */
import type { Vector3 } from '@babylonjs/core';
import type { ParleyHooks } from './parley';
import { walkingHoldCidsOf, type PresencePlayer, type PresenceRow } from './presenceFeed';

export interface ParleyTier {
  /** The lord's name as this tier knows it; nullish = "You". */
  playerName(): string | null | undefined;
  playerAnchor(): Vector3 | null;
  npcAnchor(cid: string): (() => Vector3 | null) | null;
  cidByName(name: string): string | null;
  /** The tier's live rows (the room's roster, the street's life), masked as the lord knows them. */
  rows(): readonly PresenceRow[] | null | undefined;
  /** The lord's own block (pose_with: his hand partners). */
  player(): PresencePlayer | null | undefined;
}

export type TierStaging = Partial<ParleyHooks> & Pick<ParleyHooks, 'onEnded'>;

export interface ParleyOpenOpts {
  inParley?: boolean;
  noGreeting?: boolean;
}

export function createParleyHooks(t: ParleyTier, opts: ParleyOpenOpts, staging: TierStaging): ParleyHooks {
  const hooks: ParleyHooks = {
    playerName: () => t.playerName() || 'You',
    playerAnchor: () => t.playerAnchor(),
    npcAnchor: (cid) => t.npcAnchor(cid),
    cidByName: (name) => t.cidByName(name),
    // a bystander outside the talk, by the roster's (masked) name: never "someone" for a known face.
    // The LIVE roster, never a name cache: that cache outlives the room and is not updated for a
    // shape, so it would name a dark-room figure (or a soul not here) from a lit room (fix round, L4102).
    // (an unmet soul by what he sees of her: the street's rows send her descriptor apart)
    nameOf: (cid) => {
      const r = t.rows()?.find((n) => n.id === cid);
      return r?.name ?? r?.descriptor ?? null;
    },
    // the LIVE holds (steerHoldLock's own candidates), not holdLocks: a hand held
    // while he stands still is not locked until a walk begins (review Neon rev2)
    walkingHoldCids: () => walkingHoldCidsOf(t.rows() ?? [], t.player()),
    onEnded: () => undefined,
    // `inParley` means the SERVER already staged this conversation (a
    // scene join, a solo scene that turned, an approach): no greeting
    // line, and openParley must not close the parley it is picking up.
    ...(opts.inParley ? { greeting: false as const, continuesScene: true } : {}),
    // A talk that opens ON a deed (V9: the right-click Feed) offers no
    // greeting — the deed is the opening.
    ...(opts.noGreeting ? { greeting: false as const } : {}),
  };
  return Object.defineProperties(hooks, Object.getOwnPropertyDescriptors(staging));
}
