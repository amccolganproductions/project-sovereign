/**
 * THE PLACE ON SCREEN - the ONE "is it here, and can it be shown?" (on-foot wave 3, P3.10; S5.8).
 *
 * The dossier's Whereabouts, the HUD's rows and the case files offer "Show" for a soul in the
 * place the screen holds and "Travel" for anywhere else. That test was the keep's alone
 * (`window.__sovereignInteriorId` + `__sovereignShowRoom`), so out of doors every soul - even one
 * standing across the bailey - read as elsewhere, and "Show" reloaded the scene. Now each tier
 * registers the place it draws:
 *   - the keep (InteriorTier): its building, and its room framing (never on the intro's spotlight);
 *   - the street (SettlementTier, while he stands there): its ground, a soul's live body (the rig
 *     pans to her), and a building's door for a soul inside it.
 * One place at a time: SceneManager disposes the old scene before the new one is made.
 */
import type { HudNav } from '../net/BackendAPI';

export interface HereRegistration {
  kind: 'interior' | 'settlement';
  /** The building (interior) or the ground (settlement) the scene draws. */
  placeId: string;
  /** The other ground this one scene draws as its own (a town's castle, an estate's hamlet). */
  alsoIds?: readonly string[];
  /** Bring the eye to the soul where she stands in this scene; false when she is not drawn here. */
  showSoul(cid: string): boolean;
  /** (interior) Frame a room on its storey, the lord not moved (dossier whereabouts). */
  showRoom?(roomId: string, opts?: { coarse?: boolean }): boolean;
  /** (settlement) A building's door in this scene, for a soul inside it; false when none is drawn. */
  showDoor?(structureId: string): boolean;
  /** The lord truly stands in it (false: a look from afar, or not yet known). Absent = he does
   *  (the street registers only once he is found there). */
  present?: boolean;
}

let current: HereRegistration | null = null;

/** The tier's place is on screen now (replaces whatever was registered). */
export function registerHere(r: HereRegistration): void {
  current = r;
}

/** Its scene is gone: forget it - only if it is still the one registered. */
export function unregisterHere(placeId: string): void {
  if (current?.placeId === placeId) current = null;
}

/** The place of that kind on screen now, else null. `lordIn`: only one he stands in - never a
 *  look from afar (a walk's arrival there must build the scene he is in: w2+3 review carbon-C01). */
export function herePlace(kind: HereRegistration['kind'], opts?: { lordIn?: boolean }): string | null {
  if (opts?.lordIn && current?.present === false) return null;
  return current?.kind === kind ? current.placeId : null;
}

/** Is the nav's place the one on screen? The keep: the same building. The street: the same
 *  ground (whatever building on it she is in - its door is drawn here). */
export function isHere(nav: HudNav | null | undefined): boolean {
  const h = current;
  if (!h || !nav) return false;
  if (h.kind === 'interior') return !!nav.interior && nav.interior === h.placeId;
  const ids = [h.placeId, ...(h.alsoIds ?? [])];
  return (!!nav.settlement && ids.includes(nav.settlement)) || (!!nav.fort && ids.includes(nav.fort));
}

/**
 * Show the nav's target here, if it is here: the keep frames the room; the street brings the eye
 * to her body (`cid`), else to the door of the building she is in. True when it was shown here
 * (the caller then travels nowhere); false leaves the caller its own path (the tier switch).
 */
export function showHere(nav: HudNav | null | undefined, cid?: string | null): boolean {
  const h = current;
  if (!h || !nav || !isHere(nav)) return false;
  if (h.kind === 'interior') {
    if (nav.room && h.showRoom) {
      h.showRoom(nav.room, { coarse: nav.coarse });
      return true;
    }
    return !!cid && h.showSoul(cid);
  }
  if (cid && h.showSoul(cid)) return true;
  return !!nav.interior && !!(nav.room || cid) && !!h.showDoor?.(nav.interior);
}
