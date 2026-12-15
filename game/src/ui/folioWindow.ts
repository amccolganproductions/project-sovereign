import type { BackendAPI } from '../net/BackendAPI';
import { ModalFrame } from './ModalFrame';
import { iconSvg } from './icons';
import { portraitEl } from './portrait';
import { shieldSvg } from './heraldry/index';
import { armsTitle, titleArmsOf } from './heraldry/armsResolver';

/**
 * THE FOLIO WINDOW — the two-page book the Letters window (realm statecraft
 * 1.6) set down, shared by the windows that came after it: Realms & Rulers
 * (R), the Council (N) and the Prisoners (wave 2, 2.3/2.4).
 *
 * One skeleton (the gilt frame and its corners, the small-caps kicker over
 * the lozenge rule, a sub line, the left and right pages), one keyboard law
 * (Escape closes the TOP window only; while one is up it owns the keys, so
 * nothing fires in the world beneath a book), one armed two-step chip, one
 * inline note, one face. Every window wears `.lw` so the Letters window's
 * rows, rings, chips and notes apply unchanged; what is its own is prefixed
 * (`rw-`, `cw-`, `pw-`) in folio.css.
 *
 * The book law, as the Letters window keeps it: it SHOWS, and the lord may
 * ACT on it, but it never prompts — an irreversible act is a two-step armed
 * chip, its answer written inline beside it; a redraw keeps both pages'
 * scroll.
 */

export const esc = (s: string | number | null | undefined): string =>
  String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

export const ico = (name: string, cls = ''): string =>
  `<span class="fo-ico${cls ? ` ${cls}` : ''}" aria-hidden="true">${iconSvg(name)}</span>`;

export const cap = (s: string): string => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

/** "he is a child" -> "He is a child." */
export const sentence = (s: string): string => {
  const t = (s ?? '').trim();
  if (!t) return '';
  return cap(t) + (/[.!?…]$/.test(t) ? '' : '.');
};

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
  'September', 'October', 'November', 'December'];

