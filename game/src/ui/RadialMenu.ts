import { placeAtPointer, zoomOf } from './uiZoom';
import { iconSvg } from './icons';

export interface WheelItem {
  /** Short — one to three words. It has its wedge's width (about a hundred
   *  pixels in a full ring) and two lines to live in. */
  label: string;
  /** A key into icons.ts; an unknown key draws nothing rather than breaking. */
  icon?: string;
  /** Leaf: fires and closes. */
  action?: () => void;
  /** One level of children: clicking re-renders the ring in place and the hub
   *  becomes '‹ Back'. Like ContextMenu, never a hover flyout — a wheel of
   *  flyouts is edge geometry and pointer races we don't need. */
  sub?: WheelItem[];
  /** Hover callback (the composer's object highlight): true on enter,
   *  false on leave — and false again when the wheel closes or re-renders,
   *  so a highlight can never be stranded on. */
  onHover?: (on: boolean) => void;
  /** Draws the icon and label in the warn tint (var(--danger)). */
  warn?: boolean;
  /** Dimmed and unclickable — pair with `hint` for the honest "why not". */
  disabled?: boolean;
  /** Small italic caption under the label. */
  hint?: string;
}

/**
 * THE WHEEL GROWS WITH ITS CONTENT (action surfaces, 2026-10-04). It used to
 * be one fixed 300px box with eight wedges at most, so a ring of ten verbs
 * folded half of them behind 'More…' and the rest wore 11px labels in arcs
 * too short to hold them. Now each wedge is promised about ARC pixels of arc
 * at the label radius, and the ring's radii follow from the wedge count —
 * from a small ring for four items up to R_LABEL_MAX, past which the tail
 * folds behind 'More…' as before.
 *
 * THE REVAMP (Epic B, 2026-10-29; user: "some places are simply very squashed
 * now that extra stuff has been added"). Seen on the bench at UI scale 1 and 2:
 *  - a label cell was a flat 84-132px whatever the wedge, so an 8- or 12-wedge
 *    ring wrapped "SEND FOR THE PHYSICIAN" to three lines and a name list to
 *    "FRITHUSWITH / OF / ASHFORD". The cell is now as wide as its own wedge at the
 *    label radius, the type is Cinzel's small capitals (the HUD's own voice,
 *    not forced capitals, a quarter narrower), and a label that still will not
 *    sit in two lines steps its size down (fitLabels) rather than spill;
 *  - the '›' that marked a sub-ring rode the label and wrapped onto a line of
 *    its own: it is now a chevron on the wedge's outer rim;
 *  - the hub took a long name to six lines over its own edge: it widens for a
 *    long title, fits it to three lines, and in a sub-ring names whose ring it
 *    is ("Combat" under "Drogo Bridger"), which the old hub forgot;
 *  - a ring where every wedge is shut for one reason (mid-fight: eight times
 *    "you are fighting") says the reason once, in the hub;
 *  - the first wedge is centred at twelve o'clock, so a four-item ring reads
 *    as a cross (top, right, bottom, left) instead of four diagonals;
 *  - the backing is near-opaque (the in-world name labels showed through it),
 *    a hovered wedge lights its rim, and a sub-ring opens with a short pop;
 *  - a ring larger than the window (a 12-wedge ring on a small window at a big
 *    UI scale) is scaled to fit (--rk), never clipped by the edge clamp.
 */
interface Geo {
  /** The square box the wheel is placed as (the root's inline size). */
  box: number;
  /** Its centre, in its own units. */
  c: number;
  rOut: number;
  rIn: number;
  rLabel: number;
  /** The fit-to-window scale (1 unless the ring would not fit). */
  k: number;
}
/** Arc a wedge's label wants at the label radius, in px. */
const ARC = 116;
const R_LABEL_MIN = 118;
const R_LABEL_MAX = 222;
/** How far the wedge runs either side of its label radius. */
const HALF_DEPTH = 58;
/** ...and deeper for a small ring of long labels: a side wedge's width IS the
 *  band's depth (a straw pallet's "Sleep on it — give the night its hours…"). */
