/**
 * GARMENT SILHOUETTES (clothes-values phase 2) — the ONE module that draws a
 * garment for the wardrobe: a simple readable outline per `shape` kind
 * (db/outfit_catalogue's `shape` key), filled with the garment's dye colour.
 *
 * Unlike ui/icons (stroke-only, currentColor), these are FILLED shapes: the
 * colour is the point — a card says "the green one" before it says anything
 * else. 24x24 viewBox, one or two closed paths each, no text, no gradients.
 * A missing or unknown shape falls back to its slot's usual silhouette, then
 * to a plain generic one.
 */

const SHAPES: Record<string, string> = {
  // ---- body garments -----------------------------------------------------
  /** A fitted cotehardie or doublet: close body, set-in sleeves, hip length. */
  fitted: 'M9 3 L12 4.5 L15 3 L19 6 L17.5 9 L16 8.3 L16.5 17 H7.5 L8 8.3 L6.5 9 L5 6 Z',
  /** A gown to the floor, flaring. */
  gown: 'M9 3 L12 4.5 L15 3 L18.5 6 L17 8.5 L16 8 L19 21 H5 L8 8 L7 8.5 L5.5 6 Z',
  /** A short tunic or jupon, to the knee. */
  short: 'M9 3 L12 4.5 L15 3 L19.5 6.5 L18 9.5 L16 8.5 L16.8 15 H7.2 L8 8.5 L6 9.5 L4.5 6.5 Z',
  /** A long robe with wide sleeves (habit, thobe, cassock, houppelande). */
  robe: 'M9 2.5 L12 4 L15 2.5 L22 10 L19 12 L16.5 9 L18 21.5 H6 L7.5 9 L5 12 L2 10 Z',
  /** A shirt or chemise: plain body, a slit at the neck. */
  shirt: 'M9 4 L11 5 L12 7 L13 5 L15 4 L19 7 L17.5 10 L16 9.3 V19 H8 V9.3 L6.5 10 L5 7 Z',
  /** Braies: loose linen drawers. */
  braies: 'M5.5 6 H18.5 L18 15.5 H13.2 L12 10.5 L10.8 15.5 H6 Z',
  /** A kirtle: fitted bodice, full skirt to the ankle. */
  kirtle: 'M9.5 3 L12 4.2 L14.5 3 L16 4 L15.5 10 L18.5 21 H5.5 L8.5 10 L8 4 Z',
  /** A sideless surcoat: the deep armholes open to the hip. */
  sideless: 'M9.5 3 L12 4.5 L14.5 3 L15.5 4 C14.5 7 14.5 10 16.5 12 L18.5 21 H5.5 L7.5 12 C9.5 10 9.5 7 8.5 4 Z',
  /** A tabard: a panel front and back, open at the sides. */
  tabard: 'M9 3 L12 4.5 L15 3 L18.5 4.5 L17.5 7.5 L16.5 7.2 V19 H7.5 V7.2 L6.5 7.5 L5.5 4.5 Z',
  /** An apron: a bib and a tied skirt. */
  apron: 'M9.5 4 H14.5 V9 H18 L17 20 H7 L6 9 H9.5 Z',
  /** An infant's swaddling: a wrapped bundle. */
  swaddle: 'M12 3 C15 3 16.5 5 16.5 8 L16 19 C16 20.5 14.5 21.5 12 21.5 C9.5 21.5 8 20.5 8 19 L7.5 8 C7.5 5 9 3 12 3 Z',
  // ---- outer garments ----------------------------------------------------
  /** A mantle or cloak, fastened at the shoulder. */
  cloak: 'M12 3 C9.5 3 8.5 4.5 8 5.5 L4 21 H20 L16 5.5 C15.5 4.5 14.5 3 12 3 Z',
  /** A hooded riding cloak. */
  hooded_cloak: 'M12 1.8 C9.2 1.8 8 4 8 6 L4 21 H20 L16 6 C16 4 14.8 1.8 12 1.8 Z',
  /** A shawl or tippet laid over the shoulders. */
  shawl: 'M4 7 C7 5 17 5 20 7 L17 15 L12 18 L7 15 Z',
  // ---- the head ------------------------------------------------------------
  /** A coif or arming cap: a close cap tied under the chin. */
  coif: 'M12 4 C8 4 6.5 7 6.5 10.5 V16 H9 V12 C9 10 10.2 9 12 9 C13.8 9 15 10 15 12 V16 H17.5 V10.5 C17.5 7 16 4 12 4 Z',
  /** A veil or wimple falling to the shoulders. */
  veil: 'M12 3 C8 3 6 6 6 10 L4.5 20 H19.5 L18 10 C18 6 16 3 12 3 Z',
  /** A hood with its liripipe. */
  hood: 'M12 3 C8 3 6 7 6 11 L4 17 H15 L14 12 C16.5 11.5 18.5 9 18.5 6.5 L21.5 13 L19.5 5.5 C18 3.8 15.5 3 12 3 Z',
  /** A hat with a brim. */
  hat: 'M8.5 7 C8.5 5 10 4 12 4 C14 4 15.5 5 15.5 7 V12 H20.5 C20.5 13.5 17 14.5 12 14.5 C7 14.5 3.5 13.5 3.5 12 H8.5 Z',
  /** A helm (bascinet, kettle hat, great helm). */
  helm: 'M12 3 C8 3 6 6.5 6 10.5 V18 H18 V10.5 C18 6.5 16 3 12 3 Z M8 11 H16 V12.5 H8 Z',
  // ---- the legs and feet ---------------------------------------------------
  /** Hose or stockings: two legs. */
  hose: 'M8 3 H11 V20 L8 21 Z M13 3 H16 V21 L13 20 Z',
  /** A shoe. */
  shoe: 'M3 16 C6 14 8 12 10 12 L13 15 L21.5 17 L13 18.5 H3 Z',
  /** A boot to the calf. */
  boot: 'M7 3 H12 V13 L20.5 16 L19.5 19 H7 Z',
  /** A soft slipper. */
  slipper: 'M3 17 C4 14.5 8 13.5 11 14 C15 14.5 19 15.5 21 17 C19 18.5 15 19 11 19 C7 19 4 18.5 3 17 Z',
  // ---- the belt and gear -------------------------------------------------
  /** A girdle or belt with its buckle and hanging end. */
  girdle: 'M3 10 H21 V13 H3 Z M9 13 L8 20 H11 Z',
  /** A sash or baldric worn across the body. */
  sash: 'M5 4 L8 3 L19 19 L16 21 Z',
  /** A blade in its scabbard (sword, dagger, knife). */
  blade: 'M11 2.5 H13 V16 H11 Z M8 16 H16 V17.5 H8 Z M11.2 17.5 H12.8 V21.5 H11.2 Z',
  /** A purse or pouch. */
  purse: 'M8 7 H16 L18 12 C18 17 15.5 20 12 20 C8.5 20 6 17 6 12 Z M10 7 L12 4 L14 7 Z',
  /** A paternoster: a string of beads. */
  beads: 'M12 3 C16 3 18 6 18 9.5 C18 13 15.5 15 12 15 C8.5 15 6 13 6 9.5 C6 6 8 3 12 3 Z M9 9.5 C9 11.3 10.3 12.5 12 12.5 C13.7 12.5 15 11.3 15 9.5 C15 7.7 13.7 6.5 12 6.5 C10.3 6.5 9 7.7 9 9.5 Z M11 15 H13 V21 H11 Z',
  /** Keys on a ring. */
  keys: 'M12 3 C14.2 3 16 4.8 16 7 C16 9.2 14.2 11 12 11 C9.8 11 8 9.2 8 7 C8 4.8 9.8 3 12 3 Z M11 11 H13 V21 H11 Z M13 16 H16 V17.5 H13 Z M13 19 H15.5 V20.5 H13 Z',
  /** A badge or brooch. */
  badge: 'M12 3 L19 7 V13 C19 17 15.5 20 12 21 C8.5 20 5 17 5 13 V7 Z',
  // ---- armour --------------------------------------------------------------
  /** A hauberk, coat of plates or breastplate on the body. */
  armour_body: 'M8 3 L12 4.5 L16 3 L20 6 L19 11 L17 10.5 L17.5 18 H6.5 L7 10.5 L5 11 L4 6 Z M7 13 H17 V14.2 H7 Z',
  /** Harness for the limbs (greaves, vambraces, chausses). */
  armour_limb: 'M7.5 3 H11 V11 L10.5 13 L11 21 H7 L7.5 13 L7 11 Z M13 3 H16.5 L17 11 L16.5 13 L17 21 H13 L13.5 13 L13 11 Z',
  // ---- jewellery (the jeweller, 2026-11-12) ---------------------------------
  // Filled in the METAL's colour. A band's hole is a second ring wound the other way, so it
  // stays open under the default nonzero fill; a stone or pin over the band winds WITH the
  // outer ring, or it would cut a gap in the metal.
  /** A finger ring with a bezel at the top. */
  ring: 'M5.5 14 A6.5 6.5 0 1 0 18.5 14 A6.5 6.5 0 1 0 5.5 14 Z M8 14 A4 4 0 1 1 16 14 A4 4 0 1 1 8 14 Z M12 3.5 L9.4 6.4 L12 9.2 L14.6 6.4 Z',
  /** An arm-ring or bracelet: a broad band seen a little from above. */
  bangle: 'M3.5 12 A8.5 5.5 0 1 0 20.5 12 A8.5 5.5 0 1 0 3.5 12 Z M6.2 12 A5.8 3.2 0 1 1 17.8 12 A5.8 3.2 0 1 1 6.2 12 Z',
  /** A ring brooch: the ring and its pin across it. */
  brooch: 'M4.5 12 A7.5 7.5 0 1 0 19.5 12 A7.5 7.5 0 1 0 4.5 12 Z M7.3 12 A4.7 4.7 0 1 1 16.7 12 A4.7 4.7 0 1 1 7.3 12 Z M5 12.8 H19 L20.5 12 L19 11.2 H5 Z',
  /** A chain hung about the neck, its links marked across the band. */
  chain: 'M4 3 C4 15 7.5 20 12 20 C16.5 20 20 15 20 3 H18.2 C18.2 13.8 15.4 18.2 12 18.2 C8.6 18.2 5.8 13.8 5.8 3 Z',
  /** A pendant: a drop on a fine chain. */
  pendant: 'M5 3 C5 9 8 13 11.3 13.6 V12.5 C8.8 11.9 6.3 8.5 6.3 3 Z M19 3 C19 9 16 13 12.7 13.6 V12.5 C15.2 11.9 17.7 8.5 17.7 3 Z M12 12.6 C14.6 15.2 15.4 17.2 15.4 18.4 C15.4 20.2 13.9 21.6 12 21.6 C10.1 21.6 8.6 20.2 8.6 18.4 C8.6 17.2 9.4 15.2 12 12.6 Z',
  /** A circlet: a slender band about the brow, a stone at its front. */
  circlet: 'M2.5 12 A9.5 4.5 0 1 0 21.5 12 A9.5 4.5 0 1 0 2.5 12 Z M4.4 12 A7.6 3 0 1 1 19.6 12 A7.6 3 0 1 1 4.4 12 Z M12 13.4 L10.3 15.6 L12 17.8 L13.7 15.6 Z',
  /** Anything without a shape of its own. */
  generic: 'M7 4 H17 L19 9 L17 20 H7 L5 9 Z',
};

