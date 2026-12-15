import { Matrix, Vector3 } from '@babylonjs/core';
import type { Scene } from '@babylonjs/core';
import { zoomOf } from './uiZoom';
import type { TownTrade } from '../render/townTrades';
import { tradeIcon } from '../render/townEmblems';

/**
 * NAMES IN THE AIR (Living Towns WP-F). While the key is held (Z — free in
 * every tier; Alt would show Electron's menu bar), or while the HUD toggle
 * beside the town's banner is on, every working building of the town shows
 * its name and its emblem over its roof; dwellings stay unlabelled. They
 * fade in and out, shrink with distance, and the nearer of two that would
 * overlap wins.
 *
 * DOM, not Babylon GUI: the plates live under `#ui`, so the UI scale zooms
 * them with everything else (AGENTS.md, UI scaling law). A projected point
 * is in SCREEN pixels; it is divided by the layer's measured zoom before it
 * is written (ui/uiZoom.ts), exactly as the speech bubbles do.
 */

export interface TownLabelSite {
  lot: number;
  name: string;
  trade: TownTrade;
  /** Over the roof, world. */
  x: number;
  y: number;
  z: number;
}

/** Dynamic outdoor plate (e.g. an open market stall) shown under Names [Z]. */
export interface TownDynamicLabel {
  id: string;
  name: string;
  x: number;
  y: number;
  z: number;
}

export const TOWN_LABEL_KEY = 'z';

interface Plate {
  site: { lot?: number; x: number; y: number; z: number };
  el: HTMLElement;
  /** Its unscaled size, measured once laid out (box px). */
  w: number;
  h: number;
}

export class TownLabels {
  private readonly layer: HTMLElement;
  private readonly plates: Plate[] = [];
  private dynamicPlates: Plate[] = [];
  private dynamicKey = '';
  private held = false;
  private sticky = false;
  /** Frames left to keep placing while the layer fades out. */
  private fading = 0;
  private readonly observer: ReturnType<Scene['onAfterRenderObservable']['add']>;
  private readonly onDown: (e: KeyboardEvent) => void;
  private readonly onUp: (e: KeyboardEvent) => void;
  private readonly onBlur: () => void;
  /** Told whenever the shown state changes (the HUD toggle's look). */
  onChange: ((shown: boolean) => void) | null = null;
  /** The lots he knows in a strange town (Towns M6 P10); null = every lot
   *  (his own realm, castle grounds, an older server). An unknown lot's plate
   *  is never shown: its name is learned from its sign, not from the air. */
  private known: ReadonlySet<number> | null = null;

  constructor(private readonly scene: Scene, parent: HTMLElement, sites: readonly TownLabelSite[], townKey: string) {
    this.layer = document.createElement('div');
    this.layer.className = 'town-labels';
    // First in the overlay, so the HUD draws over the names.
    parent.insertBefore(this.layer, parent.firstChild);
    for (const site of sites) {
      const el = document.createElement('div');
      el.className = 'tl-plate';
      const img = document.createElement('img');
      img.className = 'tl-icon';
      img.alt = '';
      img.src = tradeIcon(site.trade, 20, townKey);
      const name = document.createElement('span');
      name.className = 'tl-name';
      name.textContent = site.name;
      el.append(img, name);
      el.style.visibility = 'hidden';
      this.layer.appendChild(el);
      this.plates.push({ site, el, w: 0, h: 0 });
    }
    const typing = (e: KeyboardEvent): boolean => {
      const t = e.target as HTMLElement | null;
      return !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    };
    // Z raises nothing behind a modal: the pause menu, the Controls page, the
    // calendar, the Span's book, the bug box, an appointment (their body
    // classes), the dossier, and the record panels on the trip-planner
    // veil (trade, ledger, letters, justice). The folio books stop every key
    // on the window's capture path themselves.
    const modalUp = (): boolean => {
      const b = document.body.classList;
      if (['menu-open', 'controls-open', 'calendar-open', 'span-book-open', 'bug-open', 'appt-open', 'map-overlay-open'].some((c) => b.contains(c))) return true;
      const up = (n: HTMLElement): boolean => n.style.display !== 'none' && !n.hidden;
      return [...document.querySelectorAll<HTMLElement>('.char-card-veil, .trip-planner')].some(up);
    };
    this.onDown = (e) => {
      if (e.key.toLowerCase() !== TOWN_LABEL_KEY || e.ctrlKey || e.altKey || e.metaKey || typing(e)) return;
      if (modalUp()) return;
      if (!this.held) {
        this.held = true;
        this.sync();
      }
    };
    this.onUp = (e) => {
      if (e.key.toLowerCase() !== TOWN_LABEL_KEY) return;
      if (this.held) {
        this.held = false;
        this.sync();
      }
    };
    // A key let go while the window had no focus never sends its keyup.
    this.onBlur = () => {
      if (this.held) {
        this.held = false;
        this.sync();
      }
    };
    window.addEventListener('keydown', this.onDown);
    window.addEventListener('keyup', this.onUp);
    window.addEventListener('blur', this.onBlur);
    this.observer = scene.onAfterRenderObservable.add(() => this.place());
  }

