import type { ArmsSpec } from '../ui/heraldry/index';
import { paintArmsToCanvas } from './heraldryCanvas';
import type { Emblem, TownTrade } from './townTrades';

/**
 * THE TRADE EMBLEMS, PAINTED (Living Towns WP-F) — one set of drawings for
 * the hanging signs' atlas (render/townSigns.ts) and for the small icons the
 * names in the air and the town's directory show (ui/TownLabels.ts,
 * ui/TownDirectory.ts), so a smithy wears the same anvil over its door and on
 * its row.
 *
 * Period sign-painting: a flat silhouette in one colour on a ground of
 * another — the heraldic tinctures (gules, azure, vert, sable, ochre) under
 * or, argent or sable — inside a painted border on a planked board, with the
 * wear of weather in it. Everything is drawn in a 100-unit box and scaled.
 */

type Ctx = CanvasRenderingContext2D;

/** A board's two paints: the ground and the figure. */
interface Paint {
  ground: string;
  figure: string;
}

const GULES = '#7f2a21';
const AZURE = '#2a4672';
const VERT = '#2d5634';
const SABLE = '#2b2521';
const OCHRE = '#a87a2c';
const OR = '#d8b25a';
const ARGENT = '#e6dcc2';

/** Each emblem's paints: a trade's colours read as a code down the street. */
const PAINT: Record<Emblem, Paint> = {
  anvil: { ground: GULES, figure: OR },
  loaf: { ground: AZURE, figure: OR },
  alebush: { ground: OCHRE, figure: VERT },
  tankard: { ground: VERT, figure: OR },
  shears: { ground: AZURE, figure: ARGENT },
  boot: { ground: OCHRE, figure: SABLE },
  fish: { ground: AZURE, figure: ARGENT },
  horseshoe: { ground: SABLE, figure: ARGENT },
  key: { ground: SABLE, figure: OR },
  pestle: { ground: VERT, figure: ARGENT },
  scales: { ground: GULES, figure: OR },
  hammer: { ground: VERT, figure: ARGENT },
  barrel: { ground: GULES, figure: OR },
  candle: { ground: SABLE, figure: OR },
  quill: { ground: GULES, figure: ARGENT },
  wheel: { ground: OCHRE, figure: SABLE },
  coin: { ground: AZURE, figure: OR },
  bed: { ground: GULES, figure: ARGENT },
  needle: { ground: VERT, figure: OR },
  pot: { ground: OCHRE, figure: GULES },
  arrow: { ground: SABLE, figure: ARGENT },
  skep: { ground: VERT, figure: OR },
  sheaf: { ground: AZURE, figure: OR },
};

export const paintOf = (e: Emblem): Paint => PAINT[e];

/** A small seeded noise, so the same board weathers the same way. */
function rng(seed: number): () => number {
  let s = (seed * 2654435761) >>> 0 || 1;
  return () => {
    s ^= s << 13;
    s ^= s >>> 17;
    s ^= s << 5;
    return ((s >>> 0) % 100000) / 100000;
  };
}

// ---------------------------------------------------------------------------
// the figures, in a 100-unit box (y down), filled or stroked in ctx's colours
// ---------------------------------------------------------------------------

/** Draw emblem `e`'s figure. `fig` is the figure colour, `gr` the ground's
 *  (for the cut lines a silhouette painter leaves in the figure). */