const HALF_DEPTH_DEEP = 74;
const LONG_LABEL = 18;
/** The hub never shrinks below this — it carries the title. */
const R_IN_MIN = 64;
/** ...and widens to this for a long title (a knight's full name). */
const R_IN_LONG = 80;
const LONG_TITLE = 22;
const CELL_MIN = 84;
const CELL_MAX = 156;
/** The smallest a ring is scaled to fit the window. */
const K_MIN = 0.72;

const clamp = (v: number, lo: number, hi: number): number => Math.max(lo, Math.min(hi, v));

function geometry(n: number, hubMin = R_IN_MIN, avail = Infinity, deep = false): Geo {
  const count = Math.max(1, n);
  const need = (count * ARC) / (2 * Math.PI);
  let rLabel = clamp(need, R_LABEL_MIN, R_LABEL_MAX);
  const half = deep ? HALF_DEPTH_DEEP : HALF_DEPTH;
  let rIn = Math.max(hubMin, rLabel - half - 14);
  // A wide hub pushes the labels out with it: they keep their band.
  rLabel = Math.max(rLabel, rIn + half - 4);
  let rOut = rLabel + half;
  let k = 1;
  // Short of the box edge so the gold stroke and the backing aren't clipped.
  const want = 2 * rOut + 10;
  if (want > avail) {
    k = Math.max(K_MIN, avail / want);
    rLabel *= k; rIn *= k; rOut *= k;
  }
  const box = Math.ceil(2 * rOut + 10);
  return { box, c: box / 2, rOut, rIn, rLabel, k };
}
/**
 * How wide a level label box centred on a wedge's label point may be and stay
 * inside its wedge: marched out along three lines (the label's middle, a line
 * above and one below) until a divider or either circle. A wedge at the top
 * has its chord; one at the side has the band's depth, which in a four-item
 * ring is far less (a flat chord width ran "Sleep on it — give the night its
 * hours…" over the hub and off the rim).
 */
function roomAt(g: Geo, n: number, mid: number, sub = false): number {
  const half = n <= 1 ? 180 : 180 / n;
  const pad = 7 * g.k;
  // A wedge that opens a ring keeps its rim chevron clear of the words.
  const outPad = (sub ? 20 : 7) * g.k;
  const at = polar(g, mid, g.rLabel);
  const inside = (x: number, y: number): boolean => {
    const dx = x - g.c;
    const dy = y - g.c;
    const r = Math.hypot(dx, dy);
    if (r < g.rIn + pad || r > g.rOut - outPad) return false;
    if (n <= 1) return true;
    let d = (Math.atan2(dy, dx) * 180) / Math.PI - mid;
    d = ((d + 540) % 360) - 180;
    const off = half - Math.abs(d);
    return off > 0 && r * Math.sin((off * Math.PI) / 180) >= pad;
  };
  let room = Infinity;
  for (const dy of [-14 * g.k, 0, 14 * g.k]) {
    const y = at.y + dy;
    let l = 0;
    let r = 0;
    while (l < 260 && inside(at.x - l - 1, y)) l++;
    while (r < 260 && inside(at.x + r + 1, y)) r++;
    room = Math.min(room, 2 * Math.min(l, r));
  }
  return room;
}

/** A hair of dark between wedges, in degrees — also stops a lone item's arc
 *  from degenerating into a zero-length path. */
const GAP_DEG = 0.9;
/** Beyond this many items the tail is folded behind a 'More…' wedge. */
const MAX_WEDGES = 12;

const SVG_NS = 'http://www.w3.org/2000/svg';

interface Frame {
  title: string | null;
  items: WheelItem[];
}

function polar(g: Geo, deg: number, r: number): { x: number; y: number } {
  const a = (deg * Math.PI) / 180;
  return { x: g.c + r * Math.cos(a), y: g.c + r * Math.sin(a) };
}

const fx = (v: number): string => v.toFixed(2);

/** An annular sector from a0 to a1 (degrees, 0 = 3 o'clock, clockwise). */
function wedgePath(g: Geo, a0: number, a1: number): string {
  const large = a1 - a0 > 180 ? 1 : 0;
  const oa = polar(g, a0, g.rOut);
  const ob = polar(g, a1, g.rOut);
  const ia = polar(g, a0, g.rIn);
  const ib = polar(g, a1, g.rIn);
  return (
    `M ${fx(ia.x)} ${fx(ia.y)} L ${fx(oa.x)} ${fx(oa.y)} ` +
    `A ${fx(g.rOut)} ${fx(g.rOut)} 0 ${large} 1 ${fx(ob.x)} ${fx(ob.y)} ` +
    `L ${fx(ib.x)} ${fx(ib.y)} ` +
    `A ${fx(g.rIn)} ${fx(g.rIn)} 0 ${large} 0 ${fx(ia.x)} ${fx(ia.y)} Z`
  );
}

