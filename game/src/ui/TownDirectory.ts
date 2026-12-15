import '../style/town-directory.css';
import { zFloat, type ZHandle } from './zorder';
import { TOWN_GROUPS, type TownGroup, type TownTrade } from '../render/townTrades';
import { tradeIcon } from '../render/townEmblems';
import { TOWN_LABEL_KEY } from './TownLabels';

/**
 * THE TOWN'S DIRECTORY (Living Towns WP-F): a card of the town's places by
 * kind — Market, Food and drink, Crafts, Arms and horses, Lodging, Health,
 * the town's business, Faith — each row its emblem and its name. Hovering a
 * row rings the building; a click turns the camera to it and marks it; a
 * second click (or "Walk there") walks the lord to its door. Dwellings are
 * not listed. Open or shut is not shown (hours are a later phase). In a
 * strange town only the places he has found are listed, with a quiet count
 * of the rest (`setKnownLots`, Towns M6 P10).
 *
 * Opened from a small HUD pair under the town's banner, which also carries
 * the toggle for the names in the air (the key's own hint is on the Controls
 * sheet and in the toggle's title). Everything mounts under `#ui`, so the UI
 * scale zooms it (AGENTS.md, UI scaling law); the card is sized in its own
 * box's units, never in vh.
 */

export interface TownPlace {
  lot: number;
  name: string;
  trade: TownTrade;
  /** Where it stands from the town's middle, in words ("north of the market"). */
  where: string;
  /** Its door, when the payload names one (the walk's end). */
  door: [number, number] | null;
}

export interface TownDirectoryHooks {
  /** Ring the building (null: put the ring away). */
  hover(lot: number | null): void;
  /** Turn the camera to it and mark it. */
  show(lot: number): void;
  /** Can the lord walk there — does he stand in this town? Asked whenever
   *  the card opens (his presence is set up after the town is built). */
  canWalk(): boolean;
  /** Is a journey being charted (no presence in any town meanwhile)? */
  charting(): boolean;
  /** Walk to its door. */
  walk(lot: number): void;
  /** The names in the air: flip the HUD toggle, and whether they are up. */
  toggleNames(): void;
  namesShown(): boolean;
  /** The card closed (clear the mark). */
  closed(): void;
}

export class TownDirectory {
  private readonly hud: HTMLElement;
  private readonly card: HTMLElement;
  private readonly z: ZHandle;
  private readonly namesBtn: HTMLButtonElement;
  private readonly dirBtn: HTMLButtonElement;
  private picked: number | null = null;
  private readonly rows = new Map<number, HTMLElement>();
  private readonly onKey: (e: KeyboardEvent) => void;
  private readonly foot: HTMLElement;
  private readonly body: HTMLElement;
  /** The lots he knows in a strange town (Towns M6 P10); null = every lot. */
  private known: ReadonlySet<number> | null = null;