export function drawFigure(c: Ctx, e: Emblem, fig: string, gr: string): void {
  c.save();
  c.fillStyle = fig;
  c.strokeStyle = fig;
  c.lineJoin = 'round';
  c.lineCap = 'round';
  const P = (pts: number[][]) => {
    c.beginPath();
    c.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) c.lineTo(pts[i][0], pts[i][1]);
    c.closePath();
    c.fill();
  };
  const line = (w: number, ...pts: number[][]) => {
    c.lineWidth = w;
    c.beginPath();
    c.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) c.lineTo(pts[i][0], pts[i][1]);
    c.stroke();
  };
  const cut = (w: number, ...pts: number[][]) => {
    c.save();
    c.strokeStyle = gr;
    line(w, ...pts);
    c.restore();
  };
  const disc = (x: number, y: number, r: number, col = fig) => {
    c.save();
    c.fillStyle = col;
    c.beginPath();
    c.arc(x, y, r, 0, Math.PI * 2);
    c.fill();
    c.restore();
  };
  switch (e) {
    case 'anvil': {
      // face and horn, waist, foot
      c.beginPath();
      c.moveTo(8, 33);
      c.quadraticCurveTo(24, 31, 34, 28);
      c.lineTo(88, 28);
      c.lineTo(88, 41);
      c.lineTo(72, 41);
      c.quadraticCurveTo(62, 44, 61, 56);
      c.lineTo(70, 62);
      c.lineTo(78, 74);
      c.lineTo(28, 74);
      c.lineTo(36, 62);
      c.lineTo(45, 56);
      c.quadraticCurveTo(44, 44, 34, 41);
      c.quadraticCurveTo(22, 39, 8, 33);
      c.closePath();
      c.fill();
      cut(1.6, [40, 34], [84, 34]);
      break;
    }
    case 'loaf': {
      c.beginPath();
      c.moveTo(14, 66);
      c.bezierCurveTo(12, 36, 32, 28, 50, 28);
      c.bezierCurveTo(68, 28, 88, 36, 86, 66);
      c.quadraticCurveTo(50, 74, 14, 66);
      c.closePath();
      c.fill();
      for (const x of [32, 48, 64]) cut(3.2, [x - 5, 52], [x + 6, 38]);
      line(3, [16, 76], [84, 76]);
      break;
    }
    case 'tankard': {
      P([[30, 30], [66, 30], [63, 80], [33, 80]]);
      P([[27, 22], [69, 22], [69, 30], [27, 30]]);
      P([[40, 22], [46, 12], [54, 12], [54, 22]]);
      c.lineWidth = 7;
      c.beginPath();
      c.moveTo(64, 38);
      c.bezierCurveTo(86, 38, 86, 66, 63, 68);
      c.stroke();
      cut(2.4, [32, 44], [64, 44]);
      cut(2.4, [33, 70], [63, 70]);
      break;
    }
    case 'alebush': {
      // the ale-stake's garland: a ball of greenery on a stick, hung by a ring
      line(4, [50, 8], [50, 30]);
      c.lineWidth = 3;
      c.beginPath();
      c.arc(50, 10, 4, 0, Math.PI * 2);
      c.stroke();
      const r = rng(7);
      for (let i = 0; i < 46; i++) {
        const a = r() * Math.PI * 2;
        const d = Math.sqrt(r()) * 25;
        const x = 50 + Math.cos(a) * d;
        const y = 56 + Math.sin(a) * d * 0.95;
        c.save();
        c.translate(x, y);
        c.rotate(a + r());
        c.beginPath();
        c.ellipse(0, 0, 7.5, 3.6, 0, 0, Math.PI * 2);
        c.fill();
        c.restore();
      }
      for (let i = 0; i < 9; i++) {
        const a = r() * Math.PI * 2;
        const d = 6 + r() * 15;
        disc(50 + Math.cos(a) * d, 56 + Math.sin(a) * d, 1.6, gr);
      }
      break;
    }
    case 'shears': {
      // two blades crossing at a rivet, two bows below
      P([[50, 52], [24, 10], [30, 9], [55, 46]]);
      P([[50, 52], [76, 10], [70, 9], [45, 46]]);
      line(5, [48, 54], [38, 70]);
      line(5, [52, 54], [62, 70]);
      c.lineWidth = 5;
      c.beginPath();
      c.arc(33, 78, 9, 0, Math.PI * 2);
      c.stroke();
      c.beginPath();
      c.arc(67, 78, 9, 0, Math.PI * 2);
      c.stroke();
      disc(50, 51, 2.4, gr);
      break;
    }
    case 'boot': {
      c.beginPath();
      c.moveTo(34, 12);
      c.lineTo(60, 12);
      c.lineTo(60, 52);
      c.quadraticCurveTo(64, 58, 78, 60);
      c.quadraticCurveTo(90, 62, 90, 72);
      c.lineTo(90, 78);
      c.lineTo(30, 78);
      c.lineTo(30, 70);
      c.quadraticCurveTo(34, 60, 34, 52);
      c.closePath();
      c.fill();
      P([[31, 12], [63, 12], [63, 19], [31, 19]]);
      cut(2.2, [34, 72], [88, 72]);
      break;
    }
    case 'fish': {
      c.beginPath();
      c.moveTo(10, 52);
      c.bezierCurveTo(26, 30, 56, 28, 72, 50);
      c.bezierCurveTo(56, 72, 26, 72, 10, 52);
      c.closePath();
      c.fill();
      P([[68, 50], [90, 32], [84, 50], [90, 68]]);
      P([[38, 36], [48, 24], [56, 36]]);
      disc(22, 48, 2.6, gr);
      cut(2, [30, 42], [32, 60]);
      break;
    }
    case 'horseshoe': {
      c.lineWidth = 13;
      c.lineCap = 'butt';
      c.beginPath();
      c.arc(50, 48, 26, -Math.PI / 2 + 0.62, -Math.PI / 2 - 0.62 + Math.PI * 2);
      c.stroke();
      c.lineCap = 'round';
      for (const a of [-0.2, 0.55, 1.3, 1.84, 2.59, 3.34]) {
        disc(50 + Math.cos(a) * 26, 48 + Math.sin(a) * 26, 1.9, gr);
      }
      break;
    }
    case 'key': {
      c.lineWidth = 7;
      c.beginPath();
      c.arc(26, 50, 12, 0, Math.PI * 2);
      c.stroke();
      P([[37, 46], [88, 46], [88, 54], [37, 54]]);
      P([[66, 54], [74, 54], [74, 70], [66, 70]]);
      P([[78, 54], [86, 54], [86, 64], [78, 64]]);
      break;
    }
    case 'pestle': {
      line(9, [52, 52], [80, 12]);
      disc(81, 11, 6);
      c.beginPath();
      c.moveTo(18, 44);
      c.lineTo(82, 44);
      c.quadraticCurveTo(80, 72, 62, 78);
      c.lineTo(38, 78);
      c.quadraticCurveTo(20, 72, 18, 44);
      c.closePath();
      c.fill();
      P([[36, 78], [64, 78], [68, 86], [32, 86]]);
      cut(2.2, [22, 52], [78, 52]);
      break;
    }
    case 'scales': {
      line(5, [50, 18], [50, 80]);
      P([[34, 80], [66, 80], [70, 88], [30, 88]]);
      line(4, [16, 28], [84, 28]);
      disc(50, 16, 5);
      c.lineWidth = 1.8;
      for (const x of [20, 80]) {
        c.beginPath();
        c.moveTo(x, 28);
        c.lineTo(x - 11, 58);
        c.moveTo(x, 28);
        c.lineTo(x + 11, 58);
        c.stroke();
        c.beginPath();
        c.moveTo(x - 14, 58);
        c.quadraticCurveTo(x, 72, x + 14, 58);
        c.closePath();
        c.fill();
      }
      break;
    }
    case 'hammer': {
      line(8, [28, 86], [60, 34]);
      c.save();
      c.translate(64, 28);
      c.rotate(0.56); // square to the haft
      c.fillRect(-22, -9, 44, 18);
      c.restore();
      cut(2, [52, 22], [76, 36]);
      break;
    }
    case 'barrel': {
      c.beginPath();
      c.moveTo(30, 14);
      c.quadraticCurveTo(18, 50, 30, 86);
      c.lineTo(70, 86);
      c.quadraticCurveTo(82, 50, 70, 14);
      c.closePath();
      c.fill();
      for (const [y, k] of [[24, 0.7], [38, 0.9], [62, 0.9], [76, 0.7]] as const) {
        c.save();
        c.strokeStyle = gr;
        c.lineWidth = 3;
        c.beginPath();
        const half = 26 + (k - 0.7) * 22;
        c.moveTo(50 - half, y);
        c.quadraticCurveTo(50, y + 4, 50 + half, y);
        c.stroke();
        c.restore();
      }
      cut(1.2, [42, 16], [41, 84]);
      cut(1.2, [58, 16], [59, 84]);
      break;
    }
    case 'candle': {
      P([[44, 34], [56, 34], [56, 72], [44, 72]]);
      c.beginPath();
      c.moveTo(50, 8);
      c.quadraticCurveTo(60, 22, 50, 30);
      c.quadraticCurveTo(40, 22, 50, 8);
      c.fill();
      P([[30, 72], [70, 72], [66, 78], [34, 78]]);
      P([[46, 78], [54, 78], [56, 86], [44, 86]]);
      P([[28, 86], [72, 86], [72, 91], [28, 91]]);
      disc(43, 40, 2.4);
      cut(1.6, [50, 30], [50, 35]);
      break;
    }
    case 'quill': {
      c.beginPath();
      c.moveTo(22, 88);
      c.quadraticCurveTo(40, 52, 82, 10);
      c.quadraticCurveTo(76, 40, 46, 64);
      c.quadraticCurveTo(36, 72, 28, 82);
      c.closePath();
      c.fill();
      c.save();
      c.strokeStyle = gr;
      c.lineWidth = 1.6;
      for (let i = 0; i < 7; i++) {
        const t = 0.25 + i * 0.09;
        const x = 22 + (82 - 22) * t;
        const y = 88 + (10 - 88) * t;
        c.beginPath();
        c.moveTo(x, y);
        c.lineTo(x + 7, y + 3);
        c.stroke();
      }
      c.restore();
      line(2.4, [22, 88], [16, 94]);
      break;
    }
    case 'wheel': {
      c.lineWidth = 8;
      c.beginPath();
      c.arc(50, 50, 33, 0, Math.PI * 2);
      c.stroke();
      for (let i = 0; i < 8; i++) {
        const a = (i / 8) * Math.PI * 2;
        line(4.2, [50, 50], [50 + Math.cos(a) * 31, 50 + Math.sin(a) * 31]);
      }
      disc(50, 50, 9);
      disc(50, 50, 3, gr);
      break;
    }
    case 'coin': {
      disc(50, 50, 34);
      c.save();
      c.strokeStyle = gr;
      c.lineWidth = 2;
      c.beginPath();
      c.arc(50, 50, 28, 0, Math.PI * 2);
      c.stroke();
      // the long voided cross of a silver penny, and its pellets
      c.lineWidth = 5;
      c.beginPath();
      c.moveTo(50, 17);
      c.lineTo(50, 83);
      c.moveTo(17, 50);
      c.lineTo(83, 50);
      c.stroke();
      c.restore();
      line(1.6, [50, 18], [50, 82]);
      line(1.6, [18, 50], [82, 50]);
      for (const [x, y] of [[38, 38], [62, 38], [38, 62], [62, 62]]) disc(x, y, 3.4, gr);
      break;
    }
    case 'bed': {
      P([[12, 34], [21, 34], [21, 80], [12, 80]]);
      P([[79, 50], [88, 50], [88, 80], [79, 80]]);
      P([[21, 58], [79, 58], [79, 68], [21, 68]]);
      c.beginPath();
      c.ellipse(32, 52, 10, 6, 0, 0, Math.PI * 2);
      c.fill();
      c.beginPath();
      c.moveTo(40, 56);
      c.quadraticCurveTo(60, 44, 80, 54);
      c.lineTo(80, 72);
      c.lineTo(40, 72);
      c.closePath();
      c.fill();
      disc(16.5, 30, 4);
      disc(83.5, 46, 4);
      cut(1.8, [42, 64], [78, 64]);
      break;
    }
    case 'needle': {
      line(4, [22, 86], [74, 16]);
      c.save();
      c.strokeStyle = gr;
      c.lineWidth = 1.6;
      c.beginPath();
      c.moveTo(70, 21);
      c.lineTo(73.5, 16.5);
      c.stroke();
      c.restore();
      c.lineWidth = 2.6;
      c.beginPath();
      c.moveTo(72, 18);
      c.bezierCurveTo(92, 26, 86, 52, 64, 52);
      c.bezierCurveTo(40, 52, 40, 76, 62, 82);
      c.bezierCurveTo(74, 85, 82, 78, 84, 72);
      c.stroke();
      break;
    }
    case 'pot': {
      // a potter's jug: belly, neck, lip and a handle
      c.beginPath();
      c.moveTo(40, 22);
      c.lineTo(60, 22);
      c.quadraticCurveTo(58, 34, 70, 46);
      c.quadraticCurveTo(80, 60, 66, 80);
      c.lineTo(34, 80);
      c.quadraticCurveTo(20, 60, 30, 46);
      c.quadraticCurveTo(42, 34, 40, 22);
      c.closePath();
      c.fill();
      P([[35, 16], [65, 16], [63, 23], [37, 23]]);
      P([[36, 80], [64, 80], [62, 86], [38, 86]]);
      c.lineWidth = 5;
      c.beginPath();
      c.moveTo(63, 28);
      c.bezierCurveTo(84, 26, 84, 50, 72, 52);
      c.stroke();
      cut(2, [27, 56], [73, 56]);
      break;
    }
    case 'arrow': {
      line(4, [18, 82], [76, 24]);
      P([[86, 14], [64, 22], [70, 28], [78, 36]]);
      P([[24, 76], [10, 72], [16, 66], [28, 70]]);
      P([[24, 76], [28, 90], [34, 84], [30, 72]]);
      P([[32, 68], [18, 64], [24, 58], [36, 62]]);
      P([[32, 68], [36, 82], [42, 76], [38, 64]]);
      break;
    }
    case 'skep': {
      c.beginPath();
      c.moveTo(20, 80);
      c.bezierCurveTo(18, 34, 32, 18, 50, 18);
      c.bezierCurveTo(68, 18, 82, 34, 80, 80);
      c.closePath();
      c.fill();
      c.save();
      c.strokeStyle = gr;
      c.lineWidth = 2.2;
      for (const y of [30, 41, 52, 63, 73]) {
        const w = y < 32 ? 16 : y < 44 ? 25 : 29;
        c.beginPath();
        c.moveTo(50 - w, y);
        c.quadraticCurveTo(50, y + 3, 50 + w, y);
        c.stroke();
      }
      c.fillStyle = gr;
      c.beginPath();
      c.arc(50, 80, 6, Math.PI, 0);
      c.fill();
      c.restore();
      P([[14, 80], [86, 80], [86, 86], [14, 86]]);
      disc(84, 30, 2.4);
      disc(90, 40, 2.1);
      break;
    }
    case 'sheaf': {
      c.lineWidth = 2.6;
      for (let i = -4; i <= 4; i++) {
        c.beginPath();
        c.moveTo(50 + i * 1.6, 56);
        c.lineTo(50 + i * 5.2, 90);
        c.moveTo(50 + i * 1.6, 56);
        c.lineTo(50 + i * 4.6, 26);
        c.stroke();
        c.save();
        c.translate(50 + i * 4.9, 20 + Math.abs(i) * 1.4);
        c.rotate(i * 0.13);
        c.beginPath();
        c.ellipse(0, 0, 3.4, 9, 0, 0, Math.PI * 2);
        c.fill();
        c.restore();
      }
      P([[38, 52], [62, 52], [62, 60], [38, 60]]);
      cut(1.4, [38, 56], [62, 56]);
      break;
    }
  }
  c.restore();
}

