/**
 * The charges: the beasts, birds and things borne on a shield.
 *
 * THE HOUSE STYLE (heraldry plan D2b, D5):
 *  - Each charge lives in a 100x100 box, centred, facing DEXTER (the viewer's
 *    left), as heraldic beasts do.
 *  - It is a list of primitives: filled shapes, and thick round-capped strokes
 *    for limbs, tails, hafts. The renderer draws every primitive twice: once
 *    wider in the outline ink, once in the tincture. So the outline runs round
 *    the WHOLE silhouette and never between its parts.
 *  - Bold silhouettes, no hairlines: it must read as wax at 16 px. A charge is
 *    told from its family by its outline alone (a lion's mane, a griffin's
 *    wing, a dragon's bat wing and barbed tail).
 *  - Keys match backend/db/heraldry.py CHARGES exactly.
 *  - Absolute M L H V C Q Z only, no arcs: geom.ts measures the ink.
 */

export type Prim =
  | { k: 'path'; d: string }
  | { k: 'circle'; cx: number; cy: number; r: number }
  | { k: 'ellipse'; cx: number; cy: number; rx: number; ry: number; rot?: number }
  | { k: 'line'; d: string; w: number }
  /** A ring or a hole-bearing shape: stroked only, never filled. */
  | { k: 'ring'; cx: number; cy: number; r: number; w: number }
  /** Interior lines in the outline ink (a petal's edge, a door): drawn over the
   *  fill, never outlined, dropped when the charge is too small to show them. */
  | { k: 'detail'; d: string; w: number };

const P = (d: string): Prim => ({ k: 'path', d });
const C = (cx: number, cy: number, r: number): Prim => ({ k: 'circle', cx, cy, r });
const L = (d: string, w: number): Prim => ({ k: 'line', d, w });

/** Mirror a path's x coordinates about x = 50 (absolute M/L/Q/C/Z paths only). */
function mx(d: string): string {
  let i = 0;
  return d.replace(/-?\d+(\.\d+)?/g, (n) => (i++ % 2 === 0 ? String(100 - Number(n)) : n));
}

/** Move an absolute M/L/C/Q path by (dx, dy). */
function mv(d: string, dx: number, dy: number): string {
  let i = 0;
  return d.replace(/-?\d+(\.\d+)?/g, (n) => {
    const v = Number(n) + (i++ % 2 === 0 ? dx : dy);
    return String(Math.round(v * 10) / 10);
  });
}

function starPath(points: number, ro: number, ri: number, rot = -90, cx = 50, cy = 50): string {
  let d = '';
  for (let i = 0; i < points * 2; i++) {
    const r = i % 2 === 0 ? ro : ri;
    const a = ((rot + (i * 180) / points) * Math.PI) / 180;
    d += `${i ? 'L' : 'M'}${(cx + r * Math.cos(a)).toFixed(1)} ${(cy + r * Math.sin(a)).toFixed(1)} `;
  }
  return d + 'Z';
}

// ------------------------------------------------------------ the beasts --
// Every body is DRAWN, never an oval: a deep chest, a waist, a rounded haunch;
// limbs taper to jointed paws with claws; manes and tail-tufts are flames. The
// rampant beasts rear on the sinister hind leg, forepaws raised to dexter.

/** Clawed paws, raised: the lion's forelegs, reused (narrowed) by the wolf. */
const LION_FORE: Prim[] = [
  P(mv('M41 35 C34 32 28 29 22 25 L18 21 L16 25 L12 23 L14 28 L9 29 L15 32 L22 32 ' +
    'C29 37 34 41 41 43 Z', 0, 9)),
  P(mv('M42 46 C35 49 29 51 23 50 L18 47 L17 51 L12 51 L16 55 L13 58 L20 57 L25 56 ' +
    'C32 57 38 56 45 53 Z', 0, 6)),
];
const LION_HIND: Prim[] = [
  // the dexter hind leg, kicked forward
  P('M55 69 C50 77 45 82 39 84 L34 82 L31 86 L34 88 L30 91 L36 92 L42 91 ' +
    'C50 89 57 84 62 77 Z'),
  // the sinister hind leg, planted
  P('M65 71 C73 77 76 85 72 90 L75 95 L73 97 L60 97 L58 94 L64 92 C66 87 63 82 57 77 Z'),
];
const LION_TORSO = 'M40 29 C31 36 31 48 38 56 C44 62 49 66 52 72 C55 80 65 84 72 77 ' +
  'C78 70 73 60 65 52 C58 44 55 35 51 28 Z';