  constructor(parent: HTMLElement, private readonly title: string, private readonly places: readonly TownPlace[],
              private readonly hooks: TownDirectoryHooks, private readonly townKey: string) {
    // --- the HUD pair -------------------------------------------------------
    this.hud = document.createElement('div');
    this.hud.className = 'town-hud fo-cap';
    this.dirBtn = document.createElement('button');
    this.dirBtn.type = 'button';
    this.dirBtn.className = 'fo-copt town-hud-btn town-dir-btn';
    this.dirBtn.textContent = "The town's places";
    this.dirBtn.title = `Every shop, workshop and hall of ${title}, by kind`;
    this.dirBtn.addEventListener('click', () => this.toggle());
    this.namesBtn = document.createElement('button');
    this.namesBtn.type = 'button';
    this.namesBtn.className = 'fo-copt town-hud-btn town-names-btn';
    this.namesBtn.innerHTML = `Names <kbd>${TOWN_LABEL_KEY.toUpperCase()}</kbd>`;
    this.namesBtn.title = `Show the names of the town's working buildings over their roofs (or hold ${TOWN_LABEL_KEY.toUpperCase()})`;
    this.namesBtn.addEventListener('click', () => {
      hooks.toggleNames();
      this.syncNames();
    });
    this.hud.append(this.dirBtn, this.namesBtn);
    parent.appendChild(this.hud);

    // --- the card -----------------------------------------------------------
    this.card = document.createElement('div');
    this.card.className = 'town-dir';
    this.card.style.display = 'none';
    const head = document.createElement('div');
    head.className = 'td-head';
    head.innerHTML = '<div class="td-titles"><div class="td-kind">The town\'s places</div><div class="td-name"></div></div>';
    (head.querySelector('.td-name') as HTMLElement).textContent = title;
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'td-close';
    close.textContent = '✕';
    close.title = 'Close (Esc)';
    close.addEventListener('click', () => this.hide());
    head.appendChild(close);
    this.body = document.createElement('div');
    this.body.className = 'td-body';
    this.renderBody();
    this.foot = document.createElement('div');
    this.foot.className = 'td-foot';
    this.card.append(head, this.body, this.foot);
    parent.appendChild(this.card);
    this.z = zFloat(this.card);

    // Esc closes the card only when nothing above it took the key: BUBBLE
    // phase on document, so a place card (document capture), a parley's
    // drawer or confirm (their own elements) and the window-capture layers
    // (menus, the dossier, the books) all see it first and stop it. The
    // pause menu stays shut while the card is up (MenuManager's
    // hasOpenTransientUI lists `.town-dir`).
    this.onKey = (e) => {
      if (e.key === 'Escape' && this.isOpen && !e.defaultPrevented && !document.body.classList.contains('map-overlay-open')) {
        e.stopPropagation();
        this.hide();
      }
    };
    document.addEventListener('keydown', this.onKey);
  }

  /** A STRANGE TOWN'S PLACES ARE LEARNED (Towns M6 P10): list only the lots
   *  he knows (null: every lot, his own realm), and say quietly how many more
   *  there are — a count, never their names or kinds. Live: called again as
   *  each sign is read; the set is read, not copied. */
  setKnownLots(known: ReadonlySet<number> | null): void {
    this.known = known;
    this.dirBtn.title = known
      ? `The shops, workshops and halls of ${this.title} you have found, by kind`
      : `Every shop, workshop and hall of ${this.title}, by kind`;
    if (this.picked !== null && known && !known.has(this.picked)) this.setPicked(null);
    this.renderBody();
  }

  /** The card's lists, from the places and the known set. Rows are made
   *  afresh on each render (a place's `where` may have changed: the market is
   *  named only once he knows it); the pick is kept. */
  private renderBody(): void {
    const known = this.known;
    this.rows.clear();
    const shown = known ? this.places.filter((p) => known.has(p.lot)) : this.places;
    // (a sign read while the card is open must not jump the list he is reading)
    const scrolled = this.body.scrollTop;
    this.body.replaceChildren();
    const byGroup = new Map<TownGroup, TownPlace[]>();
    for (const p of shown) {
      const g = p.trade.group;
      if (!g) continue;
      if (!byGroup.has(g)) byGroup.set(g, []);
      byGroup.get(g)!.push(p);
    }
    for (const g of TOWN_GROUPS) {
      const list = byGroup.get(g);
      if (!list?.length) continue;
      list.sort((a, b) => a.name.localeCompare(b.name) || a.lot - b.lot);
      const sec = document.createElement('section');
      sec.className = 'td-group';
      const h = document.createElement('div');
      h.className = 'td-group-head';
      h.textContent = g;
      sec.appendChild(h);
      for (const p of list) sec.appendChild(this.row(p, this.townKey));
      this.body.appendChild(sec);
    }
    if (this.picked !== null) this.rows.get(this.picked)?.classList.add('picked');
    const unfound = known ? this.places.filter((p) => p.trade.group && !known.has(p.lot)).length : 0;
    if (!this.body.childElementCount) {
      const none = document.createElement('div');
      none.className = 'td-none';
      none.textContent = unfound
        ? 'You have found none of its places yet. A shop is known by its sign, read at its door.'
        : 'No shop, workshop or hall stands here — only homes.';
      this.body.appendChild(none);
    }
    if (unfound) {
      const more = document.createElement('div');
      more.className = 'td-none td-unfound';
      more.textContent = `${unfound} more ${unfound === 1 ? 'place' : 'places'} not yet found.`;
      this.body.appendChild(more);
    }
    this.body.scrollTop = scrolled;
  }