// ---------------------------------------------------------------------------
// boards
// ---------------------------------------------------------------------------

/** The planks a board is made of, weathered: drawn over the ground paint
 *  before the figure, so the grain shows through the colour. */
function grainAndWear(c: Ctx, x: number, y: number, w: number, h: number, seed: number): void {
  const r = rng(seed);
  c.save();
  c.beginPath();
  c.rect(x, y, w, h);
  c.clip();
  // grain: faint horizontal streaks, three planks' seams
  for (let i = 0; i < 70; i++) {
    const yy = y + r() * h;
    c.strokeStyle = r() < 0.5 ? 'rgba(0,0,0,0.07)' : 'rgba(255,240,210,0.05)';
    c.lineWidth = 0.6 + r() * 1.4;
    c.beginPath();
    c.moveTo(x, yy);
    c.bezierCurveTo(x + w * 0.3, yy + (r() - 0.5) * 3, x + w * 0.7, yy + (r() - 0.5) * 3, x + w, yy + (r() - 0.5) * 2);
    c.stroke();
  }
  c.strokeStyle = 'rgba(0,0,0,0.28)';
  c.lineWidth = Math.max(1, w * 0.008);
  for (const k of [1 / 3, 2 / 3]) {
    c.beginPath();
    c.moveTo(x, y + h * k);
    c.lineTo(x + w, y + h * k);
    c.stroke();
  }
  // wear: flecks where the paint has lifted, darker toward the foot
  for (let i = 0; i < 160; i++) {
    const fx = x + r() * w;
    const fy = y + r() * h;
    c.fillStyle = r() < 0.6 ? `rgba(40,28,18,${0.06 + r() * 0.14})` : `rgba(230,215,185,${0.04 + r() * 0.08})`;
    c.fillRect(fx, fy, 0.6 + r() * w * 0.012, 0.5 + r() * h * 0.006);
  }
  const g = c.createLinearGradient(0, y, 0, y + h);
  g.addColorStop(0, 'rgba(0,0,0,0)');
  g.addColorStop(0.7, 'rgba(0,0,0,0.04)');
  g.addColorStop(1, 'rgba(20,12,4,0.22)');
  c.fillStyle = g;
  c.fillRect(x, y, w, h);
  const v = c.createRadialGradient(x + w / 2, y + h / 2, w * 0.2, x + w / 2, y + h / 2, w * 0.75);
  v.addColorStop(0, 'rgba(0,0,0,0)');
  v.addColorStop(1, 'rgba(0,0,0,0.25)');
  c.fillStyle = v;
  c.fillRect(x, y, w, h);
  c.restore();
}

