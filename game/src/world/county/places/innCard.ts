/**
 * THE INN'S CARD — what a Traveler's Inn on the county map says for itself
 * before the lord walks in (Living Inn epic).
 *
 * The county payload gives every inn a `venue` (backend db/county_inn_card.py:
 * a read-only pass, written nowhere): its sign, its grade, the common price of
 * a cup of ale and of a bed, and whether a musician plays tonight. It is
 * declared HERE rather than on `CountyMember` so the map's own files carry it
 * (BackendAPI.ts belongs to the interior's builder this phase); a backend
 * without the field reads as no venue at all and the card says only what the
 * map always said.
 *
 * `sign_name` is null while nobody has ever walked in: the building (and with
 * it the sign painted over its door, keyed on the building's own id) does not
 * stand until then, so the card carries the inn's map name until it does.
 *
 * Narration and UI only; nobody speaks here.
 */

export type InnKind = 'alehouse' | 'inn' | 'coaching_inn' | 'great_tavern';

export interface CountyInnVenue {
  /** "The White Hart" — null until the building stands. */
  sign_name: string | null;
  kind: InnKind;
  /** "an alehouse" / "an inn" / "a coaching inn" / "a great tavern". */
  grade_label: string;
  /** The common price of a cup of ale ("2d"). */
  ale_price_text: string;
  /** What the cheapest bed costs ("1d"). */
  room_from_text: string;
  /** A musician plays in the taproom this evening. */
  music_tonight: boolean;
}

/** The venue a county payload member carries, normalised; undefined when the
 *  backend gave none (an older backend, or a read that failed). */
export function innVenueOf(member: unknown): CountyInnVenue | undefined {
  const v = (member as { venue?: Partial<CountyInnVenue> | null } | null)?.venue;
  if (!v || typeof v !== 'object') return undefined;
  if (typeof v.grade_label !== 'string' || !v.grade_label) return undefined;
  return {
    sign_name: typeof v.sign_name === 'string' && v.sign_name ? v.sign_name : null,
    kind: (v.kind ?? 'inn') as InnKind,
    grade_label: v.grade_label,
    ale_price_text: typeof v.ale_price_text === 'string' ? v.ale_price_text : '',
    room_from_text: typeof v.room_from_text === 'string' ? v.room_from_text : '',
    music_tonight: v.music_tonight === true,
  };
}

/** The name an inn goes by: its sign when it has one, else its map name. */
export function innDisplayName(mapName: string, v: CountyInnVenue | undefined): string {
  return v?.sign_name ?? mapName;
}

export interface InnCardText {
  name: string;
  /** The card's kind line from the house's GRADE ("Coaching inn"), so it never
   *  disagrees with the body; undefined leaves the map's landmark kind. */
  kind?: string;
  /** The map's own name, shown beside the kind when the sign is the title. */
  where?: string;
  line: string;
  fact?: string;
  note?: string;
}

/** The words on an inn's card: title (sign, else the map name), "{grade} on
 *  the road", "Ale {p} · Beds from {p}", and the musician when one plays. */
export function innCardText(mapName: string, fallbackLine: string, v: CountyInnVenue | undefined): InnCardText {
  if (!v) return { name: mapName, line: fallbackLine };
  const grade = v.grade_label.charAt(0).toUpperCase() + v.grade_label.slice(1);
  const prices: string[] = [];
  if (v.ale_price_text) prices.push(`Ale ${v.ale_price_text}`);
  if (v.room_from_text) prices.push(`Beds from ${v.room_from_text}`);
  const bare = v.grade_label.replace(/^an?\s+/i, '');
  return {
    name: innDisplayName(mapName, v),
    kind: bare.charAt(0).toUpperCase() + bare.slice(1),
    where: v.sign_name ? mapName : undefined,
    line: `${grade} on the road.`,
    fact: prices.length ? prices.join(' · ') : undefined,
    note: v.music_tonight ? 'A musician plays tonight.' : undefined,
  };
}
