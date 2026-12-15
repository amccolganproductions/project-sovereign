import { zFloat, type ZHandle } from './zorder';
import { zoomOf } from './uiZoom';

/**
 * THE PLACE CARD — what a place on the county map says for itself when it
 * has nothing to open (the County Atlas epic, user decision 3, 10-04).
 *
 * Some structures have no purpose-built inside yet (a Salt Pans, a
 * Shipwreck, a Burial Mound: "placeholder them at least for a future
 * epic"), and the open country's points (a forest, the hills) have none at
 * all. A click on one opens this small parchment card beside it: its name,
 * what kind of place it is, one line of what it is, a note when no one has
 * mapped its inside, and what can be done — travel there, plan a journey
 * there, or (a structure, where a keeper may live) look inside anyway.
 *
 * Since the ONE ENTRY RULE (user, 10-22; bug inbox 10-21 eve) every place on
 * every map opens it on a left click — the world map's pins and counties, the
 * county map's castles, towns, inns, mines, landmarks and open country, a
 * town's buildings, a landmark seen from its own open country — and its gilt
 * lead button is the way in (Enter, Go in, View the plains). A second click
 * on the same place while its card is up runs that lead (`secondClick`).
 *
 * Narration and UI only; nobody speaks here. Dismisses on its close button,
 * a click elsewhere, Escape, or the tier going away.
 */

export interface PlaceCardAction {
  label: string;
  /** The card's main action (drawn as the gilt button). */
  primary?: boolean;
  /** The button's hover text ("About 20 minutes on foot."). */
  title?: string;
  /** A journey (it spends the lord's minutes): never the second click's lead. */
  travel?: boolean;
  run: () => void;
}

export interface PlaceCardData {
  id: string;
  name: string;
  /** "Salt pans", "Hills", "Bridge toll house". */
  kind: string;
  /** Where it stands ("in the Hills", "at MEG <3 Castle"), optional. */
  where?: string;
  /** One line of what the place is. */
  line: string;
  /** A note under the line ("No one has mapped the inside of this place yet."). */
  note?: string;
  /** An extra fact (a toll's rate). */
  fact?: string;
  /** Zero-omniscience last-reported badge label ("Seen yourself: today"). */
  report?: string;
  /** Compact summary paired with `report`, if any. */
  reportDetail?: string;
  /** Zero-omniscience war / siege / occupation report badge. */
  warStatus?: string;
  /** Compact summary paired with `warStatus`, if any. */
  warDetail?: string;
  actions: PlaceCardAction[];
}

export class PlaceCard {
  private readonly root: HTMLElement;
  private readonly z: ZHandle;
  private shownId: string | null = null;
  /** The card's lead action (its gilt button, else its first). */
  private lead: (() => void) | null = null;
  /** The left press, outside the card, that closed it: which place's card
   *  it was and where the press fell (see `secondClick`). */
  private closedBy: { id: string; lead: (() => void) | null; x: number; y: number; t: number } | null = null;
  private readonly onDown: (e: PointerEvent) => void;
  private readonly onKey: (e: KeyboardEvent) => void;