/** The outer arc alone, a little inside the rim: the hovered wedge's light. */
function rimPath(g: Geo, a0: number, a1: number): string {
  const r = g.rOut - 2;
  const large = a1 - a0 > 180 ? 1 : 0;
  const a = polar(g, a0 + 0.6, r);
  const b = polar(g, a1 - 0.6, r);
  return `M ${fx(a.x)} ${fx(a.y)} A ${fx(r)} ${fx(r)} 0 ${large} 1 ${fx(b.x)} ${fx(b.y)}`;
}

/** A small chevron on the wedge's outer rim, pointing out: "opens a ring". */
function chevronPath(g: Geo, mid: number): string {
  const s = 4.5 * g.k;
  const r = g.rOut - 11 * g.k;
  const a = (mid * Math.PI) / 180;
  const ux = Math.cos(a), uy = Math.sin(a);   // outward
  const px = -uy, py = ux;                    // across
  const tip = { x: g.c + (r + s) * ux, y: g.c + (r + s) * uy };
  const b = { x: g.c + (r - s * 0.6) * ux, y: g.c + (r - s * 0.6) * uy };
  return `M ${fx(b.x + px * s)} ${fx(b.y + py * s)} L ${fx(tip.x)} ${fx(tip.y)} ` +
    `L ${fx(b.x - px * s)} ${fx(b.y - py * s)}`;
}

/**
 * The wheel: the same menu as ContextMenu, laid round the cursor instead of
 * under it. Tiers decide the items; this only renders. Closes on selection,
 * click-away, or Escape — Escape in a sub-ring steps back first.
 *
 * The pointer sits at the CENTRE, which is the whole point of a wheel, so the
 * placement goes through placeAtPointer with anchor 'center'. Nothing here may
 * do its own arithmetic on clientX: at 130% UI zoom the ring would open a
 * hand's width off the cursor, exactly as the list menu once did.
 *
 * Automation reads the N-th `.radial-label` as the N-th `.radial-wedge`
 * (InteriorTier's inn hook, the look bench): keep exactly one wedge path per
 * cell, in item order, and no other element with that class.
 */
export class RadialMenu {
  private readonly el: HTMLElement;
  private readonly svg: SVGSVGElement;
  private readonly overlay: HTMLElement;
  /** Root ring at [0]; each opened `sub` pushes a frame. */
  private stack: Frame[] = [];

  constructor(parent: HTMLElement) {
    this.el = document.createElement('div');
    this.el.className = 'radial-menu';
    this.el.style.display = 'none';

    this.svg = document.createElementNS(SVG_NS, 'svg');
    this.el.appendChild(this.svg);

    this.overlay = document.createElement('div');
    this.overlay.className = 'radial-overlay';
    this.el.appendChild(this.overlay);

    parent.appendChild(this.el);

    window.addEventListener(
      'pointerdown',
      (e) => {
        if (!this.isOpen) return;
        if (!this.el.contains(e.target as Node)) this.hide();
      },
      true,
    );
    window.addEventListener(
      'keydown',
      (e) => {
        if (!this.isOpen || e.key !== 'Escape') return;
        // A sub-ring steps back; the root ring closes. BOTH stop the key —
        // IMMEDIATELY: MenuManager's pause listener sits on this same window
        // capture phase, so a plain stopPropagation let the root's Escape close
        // the wheel and then reach it with the wheel already gone, and it
        // opened the pause menu in the same press (seen on the bench, 10-29).
        e.stopImmediatePropagation();
        if (this.stack.length > 1) {
          this.stack.pop();
          this.render();
        } else {
          this.hide();
        }
      },
      true,
    );
  }

  get isOpen(): boolean {
    return this.el.style.display !== 'none';
  }