const FLAME_TUFT = (x: number, y: number): Prim =>
  P(`M${x - 3} ${y + 3} C${x - 7} ${y - 4} ${x - 3} ${y - 11} ${x + 3} ${y - 13} ` +
    `C${x + 2} ${y - 8} ${x + 8} ${y - 8} ${x + 6} ${y - 2} C${x + 11} ${y - 1} ` +
    `${x + 8} ${y + 6} ${x + 2} ${y + 4} Z`);

const LION_MANE = 'M44 6 Q50 1 53 2 Q51 6 55 8 Q60 4 63 6 Q59 10 61 14 Q67 13 68 17 Q62 19 63 23 ' +
  'Q69 25 68 30 Q62 29 61 33 Q65 38 62 41 Q57 37 55 40 Q57 46 53 48 Q51 42 47 43 ' +
  'Q46 49 41 48 Q43 43 39 40 L44 25 Z';
const LION_HEAD = 'M27 15 C31 9 41 8 47 13 C51 17 51 24 48 29 L41 32 C37 34 33 33 31 31 L25 32 ' +
  'L20 30 L26 27 L17 25 L17 19 C21 18 24 18 27 15 Z';
const LION_EAR = 'M40 10 L43 3 L47 11 Z';

const LION_RAMPANT: Prim[] = [
  L('M71 76 C88 76 92 60 85 50 C79 42 80 32 86 26', 4.2), // the tail, rising
  FLAME_TUFT(86, 26),
  P(LION_TORSO),
  ...LION_HIND,
  ...LION_FORE,
  // the mane: flames down the neck and behind the head
  P(LION_MANE),
  P(LION_HEAD), // the head in profile: a square muzzle, jaws open
  P(LION_EAR),
  { k: 'detail', d: 'M33 18 L36 18', w: 2.4 },
];

const GRIFFIN: Prim[] = [
  L('M71 76 C88 78 92 64 86 56', 4.2),
  FLAME_TUFT(87, 54),
  // the raised wing, its feathers stepped
  P('M50 33 C53 22 60 12 70 4 L72 12 L78 6 L79 15 L86 10 L85 20 L92 18 L88 28 ' +
    'L95 30 L86 36 C76 41 64 44 55 46 Z'),
  P(LION_TORSO),
  ...LION_HIND,
  // the eagle's forelegs: talons spread
  P(mv('M41 35 C34 32 28 29 22 25 L17 19 L16 25 L10 22 L14 28 L7 29 L15 32 L22 32 ' +
    'C29 37 34 41 41 43 Z', 0, 15)),
  P(mv('M42 46 C35 49 29 51 23 50 L17 46 L17 51 L10 51 L16 55 L11 59 L20 57 L25 56 ' +
    'C32 57 38 56 45 53 Z', 0, 12)),
  // the neck's feathers and the eagle's head, beak hooked
  P('M38 40 C36 32 38 26 42 22 L50 26 C52 32 50 38 46 42 Z'),
  P('M30 15 C35 9 45 10 48 17 C50 23 48 29 43 31 L35 31 C33 29 33 28 32 27 Z'),
  P('M33 18 L16 23 C15 27 18 30 22 28 L20 26 L34 27 Z'),
  P('M42 11 L46 2 L49 13 Z'), // ear-tuft
  { k: 'detail', d: 'M37 19 L40 19', w: 2.4 },
];

