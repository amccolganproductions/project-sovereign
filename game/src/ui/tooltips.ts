/**
 * THE GAME'S OWN TOOLTIP.
 *
 * Fifty-odd controls carry a native `title`, and a native tooltip is drawn by
 * the browser's own chrome: no CSS reaches it, `#ui { zoom }` least of all. So
 * at 200% every panel doubled and the hover text stayed the size the operating
 * system felt like drawing it, which is the one piece of the interface the
 * scale setting could not touch.
 *
 * This replaces it with a real element. Nothing else has to change: the source
 * of truth is still `el.title`, exactly as the fifty call sites already write
 * it. The attribute is lifted off only while the pointer rests on the control
 * (otherwise the browser would draw its own on top of ours) and put straight
 * back on the way out, so anything that reads `.title` later still finds it.
 *
 * The box hangs off document.body rather than #ui, because #menu and the intro
 * layer both stack above #ui and a tooltip must never open behind the thing it
 * describes. registerZoomedLayer gives it the scale that being outside #ui
 * would otherwise cost it.
 */
import { registerZoomedLayer } from '../core/settings';
import { placeAtPointer } from './uiZoom';

/** Where the lifted title is parked while the pointer is on the control. */
const STASH = 'sovTip';

let tip: HTMLElement | null = null;
let host: HTMLElement | null = null;

/** The control the pointer is currently resting on, if it had a title. */
function titledAncestor(target: EventTarget | null): HTMLElement | null {
  // The pointer lands on an <svg>/<path> inside an icon-only button, and those
  // are not HTMLElements: start from any Element and climb to the titled one.
  let el = target instanceof Element ? target : null;
  while (el) {
    if (el instanceof HTMLElement && (el.title || el.dataset[STASH])) return el;
    el = el.parentElement;
  }
  return null;
}

function hide(): void {
  if (tip) tip.hidden = true;
}

function show(el: HTMLElement, x: number, y: number): void {
  if (!tip) return;
  const text = el.title || el.dataset[STASH] || '';
  if (!text) return;
  // Lift the native one for as long as we are drawing ours.
  if (el.title) {
    el.dataset[STASH] = el.title;
    el.title = '';
  }
  tip.textContent = text;
  // Show BEFORE measuring: a hidden box has no offsetWidth, and placeAtPointer
  // reads the zoom from the ratio of its rect to its own width (see uiZoom).
  tip.hidden = false;
  // Flip above the pointer when there is no room below. Most of the controls
  // that carry a title live in the lower bar, where a box dropped under the
  // cursor covers the neighbouring buttons -- or the screen edge eats it.
  // The comparison is in REAL screen pixels, which is what a client rect and
  // innerHeight both speak; placeAtPointer converts into the box's own units.
  const h = tip.getBoundingClientRect().height;
  const below = y + 18 + h <= window.innerHeight - 8;
  placeAtPointer(tip, x + 14, below ? y + 18 : y - h - 14, {
    width: tip.offsetWidth,
    height: tip.offsetHeight,
  });
}

function restore(el: HTMLElement): void {
  const held = el.dataset[STASH];
  if (held !== undefined) {
    // Only put it back if nothing else has written a newer one meanwhile.
    if (!el.title) el.title = held;
    delete el.dataset[STASH];
  }
}

/**
 * Start drawing our own tooltips. Call once at boot, after #ui exists.
 * Listeners are capturing so a control that stops propagation cannot leave a
 * tooltip stranded on screen.
 */
export function installTooltips(): void {
  if (tip) return;
  host = document.createElement('div');
  host.className = 'ui-tip-layer';
  tip = document.createElement('div');
  tip.className = 'ui-tip';
  tip.hidden = true;
  host.appendChild(tip);
  document.body.appendChild(host);
  registerZoomedLayer(host);

  document.addEventListener('pointerover', (e) => {
    const el = titledAncestor(e.target);
    if (el) show(el, e.clientX, e.clientY);
    else hide();
  }, true);

  document.addEventListener('pointerout', (e) => {
    const el = titledAncestor(e.target);
    if (el) restore(el);
    hide();
  }, true);

  // A tooltip that outlives the thing it describes is worse than none: a click
  // usually opens a menu or changes the scene under the pointer.
  document.addEventListener('pointerdown', () => hide(), true);
  window.addEventListener('blur', () => hide());
}
