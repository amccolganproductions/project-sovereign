/**
 * Arms drawn: the shield in its tinctures, and the same arms pressed into wax.
 *
 * One spec (backend/db/heraldry.py, served by /api/arms) and two outputs, both
 * SVG markup strings so any panel can drop them in:
 *   shieldSvg(spec, px)  the coloured shield (faces, realm cards, hover)
 *   sealSvg(spec, opts)  a wax seal: round for a lay lord, a vesica (pointed
 *                        oval) for clergy and women; colourless relief, since a
 *                        seal shows SHAPE only (the reason the generator judges
 *                        uniqueness on shape, plan D2b)
 *
 * The geometry lives in one 100 x 120 box. The positions table below is the
 * renderer's half of the generator's readability table: every (ordinary, n,
 * arr) heraldry.py can roll has a place to put its charges.
 */
import { CHARGES, type Prim } from './charges';
import { primsBox, type Box } from './geom';

export interface ArmsSpec {
  v: number;
  field: { div: string; t: string[] };
  ordinary: { kind: string; t: string } | null;
  charge: { kind: string; t: string; n: number; arr: string } | null;
  diff: null;
}

/** Display pigments - mirror of heraldry.TINCTURE_RGB (heraldry_probe checks it). */
export const TINCTURE_RGB: Record<string, [number, number, number]> = {
  or: [0.84, 0.68, 0.24],
  argent: [0.91, 0.9, 0.85],
  gules: [0.69, 0.16, 0.15],
  azure: [0.16, 0.32, 0.62],
  vert: [0.16, 0.44, 0.24],
  sable: [0.11, 0.1, 0.11],
  purpure: [0.44, 0.2, 0.48],
  tenne: [0.77, 0.42, 0.13],
};

const hex = (t: string): string => {
  const c = TINCTURE_RGB[t] ?? [0.5, 0.5, 0.5];
  return '#' + c.map((v) => Math.round(v * 255).toString(16).padStart(2, '0')).join('');
};

export const INK = '#1b1612';
export const SHIELD = 'M4 4 H96 V52 C96 84 74 104 50 116 C26 104 4 84 4 52 Z';
/** A woman's (and a cleric's) arms are borne on a LOZENGE; it is also the
 *  shape that fills a vesica seal, widest where the vesica is widest. */
const LOZENGE = 'M50 2 L98 60 L50 118 L2 60 Z';

let uid = 0;
const nextId = (p: string): string => `${p}${++uid}`;

// ---------------------------------------------------------------- the field --
function fieldMarkup(div: string, t1: string, t2: string): string {
  const a = hex(t1);
  const b = hex(t2 ?? t1);
  const rect = (x: number, y: number, w: number, h: number, c: string) =>
    `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"/>`;
  const poly = (pts: string, c: string) => `<polygon points="${pts}" fill="${c}"/>`;
  switch (div) {
    case 'per_pale':
      return rect(0, 0, 50, 120, a) + rect(50, 0, 50, 120, b);
    case 'per_fess':
      return rect(0, 0, 100, 56, a) + rect(0, 56, 100, 64, b);
    case 'per_bend':
      return rect(0, 0, 100, 120, b) + poly('0,0 100,0 100,120', a);
    case 'per_chevron':
      return rect(0, 0, 100, 120, a) + poly('50,44 104,104 104,124 -4,124 -4,104', b);
    case 'per_saltire':
      return rect(0, 0, 100, 120, b) + poly('0,0 100,0 50,56', a) + poly('0,120 100,120 50,56', a);
    case 'quarterly':
      return rect(0, 0, 100, 120, b) + rect(0, 0, 50, 56, a) + rect(50, 56, 50, 64, a);
    case 'paly': {
      let s = rect(0, 0, 100, 120, a);
      for (let i = 1; i < 6; i += 2) s += rect((i * 100) / 6, 0, 100 / 6, 120, b);
      return s;
    }
    case 'barry': {
      let s = rect(0, 0, 100, 120, a);
      for (let i = 1; i < 6; i += 2) s += rect(0, (i * 120) / 6, 100, 20, b);
      return s;
    }
    case 'bendy': {
      let s = rect(0, 0, 100, 120, a);
      for (let i = -3; i < 6; i += 2) {
        const o = i * 26;
        s += poly(`${o},0 ${o + 26},0 ${o + 146},120 ${o + 120},120`, b);
      }
      return s;
    }
    case 'chequy': {
      let s = rect(0, 0, 100, 120, a);
      for (let r = 0; r < 6; r++)
        for (let c = 0; c < 5; c++) if ((r + c) % 2) s += rect(c * 20, r * 20, 20, 20, b);
      return s;
    }
    case 'gyronny': {
      let s = rect(0, 0, 100, 120, a);
      const cx = 50, cy = 56;
      const rim: [number, number][] = [[0, 0], [50, -10], [100, 0], [110, 56], [100, 120],
        [50, 130], [0, 120], [-10, 56]];
      for (let i = 0; i < 8; i += 2) {
        const p = rim[i], q = rim[(i + 1) % 8];
        s += poly(`${cx},${cy} ${p[0]},${p[1]} ${q[0]},${q[1]}`, b);
      }
      return s;
    }
    default:
      return rect(0, 0, 100, 120, a);
  }
}