  constructor(private readonly parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'place-card';
    this.root.style.display = 'none';
    parent.appendChild(this.root);
    this.z = zFloat(this.root);
    this.onDown = (e) => {
      if (this.isOpen && !this.root.contains(e.target as Node)) {
        // (a left press only: a right-drag or a right-click closes the card
        // too, and must never count as the second click that enters)
        this.closedBy = this.shownId && e.button === 0
          ? { id: this.shownId, lead: this.lead, x: e.clientX, y: e.clientY, t: performance.now() }
          : null;
        this.hide();
      }
    };
    this.onKey = (e) => {
      if (e.key === 'Escape' && this.isOpen) {
        e.stopPropagation();
        this.hide();
      }
    };
    document.addEventListener('pointerdown', this.onDown, { capture: true });
    document.addEventListener('keydown', this.onKey, { capture: true });
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** The id of the place on show, or null. */
  get current(): string | null {
    return this.isOpen ? this.shownId : null;
  }

  /**
   * A SECOND CLICK ON THE SAME PLACE ENTERS (the one entry rule, bug inbox
   * 10-21 eve): a player who double-clicks a town, or clicks it again with
   * its card up, means to go in. The press that click began with has already
   * closed the card (the capture listener above runs first), so the tier asks
   * here: was that very press — a left one, at this spot, a moment ago — the
   * one that closed THIS place's card? Then its lead action is handed back
   * (once) for the tier to run. Anything else is a first click: null.
   */
  secondClick(id: string, at?: { x: number; y: number }): (() => void) | null {
    const c = this.closedBy;
    this.closedBy = null;
    if (!c || c.id !== id || !c.lead || performance.now() - c.t > 1500) return null;
    if (at && Math.hypot(at.x - c.x, at.y - c.y) > 8) return null;
    return c.lead;
  }

  /** Show the card, beside a screen point (CSS px) when given, else centred. */
  show(d: PlaceCardData, at?: { x: number; y: number }): void {
    this.shownId = d.id;
    this.closedBy = null;
    // A second click ENTERS, it never sets out: a place with no way in (a toll
    // house, a bare Mountain) leads with "Travel here", and a second look at it
    // walked the lord off (review 10-22). Such a card keeps its card.
    const lead = d.actions.find((a) => a.primary) ?? d.actions[0];
    this.lead = lead && !lead.travel ? lead.run : null;
    const el = (tag: string, cls: string, text?: string) => {
      const e = document.createElement(tag);
      e.className = cls;
      if (text !== undefined) e.textContent = text;
      return e;
    };
    this.root.replaceChildren();
    const head = el('div', 'pc-head');
    const titles = el('div', 'pc-titles');
    titles.append(el('div', 'pc-kind', d.where ? `${d.kind} · ${d.where}` : d.kind), el('div', 'pc-name', d.name));
    const close = el('button', 'pc-close', '✕') as HTMLButtonElement;
    close.type = 'button';
    close.title = 'Close';
    close.addEventListener('click', () => this.hide());
    head.append(titles, close);
    this.root.append(head, el('div', 'pc-line', d.line));
    if (d.fact) this.root.append(el('div', 'pc-fact', d.fact));
    if (d.warStatus) {
      const wb = el('div', 'pc-war', d.warDetail ? `${d.warStatus} — ${d.warDetail}` : d.warStatus);
      wb.style.cssText = 'margin:8px 18px 0;padding:4px 9px;font-family:var(--fo-serif);font-size:13px;line-height:1.35;color:var(--fo-ink);border-left:3px solid var(--fo-rubric,#c45444);background:rgba(164,48,38,0.16)';
      this.root.append(wb);
    }
    if (d.report) {
      const badge = el('div', 'pc-report', d.reportDetail ? `${d.report} — ${d.reportDetail}` : d.report);
      badge.style.cssText = 'margin:8px 18px 0;padding:4px 9px;font-family:var(--fo-serif);font-size:13px;line-height:1.35;color:var(--fo-dim);border-left:2px solid var(--fo-edge);background:var(--fo-band)';
      this.root.append(badge);
    }
    if (d.note) this.root.append(el('div', 'pc-note', d.note));
    const row = el('div', 'pc-actions');
    for (const a of d.actions) {
      const b = el('button', a.primary ? 'pc-btn pc-primary' : 'pc-btn', a.label) as HTMLButtonElement;
      b.type = 'button';
      if (a.title) b.title = a.title;
      b.addEventListener('click', () => {
        this.hide();
        a.run();
      });
      row.append(b);
    }
    this.root.append(row);
    this.root.style.display = '';
    this.z.raise();
    // beside the point, kept inside the window. `#ui` is zoomed by the UI
    // scale (ui/uiZoom.ts): the parent's rect and `at` are SCREEN px, while
    // offsetWidth and left/top are the box's own — so the screen numbers are
    // divided into the box's units first, then everything is summed and
    // clamped there. Mixing the two put the "kept inside" clamp a seventh of
    // the screen past the right edge at 113% (the cliffs card, 10-06).
    const z = zoomOf(this.root);
    const pr = this.parent.getBoundingClientRect();
    const pw = pr.width / z;
    const ph = pr.height / z;
    const ax = at ? (at.x - pr.left) / z : 0;
    const ay = at ? (at.y - pr.top) / z : 0;
    const w = this.root.offsetWidth || 300;
    const h = this.root.offsetHeight || 180;
    let x = at ? ax + 22 : (pw - w) / 2;
    let y = at ? ay - h / 2 : (ph - h) / 2;
    if (at && x + w > pw - 12) x = ax - w - 22;
    x = Math.max(12, Math.min(pw - w - 12, x));
    y = Math.max(60, Math.min(ph - h - 90, y));
    this.root.style.left = `${Math.round(x)}px`;
    this.root.style.top = `${Math.round(y)}px`;
  }

  hide(): void {
    this.root.style.display = 'none';
    this.shownId = null;
    this.lead = null;
    // Give the map its keyboard back: after a card button the focus sat on
    // BODY and Backspace (ascend) did nothing until the map was clicked.
    const active = document.activeElement;
    if (!active || active === document.body || this.root.contains(active)) {
      (document.getElementById('renderCanvas') as HTMLCanvasElement | null)?.focus({ preventScroll: true });
    }
  }

  dispose(): void {
    document.removeEventListener('pointerdown', this.onDown, { capture: true });
    document.removeEventListener('keydown', this.onKey, { capture: true });
    this.z.release(); // the band keeps no element of a card that is gone
    this.root.remove();
  }
}
