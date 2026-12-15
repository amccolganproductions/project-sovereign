import type { MapMode } from '../world/PoliticalOverlay';
import { FOOD_BAND_COLOR, FOOD_BAND_LABEL, MAP_MODES, faithColor } from '../world/PoliticalOverlay';

const LABELS: Record<MapMode, string> = {
  terrain: 'Terrain',
  kingdom: 'Kingdoms',
  duchy: 'Duchies',
  county: 'Counties',
  economy: 'Economy',
  faith: 'Faith',
  war: 'War',
};

/** A faith the Faith mode's key names (/api/world/faith_map `faiths`). */
export interface FaithKeyEntry {
  id: string;
  name: string;
  symbol: string;
}

/**
 * The map-mode selector: a capsule row of four segments in the atlas leaf
 * (the left margin of the map screen). Owned by the UIOverlay; the overworld
 * tier shows it, subscribes, and resets it on dispose. Hotkeys 1–4 are wired
 * by the tier (they belong to its scene); each segment's tooltip names its key.
 */
export class MapModeControl {
  private readonly root: HTMLElement;
  private readonly buttons = new Map<MapMode, HTMLButtonElement>();
  private listeners: ((mode: MapMode) => void)[] = [];
  private current: MapMode = 'terrain';

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'map-modes fo-cap';
    this.root.style.display = 'none';
    MAP_MODES.forEach((mode, i) => {
      const b = document.createElement('button');
      b.className = 'map-mode-chip fo-copt';
      b.textContent = LABELS[mode];
      b.title = `${LABELS[mode]} (${i + 1})`;
      b.addEventListener('click', () => this.set(mode));
      this.root.appendChild(b);
      this.buttons.set(mode, b);
    });
    // The Economy mode's key: the five food bands, and what an unknown
    // county looks like (bare land - the lord has no word of its barns).
    this.legend = document.createElement('div');
    this.legend.className = 'map-legend';
    this.legend.style.cssText =
      'display:none;flex-direction:column;gap:3px;margin-top:6px;padding:6px 9px;font-size:12px;' +
      'background:rgba(28,22,14,0.72);border:1px solid rgba(200,170,110,0.35);border-radius:4px;color:#efe4c8;';
    const swatch = (rgb: [number, number, number] | null, label: string): HTMLElement => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;';
      const sw = document.createElement('span');
      const fill = rgb ? `rgb(${rgb.map((v) => Math.round(v * 255)).join(',')})` : 'transparent';
      sw.style.cssText = `width:12px;height:12px;border-radius:2px;flex:none;background:${fill};` +
        `border:1px ${rgb ? 'solid rgba(0,0,0,0.35)' : 'dashed rgba(239,228,200,0.6)'};`;
      const t = document.createElement('span');
      t.textContent = label;
      row.append(sw, t);
      return row;
    };
    for (const band of ['plenty', 'enough', 'lean', 'dearth', 'famine']) {
      this.legend.appendChild(swatch(FOOD_BAND_COLOR[band], FOOD_BAND_LABEL[band]));
    }
    this.legend.appendChild(swatch(null, 'No word of it'));
    // The Faith mode's key: built from the faiths the map actually shows
    // (setFaithKey), each with its sign; the same box style as the barns'.
    this.faithLegend = document.createElement('div');
    this.faithLegend.className = 'map-legend';
    this.faithLegend.style.cssText = this.legend.style.cssText;
    this.swatch = swatch;
    this.setFaithKey([]);
    parent.appendChild(this.root);
    parent.appendChild(this.legend); // a sibling: the capsule row stays one row
    parent.appendChild(this.faithLegend);
    this.applyActive();
  }

  private readonly legend: HTMLElement;
  private readonly faithLegend: HTMLElement;
  private readonly swatch: (rgb: [number, number, number] | null, label: string) => HTMLElement;

  /** Rebuild the Faith key from the faiths the map shows (sorted by name). */
  setFaithKey(faiths: FaithKeyEntry[]): void {
    this.faithLegend.replaceChildren();
    const sorted = [...faiths].sort((a, b) => a.name.localeCompare(b.name));
    for (const f of sorted) {
      this.faithLegend.appendChild(this.swatch(faithColor(f.id), `${f.symbol} ${f.name}`));
    }
    this.faithLegend.appendChild(this.swatch(null, 'No word of it'));
  }

  get mode(): MapMode {
    return this.current;
  }

  set(mode: MapMode): void {
    this.current = mode;
    this.applyActive();
    for (const cb of this.listeners) cb(mode);
  }

  onChange(cb: (mode: MapMode) => void): void {
    this.listeners.push(cb);
  }

  show(): void {
    // In the atlas leaf (left margin) the row collides with nothing: the
    // old body.map-modes-up lift for the journey bar and the parley is gone.
    this.root.style.display = '';
    this.applyActive();
  }

  /**
   * Take the control for a new overworld scene: drops any old subscribers and
   * returns a token for reset(). A scene disposed AFTER its successor set up
   * (an overworld re-entered from the overworld) must not wipe the
   * successor's mode and listeners, so reset() ignores a stale token.
   */
  claim(): number {
    this.owner += 1;
    this.listeners = [];
    return this.owner;
  }

  private owner = 0;

  /** Hide and drop subscribers — called when leaving the overworld. With a
   *  token from claim(), only the scene that holds the control resets it. */
  reset(token?: number): void {
    if (token !== undefined && token !== this.owner) return;
    this.root.style.display = 'none';
    this.listeners = [];
    this.current = 'terrain';
    this.applyActive();
  }

  private applyActive(): void {
    for (const [mode, b] of this.buttons) {
      b.classList.toggle('active', mode === this.current);
    }
    const shown = this.root.style.display !== 'none';
    this.legend.style.display = shown && this.current === 'economy' ? 'flex' : 'none';
    this.faithLegend.style.display = shown && this.current === 'faith' ? 'flex' : 'none';
  }
}
