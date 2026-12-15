/**
 * WHO IS HERE, AND WHO HEARS HIM - the ONE presence emitter (on-foot P1.3; swarm S2.4, S5.6,
 * S5.7, S1.8). Every tier that knows the souls around the lord says so through here:
 *
 *   sovereign:presence  the rows the parley rail, the folio (page orders, vampire tiles, the
 *                       state strip), the case files and the street read - WITH the lord's own
 *                       player block, so the state strip follows his body and never keeps an
 *                       indoor "seated on the throne" out in the street;
 *   sovereign:tails     who keeps to his heels - the HUD's follow pill, from the SAME rows.
 *
 * The keep's room is its earshot (a room hears the room), so the interior passes no earshot
 * set. A town street is not: the server's earshot (backend db/earshot.py, street mode) is
 * HEARD_M from the lord plus the talk's members, and only those are "within earshot" on the
 * rail - never the whole town (S5.6). The rows' `in_earshot` (the presence serializer) is the
 * server's answer at read time; `earshotIds` re-asks it from the live bodies when the lord
 * moves (R7), and the street re-emits only when the set changed.
 *
 * resetPresence: a tier switch forgets the last tier's people and the lord's last posture
 * (SceneManager) - the next tier's own rows put them back.
 */
import type { HeldPair, RoomNpc, RoomPayload, SelfPair, VenueMenuRow } from '../net/BackendAPI';
import { inEarshot, STREET_EARSHOT_M } from './sceneTalk';

/** One soul as a room or a street reports it (the presence serializer's row). */
export type PresenceRow = Partial<Omit<RoomNpc, 'id' | 'name'>> & {
  id: string;
  name?: string | null;
  descriptor?: string;
  /** The server's earshot at read time (db/earshot.py's mode rule). */
  in_earshot?: boolean;
  known_vampire?: boolean;
  /** Open market stall id kept by this soul on `/life`. */
  stall_id?: string | null;
};

/** The lord's own block (GET /api/room `player`, /life `player`). */
export type PresencePlayer = Partial<RoomPayload['player']> & { id?: string };

export interface PresenceFeed {
  npcs: PresenceRow[];
  /** The lord's block; null clears the state strip; undefined leaves it as it stands. */
  player?: PresencePlayer | null;
  venue_menu?: VenueMenuRow[] | null;
  shop?: RoomPayload['shop'] | null;
  /** The indoor room id the lord stands in (null outdoors/overworld). */
  room_id?: string | null;
  /** Who hears him (street mode); absent = every row (room mode). */
  earshot?: ReadonlySet<string> | null;
}