// ------------------------------------------------------------ the ordinary --
function ordinaryMarkup(kind: string, fill: string, stroke: string, sw: number, small: boolean,
                        edge = SHIELD): string {
  const st = sw > 0 ? ` stroke="${stroke}" stroke-width="${sw}"` : '';
  const poly = (pts: string) => `<polygon points="${pts}" fill="${fill}"${st}/>`;
  switch (kind) {
    case 'fess':
      return poly('-4,42 104,42 104,72 -4,72');
    case 'pale':
      return poly('35,-4 65,-4 65,124 35,124');
    case 'bend':
      return poly('-4,-14 14,-14 104,94 104,120 86,120 -4,12');
    case 'bend_sinister':
      return poly('104,-14 86,-14 -4,94 -4,120 14,120 104,12');
    case 'chevron':
      return poly('50,28 106,88 106,110 50,52 -6,110 -6,88');
    case 'cross':
      return poly('39,-4 61,-4 61,44 104,44 104,66 61,66 61,124 39,124 39,66 -4,66 -4,44 39,44');
    case 'saltire':
      return poly('-4,4 8,-6 50,42 92,-6 104,4 60,54 104,108 92,124 50,68 8,124 -4,108 40,54');
    case 'chief':
      return poly('-4,-4 104,-4 104,34 -4,34');
    case 'canton':
      return poly('-4,-4 40,-4 40,40 -4,40');
    case 'pile':
      return poly('22,-4 78,-4 50,96');
    case 'bordure':
      // drawn as a thick stroke of the shield's own outline (clipped inside)
      return small ? '' : `<path d="${edge}" fill="none" stroke="${fill}" stroke-width="22"/>`;
    default:
      return '';
  }
}

// ------------------------------------------------------- where charges go --
export type Spot = [number, number, number]; // cx, cy, size
export const SPOTS: Record<string, Spot[]> = {
  // Each spot is a square the charge's MEASURED ink is fitted into (geom.ts),
  // sized to keep clear of the shield's narrowing base and of the ordinary.
  'none|1|centre': [[50, 53, 70]],
  'none|2|pale': [[50, 29, 38], [50, 78, 36]],
  'none|2|fess': [[28, 50, 38], [72, 50, 38]],
  'none|3|2_1': [[28, 30, 34], [72, 30, 34], [50, 77, 34]],
  'chief|1|centre': [[50, 70, 50]],
  'chief|3|2_1': [[29, 54, 28], [71, 54, 28], [50, 87, 26]],
  'bordure|1|centre': [[50, 54, 52]],
  'bordure|3|2_1': [[33, 37, 26], [67, 37, 26], [50, 75, 26]],
  'canton|1|centre': [[58, 64, 50]],
  'canton|3|2_1': [[72, 22, 26], [31, 62, 28], [70, 62, 28]],
  'fess|2|pale': [[50, 21, 28], [50, 89, 24]],
  'fess|3|2_1': [[26, 21, 26], [74, 21, 26], [50, 89, 24]],
  'chevron|3|2_1': [[21, 22, 26], [79, 22, 26], [50, 89, 24]],
  // in the middle of the two triangles a bend leaves (the lower one is cut
  // short by the shield's curving base)
  'bend|2|sides': [[72, 27, 30], [29, 68, 28]],
  'bend_sinister|2|sides': [[28, 27, 30], [71, 68, 28]],
  'pale|2|fess': [[17, 54, 26], [83, 54, 26]],
};

