import { placeAtPointer } from './uiZoom';
import { registerZoomedLayer } from '../core/settings';
import { iconSvg } from './icons';

export interface MenuItem {
  label: string;
  /** Required unless `sub` is present. */
  action?: () => void;
  /** One level of children: clicking re-renders the list in place with a
   *  '‹ Back' row. No hover flyouts — edge geometry and pointer races are
   *  framework we don't need. */
  sub?: MenuItem[];
  /** Renders a ' ⚠' suffix; the string becomes the hover tooltip. */
  warn?: string | null;
  /** Small grey second line under the label ("quietly — if your luck holds"). */
  hint?: string | null;
  /** The row's hover tooltip (a `warn` row's own tooltip wins). */
  title?: string | null;
  /** Dimmed and unclickable — pair with `hint` for the honest "why not". */
  disabled?: boolean;
  /** A key into icons.ts drawn before the label; an unknown key draws an
   *  empty slot, so the labels of a section still line up. */
  icon?: string;
  /** The section the row belongs to. A thin divider is drawn wherever it
   *  changes between two rows — so the tier groups by giving neighbours the
   *  same word, and an ungrouped list renders exactly as it always did. */
  group?: string;
}

/** The card's head, beside the title: a face (a portrait, else an icon) and
 *  one line of state ("Walks with you", "Shut", "At the hearth"). */
export interface MenuHeader {
  /** A portrait URL. A failed load (no painted face yet) swaps in `icon`. */
  portrait?: string | null;
  icon?: string | null;
  state?: string | null;
}

interface Page {
  items: MenuItem[];
  /** The row that opened this page — the back row names it. */
  from: string | null;
}

/**
 * The right-click menu: a small parchment card at the cursor. Tiers decide
 * the items ("Move here", "Hail them", "Sit here"…); this only renders.
 * Closes on selection, click-away, or Escape (Escape in a sub-page steps
 * back first). Right-DRAG still rotates the camera — tiers only open this on
 * a drag-free right click.
 *
 * KEYBOARD: ↑/↓ walk the rows, Enter takes one, → opens a branch, ← or
 * Backspace steps back. The keys are read on the window while the card is
 * open and the DOM focus is never moved — the parley's caret stays where it
 * was (the focus law the act lane keeps too).
 */
export class ContextMenu {
  private readonly el: HTMLElement;
  private title: string | null = null;
  private header: MenuHeader | null = null;
  private stack: Page[] = [];
  /** Where the pointer asked for the card, so a sub-page of another size is
   *  re-clamped from the same point rather than from where the last one sat. */
  private at = { x: 0, y: 0 };
  /** The keyboard's row (an index into `rows`), -1 until a key is pressed. */
  private active = -1;
  private rows: { btn: HTMLButtonElement; item: MenuItem }[] = [];

  constructor(parent: HTMLElement, extraClass?: string) {
    this.el = document.createElement('div');
    this.el.className = extraClass ? `ctx-menu ${extraClass}` : 'ctx-menu';
    this.el.style.display = 'none';
    this.el.setAttribute('role', 'menu');
    parent.appendChild(this.el);
    // A menu mounted straight on <body> (the text Cut/Copy/Paste menu, installed
    // at boot before #ui exists) sits outside every zoomed box, so it takes the
    // UI scale itself (bug inbox 10-21: unscaled at 5120x2160).
    if (parent === document.body) registerZoomedLayer(this.el);
    window.addEventListener(
      'pointerdown',
      (e) => {
        if (!this.el.contains(e.target as Node)) this.hide();
      },
      true,
    );
    window.addEventListener('keydown', (e) => this.onKey(e), true);
  }

  get isOpen(): boolean {
    return this.el.style.display !== 'none';
  }

  show(
    x: number,
    y: number,
    title: string | null,
    items: MenuItem[],
    header?: MenuHeader | null,
  ): void {
    if (items.length === 0) {
      this.hide();
      return;
    }
    this.title = title;
    this.header = header ?? null;
    this.stack = [{ items, from: null }];
    this.at = { x, y };
    this.render(null);
    // SHOWN FIRST, THEN PLACED. The cursor arrives in real screen pixels and
    // this list lives inside `#ui { zoom }`, so writing clientX straight into
    // `left` opened the menu a hand's width from the pointer at 130% — the
    // same one line of settings that used to carry the face-pips off their
    // heads. placeAtPointer divides it back out; it has to measure the box to
    // do that, and a `display: none` box has no width to measure.
    this.el.style.display = '';
    this.place();
  }

  /** Clamp by the card's REAL laid-out size (its own units, as
   *  placeAtPointer wants) — not a guessed row height, which let a card of
   *  hinted rows run off the bottom of the screen. */
  private place(): void {
    const width = this.el.offsetWidth || 240;
    const height = this.el.offsetHeight || 200;
    placeAtPointer(this.el, this.at.x, this.at.y, { width, height });
  }

