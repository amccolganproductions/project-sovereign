import type { RegardBar } from '../net/BackendAPI';

/**
 * Where an ordinary soul's SKILL sits on the 0..1 track: the mean of the
 * skills curve, about 8 of 20 (Knights II K10, skills.base_roll), so an
 * ordinary man reads gold, not red. Regard bars keep their neutral at 0.5.
 */
export const SKILL_MID = 8 / 20;

/**
 * A feeling's position on the 0..1 track → a diverging colour: brick-red at the
 * cold end, the card's gold at neutral (`mid`, 0.5 unless given), sage-green at
 * the warm end. Anchored to the parchment palette so it reads elegantly on the
 * cream card, not neon.
 */
export function valenceColor(t: number, mid = 0.5): [number, number, number] {
  const RED: [number, number, number] = [192, 80, 58]; // warm brick
  const GOLD: [number, number, number] = [201, 162, 39]; // theme gold (neutral)
  const GREEN: [number, number, number] = [95, 147, 80]; // sage
  const c = Math.max(0, Math.min(1, t));
  const mix = (
    a: [number, number, number],
    b: [number, number, number],
    k: number,
  ): [number, number, number] => [
    Math.round(a[0] + (b[0] - a[0]) * k),
    Math.round(a[1] + (b[1] - a[1]) * k),
    Math.round(a[2] + (b[2] - a[2]) * k),
  ];
  const m = Math.max(0.01, Math.min(0.99, mid));
  return c < m ? mix(RED, GOLD, c / m) : mix(GOLD, GREEN, (c - m) / (1 - m));
}

/**
 * The fuzzy-regard grid — one bar per feeling, never a number. The band is a
 * region on the 0..1 track: tight for a confidant, a wide haze for an
 * acquaintance, a greyed placeholder for a stranger. Band positions arrive
 * pre-blurred from the server. Shared by the dossier card and the intro
 * spotlight so the two renderings can never drift apart again.
 *
 * Appends a `.regard-grid` (plus optional `.cc-section-title`) into `host`.
 * `opts.mid` moves the neutral point (tick and colour) off 0.5: the skill
 * bars pass SKILL_MID; the regard bars leave it.
 */
export function renderRegardBars(
  host: HTMLElement,
  // Structural, not RegardBar itself: the dossier's skill bands ride the
  // same grid (a feeling, never a number) and carry no regard key.
  bars: Pick<RegardBar, 'label' | 'state' | 'word' | 'band'>[],
  opts: { title?: string; mid?: number } = {},
): void {
  if (!bars.length) return;
  const midPt = opts.mid ?? 0.5;
  if (opts.title) {
    const t = document.createElement('div');
    t.className = 'cc-section-title';
    t.textContent = opts.title;
    host.appendChild(t);
  }
  const grid = document.createElement('div');
  grid.className = 'regard-grid';
  const clamp = (n: number): number => Math.max(0, Math.min(1, n));
  for (const bar of bars) {
    const row = document.createElement('div');
    row.className = `regard-row regard-${bar.state}`;
    const label = document.createElement('span');
    label.className = 'regard-label';
    label.textContent = bar.label;
    row.appendChild(label);
    const track = document.createElement('div');
    track.className = 'regard-track';
    const mid = document.createElement('span');
    mid.className = 'regard-mid'; // the neutral midpoint tick
    if (midPt !== 0.5) mid.style.left = `${clamp(midPt) * 100}%`;
    track.appendChild(mid);
    if (bar.band) {
      const lo = clamp(bar.band.lo);
      const hi = clamp(bar.band.hi);
      const fill = document.createElement('span');
      fill.className = 'regard-band';
      fill.style.left = `${lo * 100}%`;
      fill.style.width = `${Math.max(hi - lo, 0) * 100}%`;
      // Colour by where the band sits: red (cold) → gold (neutral) → green.
      // Without this inline sweep the band is transparent and reads as empty.
      const [r, g, b] = valenceColor((lo + hi) / 2, midPt);
      fill.style.background =
        `linear-gradient(90deg, rgba(${r},${g},${b},0.08), rgba(${r},${g},${b},0.92) 44%,` +
        ` rgba(${r},${g},${b},0.92) 56%, rgba(${r},${g},${b},0.08))`;
      fill.style.boxShadow = `0 0 6px rgba(${r},${g},${b},0.4)`;
      track.appendChild(fill);
    }
    if (bar.state === 'stranger') track.title = 'Meet them to form a first impression.';
    row.appendChild(track);
    const word = document.createElement('span');
    word.className = 'regard-word';
    word.textContent = bar.word ?? (bar.state === 'stranger' ? 'Not yet met' : '');
    row.appendChild(word);
    grid.appendChild(row);
  }
  host.appendChild(grid);
}
