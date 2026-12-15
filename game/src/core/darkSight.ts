/**
 * WHO THE PLAYER CANNOT MAKE OUT IN THE DARK (the room lighting epic).
 *
 * The server decides it: when the player's room reads `dark` or `pitch`,
 * every soul in it arrives on the roster as a silhouette
 * (`RoomNpc.silhouette`), already masked. This module is only the client's
 * shared memory of that answer, so the surfaces that are NOT fed the roster
 * directly — the parley rail, the speech bubbles, the dossier doors, the
 * drama verbs — can ask the same question and give the same refusal. The
 * interior tier writes it on every roster and clears it when it leaves;
 * nothing else writes the roster sets. (The soul behind a door — a talk
 * through the wood — is held apart: setDoorPartner, written from the
 * door-parley state that rides every reply of such a talk.)
 *
 * TWO SETS since the doors epic WP4 (identity by voice, the user
 * 2026-09-28): "you don't know who it is until they say something, then you
 * either recognise their voice and can open their dossier as normal. But
 * things like appearance and clothing remain foggy."
 *   - SILHOUETTE (sight): he cannot SEE this soul — the face, the portrait,
 *     the dress, the posture, the bearing and which shape is which. 3D
 *     picking, portraits and posture read this.
 *   - UNIDENTIFIED (identity): he does not know WHO this is — the name, the
 *     role and the dossier. Every name label reads this. A soul is
 *     unidentified only while she is also a silhouette; once her name is
 *     heard, or her voice is one he knows, she is named but still unseen.
 */

/** The label the server gives a shape in the dark. Mirrors backend
 *  main.DARK_FIGURE_LABEL. */
export const DARK_FIGURE_LABEL = 'A figure in the dark';

/** The in-room refusal where a dossier would open (right-click, rail card).
 *  Mirrors backend main.TOO_DARK_TO_MAKE_OUT. */
export const TOO_DARK_TO_MAKE_OUT = 'Too dark to make them out';

const shapes = new Set<string>();
const unknowns = new Set<string>();

/** THE SOUL BEHIND THE DOOR (doors review 2026-09-28). A talk through a door
 *  has its partner in the NEXT room, so the roster sets above (the player's
 *  own room, replaced wholesale on every roster) never hold her — and the
 *  rail card that masked her name opened her true page. Her masks ride the
 *  door-parley payload (`silhouette`, `unidentified`) and live here, beside
 *  the roster sets, untouched by a roster refresh, until the door talk ends
 *  (setDoorPartner(null)). */
let doorPartner: { cid: string; silhouette: boolean; unidentified: boolean } | null = null;

/** Hold (or, with null, drop) the door partner's masks — from every reply
 *  that carries a door-parley state, and cleared when the talk ends. */
export function setDoorPartner(
  dp: { cid: string; silhouette?: boolean; unidentified?: boolean } | null | undefined,
): void {
  doorPartner = dp && dp.cid
    ? { cid: dp.cid, silhouette: dp.silhouette === true, unidentified: dp.unidentified === true }
    : null;
}

/** Is this soul the partner of a talk across a DOOR right now? The wood
 *  between them refuses every contact offer (chip audit 2026-10-12). */
export function isDoorPartner(cid: string | null | undefined): boolean {
  return !!cid && !!doorPartner && doorPartner.cid === cid;
}

/** A fresh room roster names these souls as present: if the door partner is
 *  among them she is in the player's own room now (he stepped in, or she
 *  came out), and the roster's own flags answer for her from here on. */
export function rosterPresent(cids: Iterable<string>): void {
  if (!doorPartner) return;
  for (const c of cids) {
    if (c === doorPartner.cid) {
      doorPartner = null;
      return;
    }
  }
}

/** Replace the SIGHT set from a fresh roster (the interior tier's job alone). */
export function setSilhouettes(cids: Iterable<string>): void {
  shapes.clear();
  for (const c of cids) shapes.add(c);
}

/** Can the player NOT see this soul right now (dark room, or unseen)? */
export function isSilhouette(cid: string | null | undefined): boolean {
  if (!cid) return false;
  if (doorPartner && doorPartner.cid === cid && doorPartner.silhouette) return true;
  return shapes.has(cid);
}

/** Replace the IDENTITY set from a fresh roster (the interior tier's job
 *  alone). */
export function setUnidentified(cids: Iterable<string>): void {
  unknowns.clear();
  for (const c of cids) unknowns.add(c);
}

/** Does the player not know WHO this soul is right now? Names and the
 *  dossier read this; a soul he has identified by voice or name is named
 *  though still a silhouette. */
export function isUnidentified(cid: string | null | undefined): boolean {
  if (!cid) return false;
  if (doorPartner && doorPartner.cid === cid && doorPartner.unidentified) return true;
  return unknowns.has(cid);
}