// Old names and near kinds.
SHAPES.cap = SHAPES.coif;
SHAPES.hooded = SHAPES.hooded_cloak;
SHAPES.armour = SHAPES.armour_body;

/** The silhouette a slot usually wears, when a garment names no shape. */
const SLOT_SHAPE: Record<string, string> = {
  shirt: 'shirt', smallclothes: 'braies', body: 'fitted', armour: 'armour_body',
  over: 'tabard', outer: 'cloak', head_under: 'coif', head: 'hat', legs: 'hose',
  limb_armour: 'armour_limb', feet: 'shoe', girdle: 'girdle', blade: 'blade',
  purse: 'purse', hanging: 'badge',
  // jewellery: either ring slot holds any ring
  ring: 'ring', ring_2: 'ring', brooch: 'brooch', neck: 'chain', circlet: 'circlet', wrist: 'bangle',
};

/** The path for a shape kind (slot fallback, then generic). */
export function shapePath(shape: string | null | undefined, slot?: string | null): string {
  if (shape && SHAPES[shape]) return SHAPES[shape];
  const bySlot = slot ? SLOT_SHAPE[slot] : undefined;
  return (bySlot && SHAPES[bySlot]) || SHAPES.generic;
}

/** Relative luminance, for the outline that must show on any dye. */
function lum(hex: string): number {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return 0.5;
  const n = parseInt(m[1], 16);
  const c = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}

