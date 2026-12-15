/**
 * THE ZOOM THE OVERLAY SITS IN — one reading, for everything that places DOM
 * by a screen coordinate.
 *
 * Settings' uiScale is applied as `#ui { zoom }` (core/settings.ts), and CSS
 * zoom multiplies the coordinate space of everything inside it. So a point
 * measured in REAL screen pixels — a projected world position, a pointer
 * event's clientX — and then written as that many `left` pixels inside the box
 * lands `zoom` times further out. At 130% a right-click menu opens a hand's
 * width from the cursor and a face floats off its soul, from the same one line
 * of settings; Babylon's own in-canvas labels never move, because no CSS can
 * reach inside the canvas, which is what made these look like different bugs.
 *
 * MEASURED, not read from settings, so it stays right whatever else zooms an
 * ancestor: a client rect is in real screen pixels, offsetWidth is in the
 * element's own, and their ratio is every zoom above it multiplied together.
 *
 * The element must be LAID OUT when asked — a `display: none` box has no
 * offsetWidth and answers 1. Show it first, then place it.
 *
 * This lived three times over (AvatarPips, SpeechBubbles, and very nearly a
 * third copy in ContextMenu) before it earned a home.
 */
export function zoomOf(el: HTMLElement): number {
  const w = el.offsetWidth;
  if (!w) return 1;
  const z = el.getBoundingClientRect().width / w;
  return z > 0.01 && Number.isFinite(z) ? z : 1;
}

/**
 * Place a box at a REAL-SCREEN point, kept on screen.
 *
 * Both halves of that have to happen in the same space, and they used not to:
 * the cursor came in as screen pixels while `width`/`height` are the box's own
 * units, so the edge clamp fought the placement at any zoom but 100%.
 * `window.innerWidth` is screen pixels too — divide it in.
 *
 * `anchor` says which part of the box the point names. A list menu hangs its
 * TOP-LEFT corner off the cursor ('corner', the default, and what every caller
 * before the wheel wanted); a radial menu wants the cursor at its CENTRE. The
 * half-size shift happens HERE, before the clamp, so that the one place that
 * knows about zoom stays the only place that knows about zoom — a caller doing
 * its own `x - 150` would be shifting screen pixels into a zoomed box and
 * reopening the 130% bug from the other end.
 */
export function placeAtPointer(
  el: HTMLElement,
  x: number,
  y: number,
  size: { width: number; height: number; margin?: number },
  anchor: 'corner' | 'center' = 'corner',
): void {
  const z = zoomOf(el);
  const m = size.margin ?? 8;
  // Into the box's own units FIRST, then shift, then clamp — all three in the
  // same space.
  let left = x / z;
  let top = y / z;
  if (anchor === 'center') {
    left -= size.width / 2;
    top -= size.height / 2;
  }
  const maxL = window.innerWidth / z - size.width - m;
  const maxT = window.innerHeight / z - size.height - m;
  el.style.left = `${Math.max(m, Math.min(left, maxL)).toFixed(1)}px`;
  el.style.top = `${Math.max(m, Math.min(top, maxT)).toFixed(1)}px`;
}
