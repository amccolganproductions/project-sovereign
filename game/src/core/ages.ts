/**
 * The one age the CLIENT has to know about.
 *
 * MIRROR: `backend/db/ages.py` INFANT_AGE. Below it a soul is a babe in
 * arms — no traits, no regard, no figure of their own, a cradle instead.
 * The server is the authority and every payload that can carry the verdict
 * carries it as a FLAG (`RoomPayload.infants`, `DossierPayload.infant`);
 * read the flag wherever there is one. This constant exists only for the
 * places where the client holds a bare age and nothing else, so that the
 * number lives in exactly one file on this side of the wire.
 */
export const INFANT_AGE = 2;

/** True for a babe in arms. An unknown age is never one — the same rule
 *  db/ages.py::is_infant keeps (an unknown age must not silence a soul). */
export function isInfantAge(age: number | null | undefined): boolean {
  return typeof age === 'number' && age < INFANT_AGE;
}