const WOLF: Prim[] = [
  // the brush, hanging then curling
  P('M68 74 C78 78 86 86 87 97 C81 93 75 91 70 87 C74 85 72 81 65 81 Z'),
  P('M40 31 C33 38 34 48 40 55 C45 61 49 66 52 72 C55 80 64 83 70 77 C75 70 71 61 ' +
    '64 53 C58 45 54 37 49 30 Z'),
  P('M55 70 C51 77 46 82 40 84 L35 82 L33 86 L36 87 L33 90 L42 90 C50 88 56 83 61 77 Z'),
  P('M64 72 C71 78 73 85 70 90 L73 95 L71 97 L60 97 L59 94 L64 92 C65 87 62 82 57 77 Z'),
  P(mv('M42 37 C35 34 29 31 23 27 L19 23 L17 27 L13 26 L15 30 L11 31 L16 33 L23 33 ' +
    'C30 38 35 41 42 42 Z', 0, 15)),
  P(mv('M43 47 C36 50 30 52 24 51 L19 48 L18 52 L14 52 L17 55 L15 58 L22 57 ' +
    'C31 58 38 56 45 53 Z', 0, 12)),
  // the ruff and the long head, jaws open
  P('M44 22 C51 24 53 33 49 40 L39 38 L40 26 Z'),
  P('M30 18 C34 12 42 12 46 18 L48 26 C44 30 38 31 33 30 L12 27 C10 25 11 22 15 21 Z'),
  P('M31 29 L14 30 L20 34 L33 33 Z'),
  P('M37 14 L39 2 L44 15 Z'), // pricked ears
  P('M42 15 L47 4 L48 18 Z'),
  { k: 'detail', d: 'M33 19 L36 19', w: 2.2 },
];

const BEAR: Prim[] = [
  // the heavy body, hunched shoulders
  P('M36 26 C25 35 26 50 34 58 C40 64 44 70 46 77 C50 87 66 89 74 81 C80 73 77 61 ' +
    '69 51 C63 41 59 32 53 25 Z'),
  // thick hind legs, broad paws
  P('M52 72 C46 80 42 85 36 87 L30 86 L29 90 L33 92 L46 92 C54 90 60 84 64 78 Z'),
  P('M66 72 C75 79 77 87 73 92 L76 97 L58 97 L58 93 L64 91 C66 86 62 81 56 77 Z'),
  // thick forelegs, claws
  P(mv('M38 34 C31 32 25 29 19 25 L15 22 L14 26 L11 26 L13 30 L10 32 L15 34 L22 35 ' +
    'C29 40 33 42 39 44 Z', 0, 15)),
  P(mv('M39 47 C32 50 26 52 20 51 L16 49 L15 53 L12 54 L15 57 L13 60 L20 59 L26 58 ' +
    'C33 59 38 57 44 54 Z', 0, 12)),
  // the head: a heavy brow, a long snout, one small round ear set back
  P('M31 14 C36 8 46 8 50 14 C53 20 52 27 47 31 L37 32 L17 29 C13 28 13 23 17 21 ' +
    'C22 20 26 19 31 14 Z'),
  C(44, 10, 3.6),
  { k: 'detail', d: 'M34 18 L37 18 M22 27 L28 27', w: 2.2 },
];

const DRAGON: Prim[] = [
  // the long tail, coiled, ending in a barb
  L('M70 76 C92 82 94 64 86 56 C80 50 84 40 92 38', 4),
  P('M88 40 L98 30 L97 44 Z'),
  // the bat wing: ribs and a scalloped trailing edge
  P('M52 33 C55 20 62 10 72 3 L73 20 L82 9 L82 26 L93 19 L88 36 ' +
    'C82 34 78 38 77 43 C72 40 67 42 65 47 Z'),
  P('M40 31 C33 38 34 48 40 55 C45 61 49 66 52 72 C55 80 64 83 70 77 C75 70 71 61 ' +
    '64 53 C58 45 54 37 49 30 Z'),
  // the dorsal crest
  P('M50 30 L56 30 L56 36 L61 37 L60 43 L66 45 L64 51 L58 47 Z'),
  P('M55 70 C51 77 46 82 40 84 L35 81 L32 86 L36 87 L32 91 L42 90 C50 88 56 83 61 77 Z'),
  P('M64 72 C71 78 73 85 70 90 L74 94 L72 97 L60 97 L58 94 L64 92 C65 87 62 82 57 77 Z'),
  P(mv('M42 37 C35 34 29 31 23 27 L18 21 L17 27 L11 25 L15 30 L9 32 L16 33 L23 33 ' +
    'C30 38 35 41 42 42 Z', 0, 15)),
  P(mv('M43 47 C36 50 30 52 24 51 L18 47 L18 52 L12 52 L17 55 L13 59 L22 57 ' +
    'C31 58 38 56 45 53 Z', 0, 12)),
  // the neck and the long head, horned, jaws open, tongue barbed
  P('M38 40 C36 32 37 26 40 22 L48 25 C50 31 48 37 45 41 Z'),
  P('M32 17 C37 12 45 13 48 19 L47 25 L38 27 L14 25 L12 21 Z'),
  P('M36 26 L16 30 L20 33 L37 31 Z'),
  P('M14 27 L5 26 L8 23 Z'),
  P('M42 14 L47 3 L49 17 Z'),
  P('M38 14 L38 5 L43 15 Z'),
  { k: 'detail', d: 'M36 18 L39 18', w: 2.2 },
];

