/**
 * The portrait circle — ONE builder for the whole client.
 *
 * This lived twice (HUDBar and IntroSlideshow) with the same gradient formula
 * and the same class names, which was harmless while it was only initials. It
 * stops being harmless the moment there is a real image to hang, a cache to
 * respect and a fade to run: two copies would have drifted on the first change.
 *
 * The initials gradient is not a fallback that lost — it is the PLACEHOLDER, and
 * a good one: deterministic per cid, so a soul's circle has the same colour
 * before and after they are painted. The <img> fades in over it when a face
 * exists, and removes ITSELF if the fetch 404s (a stranger, or a face the
 * painters have not reached). That is the DOM twin of the optional-texture
 * pattern in render/interiorStyles.ts: draw the procedural thing now, swap in
 * the real one if and when it loads.
 */

import { shieldSvg } from './heraldry/index';
import { armsOf, armsTitle } from './heraldry/armsResolver';

const TITLE_WORDS = new Set([
  'count', 'countess', 'duke', 'duchess', 'king', 'queen',
  'lord', 'lady', 'sir', 'of', 'the',
]);

export function initialsOf(name: string): string {
  const clean = (name ?? '').replace(/†/g, '').trim();
  const words = clean.split(/\s+/).filter((w) => w && !TITLE_WORDS.has(w.toLowerCase()));
  const src = words.length ? words : clean.split(/\s+/).filter(Boolean);
  if (!src.length) return '?';
  const first = src[0][0] ?? '';
  const last = src.length > 1 ? (src[src.length - 1][0] ?? '') : '';
  return (first + last).toUpperCase();
}

export function hueOf(id: string): number {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) % 360;
  return h;
}

export interface PortraitOpts {
  big?: boolean;
  /** Backend origin. Omit to draw initials only (the intro's own cache does this). */
  base?: string;
  /** Skip the image entirely — used where we know there is no face. */
  noImage?: boolean;
  /**
   * Show NOTHING until a painted face actually loads.
   *
   * The initials gradient is the right placeholder in a dossier or the HUD,
   * where a circle is expected and its absence would leave a hole. It is the
   * wrong one over a soul's head in a crowded hall: twenty initial-discs
   * floating over a room is worse clutter than the names they replaced. So
   * the in-world uses ask for this — a face or nothing.
   *
   * `onFace` fires once, when the image lands. The caller uses it to take the
   * text nameplate down, so the two never show at once.
   */
  onlyWithFace?: boolean;
  onFace?: () => void;
  /** The circle's drawn size in px, for the shield's level of detail (a
   *  shield at 20 px and under drops its outline ink). Default: the CSS
   *  size, 34 or 46 when `big`. */
  px?: number;
  /** false: never show house arms here, even for a noble the lord can name. */
  arms?: boolean;
  /** The context already NAMES this soul (a ruler on the Rulers roll): his
   *  arms need only his name, not a meeting. Default: a face, which does. */
  armsDeclared?: boolean;
}

/**
 * A circle for one soul: initials always, a painted face when there is one.
 *
 * The <img> is fire-and-forget. We never ask the backend whether a portrait
 * exists before requesting it — a 404 IS the answer, and it costs one cheap
 * request that the browser then caches. Asking first would double the traffic to
 * say the same thing.
 */
export function portraitEl(
  id: string,
  name: string,
  noble: boolean,
  opts: PortraitOpts = {},
): HTMLElement {
  const el = document.createElement('div');
  el.className =
    'hud-portrait' +
    (opts.big ? ' hud-portrait-big' : '') +
    (noble ? ' hud-portrait-noble' : '');

  const hue = hueOf(id);
  el.style.background = `linear-gradient(160deg, hsl(${hue}, 32%, 34%), hsl(${hue}, 38%, 22%))`;

  // The initials sit in their own span so the <img> can be layered over them
  // without becoming a flex sibling of a bare text node.
  const ini = document.createElement('span');
  ini.className = 'hud-portrait-ini';
  ini.textContent = initialsOf(name);
  el.appendChild(ini);

  if (opts.onlyWithFace) el.classList.add('portrait-awaits-face');

  // HOUSE ARMS (heraldry plan P3): a noble the lord can name shows his
  // house's shield in place of the initials until a face is painted. The
  // server decides who may be shown (name known, not masked); the client also
  // never asks where it is already veiling the soul - no image, a "?" name,
  // or an in-world pip that wants a face or nothing.
  if (opts.base && id && !opts.noImage && !opts.onlyWithFace && opts.arms !== false &&
      initialsOf(name) !== '?') {
    const base = opts.base;
    const px = Math.round((opts.px ?? (opts.big ? 46 : 34)) * 0.74);
    void armsOf(base, id, !!opts.armsDeclared).then((e) => {
      if (!e || el.classList.contains('has-face')) return;
      const span = document.createElement('span');
      span.className = 'hud-portrait-arms';
      span.innerHTML = shieldSvg(e.arms, px);
      span.title = armsTitle(e);
      // under the painted face (the <img> is later in the circle), over the initials
      el.insertBefore(span, el.querySelector('img'));
      el.classList.add('has-arms');
    });
  }

  if (opts.base && id && !opts.noImage) {
    const img = document.createElement('img');
    img.alt = '';
    img.decoding = 'async';
    img.loading = 'lazy';
    img.addEventListener('load', () => {
      el.classList.add('has-face');
      el.classList.remove('portrait-awaits-face');
      opts.onFace?.();
    });
    img.addEventListener('error', () => img.remove());
    img.src = `${opts.base}/api/character/${encodeURIComponent(id)}/portrait`;
    el.appendChild(img);
  }
  return el;
}