/** The board's outline: a square with its corners cut, as a joiner would. */
function boardPath(c: Ctx, x: number, y: number, s: number): void {
  const k = s * 0.07;
  c.beginPath();
  c.moveTo(x + k, y);
  c.lineTo(x + s - k, y);
  c.lineTo(x + s, y + k);
  c.lineTo(x + s, y + s - k);
  c.lineTo(x + s - k, y + s);
  c.lineTo(x + k, y + s);
  c.lineTo(x, y + s - k);
  c.lineTo(x, y + k);
  c.closePath();
}

/** The frame, the ground and the border every board shares; then `inner`
 *  paints its face inside the border (in the 100-unit box). */
function board(c: Ctx, x: number, y: number, s: number, ground: string, trim: string, seed: number, inner: () => void): void {
  c.save();
  boardPath(c, x, y, s);
  c.fillStyle = '#3a2a1c';
  c.fill();
  c.clip();
  // the frame's moulding: lighter on its top edge
  const fg = c.createLinearGradient(0, y, 0, y + s);
  fg.addColorStop(0, '#5a4330');
  fg.addColorStop(1, '#2a1d12');
  c.fillStyle = fg;
  c.fillRect(x, y, s, s);
  const f = s * 0.075;
  c.fillStyle = ground;
  c.fillRect(x + f, y + f, s - 2 * f, s - 2 * f);
  grainAndWear(c, x + f, y + f, s - 2 * f, s - 2 * f, seed);
  // a painted border line inside the frame
  c.strokeStyle = trim;
  c.globalAlpha = 0.85;
  c.lineWidth = s * 0.016;
  const b = f + s * 0.035;
  c.strokeRect(x + b, y + b, s - 2 * b, s - 2 * b);
  c.globalAlpha = 1;
  c.save();
  const inset = s * 0.18;
  c.translate(x + inset, y + inset);
  c.scale((s - 2 * inset) / 100, (s - 2 * inset) / 100);
  inner();
  c.restore();
  // weather over the figure too, lightly
  const r = rng(seed * 3 + 1);
  for (let i = 0; i < 70; i++) {
    c.fillStyle = `rgba(30,22,14,${0.05 + r() * 0.12})`;
    c.fillRect(x + f + r() * (s - 2 * f), y + f + r() * (s - 2 * f), 0.8 + r() * s * 0.01, 0.6 + r() * s * 0.005);
  }
  c.restore();
}

