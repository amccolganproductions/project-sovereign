import type { TextBlock } from '@babylonjs/gui';
import type { AbstractMesh, TransformNode } from '@babylonjs/core';

/**
 * ONE rule for the name that floats over a soul's head.
 *
 * The keep and the street each grew their own copy of this, and they disagreed
 * in three ways that added up to a reported bug: outdoors you could ask a
 * stranger their name, watch the dossier fill in, and never see a plate appear.
 *
 *   1. The street created a plate only when a true name was ALREADY known, and
 *      never re-texted an existing one — there was no `else` branch. So a soul
 *      who arrived as "A countess" kept that descriptor forever, and a soul who
 *      arrived anonymous never got a plate at all. The keep has always had the
 *      upgrade branch ("a hail mid-scene upgrades 'A countess' to her true
 *      name").
 *   2. The keep creates on `met || is_noble` and then re-texts; the street
 *      created on `name != null`, which is `met && named` — so the street had no
 *      upgrade PATH even in principle.
 *   3. The street linked its plate to `wisp.core`, the keep to `wisp.head ??
 *      wisp.core`. The core sits at the root: chest-high on a floating spectre
 *      and at the ANKLES on a grounded one. Latent outdoors only because street
 *      figures still float.
 *
 * The backends never disagreed — /api/room and the settlement life endpoint
 * both mask through db/name_knowledge and both gate on `met && named`. This was
 * client-side divergence the whole way down.
 *
 * Styling stays the caller's business (the keep gilds a noble's name, the street
 * is plainer): `make` is called only when a plate must be born.
 */

export interface PlateWisp {
  core: AbstractMesh;
  /** The crown, on a figure. A flame has none — hence the `?? core` fallback. */
  head?: TransformNode | null;
}

export interface PlateHolder {
  label: TextBlock | null;
}

export interface PlateOpts {
  /** Does this soul get a plate at all? Met, or notable enough to be placarded. */
  labelled: boolean;
  /** The text it should read RIGHT NOW — a true name, or a station descriptor. */
  text: string | null;
  /** Hidden without being destroyed: another floor, or a face-pip has the name. */
  visible?: boolean;
}

/**
 * Bring `holder.label` into line with what is currently known about the soul.
 * Creates, re-texts, shows and hides; never leaves a stale name standing.
 */
export function syncPlate(
  holder: PlateHolder,
  wisp: PlateWisp,
  make: (text: string, mesh: TransformNode) => TextBlock,
  opts: PlateOpts,
): void {
  const text = (opts.text ?? '').trim();
  if (!opts.labelled || !text) {
    // Not placarded (or nothing to say). Keep the plate if one exists — a soul
    // stepping out of range should not lose a name already learned — just hide.
    if (holder.label) holder.label.isVisible = false;
    return;
  }
  if (!holder.label) {
    // Anchor to the HEAD. `head` tracks the crown through every pose; a flame
    // has none, so the core is the fallback and is correct for one.
    holder.label = make(text, wisp.head ?? wisp.core);
  } else if (holder.label.text !== text) {
    // THE UPGRADE. Asking a stranger their name turns "A countess" into her
    // true name mid-scene, and this is the line the street was missing.
    holder.label.text = text;
  }
  holder.label.isVisible = opts.visible !== false;
}
