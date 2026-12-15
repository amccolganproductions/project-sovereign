/**
 * KEYS IN A TALK (inn & arrival W2c, user 2026-11-12: "given to someone ...
 * demanded back"). Their chips moved twice: off the pen into the Matters drawer
 * (bug inbox 2026-11-15, the user: "I don't want this as a permanent option"), and
 * then off the parley altogether (crime-flow G, PLAN §8 D6, the user 12-01: "the
 * matters chips need moving, but I was also thinking about ... 'give key'"): they
 * are an order on the PERSON now - the dossier's Orders section and the Action
 * wheel's "Orders…", both read from personOrders.ts:
 *
 *   "Give a key…"  → one choice per key on his ring → POST /api/keys/give
 *     (immediate: a key handed over is handed over; to a non-servant it is a gift)
 *   "Ask for the key to X back" for each key to HIS doors the soul carries (GET
 *     /api/keys/held) → POST /api/keys/demand: a servant hands it over at once;
 *     anyone else is asked, and her answer is her own, in the talk (the server hands
 *     back a parley token, armed over the pen) - so out of a talk it is not offered.
 *
 * The talk no longer polls the ring for a group of its own; the tiers still call this
 * at their start, and it stays the door should a talk-side view of the keys return.
 */
import type { BackendAPI } from '../net/BackendAPI';
import type { UIOverlay } from './UIOverlay';

export function startKeyChips(_api: BackendAPI, _ui: UIOverlay): void {
  /* crime-flow G: nothing to poll - the keys are the person's orders (personOrders.ts) */
}