/** Emblem `e`'s board in the square (x, y, s). */
export function paintEmblemBoard(c: Ctx, e: Emblem, x: number, y: number, s: number, seed = 1): void {
  const p = PAINT[e];
  board(c, x, y, s, p.ground, p.figure, seed, () => drawFigure(c, e, p.figure, p.ground));
}

/** A plain lettered board: the word in the figure colour. */
export function paintLetteredBoard(c: Ctx, word: string, x: number, y: number, s: number, seed = 1): void {
  board(c, x, y, s, SABLE, OR, seed, () => {
    c.fillStyle = OR;
    c.textAlign = 'center';
    c.textBaseline = 'middle';
    const w = word.toUpperCase();
    const size = Math.min(34, 150 / Math.max(3, w.length));
    c.font = `700 ${size}px Georgia, 'Times New Roman', serif`;
    c.fillText(w, 50, 52, 96);
    c.fillRect(18, 52 + size * 0.62, 64, 2.2);
    c.fillRect(18, 52 - size * 0.78, 64, 2.2);
  });
}

/** A civic banner (cloth, swallow-tailed) in the cell (x, y, s): the town's
 *  two colours per pale and a tower over all. The cloth hangs from a pole
 *  in the world 0.62 wide and 1.3 tall, so the cell is painted squashed
 *  vertically and the world stretches it back. Outside the cloth: clear. */