// Walking beasts go to dexter: three paws down, the dexter fore raised.
const LION_PASSANT: Prim[] = [
  // the tail, over the back
  L('M82 44 C93 37 91 24 83 21 C77 18 77 11 83 7', 3.6),
  FLAME_TUFT(84, 8),
  P('M28 46 C30 38 42 36 52 38 C62 40 72 38 80 42 C88 46 88 58 80 62 C70 66 58 62 ' +
    '50 62 C42 62 32 62 28 56 Z'),
  // the legs: dexter fore raised, three planted, clawed
  P('M31 53 C27 57 21 59 16 58 L12 55 L11 59 L7 60 L11 62 L9 65 L18 64 C25 64 31 62 37 58 Z'),
  P('M36 58 C37 66 37 74 36 80 L31 82 L31 86 L43 86 L42 80 C43 72 44 64 44 58 Z'),
  P('M66 58 C64 66 62 74 60 80 L55 82 L55 86 L67 86 L66 80 C69 72 72 66 74 60 Z'),
  P('M78 58 C80 66 82 74 82 80 L78 83 L78 86 L90 86 L88 80 C88 72 87 64 86 56 Z'),
  // the rampant lion's own mane and head, moved to the front of the walk
  P(mv(LION_MANE, -10, 15)),
  P(mv(LION_HEAD, -10, 15)),
  P(mv(LION_EAR, -10, 15)),
  { k: 'detail', d: 'M23 33 L26 33', w: 2.2 },
];

const BOAR: Prim[] = [
  // the deep forequarters, the back falling to the rump
  P('M30 44 C34 33 46 28 60 30 C72 31 82 36 86 44 C89 52 86 60 80 62 C70 64 56 62 ' +
    '46 62 C38 62 32 58 30 52 Z'),
  // a short saw of bristles along the spine
  P('M38 35 L41 28 L44 33 L48 27 L51 32 L55 26 L58 31 L62 27 L64 32 L68 29 L69 35 Z'),
  // the long head, carried low; the snout's flat end; the upturned tusk
  P('M35 39 C27 39 19 43 13 49 L8 55 C9 59 13 60 18 58 L28 58 C32 56 35 50 37 46 Z'),
  P('M16 56 C12 52 13 47 17 47 C16 50 16 53 18 56 Z'),
  P('M31 37 L35 29 L38 38 Z'), // ear
  // thin legs and cloven trotters
  L('M38 60 L36 80', 5), L('M46 61 L47 80', 5),
  L('M72 60 L72 80', 5), L('M80 59 L83 80', 5),
  L('M33 81 L39 81 M44 81 L50 81 M69 81 L75 81 M80 81 L86 81', 3),
  L('M86 46 C93 42 95 49 90 51', 3), // the curled tail
  { k: 'detail', d: 'M24 46 L27 46 M8 53 L10 57', w: 2 },
];