  show(x: number, y: number, title: string | null, items: WheelItem[]): void {
    if (items.length === 0) {
      this.hide();
      return;
    }
    this.stack = [{ title, items }];
    this.at = { x, y };
    // SHOWN FIRST, THEN RENDERED AND PLACED — the render measures the zoom (to
    // fit the window) and its labels (to fit their cells), and placeAtPointer
    // measures the box to divide the UI zoom back out: a `display: none` box
    // has no width to measure. All of it runs before the next paint.
    this.el.style.display = '';
    this.render();
  }

  /** Where the pointer opened the wheel: a sub-ring of another size is
   *  centred on the same point. */
  private at = { x: 0, y: 0 };
  /** The ring on show's geometry (its box size is the root's inline size). */
  private geo: Geo = geometry(5);

  private place(): void {
    placeAtPointer(this.el, this.at.x, this.at.y,
      { width: this.geo.box, height: this.geo.box }, 'center');
  }

  /** The active wedge's hover-off, swept on hide and re-render so a
   *  world-side highlight can never be stranded on. */
  private hoverOff: (() => void) | null = null;

  hide(): void {
    this.hoverOff?.();
    this.hoverOff = null;
    this.el.style.display = 'none';
  }

  /** The first MAX_WEDGES-1 items, then everything else behind 'More…'. */
  private fold(items: WheelItem[]): WheelItem[] {
    if (items.length <= MAX_WEDGES) return items;
    const keep = items.slice(0, MAX_WEDGES - 1);
    keep.push({ label: 'More…', icon: 'more', sub: items.slice(MAX_WEDGES - 1) });
    return keep;
  }

  private render(): void {
    this.hoverOff?.();
    this.hoverOff = null;
    const frame = this.stack[this.stack.length - 1];
    if (!frame) return;
    const items = this.fold(frame.items);
    // The window the ring must fit, in the box's own (zoomed) units.
    const z = zoomOf(this.el);
    const avail = Math.min(window.innerWidth, window.innerHeight) / z - 16;
    const long = (frame.title ?? '').length > LONG_TITLE;
    const wordy = items.length <= 8 && items.some((it) =>
      it.label.length > LONG_LABEL || (it.hint ?? '').length > 2 * LONG_LABEL);
    const g = (this.geo = geometry(items.length, long ? R_IN_LONG : R_IN_MIN, avail, wordy));
    this.el.style.width = `${g.box}px`;
    this.el.style.height = `${g.box}px`;
    this.el.style.setProperty('--rk', g.k.toFixed(3));
    this.svg.setAttribute('viewBox', `0 0 ${g.box} ${g.box}`);
    this.svg.setAttribute('width', String(g.box));
    this.svg.setAttribute('height', String(g.box));
    this.svg.replaceChildren();
    this.overlay.replaceChildren();

    // A dark disc under the wedges: the wedge fill is a thin parchment wash, and
    // over a sunlit courtyard a wash alone leaves the labels unreadable.
    const backing = document.createElementNS(SVG_NS, 'circle');
    backing.setAttribute('class', 'radial-backing');
    backing.setAttribute('cx', String(g.c));
    backing.setAttribute('cy', String(g.c));
    backing.setAttribute('r', String(g.rOut + 3));
    this.svg.appendChild(backing);

    // ONE REASON FOR A SHUT RING is said once, in the hub — not on every wedge.
    const first = items[0]?.hint;
    const shared = items.length > 1 && first
      && items.every((it) => it.disabled && it.hint === first) ? first : null;

    const step = 360 / items.length;
    // The first wedge is CENTRED at 12 o'clock (-90° in SVG's y-down frame);
    // angles grow clockwise.
    const start = -90 - step / 2;
    items.forEach((item, i) => {
      const a0 = start + i * step + GAP_DEG / 2;
      const a1 = start + (i + 1) * step - GAP_DEG / 2;
      this.addWedge(item, a0, a1, (a0 + a1) / 2, shared !== null, items.length);
    });

    this.addHub(frame.title, shared);
    this.fitLabels();
    // A short pop on every ring, root and sub alike (the children animate,
    // never the root: placeAtPointer reads the zoom off the root's rect).
    this.el.classList.remove('radial-anim');
    void this.el.offsetWidth;
    this.el.classList.add('radial-anim');
    if (this.isOpen) this.place();
  }