export function paintBanner(
  c: Ctx,
  x: number,
  y: number,
  s: number,
  colours: [string, string],
  seed = 1,
  arms?: ArmsSpec | null,
): void {
  const hasArms = !!arms?.field?.t?.length;
  c.save();
  c.clearRect(x, y, s, s);
  const m = s * 0.02;
  const w = s - 2 * m;
  const h = s - 2 * m;
  const x0 = x + m;
  const y0 = y + m;
  c.beginPath();
  c.moveTo(x0, y0);
  c.lineTo(x0 + w, y0);
  c.lineTo(x0 + w, y0 + h);
  c.lineTo(x0 + w / 2, y0 + h * (hasArms ? 0.86 : 0.8));
  c.lineTo(x0, y0 + h);
  c.closePath();
  c.save();
  c.clip();
  if (hasArms && arms) {
    c.save();
    c.translate(x0, y0);
    paintArmsToCanvas(c, arms, w, h, 'banner', { folds: true, border: false });
    c.restore();
    // the pole sleeve shadow along the top edge
    c.fillStyle = 'rgba(0,0,0,0.35)';
    c.fillRect(x0, y0, w, h * 0.06);
    c.restore();
    c.restore();
    return;
  }
  c.fillStyle = colours[0];
  c.fillRect(x0, y0, w / 2, h);
  c.fillStyle = colours[1];
  c.fillRect(x0 + w / 2, y0, w / 2, h);
  // the hem and the pole sleeve
  c.fillStyle = 'rgba(0,0,0,0.35)';
  c.fillRect(x0, y0, w, h * 0.06);
  c.strokeStyle = OR;
  c.lineWidth = s * 0.02;
  c.strokeRect(x0 + s * 0.03, y0 + h * 0.07, w - s * 0.06, h * 0.9);
  // a tower, or (in the world: 0.62 x 1.3, so drawn at 1 : 2.1 here)
  c.save();
  c.translate(x0 + w / 2, y0 + h * 0.42);
  c.scale(w / 100, (h / 100) / 2.1 * 1.0);
  c.fillStyle = OR;
  c.fillRect(-22, -20, 44, 62);
  for (const bx of [-22, -8, 6]) c.fillRect(bx, -32, 16 - 2, 14);
  c.fillStyle = 'rgba(30,20,10,0.85)';
  c.beginPath();
  c.moveTo(-8, 42);
  c.lineTo(-8, 22);
  c.quadraticCurveTo(0, 12, 8, 22);
  c.lineTo(8, 42);
  c.closePath();
  c.fill();
  c.fillRect(-3, -8, 6, 12);
  c.restore();
  // folds: soft vertical shading
  const r = rng(seed);
  for (let i = 0; i < 6; i++) {
    const fx = x0 + w * (0.08 + i * 0.17 + r() * 0.04);
    const g = c.createLinearGradient(fx - w * 0.07, 0, fx + w * 0.07, 0);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(0.5, 'rgba(0,0,0,0.16)');
    g.addColorStop(1, 'rgba(255,255,255,0.04)');
    c.fillStyle = g;
    c.fillRect(fx - w * 0.07, y0, w * 0.14, h);
  }
  c.restore();
  c.restore();
}