/**
 * The inline SVG for a garment: its silhouette filled with `hex` (a second
 * dye, when the cloth is mi-parti, fills the right half). `empty` draws the
 * dashed outline of a place with nothing in it.
 */
export function garmentSvg(opts: {
  shape?: string | null;
  slot?: string | null;
  hex?: string | null;
  hex2?: string | null;
  size?: number;
  empty?: boolean;
}): string {
  const size = opts.size ?? 22;
  const d = shapePath(opts.shape, opts.slot);
  if (opts.empty) {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true">`
      + `<path d="${d}" fill="none" stroke="#574d42" stroke-width="1" stroke-dasharray="2 2"/></svg>`;
  }
  const fill = opts.hex || '#8a7a5c';
  const edge = lum(fill) < 0.08 ? '#8a7a5c' : '#2e261f';
  const half = opts.hex2
    ? `<clipPath id="gs-r-${size}"><rect x="12" y="0" width="12" height="24"/></clipPath>`
      + `<path d="${d}" fill="${opts.hex2}" clip-path="url(#gs-r-${size})"/>`
    : '';
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true">`
    + `<path d="${d}" fill="${fill}"/>${half}`
    + `<path d="${d}" fill="none" stroke="${edge}" stroke-width="0.9" stroke-linejoin="round"/></svg>`;
}
