const HL_KEY = 'sovereign-sel';
const SURFACES = '#ui, #menu, .bug-veil, .gameover, .intro-layer';
const SCOPES =
  '.fw-panel, .dlg-drawer, .dialogue-panel, .char-card, .tp-frame, .sb-root, .wardrobe-panel, ' +
  '.letter-panel, .ledger-panel, .trade-panel, .page-picker, .bug-dialog, .gameover, .menu-layer, ' +
  '.intro-layer, .hud-panel, .route-dock, .calendar-sheet, .appt-sheet, #ui, #menu';
const EXCLUDED =
  'button, a, select, input, textarea, [contenteditable="true"], .ctx-menu, .radial-menu, ' +
  '.idle-mon-head, .dlg-grip, .ft-scroller, .bug-ink, .no-select';
const BLOCKS = 'p, div, li, h1, h2, h3, h4, blockquote, .dlg-line, .dlg-narration, .lw-tname, .dossier-prose';
const WORD_RE = /[\p{L}\p{N}_'-]/u;

let installed = false;
let curRange: Range | null = null;

const isEditable = (t: EventTarget | null): boolean =>
  t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || (t instanceof HTMLElement && t.isContentEditable);

const elOf = (n: Node | EventTarget | null): Element | null =>
  n instanceof Element ? n : n instanceof Node ? n.parentElement : null;

function paintRange(r: Range | null): void {
  curRange = r;
  if (typeof CSS === 'undefined' || !('highlights' in CSS) || typeof Highlight !== 'function') return;
  if (!r || !r.toString()) CSS.highlights.delete(HL_KEY);
  else CSS.highlights.set(HL_KEY, new Highlight(r));
}

function liveRange(): Range | null {
  if (!curRange) return null;
  if (!curRange.startContainer.isConnected || !curRange.endContainer.isConnected) {
    paintRange(null);
    return null;
  }
  return curRange;
}

export const clearSelection = (): void => paintRange(null);
export const getSelectionText = (): string => liveRange()?.toString() ?? '';

export function isPointInSelection(x: number, y: number): boolean {
  const r = liveRange();
  if (!r || !r.toString()) return false;
  for (const rect of r.getClientRects()) {
    if (!rect.width && !rect.height) continue;
    if (x >= rect.left - 6 && x <= rect.right + 6 && y >= rect.top - 6 && y <= rect.bottom + 6) return true;
  }
  return false;
}

export async function copyText(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

function caretAt(x: number, y: number, scope: Element): Range | null {
  const r = document.caretRangeFromPoint?.(x, y) ?? null;
  const el = r ? elOf(r.startContainer) : null;
  return r && el && scope.contains(el) && !el.closest(EXCLUDED) ? r : null;
}

function spanBetween(a: Range, b: Range): Range {
  const r = document.createRange();
  const [s, e] = a.compareBoundaryPoints(Range.START_TO_START, b) <= 0 ? [a, b] : [b, a];
  r.setStart(s.startContainer, s.startOffset);
  r.setEnd(e.startContainer, e.startOffset);
  return r;
}

function wordRangeAt(caret: Range): Range | null {
  const node = caret.startContainer;
  if (node.nodeType !== Node.TEXT_NODE) return null;
  const s = node.textContent ?? '';
  if (!s) return null;
  let i = Math.min(caret.startOffset, s.length - 1);
  if (i > 0 && !WORD_RE.test(s[i]) && WORD_RE.test(s[i - 1])) i -= 1;
  if (!WORD_RE.test(s[i])) return null;
  let lo = i;
  let hi = i + 1;
  while (lo > 0 && WORD_RE.test(s[lo - 1])) lo--;
  while (hi < s.length && WORD_RE.test(s[hi])) hi++;
  const r = document.createRange();
  r.setStart(node, lo);
  r.setEnd(node, hi);
  return r;
}

export function installTextSelect(): void {
  if (installed) return;
  installed = true;
  window.addEventListener('selectstart', (e) => { if (!isEditable(e.target)) e.preventDefault(); }, true);

  let anchor: Range | null = null;
  let scope: Element | null = null;
  let downX = 0;
  let downY = 0;
  let moved = false;
  let activeId: number | null = null;
  let clicks = 0, lastT = 0, lastX = 0, lastY = 0, lastMoved = false;
  let applyMulti: ((n: number) => boolean) | null = null;
  const endDrag = (): void => { anchor = null; scope = null; activeId = null; moved = false; };

  window.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) { clicks = 0; applyMulti = null; return; }
    const el = elOf(e.target);
    if (el?.closest('.ctx-menu')) return;
    const sc = el && el.id !== 'renderCanvas' && el.id !== 'ui' && el.id !== 'menu'
      && el.closest(SURFACES) && !el.closest(EXCLUDED) ? el.closest(SCOPES) : null;
    const caret = sc ? caretAt(e.clientX, e.clientY, sc) : null;
    if (!sc || !caret) { clicks = 0; applyMulti = null; clearSelection(); return; }
    clicks = !lastMoved && e.timeStamp - lastT <= 450 && Math.hypot(e.clientX - lastX, e.clientY - lastY) <= 6 ? clicks + 1 : 1;
    lastT = e.timeStamp; lastX = e.clientX; lastY = e.clientY; lastMoved = false;
    applyMulti = (n: number): boolean => {
      if (n >= 3) {
        const blk = el!.closest(BLOCKS);
        if (blk && sc.contains(blk) && !blk.closest(EXCLUDED)) {
          const r = document.createRange();
          r.selectNodeContents(blk);
          paintRange(r);
        }
        endDrag();
        return true;
      }
      if (n === 2) {
        const wr = wordRangeAt(caret);
        if (wr) paintRange(wr);
        endDrag();
        return true;
      }
      return false;
    };
    if (applyMulti(clicks)) return;
    clearSelection();
    anchor = caret;
    scope = sc;
    downX = e.clientX;
    downY = e.clientY;
    moved = false;
    activeId = e.pointerId;
  }, true);

  window.addEventListener('mousedown', (e) => {
    if (e.button !== 0 || e.detail < 2 || e.detail <= clicks || !applyMulti) return;
    clicks = e.detail;
    applyMulti(e.detail);
  }, true);

  window.addEventListener('pointermove', (e) => {
    if (activeId === null || e.pointerId !== activeId || !anchor || !scope) return;
    if (!anchor.startContainer.isConnected) { endDrag(); clearSelection(); return; }
    if (!moved && Math.hypot(e.clientX - downX, e.clientY - downY) < 4) return;
    moved = true;
    lastMoved = true;
    clicks = 0;
    const focus = caretAt(e.clientX, e.clientY, scope);
    if (focus) paintRange(spanBetween(anchor, focus));
  }, true);

  const finish = (e: PointerEvent): void => {
    if (activeId === null || e.pointerId !== activeId) return;
    const suppressClick = moved && getSelectionText() !== '';
    endDrag();
    if (!suppressClick) return;
    const swallow = (ce: MouseEvent): void => { ce.preventDefault(); ce.stopPropagation(); };
    window.addEventListener('click', swallow, { capture: true, once: true });
    window.setTimeout(() => window.removeEventListener('click', swallow, true), 0);
  };
  window.addEventListener('pointerup', finish, true);
  window.addEventListener('pointercancel', finish, true);
}