/** The towns' banner colourways (per pale: hoist, fly), in townColours' order. */
export const TOWN_COLOUR_PAIRS: readonly (readonly [string, string])[] = [
  [GULES, ARGENT], [AZURE, OR], [VERT, ARGENT], [SABLE, OR], [GULES, OR], [AZURE, ARGENT],
];
/** The banner's charge (the tower) and the dark of its door. */
export const TOWN_BANNER_CHARGE = OR;

/** Which of TOWN_COLOUR_PAIRS a town's banner is, from its key (a stable pick). */
export function townColourIndex(key: string): number {
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return h % TOWN_COLOUR_PAIRS.length;
}

/** The town's banner colours, from its name (a stable pick of two). The
 *  street banner (townSigns) and the banners inside its hall (interiorProps'
 *  arms designs, keyed on the same settlement id) are one. */
export function townColours(key: string): [string, string] {
  const p = TOWN_COLOUR_PAIRS[townColourIndex(key)];
  return [p[0], p[1]];
}

// ---------------------------------------------------------------------------
// the small icons (the labels and the directory)
// ---------------------------------------------------------------------------

const iconCache = new Map<string, string>();

/** A data URL of a trade's icon at `px` CSS pixels (drawn at twice that
 *  for a sharp edge on a scaled UI): its emblem board, its lettered
 *  board, its banner, or — a building that hangs nothing — a plain disc
 *  with its kind's first letter. */