const STAG: Prim[] = [
  P('M30 48 C34 42 46 40 58 40 C70 40 78 42 82 48 C84 54 80 58 74 58 C64 60 50 60 ' +
    '40 58 C34 58 30 54 30 48 Z'),
  // the neck, raised; the head; the ear
  P('M30 50 C28 40 26 32 24 26 L32 24 C34 32 38 40 41 46 Z'),
  P('M18 26 C20 20 28 18 32 22 L33 28 L26 30 L11 32 L9 29 Z'),
  P('M30 21 L38 16 L34 25 Z'),
  // the antlers, tined
  L('M26 21 C24 13 22 9 18 4 M23 13 L15 13 M24 17 L17 20 M28 21 C30 13 34 9 38 3 ' +
    'M32 12 L39 12 M30 17 L37 19', 3),
  // long legs, slender, a hoof each
  L('M38 56 L35 72 L37 88', 4.6),
  L('M45 58 L46 74 L42 89', 4.6),
  L('M70 57 L73 73 L70 89', 4.6),
  L('M78 55 L84 71 L82 89', 4.6),
  P('M82 45 L89 43 L86 50 Z'), // the scut
  { k: 'detail', d: 'M21 24 L24 24', w: 2 },
];

const HORSE: Prim[] = [
  // the tail, set high, falling in a long sweep
  P('M84 40 C92 40 96 50 96 62 C96 72 92 80 90 85 C88 77 88 68 86 60 C85 54 84 48 81 44 Z'),
  // the barrel
  P('M30 42 C34 36 44 34 56 35 C68 36 78 36 84 42 C88 48 87 56 82 60 C76 63 66 62 58 61 ' +
    'C50 62 42 62 36 60 C31 57 28 50 30 42 Z'),
  // the neck, its crest arched
  P('M30 48 C26 40 25 32 27 24 L33 15 C38 16 42 20 44 26 C46 30 47 34 48 38 Z'),
  // the long head: a flat brow down to a soft muzzle, the jaw rounding back
  P('M34 14 C30 12 26 13 23 16 L11 30 C8 34 10 38 14 38 L20 37 C24 34 26 31 28 29 ' +
    'C30 27 31 24 31 21 Z'),
  P('M32 15 L34 6 L37 15 Z'), // the ear, pricked
  // the mane, in locks along the crest
  P('M34 12 C39 12 42 16 43 19 L46 19 C46 23 47 25 48 27 L51 28 C50 31 50 33 50 36 ' +
    'L48 39 C45 33 42 27 38 21 C36 18 35 16 33 15 Z'),
  // the legs: knees, hocks, fetlocks, wedge hooves; the dexter fore lifted
  P('M33 56 L28 65 L22 69 L19 75 L24 77 L26 72 L32 69 L39 60 Z'),
  P('M37 58 L36 72 L37 74 L36 86 L34 90 L41 90 L40 86 L41 74 L42 72 L43 60 Z'),
  P('M70 58 C72 64 74 68 72 72 L70 86 L68 90 L75 90 L75 86 L77 72 C79 66 78 60 77 57 Z'),
  P('M79 56 C83 62 85 68 83 72 L81 86 L79 90 L86 90 L86 86 L88 72 C90 64 88 58 86 52 Z'),
  { k: 'detail', d: 'M23 21 L25 21 M13 33 L14 34', w: 2 },
];

// --------------------------------------------------------------- the birds --
const EAGLE_WING = 'M44 40 L8 16 L12 28 L5 32 L14 40 L7 46 L18 50 L12 57 L44 58 Z';
const EAGLE: Prim[] = [
  P(EAGLE_WING),
  P(mx(EAGLE_WING)),
  P('M44 70 L34 94 L50 85 L66 94 L56 70 Z'), // tail
  L('M45 72 L33 82 M33 82 L28 82 M33 82 L31 87', 3.5),
  L('M55 72 L67 82 M67 82 L72 82 M67 82 L69 87', 3.5),
  // the body: a keel of a breast tapering to the tail
  P('M50 32 C60 34 61 46 59 58 C58 66 55 72 50 74 C45 72 42 66 41 58 C39 46 40 34 50 32 Z'),
  // the head and neck, turned to dexter; the hooked beak
  P('M45 36 C42 28 43 19 50 16 C56 15 59 20 58 26 L56 36 Z'),
  P('M46 19 L36 21 C35 25 38 27 41 25 L46 25 Z'),
  { k: 'detail', d: 'M50 21 L52 21', w: 2 },
];