function primMarkup(p: Prim, fill: string, extra: number): string {
  // `extra` > 0 is the outline pass: every shape grown by that much ink.
  const ink = extra > 0;
  const f = ink ? INK : fill;
  const sw = ink ? ` stroke="${INK}" stroke-width="${extra}" stroke-linejoin="round"` : '';
  switch (p.k) {
    case 'path':
      return `<path d="${p.d}" fill="${f}"${sw}/>`;
    case 'circle':
      return `<circle cx="${p.cx}" cy="${p.cy}" r="${p.r}" fill="${f}"${sw}/>`;
    case 'ellipse':
      return `<ellipse cx="${p.cx}" cy="${p.cy}" rx="${p.rx}" ry="${p.ry}" ` +
        `transform="rotate(${p.rot ?? 0} ${p.cx} ${p.cy})" fill="${f}"${sw}/>`;
    case 'line':
      return `<path d="${p.d}" fill="none" stroke="${f}" stroke-width="${p.w + extra}" ` +
        `stroke-linecap="round" stroke-linejoin="round"/>`;
    case 'ring':
      return `<circle cx="${p.cx}" cy="${p.cy}" r="${p.r}" fill="none" stroke="${f}" ` +
        `stroke-width="${p.w + extra}"/>`;
    case 'detail':
      return ''; // drawn by detailMarkup, after every fill
  }
}

function detailMarkup(p: Prim): string {
  return p.k === 'detail'
    ? `<path d="${p.d}" fill="none" stroke="${INK}" stroke-width="${p.w}" stroke-linecap="round" opacity="0.7"/>`
    : '';
}

const BOXES: Record<string, Box> = {};
const boxOf = (kind: string): Box => (BOXES[kind] ??= primsBox(CHARGES[kind]));

/** One charge, outlined, FITTED into the square spot (cx, cy, size): its ink
 *  (measured, not its nominal 100-box) scaled to the spot and centred on it. */
function chargeMarkup(kind: string, fill: string, cx: number, cy: number, size: number,
                      outline: number, details: boolean): string {
  const prims = CHARGES[kind];
  if (!prims) return '';
  const [x0, y0, x1, y1] = boxOf(kind);
  const w = x1 - x0, h = y1 - y0;
  const room = size - outline * 2; // the outline grows the ink on every side
  const s = Math.min(room / w, room / h);
  const tx = cx - ((x0 + x1) / 2) * s;
  const ty = cy - ((y0 + y1) / 2) * s;
  const body = (outline > 0 ? prims.map((p) => primMarkup(p, fill, outline / s)).join('') : '') +
    prims.map((p) => primMarkup(p, fill, 0)).join('') +
    (details ? prims.map(detailMarkup).join('') : '');
  return `<g transform="translate(${tx.toFixed(2)} ${ty.toFixed(2)}) scale(${s.toFixed(4)})">${body}</g>`;
}

/** One charge alone in its native 100-box, outlined (the bench's drawing desk). */
export function chargeSvg(kind: string, tincture: string, px: number, under = ''): string {
  const prims = CHARGES[kind] ?? [];
  const fill = hex(tincture);
  return `<svg viewBox="0 0 100 100" width="${px}" height="${px}" xmlns="http://www.w3.org/2000/svg">` +
    under + prims.map((p) => primMarkup(p, fill, 2.2)).join('') +
    prims.map((p) => primMarkup(p, fill, 0)).join('') + prims.map(detailMarkup).join('') + '</svg>';
}

function chargesOf(spec: ArmsSpec, fill: string, outline: number, details = false): string {
  const c = spec.charge;
  if (!c) return '';
  const key = `${spec.ordinary?.kind ?? 'none'}|${c.n}|${c.arr}`;
  const spots = SPOTS[key] ?? SPOTS['none|1|centre'];
  return spots.map(([x, y, s]) => chargeMarkup(c.kind, fill, x, y, s, outline, details)).join('');
}

// ------------------------------------------------------------- the shield --
export interface ShieldOpts {
  /** A tooltip (the blazon) on the <svg>. */
  title?: string;
}

/** The coloured shield, `px` tall (the width follows the 100:120 box). At 20 px
 *  and under it drops the outline ink and the bordure: division and charge read. */