export function tradeIcon(t: TownTrade, px: number, townKey = '', townArms?: ArmsSpec | null): string {
  const armsTag = t.sign === 'banner' && townArms?.field?.t?.length
    ? `${townArms.field.div}:${townArms.field.t.join(',')}|${townArms.ordinary?.kind ?? ''}:${townArms.ordinary?.t ?? ''}|${townArms.charge?.kind ?? ''}:${townArms.charge?.t ?? ''}:${townArms.charge?.n ?? ''}`
    : '';
  const key = `${t.sign}|${t.emblem ?? ''}|${t.word ?? ''}|${t.kind}|${px}|${t.sign === 'banner' ? `${townKey}|${armsTag}` : ''}`;
  const hit = iconCache.get(key);
  if (hit) return hit;
  const S = Math.round(px * 3);
  const cv = document.createElement('canvas');
  cv.width = S;
  cv.height = S;
  const c = cv.getContext('2d');
  if (!c) return '';
  if (t.emblem) {
    // Small: no frame or planks, the figure as large as the tile allows —
    // the board's own two paints, so it is the same sign at a glance.
    const p = PAINT[t.emblem];
    const r = S * 0.16;
    c.beginPath();
    c.moveTo(r, 0);
    c.arcTo(S, 0, S, S, r);
    c.arcTo(S, S, 0, S, r);
    c.arcTo(0, S, 0, 0, r);
    c.arcTo(0, 0, S, 0, r);
    c.closePath();
    c.fillStyle = p.ground;
    c.fill();
    c.strokeStyle = 'rgba(216,178,90,0.75)';
    c.lineWidth = S * 0.05;
    c.stroke();
    c.save();
    c.translate(S * 0.08, S * 0.08);
    c.scale((S * 0.84) / 100, (S * 0.84) / 100);
    drawFigure(c, t.emblem, p.figure, p.ground);
    c.restore();
  } else if (t.sign === 'lettered' && t.word) {
    // the lettered board's black and gold, its word's first letter
    c.fillStyle = SABLE;
    c.fillRect(0, 0, S, S);
    c.strokeStyle = 'rgba(216,178,90,0.75)';
    c.lineWidth = S * 0.06;
    c.strokeRect(S * 0.03, S * 0.03, S * 0.94, S * 0.94);
    c.fillStyle = OR;
    c.textAlign = 'center';
    c.textBaseline = 'middle';
    c.font = `700 ${Math.round(S * 0.62)}px Georgia, serif`;
    c.fillText(t.word[0].toUpperCase(), S / 2, S * 0.55);
  } else if (t.sign === 'banner') {
    c.save();
    c.translate(S * 0.2, 0);
    c.scale(0.6, 1);
    paintBanner(c, 0, 0, S, townColours(townKey), 3, townArms);
    c.restore();
  } else {
    c.fillStyle = '#3a2a1c';
    c.beginPath();
    c.arc(S / 2, S / 2, S * 0.46, 0, Math.PI * 2);
    c.fill();
    c.strokeStyle = 'rgba(216,178,90,0.7)';
    c.lineWidth = S * 0.05;
    c.stroke();
    c.fillStyle = OR;
    c.textAlign = 'center';
    c.textBaseline = 'middle';
    c.font = `700 ${Math.round(S * 0.5)}px Georgia, serif`;
    c.fillText((t.kind[0] ?? '?').toUpperCase(), S / 2, S * 0.54);
  }
  const url = cv.toDataURL('image/png');
  iconCache.set(key, url);
  return url;
}