  /**
   * A label that still will not sit — a word wider than its cell, or more
   * than two lines (three for the hub's title) — steps down a size, twice at
   * most. Measured in the box's own units, so the UI zoom does not matter.
   */
  private fitLabels(): void {
    const fits = (el: HTMLElement, lines: number): boolean => {
      const lh = parseFloat(getComputedStyle(el).lineHeight) || 16;
      const h = el.scrollHeight;
      // One word broken over two lines at its hyphen ("Arm- / wrestle")
      // is a word that does not fit.
      const oneWord = !/\s/.test((el.textContent ?? '').trim());
      return el.scrollWidth <= el.clientWidth + 1 && h <= lh * lines + 2
        && !(oneWord && h > lh * 1.5);
    };
    const fit = (el: HTMLElement | null, lines: number): void => {
      if (!el || fits(el, lines)) return;
      el.classList.add('fit-1');
      if (fits(el, lines)) return;
      el.classList.remove('fit-1');
      el.classList.add('fit-2');
    };
    for (const lab of this.overlay.querySelectorAll<HTMLElement>(
      '.radial-cell:not(.radial-hub-cell) .radial-label')) {
      fit(lab, Number(lab.parentElement?.dataset.lines ?? 2));
    }
    const title = this.overlay.querySelector<HTMLElement>('.radial-hub-cell .radial-title');
    fit(title, (title?.textContent ?? '').length > LONG_TITLE ? 4 : 3);
  }

  private addWedge(item: WheelItem, a0: number, a1: number, mid: number,
                   hintInHub: boolean, count: number): void {
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('class', 'radial-wedge' + (item.disabled ? ' disabled' : '')
      + (item.warn ? ' warn' : ''));
    const g = this.geo;
    path.setAttribute('d', wedgePath(g, a0, a1));
    this.svg.appendChild(path);

    const rim = document.createElementNS(SVG_NS, 'path');
    rim.setAttribute('class', 'radial-rim' + (item.warn ? ' warn' : ''));
    rim.setAttribute('d', rimPath(g, a0, a1));
    this.svg.appendChild(rim);

    if (item.sub) {
      const chev = document.createElementNS(SVG_NS, 'path');
      chev.setAttribute('class', 'radial-chevron' + (item.disabled ? ' disabled' : '')
        + (item.warn ? ' warn' : ''));
      chev.setAttribute('d', chevronPath(g, mid));
      this.svg.appendChild(chev);
    }

    const at = polar(g, mid, g.rLabel);
    const cell = document.createElement('div');
    cell.className = 'radial-cell' + (item.warn ? ' warn' : '')
      + (item.disabled ? ' disabled' : '') + (item.sub ? ' has-sub' : '');
    cell.dataset.label = item.label;
    cell.style.left = `${at.x.toFixed(1)}px`;
    cell.style.top = `${at.y.toFixed(1)}px`;
    // The cell is as wide as its own wedge allows at that point; a side
    // wedge of a small ring (tall, not wide) may take a third line.
    const w = clamp(roomAt(g, count, mid, !!item.sub), CELL_MIN * g.k, CELL_MAX * g.k);
    cell.style.width = `${Math.round(w)}px`;
    const sideways = count <= 6 && Math.abs(Math.cos((mid * Math.PI) / 180)) > 0.7;
    cell.dataset.lines = sideways ? '3' : '2';

    if (item.icon) {
      const ico = document.createElement('div');
      ico.className = 'radial-icon';
      ico.innerHTML = iconSvg(item.icon);
      cell.appendChild(ico);
    }
    const lab = document.createElement('div');
    lab.className = 'radial-label';
    lab.textContent = item.label;
    cell.appendChild(lab);
    if (item.hint && !hintInHub) {
      const hint = document.createElement('div');
      hint.className = 'radial-hint';
      hint.textContent = item.hint;
      cell.appendChild(hint);
    }
    this.overlay.appendChild(cell);

    if (item.disabled) return;

    // The label is pointer-transparent, so hover lives on the wedge and is
    // mirrored onto the cell by hand.
    path.addEventListener('pointerenter', () => {
      path.classList.add('is-hover');
      rim.classList.add('is-hover');
      cell.classList.add('is-hover');
      if (item.onHover) {
        this.hoverOff?.();
        this.hoverOff = () => item.onHover?.(false);
        item.onHover(true);
      }
    });
    path.addEventListener('pointerleave', () => {
      path.classList.remove('is-hover');
      rim.classList.remove('is-hover');
      cell.classList.remove('is-hover');
      if (item.onHover) {
        item.onHover(false);
        this.hoverOff = null;
      }
    });

    if (item.sub) {
      const children = item.sub;
      const label = item.label;
      path.addEventListener('click', (e) => {
        e.stopPropagation();
        this.stack.push({ title: label, items: children });
        this.render();
      });
    } else {
      // hide() THEN action(), as ContextMenu does: an action that opens a panel
      // must not find the wheel still standing over it.
      path.addEventListener('click', () => {
        this.hide();
        item.action?.();
      });
    }
  }