  private onKey(e: KeyboardEvent): void {
    if (!this.isOpen) return;
    const k = e.key;
    if (k === 'Escape') {
      // A sub-page steps back; the root closes. Both stop the key, or the
      // same press fell through and opened the pause menu / closed a panel.
      e.preventDefault();
      e.stopImmediatePropagation();
      if (this.stack.length > 1) this.back();
      else this.hide();
      return;
    }
    if (k === 'ArrowDown' || k === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      this.step(k === 'ArrowDown' ? 1 : -1);
      return;
    }
    const typing = e.target instanceof HTMLElement
      && (e.target.isContentEditable || /^(INPUT|TEXTAREA)$/.test(e.target.tagName));
    if ((k === 'ArrowLeft' || (k === 'Backspace' && !typing)) && this.stack.length > 1) {
      e.preventDefault();
      e.stopPropagation();
      this.back();
      return;
    }
    // Enter / → only once the keyboard holds a row: a bare Enter belongs to
    // whatever the player was typing into.
    if (this.active < 0) return;
    const row = this.rows[this.active];
    if (!row) return;
    if (k === 'Enter' || (k === 'ArrowRight' && row.item.sub)) {
      e.preventDefault();
      e.stopPropagation();
      this.take(row.item);
    }
  }

  private step(dir: number): void {
    const n = this.rows.length;
    if (!n) return;
    let i = this.active;
    for (let tries = 0; tries < n; tries++) {
      i = i < 0 ? (dir > 0 ? 0 : n - 1) : (i + dir + n) % n;
      if (!this.rows[i].item.disabled) break;
    }
    this.setActive(i);
  }

  private setActive(i: number): void {
    this.rows.forEach((r, j) => r.btn.classList.toggle('is-active', j === i));
    this.active = i;
  }

  private take(item: MenuItem): void {
    if (item.disabled) return;
    if (item.sub) {
      this.stack.push({ items: item.sub, from: item.label });
      this.render('in');
      return;
    }
    this.hide();
    item.action?.();
  }

  private back(): void {
    if (this.stack.length <= 1) return;
    this.stack.pop();
    this.render('back');
  }

  private render(slide: 'in' | 'back' | null): void {
    const page = this.stack[this.stack.length - 1];
    if (!page) return;
    this.el.replaceChildren();
    this.rows = [];
    this.active = -1;

    if (this.title) {
      const head = document.createElement('div');
      head.className = 'ctx-head';
      const h = this.header;
      if (h && (h.portrait || h.icon)) {
        const face = document.createElement('div');
        face.className = 'ctx-face';
        const drawIcon = (): void => {
          face.classList.add('ctx-face-icon');
          face.innerHTML = iconSvg(h.icon ?? 'more');
        };
        if (h.portrait) {
          const img = document.createElement('img');
          img.alt = '';
          img.addEventListener('error', () => {
            img.remove();
            drawIcon();
          });
          img.src = h.portrait;
          face.appendChild(img);
        } else drawIcon();
        head.appendChild(face);
      }
      const words = document.createElement('div');
      words.className = 'ctx-head-text';
      const t = document.createElement('div');
      t.className = 'ctx-title';
      t.textContent = this.title;
      words.appendChild(t);
      if (h?.state) {
        const s = document.createElement('div');
        s.className = 'ctx-state';
        s.textContent = h.state;
        words.appendChild(s);
      }
      head.appendChild(words);
      this.el.appendChild(head);
    }

    const body = document.createElement('div');
    body.className = 'ctx-body' + (slide === 'in' ? ' ctx-slide-in' : slide === 'back' ? ' ctx-slide-back' : '');
    if (page.from !== null) {
      const back = document.createElement('button');
      back.className = 'ctx-item ctx-back';
      back.type = 'button';
      back.textContent = `‹ ${page.from.replace(/…$/, '')}`;
      back.title = 'Back';
      back.addEventListener('click', (e) => {
        e.stopPropagation();
        this.back();
      });
      body.appendChild(back);
    }
    const anyIcon = page.items.some((it) => it.icon);
    let lastGroup: string | undefined;
    page.items.forEach((item, idx) => {
      if (idx > 0 && item.group !== lastGroup) {
        const sep = document.createElement('div');
        sep.className = 'ctx-sep';
        sep.setAttribute('role', 'separator');
        body.appendChild(sep);
      }
      lastGroup = item.group;
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('role', 'menuitem');
      b.className = 'ctx-item' + (item.disabled ? ' disabled' : '') + (item.warn ? ' warn' : '');
      if (anyIcon) {
        const ico = document.createElement('span');
        ico.className = 'ctx-icon';
        ico.innerHTML = item.icon ? iconSvg(item.icon) : '';
        b.appendChild(ico);
      }
      const text = document.createElement('span');
      text.className = 'ctx-text';
      const lab = document.createElement('span');
      lab.className = 'ctx-label';
      lab.textContent = item.label + (item.warn ? ' ⚠' : '');
      text.appendChild(lab);
      if (item.hint) {
        const hint = document.createElement('span');
        hint.className = 'ctx-hint';
        hint.textContent = item.hint;
        text.appendChild(hint);
      }
      b.appendChild(text);
      if (item.sub) {
        const more = document.createElement('span');
        more.className = 'ctx-more';
        more.textContent = '›';
        b.appendChild(more);
      }
      if (item.title) b.title = item.title;
      if (item.warn) b.title = item.warn;
      const at = this.rows.length;
      this.rows.push({ btn: b, item });
      if (item.disabled) {
        b.disabled = true;
      } else {
        b.addEventListener('pointerenter', () => this.setActive(at));
        b.addEventListener('click', (e) => {
          if (item.sub) e.stopPropagation();
          this.take(item);
        });
      }
      body.appendChild(b);
    });
    this.el.appendChild(body);
    if (this.isOpen) this.place();
  }

  hide(): void {
    this.el.style.display = 'none';
    this.rows = [];
    this.active = -1;
  }
}
