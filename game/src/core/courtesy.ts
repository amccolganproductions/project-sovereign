/**
 * Courtesy — seated inferiors rise when a superior comes into the room.
 *
 * Real manners, and the best beat available for nothing: the rank ladder is
 * already on every roster entry (`station`, from outfit_store.station_kind,
 * dyeing the cloak), the client already knows when the player has just walked
 * in, and after the pose rig it already knows who is sitting down.
 *
 * WHY THIS IS CLIENT-SIDE. Rising is a reaction with sub-second latency and
 * this world ticks per world-MINUTE. Fired from a server tick it would either
 * strobe the whole room on one frame — a mechanism, a stadium wave — or arrive
 * a full minute after the door opened. It has no consequences to persist: no
 * memory, no event, no clock. It is a thing bodies do while you watch.
 *
 * THE RULE IS A GAP OF TWO, not "anyone above me". A steward does not bob up
 * for a knight. A scullion rises for the countess. That single threshold is
 * the whole anti-spam design — it cuts the event rate by roughly four fifths
 * and leaves the beat for the moments that deserve it.
 *
 * And they must SIT BACK DOWN, without giving up the seat. That is the half
 * everyone forgets, and the half that makes it read as manners rather than as
 * a bug; releasing the claim instead would re-seat them somewhere else and
 * build a shuffling machine.
 *
 * Fails CLOSED. An unreadable rank means nobody rises: a room where no rank is
 * legible is a room where nothing happens, which is correct and invisible.
 * Failing open would give a yard full of yo-yos reacting to strangers. It also
 * means a DISGUISED lord — who arrives wearing a commoner's station — gets no
 * rise at all, which is the first time the sneak system pays off visually.
 */

/** The ladder, from the same words that dye the cloaks (render/station.ts). */
const RANK: Record<string, number> = {
  servant: 1,
  commoner: 2,
  merchant: 2,
  clergy: 3,
  officer: 3,
  martial: 3,
  noble: 4,
  ruler: 5,
};

/** A gap of two. One step is colleagues; two is a superior. */
export const COURTESY_GAP = 2;

/** No more than this many rise at once — twenty is a stadium wave, not a court. */
export const COURTESY_CAP = 8;

/** World minutes before a risen soul settles back onto their seat. */
export const COURTESY_HOLD_MS = 4500;

/** How long before the same soul will rise for the same superior again. */
export const COURTESY_COOLDOWN_MS = 90_000;

export function rankOf(station: string | null | undefined): number {
  if (!station) return 0; // unreadable — fails closed
  return RANK[station.toLowerCase()] ?? 0;
}

export interface CourtesyCandidate {
  cid: string;
  /** Their station word, straight off the roster entry. */
  station: string | null | undefined;
  /** Are they actually seated? Only a seated body has anywhere to rise from. */
  seated: boolean;
  /** Distance from the superior, for the nearest-first cap. */
  distance: number;
  /** Exclusions, each for its own reason (see shouldRise). */
  inParley: boolean;
  abed: boolean;
  working: boolean;
  /** Regard for the superior, -100..100, or null if unknown. A rival rises
   *  last and slowest — character you feel without being told. */
  opinion?: number | null;
}

/**
 * Does this one soul rise? Pure, so the rule can be reasoned about and tested
 * without a room around it.
 */
export function shouldRise(c: CourtesyCandidate, superiorRank: number): boolean {
  if (superiorRank <= 0) return false;      // unreadable superior: nobody moves
  if (!c.seated) return false;              // nothing to rise from
  if (c.inParley) return false;             // mid-conversation, they are busy
  if (c.abed) return false;                 // a sleeper does not rise for the king
  if (c.working) return false;              // hands full at a task
  const mine = rankOf(c.station);
  if (mine <= 0) return false;              // unreadable: fails closed
  return superiorRank - mine >= COURTESY_GAP;
}

/**
 * Who rises, in the order they rise, with each one's delay in milliseconds.
 *
 * Staggered rather than simultaneous: a room that stands as one body reads as
 * a mechanism. The delay is seeded from the cid so the same soul is always the
 * same beat behind, and a soul who dislikes the superior is last and slowest.
 */
export function courtesyRises(
  candidates: CourtesyCandidate[],
  superiorRank: number,
  now: number,
  lastRise: Map<string, number>,
): Array<{ cid: string; delayMs: number }> {
  const eligible = candidates
    .filter((c) => shouldRise(c, superiorRank))
    .filter((c) => now - (lastRise.get(c.cid) ?? -Infinity) > COURTESY_COOLDOWN_MS)
    .sort((a, b) => a.distance - b.distance)
    .slice(0, COURTESY_CAP);

  return eligible.map((c) => {
    // 120..600 ms, seeded from the cid so it is stable per soul.
    let h = 0;
    for (let i = 0; i < c.cid.length; i++) h = (h * 31 + c.cid.charCodeAt(i)) | 0;
    let delay = 120 + (Math.abs(h) % 480);
    // Grudging: a soul whose regard for you is sour rises last, and slowly.
    if (typeof c.opinion === 'number' && c.opinion < -20) delay += 350;
    return { cid: c.cid, delayMs: delay };
  });
}