export function shieldSvg(spec: ArmsSpec, px: number, opts: ShieldOpts = {}): string {
  const small = px <= 20;
  const clip = nextId('arms-clip-');
  const outline = small ? 0 : 2.2;
  const f = spec.field;
  const o = spec.ordinary;
  const title = opts.title ? `<title>${escapeXml(opts.title)}</title>` : '';
  return (
    `<svg class="arms-shield" viewBox="0 0 100 120" width="${(px * 100) / 120}" height="${px}" ` +
    `role="img" xmlns="http://www.w3.org/2000/svg">${title}` +
    `<defs><clipPath id="${clip}"><path d="${SHIELD}"/></clipPath></defs>` +
    `<g clip-path="url(#${clip})">` +
    fieldMarkup(f.div, f.t[0], f.t[1]) +
    (o ? ordinaryMarkup(o.kind, hex(o.t), INK, small ? 0 : 1.2, small) : '') +
    chargesOf(spec, hex(spec.charge?.t ?? 'or'), outline, px >= 40) +
    // a soft sheen across the shield, top-left light
    `<path d="${SHIELD}" fill="url(#${clip}-sheen)" opacity="0.5"/>` +
    `</g>` +
    `<defs><linearGradient id="${clip}-sheen" x1="0" y1="0" x2="1" y2="1">` +
    `<stop offset="0" stop-color="#fff" stop-opacity="0.22"/>` +
    `<stop offset="0.55" stop-color="#fff" stop-opacity="0"/>` +
    `<stop offset="1" stop-color="#000" stop-opacity="0.25"/></linearGradient></defs>` +
    `<path d="${SHIELD}" fill="none" stroke="${INK}" stroke-width="${small ? 4 : 2.6}"/>` +
    `</svg>`
  );
}

// --------------------------------------------------------------- the seal --
export type SealShape = 'round' | 'vesica';
export type WaxColour = 'red' | 'green' | 'brown' | 'blue';
export interface SealOpts {
  px: number;
  shape?: SealShape;
  wax?: WaxColour;
  /** The legend round the rim (large seals only), e.g. "SIGILLVM BALDWINI". */
  legend?: string;
}

const WAX: Record<WaxColour, [string, string, string]> = {
  // light, mid, dark
  red: ['#b4473a', '#8c2f23', '#5e1d15'],
  green: ['#5f7a45', '#41572e', '#2b3a1e'],
  brown: ['#a07a4a', '#7a5a33', '#523b20'],
  blue: ['#5d7586', '#3a4d5b', '#25323b'], // the lord's own, as .lw-wax-yours
};

/** The same arms, pressed into wax: no colour, only relief. The field's lines,
 *  the ordinary and the charges stand proud of the shield; the shield stands in
 *  a sunk well inside the seal's raised rim. */