/** Say who is here (and who follows him). */
export function emitPresence(f: PresenceFeed): void {
  // Who keeps to your heels - the HUD wears it as a chip. Every row, heard or not: a
  // follower a step out of earshot still follows.
  window.dispatchEvent(new CustomEvent('sovereign:tails', {
    detail: { tails: f.npcs.filter((n) => n.following_you)
      .map((n) => ({ id: n.id, name: n.name ?? n.descriptor ?? 'A stranger' })) },
  }));
  const heard = f.earshot ? f.npcs.filter((n) => f.earshot?.has(n.id)) : f.npcs;
  const r = f.player;
  const pw: HeldPair | null = r?.pose_with ?? null;
  const detail: Record<string, unknown> = {
    // The house's board: the folio's Raise a toast tile shows only in a
    // venue, and its Drink / Eat ask which item, priced.
    venue_menu: f.venue_menu ?? null,
    // The shop he stands in: the talk's "Show me your wares" with its keeper.
    shop: f.shop ?? null,
    room_id: f.room_id ?? null,
    npcs: heard.map((n) => ({
      id: n.id, name: n.name ?? n.descriptor ?? 'A stranger', met: n.met, named: n.named, mood: n.mood,
      following_you: n.following_you, leading_you: n.leading_you, lead: n.lead,
      silhouette: n.silhouette === true,
      unidentified: n.unidentified === true,
      bearing: n.bearing ?? [],
      posture: n.pose?.kind ?? n.posture ?? null,
      posture_line: n.posture_line ?? null,
      top_role: n.top_role ?? null,
      pose_with: n.pose_with ?? null,
      // bf1107 D-SERV-2 ("I can't dismiss my page?"): the folio's
      // page orders find the lord's page by `serves_you` on this very
      // dispatch (DialoguePanel), and word themselves by his duty state
      // and role (page / handmaid). Left out, the page was never found
      // and every order said "You keep no page here."
      serves_you: n.serves_you === true,
      page_state: n.page_state ?? null,
      role: n.role ?? null,
      // VAMPIRES (R6): the room says the lord KNOWS this soul is one —
      // DialoguePanel's "Offer your throat" reads it.
      known_vampire: n.known_vampire === true,
      stall_id: n.stall_id ?? null })),
  };
  if (r !== undefined) {
    detail.player = r === null ? null : {
      id: r.id,
      // VAMPIRES (R8): the lord's OWN hidden trait, for the bite tile.
      is_vampire: r.is_vampire === true,
      bite_barred_hours: r.bite_barred_hours,
      posture: r.posture ?? r.pose?.kind ?? null,
      line: r.posture_line ?? null,
      // Who he walks WITH, arm and hand both: two or more and his arms
      // are full, mixed holds included (who-moves audit 2026-10-12).
      walking_partners: r.walking_partners ?? [],
      // An older payload carries the pair without names: the rows'
      // own masked names stand in.
      pair: r.pair ?? (pw ? {
        verb: pw.verb,
        partners: pw.partners,
        names: pw.partners.map((c) => f.npcs.find((n) => n.id === c)?.name ?? 'someone'),
      } as SelfPair : null),
    };
  }
  window.dispatchEvent(new CustomEvent('sovereign:presence', { detail }));
}

/** A tier switch: nobody of the last tier is here, and his last posture is not his now. */
export function resetPresence(): void {
  emitPresence({ npcs: [], player: null });
}

/**
 * Who hears the lord (db/earshot.py's mode rule, R7). Room mode: every row. Street mode:
 * within HEARD_M of where he stands now, and the talk's members always (`member`). `at`
 * gives a soul's live ground position (null = unplaced: never heard, unless a member).
 */
export function earshotIds(
  rows: readonly PresenceRow[],
  mode: 'room' | 'street',
  lord: { x: number; z: number },
  at: (cid: string) => { x: number; z: number } | null,
  member: (cid: string) => boolean,
): Set<string> {
  if (mode === 'room') return new Set(rows.map((r) => r.id));
  const out = new Set<string>();
  for (const r of rows) {
    if (member(r.id) || inEarshot(at(r.id), lord, STREET_EARSHOT_M)) out.add(r.id);
  }
  return out;
}

/** Two earshot sets name the same souls. */
export function sameEarshot(a: ReadonlySet<string> | null, b: ReadonlySet<string>): boolean {
  if (!a || a.size !== b.size) return false;
  for (const c of b) if (!a.has(c)) return false;
  return true;
}

/** The souls walking arm-in-arm / hand-in-hand with the lord (AFK-1129): a second soul's
 *  'Go with' must not compete with that walk. The LIVE holds - an arm partner abreast at his
 *  heels, and his own hand-in-hand partners (a plain hold_hands, no shape) - never the walk's
 *  own lock, which a hand held while he stands still has not yet taken (review Neon rev2). */
export function walkingHoldCidsOf(rows: readonly PresenceRow[], player: PresencePlayer | null | undefined): string[] {
  const pw = player?.pose_with;
  const me = player?.id;
  const hands = pw && pw.verb === 'hold_hands' && !pw.variant
    ? pw.partners.filter((pid) => pid !== me && pid !== 'player') : [];
  return [...new Set([...rows.filter((n) => n.abreast && n.following_you).map((n) => n.id), ...hands])];
}
