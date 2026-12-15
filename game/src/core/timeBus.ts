/**
 * One event for "game time advanced", whatever advanced it — an End
 * Turn/Wait tick, walking somewhere (pose minutes), or travel. Ambient
 * life listens here, so the world only stirs when the clock does.
 *
 * The bus also REMEMBERS the last clock text it saw (noteClock), so scene
 * builders that need the hour before their own fetch resolves — the
 * attendant pallets, rolled by day and laid at night — can ask for the
 * client's best knowledge instead of refetching.
 */

let _lastHour: number | null = null;
let _lastMinute: number | null = null;
let _lastDate: string | null = null;
let _lastAdvanceAt = 0;

/**
 * The last game DATE the client has seen, as a CANONICAL key, or null.
 *
 * The endpoints disagree about the format ("2 Jan, 1066" from /api/room and
 * /api/player/hud, "1066-01-02" from /api/tick), and the only consumer wants
 * a stable key to SEED from — the day's weather, which must be the same for
 * everyone standing in the same town on the same date and must not change
 * because the player walked through a door. The old rule here was "never
 * parse this; hash it" — and hashing two spellings of one day gave two
 * different days: on 3 Jan 1066 the camp booted (hud spelling) with snow
 * lying and, one minute later (tick spelling), rolled a green field under
 * a chip still saying "lying" (playtest 2026-09-17). So the key is
 * normalised to YYYY-MM-DD at the door; a spelling neither pattern knows is
 * kept verbatim rather than dropped.
 */
export function worldDateKey(): string | null {
  return _lastDate;
}

const MONTHS: Record<string, string> = {
  jan: '01', feb: '02', mar: '03', apr: '04', may: '05', jun: '06',
  jul: '07', aug: '08', sep: '09', oct: '10', nov: '11', dec: '12',
};

/** "3 Jan, 1066" | "1066-01-03" -> "1066-01-03"; anything else verbatim. */
export function canonicalDateKey(dateText: string): string {
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(dateText.trim());
  if (iso) return `${iso[1]}-${iso[2].padStart(2, '0')}-${iso[3].padStart(2, '0')}`;
  const named = /^(\d{1,2})\s+([A-Za-z]{3})[A-Za-z]*,?\s+(\d{4})$/.exec(dateText.trim());
  if (named) {
    const mm = MONTHS[named[2].toLowerCase()];
    if (mm) return `${named[3]}-${mm}-${named[1].padStart(2, '0')}`;
  }
  return dateText;
}

/** Remember the date alongside the hour; see `worldDateKey`. */
export function noteDate(dateText?: string | null): void {
  if (dateText) _lastDate = canonicalDateKey(dateText);
}

/** Remember the hour from any server clock text ("01:12 PM" or "13:12"). */
export function noteClock(timeText?: string | null): void {
  if (!timeText) return;
  const m = /(\d{1,2}):(\d{2})\s*(AM|PM)?/i.exec(timeText);
  if (!m) return;
  let h = parseInt(m[1], 10);
  const ap = m[3]?.toUpperCase();
  if (ap === 'AM') h = h % 12;
  else if (ap === 'PM') h = (h % 12) + 12;
  _lastHour = ((h % 24) + 24) % 24;
  _lastMinute = _lastHour * 60 + (parseInt(m[2], 10) % 60);
}

/** The last game hour the client has seen anywhere, or null before any. */
export function lastKnownHour(): number | null {
  return _lastHour;
}

/**
 * The last game MINUTE of the day the client has seen (0..1439), or null.
 *
 * The integer world clock, as far as the client is concerned. Anything that
 * must look the same on every replay of a given minute — the per-tick drift
 * that makes a standing crowd breathe — seeds from this, never from a frame
 * delta or a wall clock.
 */
export function worldMinute(): number | null {
  return _lastMinute;
}

function fnv1a(str: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) % 9973;
}

/**
 * A small integer in the range 0..9973 identifying the current NIGHT.
 *
 * "windows can just be randomly lit. I don't think it should ALWAYS be the
 * same windows though." Keep them random, but let each NIGHT roll its own set.
 * Within one night it must stay stable (a window must not flicker on and off),
 * and the inside of the keep (the storey views) must keep agreeing with the
 * outside: the same window lit from the bailey is lit in the room.
 *
 * A night runs from its evening to 08:00 the next morning. When `worldMinute()`
 * is before 480 (08:00), the night belongs to the previous calendar day's evening.
 * Returns 0 when the date or minute is unknown (null), so behaviour before any
 * clock text is exactly today's.
 */
export function nightSalt(): number {
  const dateKey = worldDateKey();
  const minute = worldMinute();
  if (!dateKey || minute === null) return 0;
  let evening = dateKey;
  if (minute < 480) {
    const m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(dateKey);
    if (!m) return 0;
    const y = parseInt(m[1], 10);
    const mo = parseInt(m[2], 10);
    const d = parseInt(m[3], 10);
    const prev = new Date(Date.UTC(y, mo - 1, d) - 86400000);
    const py = String(prev.getUTCFullYear()).padStart(4, '0');
    const pm = String(prev.getUTCMonth() + 1).padStart(2, '0');
    const pd = String(prev.getUTCDate()).padStart(2, '0');
    evening = `${py}-${pm}-${pd}`;
  }
  return fnv1a(evening);
}

/** Real milliseconds since world time last actually moved. */
export function msSinceAdvance(): number {
  return _lastAdvanceAt === 0 ? Number.POSITIVE_INFINITY
                              : performance.now() - _lastAdvanceAt;
}

export function announceTimeAdvance(detail?: { date?: string; time?: string }): void {
  // Only a REAL change stamps the moment. Several callers announce with no
  // detail at all (a travel that already knows it spent a minute), so a
  // detail-less call counts as movement; a detail that repeats the minute we
  // already hold does not, or a re-read would keep the world stirring while
  // the player stands perfectly still.
  const before = _lastMinute;
  noteClock(detail?.time);
  noteDate(detail?.date);
  if (!detail?.time || _lastMinute !== before) _lastAdvanceAt = performance.now();
  window.dispatchEvent(new CustomEvent('sovereign:time', { detail }));
}