const MARTLET: Prim[] = [
  // the long forked tail
  P('M64 54 L97 42 L85 57 L98 67 L64 63 Z'),
  // the body, a swallow's: full breast, tapering to the tail
  P('M18 46 C22 37 34 35 44 39 C54 43 62 48 70 52 L70 62 C60 66 44 68 32 64 ' +
    'C23 61 16 55 18 46 Z'),
  C(23, 43, 9),
  P('M15 41 L6 44 L15 46 Z'), // beak
  // the folded wing, lying along the back toward the tail
  P('M34 41 C46 31 63 29 82 33 C72 40 60 47 46 53 C40 52 35 48 34 41 Z'),
  // tufts for feet: a martlet has none
  P('M38 64 L35 73 L41 68 L44 75 L47 66 Z'),
  { k: 'detail', d: 'M20 40 L22 40', w: 2 },
];

const SWAN: Prim[] = [
  P('M20 66 C24 56 40 52 58 54 C72 56 84 52 93 45 C93 58 87 72 72 76 C56 80 32 80 ' +
    '22 74 Z'),
  // the wing, half raised
  P('M42 57 C52 42 69 35 87 37 C81 47 71 56 56 61 Z'),
  // the neck, curved; the head; the beak
  L('M26 64 C18 56 18 46 24 38 C30 30 28 22 22 18', 7),
  C(22, 16, 6),
  P('M17 14 L6 17 L17 20 Z'),
];

const FISH: Prim[] = [
  P('M76 50 L97 32 L92 50 L97 68 Z'), // tail fin
  P('M8 50 C20 36 44 33 62 39 C70 42 76 46 80 50 C76 54 70 58 62 61 C44 67 20 64 8 50 Z'),
  P('M40 37 L50 23 L59 39 Z'), // dorsal fin
  P('M44 62 L52 75 L57 61 Z'),
  { k: 'detail', d: 'M22 50 C26 46 26 54 22 50 M30 42 C33 46 33 54 30 58', w: 2 },
];

// ------------------------------------------------------ the round charges --

const MULLET: Prim[] = [P(starPath(5, 46, 19))];
const SUN: Prim[] = [P(starPath(16, 47, 30)), C(50, 50, 24)];
const ROSE: Prim[] = [
  P(starPath(5, 47, 30, -54)), // the barbs between the petals
  ...[0, 1, 2, 3, 4].map((i) => {
    const a = ((-90 + i * 72) * Math.PI) / 180;
    return C(50 + 21 * Math.cos(a), 50 + 21 * Math.sin(a), 17);
  }),
  C(50, 50, 12),
  { k: 'detail', d: 'M38 50 C38 34 62 34 62 50 C62 66 38 66 38 50 Z', w: 2 },
  // the petals parted: a line from the seeds out between each pair
  { k: 'detail', d: [0, 1, 2, 3, 4].map((i) => {
    const a = ((-54 + i * 72) * Math.PI) / 180;
    const p = (r: number) => `${(50 + r * Math.cos(a)).toFixed(1)} ${(50 + r * Math.sin(a)).toFixed(1)}`;
    return `M${p(13)} L${p(30)}`;
  }).join(' '), w: 2 },
  { k: 'detail', d: 'M47 47 L47 47.5 M53 47 L53 47.5 M50 52 L50 52.5 M46 53 L46 53.5 M54 53 L54 53.5', w: 3 },
];
const ANNULET: Prim[] = [{ k: 'ring', cx: 50, cy: 50, r: 32, w: 14 }];
const WHEEL: Prim[] = [
  { k: 'ring', cx: 50, cy: 50, r: 38, w: 9 },
  L('M50 14 L50 86 M14 50 L86 50 M25 25 L75 75 M75 25 L25 75', 6),
  C(50, 50, 11),
];
// Horns up: the outer circle (50,54) r40 less the inner (50,38) r34; they
// meet at (16.5, 32.1) and (83.5, 32.1).
const CRESCENT: Prim[] = [
  // a broad crescent, horns up: the inner curve sits high
  P('M12 28 C6 62 28 92 50 92 C72 92 94 62 88 28 C80 50 66 62 50 62 C34 62 20 50 12 28 Z'),
];

