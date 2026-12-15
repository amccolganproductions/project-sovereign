/**
 * WALKING IS A CHIP IN A TALK — the ONE gate for every tier (walk-together, user 2026-10-11;
 * moved out of InteriorTier's armWalk, on-foot P1.4b; swarm S1.3 / S5.3).
 *
 * While a parley is open every movement INPUT of the lord (the keep's Move here, Walk through,
 * the stairs, Step outside; the street's Walk here, Walk over, Walk to the door, Enter) ARMS a
 * Walk chip instead of moving him; it rides his next line like every deed and the turn's
 * verdict (`walk_self` / `walk_together`) is what finally walks him — the tier's own perform
 * (the keep's performLordWalk, the street's performStreetWalk). The click-time
 * `followMode.stop('own course')` moved with it: arming a chip must not break a live lead or
 * tail - only the walk itself does. No talk open: instant, unchanged (the tier's own path).
 * Outdoors the inputs walked him off at once mid-talk, and [Go together] moved nobody.
 *
 * WHAT HE WALKED THERE FOR (on-foot P3.10, R-W3 #14; G#31): an arm may carry `then`, run ONCE
 * when the armed walk lands at its point (a stall's counter opening as he reaches it). It is
 * dropped if the chip is set down unsent, the box closes before the verdict, the verdict walks
 * him somewhere else, a newer chip is armed, or he sets another course on the way (the tier's
 * perform resolves false). Only a perform that answers with a promise can land one.
 */
import { walkToken } from '../ui/folioDeeds';
import type { ComposedToken, WalkPoint, WalkSelf, WalkTogether } from '../net/BackendAPI';
import type { UIOverlay } from '../ui/UIOverlay';

export interface WalkGate {
  /** Arm the Walk chip for a movement input made in a talk (the caller has checked inParley). */
  arm(placeId: string, placeName: string, label: string, point: WalkPoint, then?: () => void): void;
  onWalkSelf(w: WalkSelf): void;
  onWalkTogether(w: WalkTogether): void;
  /** A turn answered the sent chip with no walk and no walk offer still pending (her decline,
   *  an offer lapsed or withdrawn, an impossible walk): the armed walk's `then` is dropped, so a
   *  later walk to the same place in this talk never opens the stall he walked for before
   *  (w3 review carbon-C16). A chip still armed and unsent keeps its `then`. */
  clearPending(): void;
}

/** Two points the same spot (a verdict's echo of the chip's point). A walk that names no spot is
 *  not the armed one's (the folio's Walk to... chip, her own proposal taken: the place's middle,
 *  never the stall he once walked for - w2+3 review carbon-C16; the server's walk_self echoes the
 *  chip's own point, and every armed walk carries one). */
const samePoint = (a: WalkPoint | null | undefined, b: WalkPoint | null | undefined): boolean =>
  !!a && !!b && Math.hypot(a.x - b.x, a.z - b.z) <= 0.5;

export function createWalkGate(
  ui: UIOverlay, perform: (w: WalkSelf) => void | Promise<boolean>,
): WalkGate {
  // The spot the lord's own walk chip named: an ACCEPTED walk together
  // (walk_together carries only the place) goes where he clicked, not the
  // place's middle. Her own proposal names no spot.
  let lastArmedWalk: { place_id: string; point: WalkPoint } | null = null;
  // (P3.10) the armed walk's `then`, with the chip it rode and the box it was armed in.
  let landing: { place_id: string; point: WalkPoint; then: () => void; tok: ComposedToken; closes: number } | null = null;
  /** The verdict walks him: `then` rides along only if it is the armed walk's own, sent in this box. */
  const walk = (w: WalkSelf): void => {
    const l = landing;
    landing = null;
    const mine = !!l && ui.dialogue.wasSent(l.tok) && ui.dialogue.closeCount === l.closes
      && w.place_id === l.place_id && samePoint(w.point, l.point);
    const r = perform(w);
    if (mine && l && r) void r.then((ok) => { if (ok) l.then(); });
  };
  return {
    arm(placeId, placeName, label, point, then) {
      lastArmedWalk = { place_id: placeId, point };
      const tok = { ...walkToken(placeId, placeName, point), label };
      landing = then ? { place_id: placeId, point, then, tok, closes: ui.dialogue.closeCount } : null;
      ui.dialogue.armToken(tok);
    },
    clearPending() {
      if (landing && ui.dialogue.wasSent(landing.tok)) landing = null;
    },
    onWalkSelf: (w) => walk(w),
    onWalkTogether: (w) => {
      const mine = lastArmedWalk && lastArmedWalk.place_id === w.place_id
        ? lastArmedWalk.point : null;
      lastArmedWalk = null;
      walk({ place_id: w.place_id, point: mine });
    },
  };
}