export function sealSvg(spec: ArmsSpec, opts: SealOpts): string {
  const [hi, mid, lo] = WAX[opts.wax ?? 'red'];
  const vesica = opts.shape === 'vesica';
  const W = vesica ? 100 : 120;
  const H = vesica ? 150 : 120;
  const id = nextId('seal-');
  const outer = vesica
    ? 'M50 1 C96 32 100 106 50 149 C0 106 4 32 50 1 Z'
    : 'M60 1 A59 59 0 1 1 59.9 1 Z';
  const well = vesica
    ? 'M50 9 C88 38 92 104 50 141 C8 104 12 38 50 9 Z'
    : 'M60 9 A51 51 0 1 1 59.9 9 Z';
  const showLegend = !!opts.legend && opts.px >= 54;
  const tiny = opts.px < 34;
  // The shield FILLS the well, seated low: scaled until its top corners and
  // its point both sit on one circle (radius 47, inside the well's 51), which
  // closes the empty wax that a box-centred heater shield leaves under its
  // point. Solved: s = 224 * 47 / 14660; top = 60 + 47 - 116 s.
  // A vesica takes the arms on a lozenge, its waist at the vesica's widest.
  const escut = vesica ? LOZENGE : SHIELD;
  const sh = vesica
    ? { x: 50 - 50 * 0.56, y: 74 - 60 * 0.56, s: 0.56 }
    : { x: 60 - 50 * 0.718, y: 23.7, s: 0.718 };
  // Relief in shield units: a shadow down-right, a catch-light up-left, the
  // raised face between. Bigger offsets at small sizes, or the press is lost.
  const k = tiny ? 2.2 : 1;
  const tint = (markup: string, c: string) =>
    markup.replace(/fill="#[0-9a-f]{6}"/g, `fill="${c}"`).replace(/stroke="#[0-9a-f]{6}"/g, `stroke="${c}"`);
  const relief = (markup: string, face: string) =>
    `<g transform="translate(${2.4 * k} ${3 * k})" opacity="0.9">${tint(markup, lo)}</g>` +
    `<g transform="translate(${-1.2 * k} ${-1.4 * k})" opacity="0.85">${tint(markup, hi)}</g>` +
    tint(markup, face);
  // Inside the shield: the field's partition LINES only, then the ordinary and
  // the charges as raised shapes.
  const lines = partitionLines(spec.field.div);
  const raised =
    (spec.ordinary ? ordinaryMarkup(spec.ordinary.kind, '#000000', '#000000', 0, opts.px < 34,
                                    vesica ? LOZENGE : SHIELD) : '') +
    // a lozenge has no corners to hold charges: draw them in toward its waist
    (vesica
      ? `<g transform="translate(50 60) scale(0.74) translate(-50 -60)">${chargesOf(spec, '#000000', 0)}</g>`
      : chargesOf(spec, '#000000', 0));
  const shieldClip = `${id}-clip`;
  const legendPath = vesica ? '' :
    `<path id="${id}-rim" d="M60 60 m-51 0 a51 51 0 1 1 102 0 a51 51 0 1 1 -102 0" fill="none"/>`;
  return (
    `<svg class="arms-seal" viewBox="0 0 ${W} ${H}" width="${(opts.px * W) / H}" height="${opts.px}" ` +
    `xmlns="http://www.w3.org/2000/svg" aria-hidden="true">` +
    `<defs>` +
    `<radialGradient id="${id}-g" cx="0.42" cy="0.36" r="0.75">` +
    `<stop offset="0" stop-color="${hi}"/><stop offset="0.55" stop-color="${mid}"/>` +
    `<stop offset="1" stop-color="${lo}"/></radialGradient>` +
    `<clipPath id="${shieldClip}"><path d="${escut}"/></clipPath>` +
    legendPath +
    `</defs>` +
    `<path d="${outer}" fill="url(#${id}-g)"/>` +
    `<path d="${well}" fill="${mid}" stroke="${lo}" stroke-width="1.5"/>` +
    `<path d="${well}" fill="none" stroke="${hi}" stroke-width="1" opacity="0.5" transform="translate(-0.6 -0.6)"/>` +
    `<g transform="translate(${sh.x} ${sh.y}) scale(${sh.s})">` +
    // the shield's raised rim, its face sunk a shade below the wax
    relief(`<path d="${escut}" fill="none" stroke="#000000" stroke-width="${tiny ? 9 : 6}"/>`, mid) +
    `<path d="${escut}" fill="${sunk(mid, lo)}"/>` +
    `<g clip-path="url(#${shieldClip})">` +
    `<path d="${lines}" fill="none" stroke="${hi}" stroke-width="${tiny ? 5 : 3}" opacity="0.75"/>` +
    relief(raised, raisedFace(hi, mid)) +
    `</g></g>` +
    (showLegend
      ? `<text font-family="Cormorant Garamond, Georgia, serif" font-size="9.5" font-weight="700" ` +
        `letter-spacing="1.2" fill="${lo}"><textPath href="#${id}-rim" startOffset="25%" ` +
        `text-anchor="middle">${escapeXml('+ ' + opts.legend!.toUpperCase())}</textPath></text>`
      : '') +
    `</svg>`
  );
}

function mixHex(a: string, b: string, t: number): string {
  const p = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const x = p(a), y = p(b);
  return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, '0')).join('');
}
/** The sunk face of the shield in the wax. */
const sunk = (mid: string, lo: string) => mixHex(mid, lo, 0.45);
/** The raised charges: lighter than the wax, catching the light. */
const raisedFace = (hi: string, mid: string) => mixHex(hi, mid, 0.25);

/** A division as lines only (the seal shows the partition, never the colours). */
function partitionLines(div: string): string {
  switch (div) {
    case 'per_pale': return 'M50 0 V120';
    case 'per_fess': return 'M0 56 H100';
    case 'per_bend': return 'M0 0 L100 120';
    case 'per_chevron': return 'M0 104 L50 44 L100 104';
    case 'per_saltire': return 'M0 0 L100 120 M100 0 L0 120';
    case 'quarterly': return 'M50 0 V120 M0 56 H100';
    case 'paly': return [1, 2, 3, 4, 5].map((i) => `M${(i * 100) / 6} 0 V120`).join(' ');
    case 'barry': return [1, 2, 3, 4, 5].map((i) => `M0 ${i * 20} H100`).join(' ');
    case 'bendy': return [-3, -2, -1, 0, 1, 2, 3, 4].map((i) => `M${i * 26} 0 L${i * 26 + 120} 120`).join(' ');
    case 'chequy':
      return [1, 2, 3, 4].map((i) => `M${i * 20} 0 V120`).join(' ') + ' ' +
        [1, 2, 3, 4, 5].map((i) => `M0 ${i * 20} H100`).join(' ');
    case 'gyronny': return 'M50 -10 V130 M-10 56 H110 M0 0 L100 120 M100 0 L0 120';
    default: return '';
  }
}

function escapeXml(s: string): string {
  return s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]!));
}