  /** The centre: the title, or in a sub-ring the way back out of it — with
   *  the ring it came from named under it (whose Combat this is), and the one
   *  reason a wholly shut ring gives. */
  private addHub(title: string | null, sharedHint: string | null): void {
    const isSub = this.stack.length > 1;
    const g = this.geo;
    const circle = document.createElementNS(SVG_NS, 'circle');
    circle.setAttribute('class', 'radial-hub' + (isSub ? ' back' : ''));
    circle.setAttribute('cx', String(g.c));
    circle.setAttribute('cy', String(g.c));
    circle.setAttribute('r', String(g.rIn));
    this.svg.appendChild(circle);
    const ring = document.createElementNS(SVG_NS, 'circle');
    ring.setAttribute('class', 'radial-hub-ring');
    ring.setAttribute('cx', String(g.c));
    ring.setAttribute('cy', String(g.c));
    ring.setAttribute('r', String(Math.max(8, g.rIn - 5 * g.k)));
    this.svg.appendChild(ring);

    const cell = document.createElement('div');
    // A big ring's wide hub (a full ring's ~130px) carries its title larger.
    cell.className = 'radial-cell radial-hub-cell' + (g.rIn / g.k > 100 ? ' hub-wide' : '');
    cell.style.left = `${g.c}px`;
    cell.style.top = `${g.c}px`;
    cell.style.width = `${Math.round(Math.min(180 * g.k, 2 * g.rIn - 18 * g.k))}px`;
    if (isSub) {
      const back = document.createElement('div');
      back.className = 'radial-back';
      back.textContent = '‹ Back';
      cell.appendChild(back);
    }
    if (title) {
      const h = document.createElement('div');
      h.className = 'radial-title' + (title.length > LONG_TITLE ? ' long' : '');
      h.textContent = title;
      cell.appendChild(h);
    }
    const parent = isSub ? this.stack[this.stack.length - 2]?.title : null;
    if (parent && parent !== title) {
      const crumb = document.createElement('div');
      crumb.className = 'radial-crumb';
      crumb.textContent = parent;
      cell.appendChild(crumb);
    }
    if (sharedHint) {
      const why = document.createElement('div');
      why.className = 'radial-hub-hint';
      why.textContent = sharedHint;
      cell.appendChild(why);
    }
    this.overlay.appendChild(cell);

    if (!isSub) return;
    circle.addEventListener('pointerenter', () => {
      circle.classList.add('is-hover');
      cell.classList.add('is-hover');
    });
    circle.addEventListener('pointerleave', () => {
      circle.classList.remove('is-hover');
      cell.classList.remove('is-hover');
    });
    circle.addEventListener('click', (e) => {
      e.stopPropagation();
      this.stack.pop();
      this.render();
    });
  }
}

/**
 * Pass-through for the wheel builders: they hold plain option records and this
 * hands them over as WheelItems without each builder importing the shape.
 */
export function wheelFromMenuItems(
  items: {
    label: string;
    action?: () => void;
    sub?: any[];
    warn?: boolean;
    disabled?: boolean;
    hint?: string;
    icon?: string;
  }[],
): WheelItem[] {
  return items.map((it) => ({
    label: it.label,
    icon: it.icon,
    action: it.action,
    sub: it.sub ? wheelFromMenuItems(it.sub) : undefined,
    warn: it.warn,
    disabled: it.disabled,
    hint: it.hint,
  }));
}