/** A python date ordinal as "3 March 1067" (the Letters window's reckoning). */
export function dateText(ord: number | null | undefined): string {
  if (ord == null || !Number.isFinite(ord) || ord <= 0) return '';
  const d = new Date(Date.UTC(1970, 0, 1) + (ord - 719163) * 86_400_000);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** "1 day", "12 days". */
export const days = (n: number): string => `${n} day${n === 1 ? '' : 's'}`;

/** Worldgen doubles a realm's style now and then ("Kingdom of Kingdom of
 *  Bayness"); rulers_api cleans it, the council's targets do not. */
export const cleanStyle = (s: string): string =>
  (s ?? '').replace(/^(Empire|Kingdom|Duchy|County) of \1 of /i, '$1 of ');

/** diplomacy.label_of's mask for a name the lord does not know. */
export const UNKNOWN_NAME = 'a name unknown to you';

export interface Note {
  text: string;
  ok: boolean;
}

/** What a section is and how it works, behind its (i): one plain sentence of
 *  what it is, then the workings, a line a fact. Plain words, the code's
 *  numbers — never the book's own voice. */
export interface InfoCard {
  title: string;
  what: string;
  how?: string[];
}

/** A face placeholder; `hydrateFaces` swaps it for the one portrait builder
 *  (ui/portrait.ts), so `.hud-portrait.has-face` means the same thing here
 *  as in the HUD — and the portrait probe can count it. */
export function faceSlot(cid: string, name: string, size: '' | 'sm' | 'lg' = '', noble = true,
                         declared = false): string {
  return (
    `<span class="fw-face${size ? ` fw-face-${size}` : ''}" data-face="${esc(cid)}" data-name="${esc(name)}"` +
    `${noble ? ' data-noble="1"' : ''}${declared ? ' data-declared="1"' : ''}></span>`
  );
}

/** A title's own arms (heraldry P3), `px` tall; `hydrateFaces` fills it.
 *  The slot holds its size from the first paint, so a row does not jump when
 *  the shield arrives. Titles' arms are public. */
export function titleArmsSlot(tid: string, px: number): string {
  return `<span class="fw-arms" data-title-arms="${esc(tid)}" data-px="${px}" ` +
    `style="width:${Math.round((px * 100) / 120)}px;height:${px}px"></span>`;
}

/** Fill every face slot under `host`. A name the lord does not know shows no
 *  face (the portrait would say who): initials of "?" only. */
export function hydrateFaces(host: HTMLElement, base: string | null): void {
  if (base) {
    for (const slot of host.querySelectorAll<HTMLElement>('.fw-arms:not([data-done])')) {
      slot.dataset.done = '1';
      const px = Number(slot.dataset.px) || 24;
      void titleArmsOf(base, slot.dataset.titleArms ?? '').then((e) => {
        if (!e || !slot.isConnected) return;
        slot.classList.add('has-arms');
        slot.title = armsTitle(e);
        slot.innerHTML = shieldSvg(e.arms, px);
      });
    }
  }
  for (const slot of host.querySelectorAll<HTMLElement>('.fw-face:not([data-done])')) {
    const cid = slot.dataset.face ?? '';
    const name = slot.dataset.name ?? '';
    const unknown = !name || name === UNKNOWN_NAME;
    const px = slot.classList.contains('fw-face-sm') ? 30
      : slot.classList.contains('fw-face-lg') ? 60 : 40;
    const el = portraitEl(cid || 'unknown', unknown ? '?' : name, slot.dataset.noble === '1', {
      base: base ?? undefined,
      noImage: unknown || !cid || !base,
      px,
      armsDeclared: slot.dataset.declared === '1',
    });
    slot.dataset.done = '1';
    slot.replaceChildren(el);
  }
}

/** The open folio windows, oldest first — Escape closes only the top one. */
const STACK: FolioWindow[] = [];

/** Is a book other than `w` up? (A page docked beside the talk never comes back over one.) */
export function folioUpBesides(w: FolioWindow): boolean {
  return STACK.some((x) => x !== w);
}

export abstract class FolioWindow {
  protected readonly modal: ModalFrame;
  protected readonly frame: HTMLElement;
  protected api: BackendAPI | null = null;
  protected pushEvent: (text: string) => void = () => undefined;
  protected readonly notes = new Map<string, Note>();
  protected busy = false;
  /** Bumped on every open/close: a late fetch from an old open is dropped. */
  protected seq = 0;
  private readonly parent: HTMLElement;
  /** The (i) cards' one floating box, and the card a click pinned open. */
  private readonly tip: HTMLElement;
  private tipKey = '';
  private tipIdx = 0;
  private tipAnchor: HTMLElement | null = null;
  private tipPinned = false;

  constructor(
    parent: HTMLElement,
    private readonly opts: { cls: string; prefix: string; label: string; kicker: string; hotkey?: string },
  ) {
    this.parent = parent;
    this.modal = new ModalFrame(parent, { extraClass: `fw-panel ${opts.cls}`, maxWidth: 1180 });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'lw', 'fw', opts.prefix);
    this.frame.setAttribute('role', 'dialog');
    this.frame.setAttribute('aria-label', opts.label);
    this.frame.tabIndex = -1;
    this.modal.onClose(() => {
      this.seq++;
      this.hideInfo();
      const i = STACK.indexOf(this);
      if (i >= 0) STACK.splice(i, 1);
      this.onClosed();
    });
    // Beside the frame, not in it: the pages repaint and scroll under it.
    this.tip = document.createElement('div');
    this.tip.className = 'fo-tip';
    this.tip.id = `${opts.prefix}-tip`;
    this.tip.setAttribute('role', 'tooltip');
    this.modal.root.appendChild(this.tip);
    this.frame.addEventListener('click', (e) => this.dispatch(e));
    this.frame.addEventListener('input', (e) => this.onInput(e));
    // A pinned card stays put while the pointer crosses other (i)s; only a
    // click (or Escape) lets it go.
    this.frame.addEventListener('mouseover', (e) => {
      if (this.tipPinned) return;
      const b = this.infoAt(e.target);
      if (b) this.showInfo(b, false);
      else this.hideInfo();
    });
    this.frame.addEventListener('mouseleave', () => {
      if (!this.tipPinned) this.hideInfo();
    });
    this.frame.addEventListener('focusin', (e) => {
      const b = this.infoAt(e.target);
      if (b && !this.tipPinned && b.matches(':focus-visible')) this.showInfo(b, false);
    });
    this.frame.addEventListener('focusout', () => {
      if (!this.tipPinned) this.hideInfo();
    });
    this.frame.addEventListener('scroll', () => this.replaceInfo(), true);
    window.addEventListener('keydown', (e) => this.onKey(e), true);
  }

  connect(api: BackendAPI, pushEvent: (text: string) => void): void {
    this.api = api;
    this.pushEvent = pushEvent;
  }

  isOpen(): boolean {
    return this.modal.isOpen();
  }

  close(): void {
    if (this.isOpen()) this.modal.close();
  }

  /** Raise the window (or bring it to the top when it is already up). */
  protected show(): boolean {
    const fresh = !this.isOpen();
    if (fresh) this.notes.clear();
    // Same z as every book: the last in the DOM is on top. A window opened
    // from another (the Rulers' "send an embassy") must sit above it.
    this.parent.appendChild(this.modal.root);
    this.modal.show();
    const i = STACK.indexOf(this);
    if (i >= 0) STACK.splice(i, 1);
    STACK.push(this);
    this.mount();
    this.frame.focus({ preventScroll: true });
    return fresh;
  }

  /** Called on any close path (backdrop, ✕, Escape, code). */
  protected onClosed(): void {}

  protected onInput(_e: Event): void {}

  /** Whether a key pressed while this is the top book is the book's: by
   *  default every key (nothing fires in the world beneath a book). A window
   *  docked BESIDE the parley (MattersWindow, docked) lets the parley's own
   *  keys by, so the pen still sends while it is up. Escape is always the
   *  top book's. */
  protected ownsKey(_e: KeyboardEvent): boolean {
    return true;
  }

  protected abstract onAct(el: HTMLElement, d: DOMStringMap): void;

  private dispatch(e: Event): void {
    // An (i) pins its card open (or shut again); any other click lets it go.
    const info = this.infoAt(e.target);
    if (info) {
      if (this.tipPinned && this.tipAnchor === info) this.hideInfo();
      else this.showInfo(info, true);
      return;
    }
    if (this.tipPinned) this.hideInfo();
    const el = (e.target as HTMLElement | null)?.closest('[data-act]') as HTMLElement | null;
    if (!el || (el as HTMLButtonElement).disabled) return;
    if (el.dataset.act === 'close') {
      this.close();
      return;
    }
    this.onAct(el, el.dataset);
  }

  /** Hidden beneath the Map Overlay while a frozen ground scene sits underneath. */
  private isHiddenByMapOverlay(): boolean {
    return (
      document.body.classList.contains('map-overlay-open')
      && this.modal.root.matches('.ccw-panel, .mhw-panel, .pmw-docked')
    );
  }

  private onKey(e: KeyboardEvent): void {
    if (!this.isOpen() || this.isHiddenByMapOverlay()) return;
    const body = document.body.classList;
    // The pause menu and the Controls page sit above every book: theirs.
    if (body.contains('menu-open') || body.contains('controls-open')) return;
    // A dossier opened from a book sits above it (UIOverlay lowers the books
    // beneath the card while it is up) and takes Escape first: its own
    // capture handler is registered earlier, closes it and stops the key.
    const card = document.querySelector<HTMLElement>('.char-card-veil');
    if (card && card.style.display !== 'none') return;
    for (const m of document.querySelectorAll<HTMLElement>('.ctx-menu, .radial-menu')) {
      if (m.style.display !== 'none') return;
    }
    let topActive: FolioWindow | undefined;
    for (let i = STACK.length - 1; i >= 0; i--) {
      if (!STACK[i].isHiddenByMapOverlay()) {
        topActive = STACK[i];
        break;
      }
    }
    if (topActive !== this) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      // An open card takes the first Escape; the book the next.
      if (this.tip.classList.contains('on')) this.hideInfo();
      else this.close();
      return;
    }
    if (!this.ownsKey(e)) return;
    if (/^F\d+$/.test(e.key)) return;
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (!typing && e.key === '?') return;
    // While a book is up it owns the keys: nothing fires in the world beneath.
    // (The HUD's own hotkeys run earlier on the capture path, so R and N
    // still toggle their windows.)
    e.stopImmediatePropagation();
  }

  /** The frame's skeleton — once per open; the pages repaint inside it. */
  private mount(): void {
    if (this.frame.querySelector('.lw-book')) return;
    const p = this.opts.prefix;
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<button class="lw-close" type="button" data-act="close" title="Close (Esc)" aria-label="Close">✕</button>` +
      `<header class="lw-title"><div class="fo-kicker">${esc(this.opts.kicker)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      '<div class="fo-sub lw-sub fw-sub"></div></header>' +
      `<div class="lw-book fw-book ${p}-book">` +
      `<section class="lw-page lw-left fw-left ${p}-left"></section>` +
      `<section class="lw-page lw-right fw-right ${p}-right"></section>` +
      '</div>';
  }

  protected q<T extends HTMLElement = HTMLElement>(sel: string): T | null {
    return this.frame.querySelector(sel) as T | null;
  }

  protected setSub(text: string): void {
    const sub = this.q('.fw-sub');
    if (sub) sub.textContent = text;
  }

  /** Paint a page keeping its scroll (and every inner scroller's). */
  protected paintPage(which: 'left' | 'right', html: string, keepScroll = true): HTMLElement | null {
    const host = this.q(`.fw-${which}`);
    if (!host) return null;
    const keep = keepScroll ? host.scrollTop : 0;
    const inner = keepScroll ? host.querySelector<HTMLElement>('.fw-scroll')?.scrollTop ?? 0 : 0;
    host.innerHTML = html;
    host.scrollTop = keep;
    const sc = host.querySelector<HTMLElement>('.fw-scroll');
    if (sc) sc.scrollTop = inner;
    hydrateFaces(host, this.api?.base ?? null);
    this.replaceInfo();
    return host;
  }

  protected head(icon: string, text: string, count = '', info = ''): string {
    return `<div class="lw-h">${ico(icon)}<span>${esc(text)}</span>${info ? this.info(info) : ''}${count ? `<span class="lw-count">${esc(count)}</span>` : ''}</div>`;
  }

  // ---- the (i): a section's workings, on hover or pinned by a click -------

  /** The card behind an (i); a window that has them overrides this. */
  protected infoCard(_key: string): InfoCard | null {
    return null;
  }

  /** The (i) for a card, or nothing when the window has no such card. */
  protected info(key: string): string {
    const c = this.infoCard(key);
    return c
      ? `<button type="button" class="fo-info" data-info="${esc(key)}" aria-label="${esc(`How it works: ${c.title}`)}" aria-controls="${this.tip.id}">i</button>`
      : '';
  }

  private infoAt(target: EventTarget | null): HTMLElement | null {
    return ((target as HTMLElement | null)?.closest?.('[data-info]') as HTMLElement | null) ?? null;
  }

  /** The same card can stand on many rows (one per county, per loan): the
   *  card follows its own (i), found again by its place among its fellows. */
  private sameInfo(key: string): HTMLElement[] {
    return [...this.frame.querySelectorAll<HTMLElement>(`[data-info="${CSS.escape(key)}"]`)];
  }

  private showInfo(b: HTMLElement, pin: boolean): void {
    const key = b.dataset.info ?? '';
    const c = this.infoCard(key);
    if (!c) return;
    if (this.tipKey !== key) {
      this.tip.innerHTML =
        `<div class="fo-tip-h">${esc(c.title)}</div><p>${esc(c.what)}</p>` +
        (c.how?.length ? `<ul>${c.how.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>` : '');
    }
    const keep = this.tipPinned && this.tipAnchor === b;
    this.releaseAnchor();
    this.tipKey = key;
    this.tipIdx = Math.max(0, this.sameInfo(key).indexOf(b));
    this.tipPinned = pin || keep;
    this.holdAnchor(b);
    this.placeInfo(b);
  }

  protected hideInfo(): void {
    this.releaseAnchor();
    this.tipKey = '';
    this.tipPinned = false;
    this.tip.classList.remove('on');
  }

  private holdAnchor(b: HTMLElement): void {
    this.tipAnchor = b;
    b.classList.toggle('on', this.tipPinned);
    b.setAttribute('aria-describedby', this.tip.id);
  }

  private releaseAnchor(): void {
    const a = this.tipAnchor;
    if (a) {
      a.classList.remove('on');
      a.removeAttribute('aria-describedby');
    }
    this.tipAnchor = null;
  }

  /** After a repaint or a scroll: the card follows its (i); a pinned card finds
   *  it again on the new page; one whose (i) is gone goes with it. */
  private replaceInfo(): void {
    if (!this.tipKey) return;
    let b = this.tipAnchor?.isConnected ? this.tipAnchor : null;
    if (!b && this.tipPinned) b = this.sameInfo(this.tipKey)[this.tipIdx] ?? null;
    if (!b) {
      this.hideInfo();
      return;
    }
    if (b !== this.tipAnchor) this.holdAnchor(b);
    this.placeInfo(b);
  }

  /** Below the (i), else above it, else beside it, kept on screen; out of
   *  sight while its (i) is scrolled out of its page. #ui is zoomed by the UI
   *  scale, so screen pixels become the box's own units. */
  private placeInfo(b: HTMLElement): void {
    const tip = this.tip;
    const r = b.getBoundingClientRect();
    const page = b.closest<HTMLElement>('.fw-scroll, .lw-page')?.getBoundingClientRect();
    if (page && (r.bottom < page.top || r.top > page.bottom)) {
      tip.classList.remove('on');
      return;
    }
    tip.classList.add('on');
    const w = tip.offsetWidth;
    const z = w ? tip.getBoundingClientRect().width / w || 1 : 1;
    const h = tip.offsetHeight;
    const vw = window.innerWidth / z;
    const vh = window.innerHeight / z;
    let x = r.left / z - 14;
    let y = r.bottom / z + 8;
    if (y + h > vh - 8) {
      y = r.top / z - h - 8;
      if (y < 8) {
        // Too tall for either side of the row: stand beside the (i) instead.
        x = r.right / z + 10 + w <= vw - 8 ? r.right / z + 10 : r.left / z - w - 10;
        y = (r.top + r.bottom) / 2 / z - h / 2;
      }
    }
    x = Math.max(8, Math.min(vw - w - 8, x));
    y = Math.max(8, Math.min(vh - h - 8, y));
    tip.style.left = `${x.toFixed(1)}px`;
    tip.style.top = `${y.toFixed(1)}px`;
  }

  protected noteHtml(key: string): string {
    const n = this.notes.get(key);
    return n ? `<div class="lw-note ${n.ok ? 'ok' : 'err'}">${esc(n.text)}</div>` : '';
  }

  /** A two-step chip: the first press arms it for six seconds. */
  protected armed(el: HTMLElement, again = 'Again to do it'): boolean {
    if (el.dataset.armed === '1') return true;
    const label = el.textContent ?? '';
    el.dataset.armed = '1';
    el.classList.add('armed');
    el.textContent = again;
    window.setTimeout(() => {
      if (!el.isConnected) return;
      el.dataset.armed = '';
      el.classList.remove('armed');
      el.textContent = label;
    }, 6000);
    return false;
  }

  /** Write an act's answer beside its control and into the chronicle. */
  protected answerNote(key: string, r: { ok: boolean; reason?: string; error?: string; lines?: string[] }, okText: string): void {
    if (r.ok) {
      for (const line of r.lines ?? []) this.pushEvent(`(${line})`);
      this.notes.set(key, { text: (r.lines ?? []).join(' ') || okText, ok: true });
    } else {
      const why = r.reason || r.error || 'it could not be done';
      this.notes.set(key, { text: sentence(why), ok: false });
    }
  }
}
