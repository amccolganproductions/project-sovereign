const ESC_STACK: ModalFrame[] = [];
let escWired = false;

function anyVisible(sel: string): boolean {
  return Array.from(document.querySelectorAll<HTMLElement>(sel)).some(
    (n) => n.style.display !== 'none' && !n.hidden,
  );
}

/** Close the topmost open esc-managed ModalFrame; returns true if one closed. */
export function closeTopModal(): boolean {
  while (ESC_STACK.length > 0) {
    const top = ESC_STACK[ESC_STACK.length - 1];
    if (top.isOpen()) {
      top.close();
      return true;
    }
    ESC_STACK.pop();
  }
  return false;
}

function wireEsc(): void {
  if (escWired) return;
  escWired = true;
  window.addEventListener(
    'keydown',
    (e) => {
      if (e.key !== 'Escape' || ESC_STACK.length === 0) return;
      const b = document.body.classList;
      if (b.contains('menu-open') || b.contains('controls-open')) return;
      if (anyVisible('.char-card-veil, .ctx-menu, .radial-menu')) return;
      if (closeTopModal()) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    },
    true,
  );
}

/**
 * The trip-planner-frame modal veil shared by the record panels (Trade,
 * Ledger, Letter, Justice…). One place owns the veil + frame scaffold, the
 * backdrop pointerdown-to-close, optional Escape dismissal, and the ✕ wiring;
 * each panel supplies only its body/foot markup.
 */
export class ModalFrame {
  /** The full-screen veil: `trip-planner <extraClass>`. */
  readonly root: HTMLElement;
  /** The parchment frame the panel renders into: `.tp-frame`. */
  readonly frame: HTMLElement;
  private readonly parent: HTMLElement;
  private readonly escClose: boolean;
  private onCloseFn: (() => void) | null = null;

  constructor(parent: HTMLElement, opts: { extraClass: string; maxWidth: number; escClose?: boolean }) {
    this.parent = parent;
    this.escClose = !!opts.escClose;
    this.root = document.createElement('div');
    this.root.className = `trip-planner ${opts.extraClass}`;
    this.root.style.display = 'none';
    this.root.innerHTML = `<div class="tp-frame" style="max-width:${opts.maxWidth}px"></div>`;
    parent.appendChild(this.root);
    this.frame = this.root.querySelector('.tp-frame') as HTMLElement;
    this.root.addEventListener('pointerdown', (e) => {
      if (e.target === this.root) this.close();
    });
    if (this.escClose) wireEsc();
  }

  /** Reset transient state on ANY close path (backdrop, ✕, Escape, or panel code). */
  onClose(fn: () => void): void {
    this.onCloseFn = fn;
  }

  show(): void {
    if (this.escClose) {
      this.parent.appendChild(this.root);
      const i = ESC_STACK.indexOf(this);
      if (i >= 0) ESC_STACK.splice(i, 1);
      ESC_STACK.push(this);
    }
    this.root.style.display = 'flex';
  }

  close(): void {
    const i = ESC_STACK.indexOf(this);
    if (i >= 0) ESC_STACK.splice(i, 1);
    if (this.root.style.display === 'none') return;
    this.root.style.display = 'none';
    this.onCloseFn?.();
  }

  isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /**
   * Replace the frame with a fresh `tp-head` (escaped title + ✕) and the
   * panel's own markup, then re-wire the ✕ — the pattern every panel's
   * open()/render() used by hand.
   */
  setContent(title: string, html: string): void {
    this.frame.innerHTML =
      `<div class="tp-head"><span class="tp-title">${escapeHtml(title)}</span>
        <button class="tp-close" title="Close">✕</button></div>` + html;
    (this.frame.querySelector('.tp-close') as HTMLElement | null)?.addEventListener('click', () =>
      this.close(),
    );
  }
}

function escapeHtml(s: string): string {
  const d = document.createElement('div');
  d.textContent = s ?? '';
  return d.innerHTML;
}
