/**
 * The words for a damaged world — one place, so the start screen's banner and
 * the in-game notice say the same thing.
 *
 * The backend's boot scan (db/damage_scan.py) names the damage: a CRASH (the
 * world's tables could not even be read safely) or SCRAMBLED columns (the read
 * works but footprint / visual_buildings / visual_roads hold other rows' data —
 * the Kuzu null-insert bug, the reason nine worlds were lost on 2026-10-05).
 * Neither can be repaired from the client; the honest advice is a new world.
 * This is UI text, not a soul's line, so it is fixed text on purpose.
 */
import type { HealthPayload } from '../../net/BackendAPI';

/** What each damaged column means to the player. */
const COLUMN_WORDS: Record<string, string> = {
  footprint: 'castle footprints',
  visual_buildings: 'village buildings',
  visual_roads: 'village roads',
};

export interface DamageNotice {
  /** The full sentence, for a toast. */
  text: string;
  /** The raw scan detail, for a tooltip: "footprint ×6709, ...". */
  detail: string;
}

/** null when the backend reports a sound world (or an older backend says nothing). */
export function damageNotice(h: HealthPayload | null, worldName?: string | null): DamageNotice | null {
  if (!h || !h.world_damaged) return null;
  const d = h.world_damage ?? null;
  const cols = d ? Object.keys(d.columns) : [];
  const what =
    d?.kind === 'scrambled' && cols.length > 0
      ? cols.map((c) => COLUMN_WORDS[c] ?? c.replace(/_/g, ' ')).join(', ')
      : 'its data could not be read safely';
  const owner = worldName ? `${worldName}'s` : "This world's";
  const text =
    `${owner} saved data is damaged (${what}). ` +
    'Places may look wrong or the game may crash. Start a new world.';
  const detail = d
    ? [d.kind, ...cols.map((c) => `${c} ×${d.columns[c]}`)].join(' · ') + (d.note ? ` — ${d.note}` : '')
    : '';
  return { text, detail };
}
