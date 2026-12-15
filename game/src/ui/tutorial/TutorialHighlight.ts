/**
 * Gold pulsing highlight ring over real `#ui` controls (`pointer-events: none`)
 * plus shared safe DOM helpers (`[[Key]]` keycaps and folio ornaments).
 */
import { iconSvg } from '../icons';
import { zoomOf } from '../uiZoom';

const KEYCAP_RE = /\[\[([^\[\]]+)\]\]/g;
const TICK_MS = 140;
const RING_PAD = 4;

/** Compact typed element builder (reduces DOM boilerplate across tutorial UI). */
export function mkEl<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  cls = '',
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Button builder with type="button" and click handler. */
export function mkBtn(
  cls: string,
  text: string,
  onClick: () => void,
  title?: string,
): HTMLButtonElement {
  const b = mkEl('button', cls, text);
  b.type = 'button';
  if (title) b.title = title;
  b.addEventListener('click', onClick);
  return b;
}

/** Convert `[[Key]]` tokens into `<kbd class="cm-kbd">` nodes safely (no innerHTML). */
export function renderRichText(text: string): DocumentFragment {
  const frag = document.createDocumentFragment();
  KEYCAP_RE.lastIndex = 0;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = KEYCAP_RE.exec(text)) !== null) {
    if (match.index > cursor) {
      frag.appendChild(document.createTextNode(text.slice(cursor, match.index)));
    }
    frag.appendChild(mkEl('kbd', 'cm-kbd', match[1].trim()));
    cursor = match.index + match[0].length;
  }
  if (cursor < text.length) frag.appendChild(document.createTextNode(text.slice(cursor)));
  return frag;
}

/** Replace element contents with `[[Key]]`-formatted DOM nodes. */
export function setRichText(el: HTMLElement, text: string): void {
  el.textContent = '';
  el.appendChild(renderRichText(text));
}

/** Folio SVG icon wrapper reusing `ui/icons`. */
export function foIconEl(name: string, cls = ''): HTMLSpanElement {
  const span = mkEl('span', cls ? `fo-ico ${cls}` : 'fo-ico');
  span.setAttribute('aria-hidden', 'true');
  span.innerHTML = iconSvg(name) || iconSvg('journal');
  return span;
}

/** Folio top corner flourishes matching `ControlsSheet` and the parley frame. */
export function appendFolioCorners(host: HTMLElement): void {
  for (const side of ['fo-corner-l', 'fo-corner-r'] as const) {
    const corner = mkEl('span', `fo-corner ${side}`);
    corner.setAttribute('aria-hidden', 'true');
    corner.innerHTML = iconSvg('flourish');
    host.appendChild(corner);
  }
}

/** Ornamental hairline-lozenge-hairline divider matching `ControlsSheet`. */
export function createFolioDivider(extra = ''): HTMLDivElement {
  const div = mkEl('div', extra ? `fo-div ${extra}` : 'fo-div');
  div.setAttribute('aria-hidden', 'true');
  div.appendChild(foIconEl('lozenge'));
  return div;
}

/**
 * Live gold pulsing highlight ring placed in `#ui`'s zoomed coordinate space.
 * Clicks pass straight through (`pointer-events: none`) to the real control.
 */
export class TutorialHighlight {
  private readonly ring: HTMLDivElement;
  private selector: string | null = null;
  private rafId: number | null = null;
  private lastTick = 0;
  private active = false;
  private readonly onViewportChange = (): void => this.measureNow();

  constructor(private readonly parent: HTMLElement) {
    this.ring = mkEl('div', 'tut-highlight');
    this.ring.setAttribute('aria-hidden', 'true');
    this.ring.hidden = true;
    this.parent.appendChild(this.ring);
  }

  /** Track the first visible non-zero element matching `selector`, or hide if null. */
  setTarget(selector: string | null): void {
    const next = selector?.trim() || null;
    if (next === this.selector) {
      if (next) this.measureNow();
      return;
    }
    this.selector = next;
    if (!next) {
      this.stopTracking();
      this.ring.hidden = true;
      return;
    }
    this.startTracking();
    this.measureNow();
  }

  destroy(): void {
    this.stopTracking();
    this.selector = null;
    this.ring.remove();
  }

  private startTracking(): void {
    if (this.active) return;
    this.active = true;
    window.addEventListener('resize', this.onViewportChange);
    window.addEventListener('scroll', this.onViewportChange, true);
    this.lastTick = 0;
    const loop = (now: number): void => {
      if (!this.active) return;
      if (now - this.lastTick >= TICK_MS) {
        this.lastTick = now;
        this.measureNow();
      }
      this.rafId = window.requestAnimationFrame(loop);
    };
    this.rafId = window.requestAnimationFrame(loop);
  }

  private stopTracking(): void {
    if (!this.active) return;
    this.active = false;
    window.removeEventListener('resize', this.onViewportChange);
    window.removeEventListener('scroll', this.onViewportChange, true);
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  private findVisibleTarget(selector: string): HTMLElement | null {
    let nodes: NodeListOf<HTMLElement>;
    try {
      nodes = this.parent.querySelectorAll<HTMLElement>(selector);
    } catch {
      return null;
    }
    for (const el of nodes) {
      if (!el.isConnected || el.hidden) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth || r.top >= window.innerHeight) {
        continue;
      }
      const st = window.getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') continue;
      return el;
    }
    return null;
  }

  private measureNow(): void {
    const b = document.body.classList;
    if (!this.selector || b.contains('menu-open') || b.contains('controls-open') || b.contains('codex-open')) {
      this.ring.hidden = true;
      return;
    }
    const target = this.findVisibleTarget(this.selector);
    if (!target) {
      this.ring.hidden = true;
      return;
    }
    const z = zoomOf(this.parent);
    const pRect = this.parent.getBoundingClientRect();
    const tRect = target.getBoundingClientRect();
    const left = (tRect.left - pRect.left) / z - RING_PAD;
    const top = (tRect.top - pRect.top) / z - RING_PAD;
    const width = tRect.width / z + RING_PAD * 2;
    const height = tRect.height / z + RING_PAD * 2;
    if (!Number.isFinite(left) || !Number.isFinite(top) || width < 4 || height < 4) {
      this.ring.hidden = true;
      return;
    }
    const br = window.getComputedStyle(target).borderRadius;
    const round =
      Math.abs(width - height) < 6 &&
      (br === '50%' ||
        parseFloat(br) >= Math.min(tRect.width, tRect.height) / (2 * z) - 2 ||
        target.classList.contains('hud-portrait') ||
        target.classList.contains('hud-portrait-btn'));
    this.ring.classList.toggle('tut-hl-round', round);
    this.ring.style.left = `${left.toFixed(1)}px`;
    this.ring.style.top = `${top.toFixed(1)}px`;
    this.ring.style.width = `${width.toFixed(1)}px`;
    this.ring.style.height = `${height.toFixed(1)}px`;
    this.ring.hidden = false;
  }
}