  get isOpen(): boolean {
    return this.card.style.display !== 'none';
  }

  /** The names toggle's lit state (the key held shows it too). */
  syncNames(): void {
    this.namesBtn.classList.toggle('on', this.hooks.namesShown());
  }

  toggle(): void {
    if (this.isOpen) this.hide();
    else this.show();
  }

  show(): void {
    const can = this.hooks.canWalk();
    this.card.classList.toggle('can-walk', can);
    // While a journey is charted the tier never sets up his presence, even
    // in his own town, so "not in this town" would be wrong there.
    this.foot.textContent = can
      ? 'Click a place to look at it; click it again, or Walk there, to go to its door.'
      : this.hooks.charting()
        ? 'Click a place to look at it. Walking waits while you chart a journey.'
        : 'Click a place to look at it. You are not in this town: travel here to walk its streets.';
    this.card.style.display = '';
    this.dirBtn.classList.add('on');
    this.z.raise();
  }

  hide(): void {
    if (!this.isOpen) return;
    this.card.style.display = 'none';
    this.dirBtn.classList.remove('on');
    this.setPicked(null);
    this.hooks.hover(null);
    this.hooks.closed();
    const active = document.activeElement;
    if (!active || active === document.body || this.card.contains(active)) {
      (document.getElementById('renderCanvas') as HTMLCanvasElement | null)?.focus({ preventScroll: true });
    }
  }

  private setPicked(lot: number | null): void {
    if (this.picked !== null) this.rows.get(this.picked)?.classList.remove('picked');
    this.picked = lot;
    if (lot !== null) this.rows.get(lot)?.classList.add('picked');
  }

  private row(p: TownPlace, townKey: string): HTMLElement {
    const r = document.createElement('div');
    r.className = 'town-dir-row';
    r.tabIndex = 0;
    const img = document.createElement('img');
    img.className = 'td-icon';
    img.alt = '';
    img.src = tradeIcon(p.trade, 26, townKey);
    const text = document.createElement('div');
    text.className = 'td-text';
    const n = document.createElement('div');
    n.className = 'td-row-name';
    n.textContent = p.name;
    const sub = document.createElement('div');
    sub.className = 'td-row-sub';
    sub.textContent = p.trade.kind.toLowerCase() === p.name.toLowerCase() ? p.where : `${p.trade.kind} · ${p.where}`;
    text.append(n, sub);
    r.append(img, text);
    const canWalk = () => !!p.door && this.hooks.canWalk();
    if (p.door) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'td-walk';
      b.textContent = 'Walk there';
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        if (canWalk()) this.hooks.walk(p.lot);
      });
      r.appendChild(b);
    }
    r.addEventListener('mouseenter', () => this.hooks.hover(p.lot));
    r.addEventListener('mouseleave', () => this.hooks.hover(this.picked));
    const pick = () => {
      if (this.picked === p.lot && canWalk()) {
        this.hooks.walk(p.lot);
        return;
      }
      this.setPicked(p.lot);
      this.hooks.show(p.lot);
    };
    r.addEventListener('click', pick);
    r.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        e.stopPropagation();
        pick();
      }
    });
    this.rows.set(p.lot, r);
    return r;
  }

  dispose(): void {
    document.removeEventListener('keydown', this.onKey);
    this.z.release();
    this.card.remove();
    this.hud.remove();
  }
}
