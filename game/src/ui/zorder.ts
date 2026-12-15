/**
 * The float band — most-recently-used window on top.
 *
 * Every floating panel used to carry a hand-tuned z-index in theme.css,
 * reasoned about pairwise ("above the journey bar, below the veils") —
 * and the pairs drifted: the full-screen dossier veil (40) rendered UNDER
 * the parley panel (45). This module owns the stacking of the windows a
 * player actually shuffles: registered windows share one band starting at
 * BASE, ordered by most-recent-use. Raising happens on any pointerdown
 * (capture phase, so a click anywhere in a window lifts it before the
 * click lands) and explicitly on open/show.
 *
 * NOT in the band, by design: the HUD (30), context menu (60), pickers
 * (60), modal record veils (70), menu layer (100), game over (200) — chrome
 * and true modals keep their fixed theme.css values, and the band tops out
 * below 60 so a menu always beats a window. The CSS values on band members
 * remain as cold-boot fallbacks; the inline styles written here win.
 */

const BASE = 45;
const entries: { els: HTMLElement[] }[] = [];

export interface ZHandle {
  /** Lift this window to the top of the band (idempotent). */
  raise(): void;
  /** Take the window out of the band for good (a window that is built per
   *  visit — the county's place card — must not leave its element in the
   *  list when it goes; the app-lifetime panels never call this). */
  release(): void;
}

function apply(): void {
  entries.forEach((entry, i) => {
    for (const el of entry.els) el.style.zIndex = String(BASE + i);
  });
}

/**
 * Enroll a window (one or more elements moving as a unit — a panel and its
 * satellite chip/rail) in the float band. Returns the raise handle; the
 * elements also raise themselves on pointerdown.
 */
export function zFloat(...els: HTMLElement[]): ZHandle {
  const entry = { els };
  entries.push(entry);
  const raise = (): void => {
    const i = entries.indexOf(entry);
    if (i >= 0 && i !== entries.length - 1) {
      entries.splice(i, 1);
      entries.push(entry);
      apply();
    }
  };
  for (const el of els) {
    el.addEventListener('pointerdown', raise, { capture: true });
  }
  apply();
  const release = (): void => {
    const i = entries.indexOf(entry);
    if (i < 0) return;
    entries.splice(i, 1);
    for (const el of els) el.removeEventListener('pointerdown', raise, { capture: true });
    apply();
  };
  return { raise, release };
}
