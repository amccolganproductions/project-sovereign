/**
 * Follow mode (travel epic M4): the player falls in behind another soul and
 * trails them across rooms and streets. One global target — the tiers do the
 * walking; this module only holds WHO is being followed and breaks the tail
 * on the seams every tier shares (a journey begins, the scene changes).
 * Everything else — a parley opening, losing sight of the mark, the player
 * setting their own course — is broken by the tier that noticed it.
 */
export interface FollowTarget {
  cid: string;
  name: string;
  /**
   * Where the mark is HEADED, when the server has told us ([go to X] armed a
   * lead). Line of sight alone is too thin a thread to hang a walk on: the
   * leader steps one room per game-minute and a single parley reply can spend
   * three of them, so she is routinely two doors off — out of
   * `adjacent_presence` — by the time the client next reads the room, and the
   * tail broke with "you lose sight of her" through no fault of anyone's.
   * Knowing the destination means the trail can walk ON instead.
   */
  dest?: { room_id: string; room_name: string } | null;
  /** A SHADOW: walked after by the lord's own choice (the street's "Follow them"), no lead
   *  behind it - the server's `leading_you` never ends it (sim/ledWalk.followAfterPresence). */
  shadow?: boolean;
}

let current: FollowTarget | null = null;
/** The follow walks through the very door the next tier switch is (on-foot P1.4b). */
let carried: FollowTarget | null = null;

const announce = (reason?: string): void => {
  window.dispatchEvent(
    new CustomEvent('sovereign:follow', { detail: { target: current, reason } }),
  );
};

export const followMode = {
  get target(): FollowTarget | null {
    return current;
  },
  start(target: FollowTarget): void {
    current = target;
    announce();
  },
  /** End the tail (no-op when idle). Returns the name that was followed. */
  stop(reason?: string): string | null {
    if (!current) return null;
    const name = current.name;
    current = null;
    carried = null;
    announce(reason);
    return name;
  },
  /** The lord crosses a building's door BEHIND his mark (a lead's threshold, a shadow's
   *  door): the next tier switch keeps this follow. Any other switch still ends it. */
  carryThroughDoor(): void {
    carried = current;
  },
  /** The crossing failed or never came (a refused door, a siege's no): the next tier switch
   *  is no longer the follow's own (w1 review U7: a stale carry kept a follow alive across an
   *  unrelated switch). */
  clearCarry(): void {
    carried = null;
  },
};

// A follow never survives leaving the scene it began in, nor the road - unless the
// crossing was the follow's own door (carryThroughDoor, on-foot P1.4b; swarm S1.4).
window.addEventListener('sovereign:tier', () => {
  const keep = carried !== null && carried === current;
  carried = null;
  if (!keep) followMode.stop('elsewhere');
});
window.addEventListener('sovereign:journey', () => followMode.stop('journey'));