// ----------------------------------------------------------- the crosses --
const CROSS_PATEE: Prim[] = [
  P('M42 40 L30 6 L70 6 L58 40 L94 30 L94 70 L58 60 L70 94 L30 94 L42 60 ' +
    'L6 70 L6 30 Z'),
];
const CROSS_MOLINE: Prim[] = [
  L('M50 22 L50 78 M22 50 L78 50', 16),
  // each arm parts into two curled ends
  L('M50 24 Q38 22 36 10 M50 24 Q62 22 64 10', 9),
  L('M50 76 Q38 78 36 90 M50 76 Q62 78 64 90', 9),
  L('M24 50 Q22 38 10 36 M24 50 Q22 62 10 64', 9),
  L('M76 50 Q78 38 90 36 M76 50 Q78 62 90 64', 9),
];

// ---------------------------------------------------- the fleur, the shell --
const FLEUR: Prim[] = [
  // the central petal, a lancet
  P('M50 2 C61 14 64 32 56 50 L44 50 C36 32 39 14 50 2 Z'),
  // the side petals: up and out from the band, curling down to a point
  P('M45 48 C34 30 12 28 8 42 C6 52 14 60 22 56 C16 52 17 44 25 43 C33 42 39 48 41 55 Z'),
  P(mx('M45 48 C34 30 12 28 8 42 C6 52 14 60 22 56 C16 52 17 44 25 43 C33 42 39 48 41 55 Z')),
  // the band
  P('M28 50 L72 50 L72 59 L28 59 Z'),
  // below the band: the stub and its two curled feet
  P('M44 59 C42 72 36 80 26 84 C40 86 47 78 50 70 C53 78 60 86 74 84 C64 80 58 72 56 59 Z'),
  { k: 'detail', d: 'M28 50 L72 50 M28 59 L72 59', w: 1.4 },
];
const ESCALLOP: Prim[] = [
  P('M50 90 L12 46 Q12 12 50 10 Q88 12 88 46 Z'),
  P('M38 86 L30 96 L50 90 L70 96 L62 86 Z'), // the ears
  { k: 'detail', d: 'M50 88 L50 14 M50 88 L30 18 M50 88 L70 18 M50 88 L17 34 M50 88 L83 34', w: 2 },
];

// --------------------------------------------------------- the tools --
const KEY: Prim[] = [
  { k: 'ring', cx: 50, cy: 18, r: 12, w: 8 },
  L('M50 30 L50 92', 9),
  P('M54 72 L70 72 L70 80 L62 80 L62 86 L70 86 L70 94 L54 94 Z'), // the bit
];
const SWORD: Prim[] = [
  P('M45 30 L55 30 L54 86 L50 97 L46 86 Z'), // blade, point down
  L('M28 28 L72 28', 7), // cross-guard
  L('M50 26 L50 10', 7), // grip
  C(50, 7, 6), // pommel
];
const AXE: Prim[] = [
  L('M58 4 L58 96', 7), // haft
  P('M56 12 Q18 2 10 32 Q18 58 56 46 Z'), // the broad blade
  P('M60 24 L76 29 L60 34 Z'), // the back spike
];
const HORSESHOE: Prim[] = [
  P('M18 92 L14 50 C12 26 30 10 50 10 C70 10 88 26 86 50 L82 92 L66 92 L68 50 C68 38 60 28 50 28 C40 28 32 38 32 50 L34 92 Z'),
];
const BUGLE_HORN: Prim[] = [
  // the baldric, peaked cleanly from the two mounts to a bold heraldic knot and tassels
  L('M32 66 L50 16 L68 62', 5.2),
  P('M43 13 C46 9 54 9 57 13 L55 21 L45 21 Z'),
  P('M46 21 L39 34 L46 33 L49 23 Z'),
  P('M54 21 L61 34 L54 33 L51 23 Z'),
  // the horn: collared mouthpiece to dexter, deep sweep, broad flared bell to sinister
  P('M6 46 L15 38 L19 42 L10 50 Z'),
  P('M12 48 L17 42 C36 68 62 66 78 38 L85 28 L96 54 L86 58 C64 89 34 88 12 48 Z'),
  // proud ferrule mounts and flared bell rim (read even in 16 px colourless wax)
  P('M27 57 L34 52 L38 71 L31 74 Z'),
  P('M62 56 L69 51 L75 68 L68 72 Z'),
  P('M81 26 L88 24 L98 55 L92 58 Z'),
  { k: 'detail', d: 'M84 31 C89 41 91 49 92 55 M31 55 L35 71 M66 53 L71 69', w: 2.2 },
];