  get shown(): boolean {
    return this.held || this.sticky;
  }

  /** Which lots may show their plate (null: all). Live: a lot learned while
   *  the names are up shows on the next frame. The set is read, not copied,
   *  so a caller may grow it in place and call this again. */
  setKnownLots(known: ReadonlySet<number> | null): void {
    this.known = known;
    if (known) {
      for (const p of this.plates) if (p.site.lot !== undefined && !known.has(p.site.lot)) p.el.style.visibility = 'hidden';
    }
  }

  /** Replace dynamic labels (e.g. open manned market stalls) rendered under Names [Z]. */
  setDynamicSites(sites: readonly TownDynamicLabel[]): void {
    const key = sites.map((s) => `${s.id}|${s.name}|${s.x.toFixed(1)},${s.z.toFixed(1)}`).join(';');
    if (key === this.dynamicKey) return;
    this.dynamicKey = key;
    for (const p of this.dynamicPlates) p.el.remove();
    this.dynamicPlates = [];
    for (const site of sites) {
      const el = document.createElement('div');
      el.className = 'tl-plate tl-stall';
      el.style.fontSize = '12.5px';
      el.style.padding = '1px 7px';
      const name = document.createElement('span');
      name.className = 'tl-name';
      name.textContent = site.name;
      el.append(name);
      el.style.visibility = 'hidden';
      this.layer.appendChild(el);
      this.dynamicPlates.push({ site, el, w: 0, h: 0 });
    }
  }

  /** The HUD toggle: names stay up until it is pressed again. */
  toggle(): void {
    this.sticky = !this.sticky;
    this.sync();
  }

  private sync(): void {
    const on = this.shown;
    this.layer.classList.toggle('on', on);
    if (!on) this.fading = 30;
    this.onChange?.(on);
  }

  private place(): void {
    if (!this.shown && this.fading <= 0) return;
    if (!this.shown) this.fading--;
    const camera = this.scene.activeCamera;
    if (!camera) return;
    const engine = this.scene.getEngine();
    const rw = engine.getRenderWidth();
    const rh = engine.getRenderHeight();
    const canvas = engine.getRenderingCanvas();
    const cw = canvas?.clientWidth || rw;
    const ch = canvas?.clientHeight || rh;
    const zoom = zoomOf(this.layer.parentElement ?? this.layer);
    const xf = camera.getViewMatrix().multiply(camera.getProjectionMatrix(true));
    const vp = camera.viewport.toGlobal(rw, rh);
    const cam = camera.globalPosition;
    const pt = new Vector3();
    const placed: { x0: number; y0: number; x1: number; y1: number }[] = [];
    // Nearest first: the nearer of two overlapping plates keeps its place.
    const known = this.known;
    const base = known ? this.plates.filter((p) => p.site.lot === undefined || known.has(p.site.lot)) : this.plates;
    const order = [...base, ...this.dynamicPlates]
      .map((p) => ({ p, d: Math.hypot(p.site.x - cam.x, p.site.y - cam.y, p.site.z - cam.z) }))
      .sort((a, b) => a.d - b.d);
    for (const { p, d } of order) {
      pt.set(p.site.x, p.site.y, p.site.z);
      const s = Vector3.Project(pt, Matrix.IdentityReadOnly, xf, vp);
      if (s.z < 0 || s.z > 1 || d > 900) {
        p.el.style.visibility = 'hidden';
        continue;
      }
      // screen px -> the layer's own px
      const x = (s.x * (cw / rw)) / zoom;
      const y = (s.y * (ch / rh)) / zoom;
      const W = cw / zoom;
      const H = ch / zoom;
      if (x < -60 || x > W + 60 || y < -40 || y > H + 40) {
        p.el.style.visibility = 'hidden';
        continue;
      }
      // Sized for distance: full size within ~90 m, never under 70%.
      const k = Math.max(0.7, Math.min(1.12, 110 / Math.max(1, d)));
      if (!p.w) {
        p.w = p.el.offsetWidth || 120;
        p.h = p.el.offsetHeight || 24;
      }
      const w = p.w * k;
      const h = p.h * k;
      const r = { x0: x - w / 2, y0: y - h, x1: x + w / 2, y1: y };
      if (placed.some((q) => r.x0 < q.x1 + 2 && r.x1 > q.x0 - 2 && r.y0 < q.y1 + 1 && r.y1 > q.y0 - 1)) {
        p.el.style.visibility = 'hidden';
        continue;
      }
      placed.push(r);
      p.el.style.visibility = 'visible';
      p.el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%) scale(${k.toFixed(3)})`;
      p.el.style.zIndex = String(1000 - Math.min(999, Math.round(d)));
    }
  }

  dispose(): void {
    window.removeEventListener('keydown', this.onDown);
    window.removeEventListener('keyup', this.onUp);
    window.removeEventListener('blur', this.onBlur);
    this.scene.onAfterRenderObservable.remove(this.observer);
    this.layer.remove();
  }
}
