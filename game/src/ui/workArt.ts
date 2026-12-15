/**
 * workArt — a small ink vignette for each work the lord can raise (finance_works.WORKS keys), drawn in
 * the folio's line style so the works list is not a wall of text (user, 2026-10-25). Drawings, not
 * screenshots: a finished work does not yet stand in the 3D world (the "works appear in the world"
 * epic will add that; these can then become real pictures).
 *
 * Every scene is a 120x72 box with the ground at y=62, stroked in currentColor.
 */

const GROUND = 62;

const wrap = (body: string): string =>
  '<svg viewBox="0 0 120 72" fill="none" stroke="currentColor" stroke-width="1.3" ' +
  `stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

/** The ground line, a few tufts either side. */
const ground = (x0 = 4, x1 = 116): string =>
  `<path d="M${x0} ${GROUND} H${x1}"/>` +
  `<path d="M${x0 + 4} ${GROUND} l1.5 -3 M${x0 + 7} ${GROUND} l-1 -2.5 M${x1 - 6} ${GROUND} l1.5 -3 M${x1 - 9} ${GROUND} l-1 -2.5" opacity=".6"/>`;

/** A gabled house: walls x..x+w, h high, a roof of `roof` rise. */
const house = (x: number, w: number, h: number, roof: number): string =>
  `<path d="M${x} ${GROUND} V${GROUND - h} H${x + w} V${GROUND}"/>` +
  `<path d="M${x - 3} ${GROUND - h} L${x + w / 2} ${GROUND - h - roof} L${x + w + 3} ${GROUND - h}"/>`;

/** An arched door w wide. */
const door = (x: number, w: number): string =>
  `<path d="M${x} ${GROUND} V${GROUND - w * 1.4} a${w / 2} ${w / 2} 0 0 1 ${w} 0 V${GROUND}"/>`;

/** A square window. */
const win = (x: number, y: number, s = 4): string => `<path d="M${x} ${y} h${s} v${s} h-${s} Z M${x + s / 2} ${y} v${s}"/>`;

/** A wisp of smoke rising from (x, y). */
const smoke = (x: number, y: number): string =>
  `<path d="M${x} ${y} c-3 -3 3 -5 0 -8 c-2 -2 1 -4 2.5 -5" opacity=".7"/>`;

/** A cask lying on the ground, centred at x. */
const cask = (x: number, y = GROUND): string =>
  `<path d="M${x - 4} ${y} c-1 -2 -1 -5 0 -7 h8 c1 2 1 5 0 7 Z M${x - 4.6} ${y - 3.5} h9.2"/>`;

/** A conifer at x, h tall. */
const fir = (x: number, h: number): string =>
  `<path d="M${x} ${GROUND} v-3 M${x - h / 3} ${GROUND - 3} L${x} ${GROUND - h} L${x + h / 3} ${GROUND - 3} Z M${x - h / 4.5} ${GROUND - h * 0.45} L${x + h / 4.5} ${GROUND - h * 0.45}" />`;

/** Waves along y from x0 to x1. */
const waves = (x0: number, x1: number, y: number): string => {
  let d = `M${x0} ${y}`;
  for (let x = x0; x < x1; x += 8) d += ` q2 -2 4 0 q2 2 4 0`;
  return `<path d="${d}" opacity=".75"/>`;
};

/** A windmill's sail along `deg` from the hub at (cx, cy). */
const sail = (cx: number, cy: number, deg: number, len: number): string => {
  const r = (deg * Math.PI) / 180;
  const ux = Math.cos(r), uy = Math.sin(r);
  const px = -uy * 3.2, py = ux * 3.2;
  const a = (k: number) => `${(cx + ux * k).toFixed(1)} ${(cy + uy * k).toFixed(1)}`;
  const b = (k: number) => `${(cx + ux * k + px).toFixed(1)} ${(cy + uy * k + py).toFixed(1)}`;
  return `<path d="M${a(0)} L${a(len)} M${a(5)} L${b(5)} L${b(len)} L${a(len)} M${b(11)} L${a(11)} M${b(17)} L${a(17)}"/>`;
};

const MILL = wrap(
  ground() +
    '<path d="M52 62 L55 31 H65 L68 62"/><path d="M53 31 L60 24.5 L67 31"/>' +
    door(57.5, 5) + win(58, 40, 4) +
    sail(60, 29, -45, 24) + sail(60, 29, 45, 24) + sail(60, 29, 135, 24) + sail(60, 29, 225, 24) +
    '<circle cx="60" cy="29" r="1.6"/>' +
    '<path d="M76 62 c0 -3 2 -5 5 -5 c3 0 5 2 5 5" opacity=".7"/><path d="M78 59 h6" opacity=".7"/>',
);

const MINE = wrap(
  '<path d="M4 62 H116"/><path d="M8 62 C20 38 40 26 62 24 C84 26 100 40 112 62"/>' +
    '<path d="M48 62 V44 H68 V62 M46 44 H70"/><path d="M52 62 V48 a6 6 0 0 1 12 0 V62"/>' +
    '<path d="M74 62 H104 M76 59 H102" opacity=".7"/>' +
    '<path d="M84 59 l2 -7 h12 l2 7"/><circle cx="88" cy="60.5" r="1.4"/><circle cx="96" cy="60.5" r="1.4"/>' +
    '<path d="M87 52 l2 -3 l3 2 l3 -3 l2 4" opacity=".8"/>' +
    '<path d="M30 46 l8 -6 M33 40 c2 0 5 2 5 5" opacity=".8"/>',
);

/** Keyed by finance_works.WORKS key. */
export const WORK_ART: Record<string, string> = {
  mill: MILL,
  'ind:mill': MILL,
  mine_works: MINE,
  'ind:mine': MINE,

  /** A market cross on its steps, a stall either side. */
  market_charter: wrap(
    ground() +
      '<path d="M50 62 H70 V58 H52 V54 H68 V58 M54 54 V50 H66 V54"/><path d="M60 50 V24 M54 30 H66"/>' +
      '<path d="M16 62 V44 M40 62 V44 M12 44 L18 38 H38 L44 44 Z M12 44 c3 3 6 3 8 0 c3 3 6 3 8 0 c3 3 6 3 8 0 c3 3 6 3 8 0"/>' +
      '<path d="M78 62 V44 M102 62 V44 M74 44 L80 38 H100 L106 44 Z M74 44 c3 3 6 3 8 0 c3 3 6 3 8 0 c3 3 6 3 8 0 c3 3 6 3 8 0"/>' +
      '<path d="M20 52 H36 M82 52 H98" opacity=".7"/>',
  ),

  /** A curtain wall with merlons, a tower and its gate. */
  walls: wrap(
    ground() +
      '<path d="M8 62 V38 H14 V34 H20 V38 H26 V34 H32 V38 H38 V34 H44 V38 H46 V62"/>' +
      '<path d="M46 62 V24 H50 V19 H56 V24 H62 V19 H68 V24 H74 V62"/><path d="M53 62 V50 a7 7 0 0 1 14 0 V62"/>' +
      '<path d="M74 38 H76 V34 H82 V38 H88 V34 H94 V38 H100 V34 H106 V38 H112 V62"/>' +
      '<path d="M58 32 v5 M63 32 v5" opacity=".7"/><path d="M60 50 V62 M53 56 H67" opacity=".55"/>',
  ),

  /** A long hall of bunks, a spear rack at its end. */
  barracks: wrap(
    ground() + house(18, 70, 18, 12) + door(48, 8) +
      win(25, 49) + win(35, 49) + win(63, 49) + win(73, 49) +
      '<path d="M96 62 V46 M104 62 V46 M94 52 H106 M98 62 V36 l-1 -4 l1 -2 l1 2 l-1 4 M102 62 V36 l-1 -4 l1 -2 l1 2 l-1 4"/>',
  ),

  /** A fenced yard: a banner on its pole, a butt to shoot at, spears stood. */
  muster_yard: wrap(
    ground() +
      '<path d="M10 62 V52 M26 62 V52 M42 62 V52 M58 62 V52 M74 62 V52 M90 62 V52 M106 62 V52 M10 55 H106 M10 52 H106" opacity=".75"/>' +
      '<path d="M30 62 V18 M30 19 H48 L44 24 L48 29 H30"/>' +
      '<circle cx="80" cy="40" r="9"/><circle cx="80" cy="40" r="5"/><circle cx="80" cy="40" r="1.4"/><path d="M74 62 L77 49 M86 62 L83 49"/>' +
      '<path d="M58 52 L54 26 l-1 -4 l2 1 M62 52 L60 24 l0 -4 l1.5 2"/>',
  ),

  /** A strong house, crossed swords over its door, a shield hung. */
  armoury: wrap(
    ground() + house(34, 52, 24, 12) + door(55, 10) +
      '<path d="M53 34 L67 22 M67 34 L53 22 M51 32 l4 4 M69 32 l-4 4"/>' +
      '<path d="M38 42 H48 V48 C48 53 44 55 43 56 C42 55 38 53 38 48 Z"/><path d="M43 42 V56" opacity=".6"/>' +
      win(74, 44),
  ),

  /** A long low stable, half-doors, hay and a trough. */
  stables: wrap(
    ground() + house(14, 76, 16, 10) +
      '<path d="M22 62 V50 H32 V62 M22 56 H32 M42 62 V50 H52 V62 M42 56 H52 M62 62 V50 H72 V62 M62 56 H72"/>' +
      '<path d="M94 62 c0 -6 3 -9 8 -9 c5 0 8 3 8 9 M96 56 h12 M95 59 h14" opacity=".8"/>' +
      '<path d="M78 62 V58 H90 V62 M78 58 L80 62 M90 58 L88 62" opacity=".8"/>',
  ),

  /** A granary on staddle stones, out of the rats' reach. */
  granary: wrap(
    ground() +
      '<path d="M38 62 V56 M36 56 h4 M60 62 V56 M58 56 h4 M82 62 V56 M80 56 h4"/>' +
      '<path d="M32 55 H88 V36 H32 Z"/><path d="M28 36 L60 16 L92 36"/>' +
      '<path d="M54 55 V42 H66 V55" opacity=".8"/><path d="M38 40 H50 M70 40 H82 M38 46 H50 M70 46 H82" opacity=".55"/>' +
      '<path d="M96 62 V54 l4 -4 l4 4 V62" opacity=".7"/>',
  ),

  /** A timber quay over the water, a bollard and a crane. */
  harbour: wrap(
    '<path d="M4 50 H70 V56 H4"/><path d="M10 56 V66 M24 56 V66 M38 56 V66 M52 56 V66 M66 56 V66"/>' +
      waves(4, 116, 64) + waves(72, 116, 56) +
      '<path d="M18 50 V46 h4 v4"/><path d="M40 50 V18 L60 24 M40 22 L56 26 M58 24 V36"/><path d="M55 36 h6 v4 h-6 Z"/>' +
      '<circle cx="34" cy="44" r="6"/><path d="M34 38 V50 M28 44 H40" opacity=".6"/>',
  ),

  /** A cog under sail: one square sail, castles fore and aft. */
  cog: wrap(
    waves(4, 116, 62) +
      '<path d="M20 50 H100 L92 60 H28 Z"/><path d="M24 50 V44 H38 V50 M84 50 V42 H100 V50"/>' +
      '<path d="M60 50 V12"/><path d="M44 16 H76 C78 26 78 36 76 42 H44 C42 36 42 26 44 16 Z"/>' +
      '<path d="M60 12 L68 15 L60 18" /><path d="M48 24 H72 M48 32 H72" opacity=".5"/>',
  ),

  /** A bakehouse with its domed oven and a smoking chimney. */
  'ind:bakery': wrap(
    ground() + house(22, 44, 22, 13) + door(38, 9) + win(26, 46) + win(54, 46) +
      '<path d="M58 27 V19 H63 V31"/>' + smoke(61, 18) +
      '<path d="M70 62 C70 46 98 46 98 62"/><path d="M80 62 V56 a4 4 0 0 1 8 0 V62"/>' +
      '<path d="M100 62 c0 -2.5 2 -4 5 -4 c3 0 5 1.5 5 4 Z M102 59.5 l1 -1.5 M105 59 l1 -1.5" opacity=".8"/>',
  ),

  /** A brewhouse, casks at its door and the ale-stake hung out. */
  'ind:brewery': wrap(
    ground() + house(26, 48, 22, 13) + door(44, 10) + win(31, 46) + win(63, 46) +
      '<path d="M66 27 V18 H71 V31"/>' + smoke(69, 17) +
      '<path d="M74 34 H92 M92 34 V38"/><path d="M88 38 c0 -3 8 -3 8 0 c2 1 2 5 -1 6 c-1 2 -5 2 -6 0 c-3 -1 -3 -5 -1 -6 Z" opacity=".85"/>' +
      cask(84) + cask(94) + cask(89, GROUND - 7),
  ),

  /** A fish hut on stilts by the water, the catch drying on a rack. */
  'ind:fishery': wrap(
    '<path d="M4 62 H60"/>' + waves(60, 116, 62) +
      '<path d="M66 62 V50 M90 62 V50 M62 50 H94 V36 H62 Z M58 36 L78 26 L98 36"/>' +
      '<path d="M74.5 50 V43 a3.5 3.5 0 0 1 7 0 V50"/>' +
      '<path d="M14 62 V40 M40 62 V40 M12 42 H42"/>' +
      '<path d="M18 42 v5 c0 2 -2 3 -2 5 M24 42 v5 c0 2 2 3 2 5 M30 42 v5 c0 2 -2 3 -2 5 M36 42 v5 c0 2 2 3 2 5" opacity=".85"/>' +
      '<path d="M100 58 H114 L111 61 H103 Z M107 58 V50 L112 56" opacity=".8"/>',
  ),

  /** A hunter's lodge among the firs, antlers over the door. */
  'ind:hunting_lodge': wrap(
    ground() + fir(14, 34) + fir(28, 26) + fir(100, 32) +
      house(42, 40, 18, 12) + door(57, 9) +
      '<path d="M43 52 H81 M43 48 H81" opacity=".45"/>' +
      '<path d="M57 34 c-2 -2 -3 -5 -2 -8 M55.5 30 l-3 -1 M63 34 c2 -2 3 -5 2 -8 M64.5 30 l3 -1 M57 34 H63"/>',
  ),

  /** A bottle kiln, smoking, the ware stacked beside it. */
  'ind:kiln': wrap(
    ground() +
      '<path d="M38 62 C30 48 34 30 50 26 V18 H58 V26 C74 30 78 48 70 62"/><path d="M48 62 V54 a6 6 0 0 1 12 0 V62"/>' +
      smoke(54, 17) + smoke(57, 15) +
      '<path d="M80 62 V52 H96 V62 M80 57 H96 M88 52 V62" opacity=".85"/>' +
      '<path d="M100 62 c-2 -3 -2 -6 1 -8 h4 c3 2 3 5 1 8 Z M101 54 v-2 h4 v2" opacity=".85"/>',
  ),

  /** A stone face cut in steps, blocks dressed and stacked, a crane. */
  'ind:quarry': wrap(
    '<path d="M4 62 H116"/><path d="M8 62 V22 H30 V32 H44 V42 H58 V62"/>' +
      '<path d="M12 30 l6 4 M20 40 l7 -3 M14 50 l8 2 M34 38 l6 2 M46 50 l6 -3" opacity=".55"/>' +
      '<path d="M66 62 H82 V54 H66 Z M70 54 H86 V46 H70 Z M84 62 H100 V54 H84 Z"/>' +
      '<path d="M104 62 V24 L90 30 M104 28 L94 32 M92 30 V40"/><path d="M89 40 h6 v3 h-6 Z"/>',
  ),

  /** A salting house: barrels packed, salt heaped, fish laid out on a board. */
  'ind:salter': wrap(
    ground() + house(16, 42, 20, 12) + door(32, 9) + win(20, 46) +
      cask(68) + cask(78) + cask(73, GROUND - 7) +
      '<path d="M86 62 c2 -6 6 -9 8 -9 c2 0 6 3 8 9" opacity=".85"/>' +
      '<path d="M86 50 H112 M90 50 V62 M108 50 V62"/><path d="M92 48 c2 -1.5 5 -1.5 7 0 l2 -1 v2 l-2 -1 c-2 1.5 -5 1.5 -7 0 Z" opacity=".85"/>',
  ),

  /** Shallow pans by the sea, the salt raked into white heaps. */
  'ind:saltern': wrap(
    waves(4, 40, 58) +
      '<path d="M44 62 H116"/><path d="M48 58 H70 V62 M74 58 H96 V62 M48 58 V62 M74 58 V62"/>' +
      '<path d="M50 50 H70 V54 H50 Z M76 50 H96 V54 H76 Z" opacity=".75"/>' +
      '<path d="M100 62 l5 -8 l5 8 M106 62 l4 -6 l4 6"/>' +
      '<path d="M30 58 L42 36 M40 40 h4" opacity=".8"/>',
  ),

  /** A wattle fold with its flock, the shepherd's crook stood by. */
  'ind:shepherds': wrap(
    ground() +
      '<path d="M14 62 C14 48 106 48 106 62" opacity=".8"/><path d="M20 62 V52 M34 62 V50 M50 62 V49 M66 62 V49 M82 62 V50 M98 62 V52" opacity=".55"/>' +
      '<path d="M32 58 c-4 0 -5 -6 0 -7 c1 -3 6 -3 8 -1 c4 -1 6 4 3 6 c0 2 -3 3 -5 2 Z M34 58 v3 M40 58 v3 M44 52 c2 -1 3 0 3 2"/>' +
      '<path d="M60 58 c-4 0 -5 -6 0 -7 c1 -3 6 -3 8 -1 c4 -1 6 4 3 6 c0 2 -3 3 -5 2 Z M62 58 v3 M68 58 v3 M72 52 c2 -1 3 0 3 2"/>' +
      '<path d="M108 62 V30 c0 -4 -5 -4 -5 -1"/>',
  ),

  /** A smithy open at the front: forge aglow, anvil, the chimney smoking. */
  'ind:smith': wrap(
    ground() +
      '<path d="M18 62 V36 H74 V62 M14 36 L46 22 L78 36"/><path d="M26 62 V42 H66 V62" opacity=".6"/>' +
      '<path d="M58 30 V18 H64 V33"/>' + smoke(61, 17) +
      '<path d="M30 62 V52 H46 V62"/><path d="M35 52 c0 -3 6 -3 6 0" /><circle cx="38" cy="49" r="1.6" opacity=".8"/>' +
      '<path d="M52 54 H64 L62 57 H57 V62 M54 62 H62"/>' +
      '<path d="M84 62 V48 M80 48 H88 M90 62 l4 -10 M94 52 l3 1" opacity=".8"/>',
  ),

  /** Vines in rows on stakes down a slope, bunches hanging. */
  'ind:vineyard': wrap(
    '<path d="M4 62 H116"/><path d="M4 40 C40 44 80 54 116 60" opacity=".55"/>' +
      '<path d="M20 61 V38 M42 61 V42 M64 61 V47 M86 61 V52"/>' +
      '<path d="M14 40 C18 36 24 36 28 40 C32 36 38 38 40 42 M36 44 C40 40 46 40 50 44 C54 40 60 42 62 46 M58 49 C62 45 68 45 72 49 C76 45 82 47 84 51"/>' +
      '<circle cx="24" cy="43.5" r="1.3"/><circle cx="26" cy="45.5" r="1.3"/><circle cx="46" cy="47.5" r="1.3"/><circle cx="48" cy="49.5" r="1.3"/><circle cx="68" cy="52.5" r="1.3"/><circle cx="70" cy="54.5" r="1.3"/>' +
      '<path d="M98 62 c-2 -4 -2 -8 1 -10 h6 c3 2 3 6 1 10 Z M98 56 h8" opacity=".8"/>',
  ),

  /** A weaver's cottage, the cloth stretched to dry on its tenter frame. */
  'ind:weaver': wrap(
    ground() + house(14, 38, 20, 12) + door(28, 8) + win(18, 46) + win(42, 46) +
      '<path d="M60 62 V38 M112 62 V38 M60 40 H112 M60 56 H112"/>' +
      '<path d="M62 41 H110 V55 H62 Z" opacity=".55"/><path d="M68 41 V55 M76 41 V55 M84 41 V55 M92 41 V55 M100 41 V55" opacity=".3"/>',
  ),

  /** Firs, a felled stump with the axe in it, logs stacked. */
  'ind:woodcutter': wrap(
    ground() + fir(16, 36) + fir(32, 28) + fir(102, 34) +
      '<path d="M48 62 V54 C48 52 58 52 58 54 V62 M48 54 C48 56 58 56 58 54"/>' +
      '<path d="M54 54 L66 40"/><path d="M62.5 44 C60 41 61 37.5 64.5 36.5 L68 40.5 C66.5 43 64.5 44.5 62.5 44 Z"/>' +
      '<circle cx="74" cy="58.5" r="3.5"/><circle cx="82" cy="58.5" r="3.5"/><circle cx="78" cy="52" r="3.5"/>' +
      '<circle cx="74" cy="58.5" r="1"/><circle cx="82" cy="58.5" r="1"/><circle cx="78" cy="52" r="1"/>',
  ),
};

/** The vignette for a work key, or '' when none is drawn. */
export const workArt = (key: string): string => WORK_ART[key] ?? '';