// ------------------------------------------------- the tower, the crown --
const TOWER: Prim[] = [
  P('M24 94 L28 30 L22 30 L22 12 L32 12 L32 20 L42 20 L42 12 L58 12 L58 20 ' +
    'L68 20 L68 12 L78 12 L78 30 L72 30 L76 94 Z'),
  { k: 'detail', d: 'M42 94 L42 72 Q50 62 58 72 L58 94 M46 42 L46 52 M54 42 L54 52', w: 2.5 },
];
const CROWN: Prim[] = [
  P('M14 74 L10 32 L30 50 L50 18 L70 50 L90 32 L86 74 Z'),
  P('M12 76 L88 76 L88 88 L12 88 Z'),
  C(10, 28, 5),
  C(50, 14, 5),
  C(90, 28, 5),
];

// ------------------------------------------------ the tree, the sheaf --
const TREE: Prim[] = [
  C(50, 32, 24),
  C(30, 42, 16),
  C(70, 42, 16),
  L('M50 50 L50 88', 11),
  L('M50 86 L34 96 M50 86 L66 96', 6), // roots
];
const GARB: Prim[] = [
  // cinched hourglass wheatsheaf: domed crown of upright grain ears above a tight waist
  P('M36 56 C27 42 20 30 20 18 L29 24 L31 11 L39 20 L44 6 L50 18 L56 6 L61 20 ' +
    'L69 11 L71 24 L80 18 C80 30 73 42 64 56 Z'),
  // drooping outer ears framing the crown
  P('M24 34 C15 30 12 24 14 16 C18 22 23 26 29 30 Z'),
  P(mx('M24 34 C15 30 12 24 14 16 C18 22 23 26 29 30 Z')),
  // broad cut-stalk skirt flaring below the band, notched across the stubble base
  P('M36 60 L22 93 L34 95 L38 89 L44 95 L50 90 L56 95 L62 89 L66 95 L78 93 L64 60 Z'),
  // proud binding cord cinching the waist (distinct silhouette notch even in 16 px wax)
  P('M30 53 L70 53 L70 63 L30 63 Z'),
  { k: 'detail', d: 'M50 20 L50 52 M41 22 L44 52 M59 22 L56 52 M31 28 L38 52 M69 28 L62 52 ' +
    'M43 64 L37 91 M50 64 L50 89 M57 64 L63 91 M35 55 L42 61 M47 55 L54 61 M59 55 L66 61', w: 1.9 },
];

export const CHARGES: Record<string, Prim[]> = {
  lion_rampant: LION_RAMPANT,
  lion_passant: LION_PASSANT,
  eagle: EAGLE,
  griffin: GRIFFIN,
  wolf: WOLF,
  boar: BOAR,
  stag: STAG,
  bear: BEAR,
  horse: HORSE,
  martlet: MARTLET,
  swan: SWAN,
  fish: FISH,
  dragon: DRAGON,
  fleur: FLEUR,
  rose: ROSE,
  mullet: MULLET,
  crescent: CRESCENT,
  sun: SUN,
  annulet: ANNULET,
  cross_patee: CROSS_PATEE,
  cross_moline: CROSS_MOLINE,
  escallop: ESCALLOP,
  key: KEY,
  tower: TOWER,
  sword: SWORD,
  axe: AXE,
  horseshoe: HORSESHOE,
  bugle_horn: BUGLE_HORN,
  crown: CROWN,
  wheel: WHEEL,
  tree: TREE,
  garb: GARB,
};
