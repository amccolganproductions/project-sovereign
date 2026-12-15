import {
  Color3,
  DynamicTexture,
  MaterialPluginBase,
  Mesh,
  ShaderLanguage,
  StandardMaterial,
  Texture,
  VertexData,
  type AbstractEngine,
  type AbstractMesh,
  type BaseTexture,
  type Material,
  type MaterialDefines,
  type Nullable,
  type Scene,
  type SubMesh,
  type UniformBuffer,
} from '@babylonjs/core';
import { scheduledLit } from '../core/sun';
import { atmosphereOf } from './atmosphere';
import { PALETTE } from './palette';
import { settlementKit } from './settlementKit';
import { archCurve } from './castleDoors';
import { frontWinding } from './settlementMeshes';
import { selfHealMips } from './textureHeal';
import { GLASS_KEYS as GLASS_TEX_KEYS, GLASS_PAINTERS, GLASS_SIZES, GLASS_TILE as TILE, type GlassTex } from './castleWindowsPaint';

/**
 * A CASTLE'S WINDOWS — the one set of window meshes, glass and numbers every
 * view of a keep draws them with.
 *
 * A keep is drawn by two pipelines (render/castleDress.ts's header): the
 * settlement tier and the keep's roof view build it from the plan's massing
 * (render/settlementBuildings.ts), the storey views from its rooms
 * (tiers/InteriorTier.ts). Both read ONE served window list (backend
 * db/castle_windows.py) and both draw each window through this module, so a
 * window is the same shape seen from the bailey and from the room it lights.
 *
 * THE VOCABULARY (the user's: "a lot were rounded at the top, many much
 * thinner with smaller panels ... massive windows for the bigger rooms and
 * halls ... stained glass for the chapels"). Five served kinds, four
 * archetypes:
 *
 *   slit       a narrow loop: a dark slot between two dressed jambs, a lintel
 *              and a sill. Unglazed.
 *   square     a SMALL LIGHT: narrow and upright, square-headed, a lintel.
 *   single     the STANDARD ARCHED LIGHT: one light, its head round
 *              (Romanesque) or pointed (a lancet) by the castle's
 *              `window_arch`, in a chamfered surround.
 *   two_light  two standard lights, a colonnette between them with a capital,
 *              under an enclosing arch (a Norman bifora; paired lancets under
 *              a drop arch when pointed).
 *   great      THE GREAT GROUP: three lights under an enclosing arch — three
 *              equal round-headed lights under a relieving arch, or three
 *              STEPPED lancets under a hood when pointed — with a transom in a
 *              tall storey.
 *
 * Old kinds (arrow_slit, square_light, lancet, mullioned) are mapped through
 * ONE table here (normalizeWindowKind): every reader goes through it.
 *
 * GEOMETRY. Every window is composed of instances of a few shared unit
 * sources, so any width, sill and head the plan serves is drawn exactly —
 * a light's straight part is stretched, its arched head scaled uniformly
 * (so a round head is always a semicircle):
 *
 *   stone (the kit's untextured detail material, the instance colour is the
 *   castle's dressing stone):
 *     jamb      both jambs of a light: the reveal, a flat front band and a
 *               chamfer back to the wall
 *     headR/P   the same section turned round a round or pointed head
 *     hoodR/P   the enclosing arch of a group (square section)
 *     box       sills, lintels, a slit's jambs, colonnettes, capitals,
 *               transoms, a group's jambs
 *     frame     one side of a WINDOW GROUP's surround (addGroup: a run of
 *               one room's crowded windows drawn as one composed window —
 *               "THE GROUP PIECE" below), with the spandrels over its lights
 *   glass (its own material, below):
 *     pane      a light's straight part
 *     paneR/P   its head
 *
 * The stone stands DEPTH proud of the wall (sunk EMBED into it, so a curved
 * or faceted wall never shows a gap behind it) and the glass stands GLASS_Z
 * off the wall face: the pane reads recessed in a deep dressed reveal, as a
 * window set in a thick wall does. A massing view's wall is a solid box, so
 * the reveal is built outward rather than cut in.
 *
 * No two faces share a plane anywhere a window's pieces meet (the zfight
 * bench): the jambs and heads are open-ended shells that abut; every box
 * that meets another is sunk a centimetre into it.
 *
 * THE GLASS: one material, three small tiling textures, painted once per
 * session and uploaded per scene with trilinear mips, 8x anisotropy and
 * selfHealMips (as the settlement kit's; a pane is seen from 15 to 450 m):
 *
 *   leaded    diamond quarries in lead cames — pale greenish glass by
 *             transmission, dark with grey cames by day from outside
 *   stained   small coloured quarries round a medallion — deep blue ground,
 *             a red medallion with a gold cross, a gold band
 *   shutter   oak boards and iron straps (a middling castle's lesser rooms)
 *
 * and a void for a slit. Which one, and whether the room is lit after dark,
 * ride the instance colour's alpha (GlassPlugin); the coordinates are metres
 * on the face derived in the shader (as archSurface.ts derives the walls'),
 * so a pane binds position, normal, the four matrix columns and the colour —
 * seven of WebGPU's eight vertex buffers — and no per-instance buffer is
 * added anywhere.
 *
 * AFTER DARK the glass is its own glow: a lit window's panes are overwritten
 * AFTER the tone curve with the ember the old glow boxes used (so the value
 * picked by looking at it is kept, render/settlementGlow.ts), the leaded
 * cames staying dark across it and stained glass glowing in its colours; a
 * lit shuttered window glows through its boards at half the ember and at
 * full through the gaps between them (a poor castle's lesser rooms are most
 * of its windows: glowing only at the gaps, it read dark from the bailey). The
 * glow follows the arch because it IS the arched pane. From inside a room
 * (mode 'inside', for the storey views) it is the other way round: the glass
 * is bright by day and hands back to lit shading after dark.
 */

// ---------------------------------------------------------------------------
// Kinds, sizes, glazing — the served record
// ---------------------------------------------------------------------------

export type WindowKindName = 'slit' | 'square' | 'single' | 'two_light' | 'great';
export type WindowArch = 'round' | 'pointed';
export type Glazing = 'none' | 'leaded' | 'stained' | 'shutter';
export type GlassMode = 'outside' | 'inside';

const CANON: readonly WindowKindName[] = ['slit', 'square', 'single', 'two_light', 'great'];

/** THE ONE KIND TABLE: the plan's old kinds, as the storey views and a
 *  Kuzu Window row may still carry them. */
export const LEGACY_WINDOW_KIND: Readonly<Record<string, WindowKindName>> = {
  arrow_slit: 'slit',
  square_light: 'square',
  lancet: 'single',
  mullioned: 'two_light',
};

/** Any served kind, canonical or old, as one of the five. An unknown kind is
 *  a single light. */
export function normalizeWindowKind(kind: string | null | undefined): WindowKindName {
  const k = String(kind ?? '');
  if ((CANON as readonly string[]).includes(k)) return k as WindowKindName;
  return LEGACY_WINDOW_KIND[k] ?? 'single';
}

/** A loop is a slot in the masonry: no dressed surround. Old names too. */
export const windowHasSurround = (kind: string | null | undefined): boolean => normalizeWindowKind(kind) !== 'slit';

/** A castle's window arch (castle_style `window_arch`); round until the
 *  backend serves one. */
export function windowArchOf(style: unknown): WindowArch {
  const a = (style as { window_arch?: unknown } | null | undefined)?.window_arch;
  return a === 'pointed' ? 'pointed' : 'round';
}

/**
 * THE SIZES — a kind's opening when the served record carries none (a
 * backend before the medieval-windows contract, a rolled bay of the
 * settlement's keep). Metres over the storey floor; `head` is the CROWN of
 * the window's outermost arch. MIRROR backend db/castle_windows.py's table
 * (plan "Sizes", review decisions 2 and 7).
 */
export const WINDOW_SIZES: Readonly<Record<WindowKindName, { w: number; sill: number; head: number; lights: 1 | 2 | 3 }>> = {
  slit: { w: 0.18, sill: 0.8, head: 2.2, lights: 1 },
  square: { w: 0.45, sill: 1.3, head: 2.1, lights: 1 },
  single: { w: 0.7, sill: 0.9, head: 2.5, lights: 1 },
  two_light: { w: 1.4, sill: 0.9, head: 2.65, lights: 2 },
  great: { w: 1.9, sill: 0.8, head: 2.65, lights: 3 },
};

/** The served record's window fields (backend db/castle_windows.py; the
 *  building payload's row blob carries the same). Every field but `kind` is
 *  optional: an older backend serves the kind alone. */
export interface WindowRecord {
  kind: string;
  lights?: number | null;
  /** The OPENING width — present only with `sill` and `head` (an older
   *  backend's `w` is the plan's 1.5 m quad, not an opening). */
  w?: number | null;
  sill?: number | null;
  head?: number | null;
  glazing?: string | null;
  transom?: boolean | null;
  /** The room's plan key: a chapel's windows are stained when the record
   *  says nothing of its glazing. */
  room?: string | null;
}

/** A window resolved: every number the drawing needs. */
export interface ResolvedWindow {
  kind: WindowKindName;
  lights: 1 | 2 | 3;
  w: number;
  sill: number;
  head: number;
  glazing: Glazing;
  transom: boolean;
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** Resolve a served record: its own sizes when it carries the contract's
 *  (sill, head and w together), else its kind's WINDOW_SIZES; old kinds
 *  mapped; glazing 'leaded' when unsaid (a chapel's 'stained'), a slit's
 *  always 'none'. */
export function resolveWindow(rec: WindowRecord): ResolvedWindow {
  const kind = normalizeWindowKind(rec.kind);
  const d = WINDOW_SIZES[kind];
  const sill = num(rec.sill);
  const head = num(rec.head);
  const w = num(rec.w);
  const full = sill !== null && head !== null && w !== null && w > 0.05 && head > sill + 0.1;
  const lightsRaw = num(rec.lights);
  const lights: 1 | 2 | 3 = kind === 'great' ? (lightsRaw === 2 ? 2 : 3) : kind === 'two_light' ? 2 : 1;
  let glazing: Glazing;
  const g = rec.glazing;
  if (kind === 'slit') glazing = 'none';
  else if (g === 'leaded' || g === 'stained' || g === 'shutter' || g === 'none') glazing = g;
  else glazing = /chapel|oratory/i.test(String(rec.room ?? '')) ? 'stained' : 'leaded';
  return {
    kind,
    lights,
    w: full ? (w as number) : d.w,
    sill: full ? (sill as number) : d.sill,
    head: full ? (head as number) : d.head,
    glazing,
    transom: !!rec.transom && kind === 'great',
  };
}

// ---------------------------------------------------------------------------
// The layout of a window in its face — shared with the storey views
// ---------------------------------------------------------------------------

/** A light's surround, as a share of the light's width: the flat front band,
 *  then the chamfer back to the wall. Neighbouring lights' surrounds meet
 *  over the pier between them. */
export const LIGHT_BAND = { front: 0.1, chamfer: 0.15 } as const;
const BAND = LIGHT_BAND.front + LIGHT_BAND.chamfer;
/** How far the dressed stone stands proud of the wall face, and how far it
 *  is sunk into it (metres). */
export const WINDOW_DEPTH = 0.2;
const EMBED = 0.02;
/** The glass's plane, off the wall face. */
export const GLASS_Z = 0.03;
/** A group's enclosing arch: its band as a share of its span, its depth. */
const HOOD_BAND = 0.07;
const HOOD_DEPTH = 0.26;
/** A pointed group's enclosing arch is a drop arch: its arcs' radius as a
 *  share of its span (an equilateral arch would put its springing on the
 *  sill). Its rise is sqrt(r² - (r - 0.5)²) of the span. */
const HOOD_R_POINTED = 0.62;
const HOOD_RISE_POINTED = Math.sqrt(HOOD_R_POINTED ** 2 - (HOOD_R_POINTED - 0.5) ** 2);
/** A light's rise from springing to crown, per metre of its width. */
const RISE: Record<WindowArch, number> = { round: 0.5, pointed: Math.sqrt(3) / 2 };
/** The least straight shaft a light keeps under its head. */
const MIN_SHAFT = 0.15;
/** Clearance between a light's surround and its group's arch: the lancets
 *  fitted under a pointed one keep HOOD_CLEAR, and the arch's intrados
 *  stands HOOD_GAP clear of the outer lights' surrounds at the springing. */
const HOOD_CLEAR = 0.05;
const HOOD_GAP = 0.04;
const SILL_H = 0.1;
const SILL_PAD = 0.04;
/** The sill's front, off the wall face: clear of WINDOW_DEPTH and
 *  HOOD_DEPTH, which stand on it. */
const SILL_OUT = 0.3;
const LINTEL_H = 0.18;
const SLIT_JAMB = 0.14;
const SLIT_DEPTH = 0.16;
const TRANSOM_H = 0.1;
const CAP_H = 0.1;

export interface WindowLight {
  /** Centre along the face from the window's centre, and width (metres). */
  x: number;
  w: number;
  /** Springing and crown over the storey floor; a flat light's are equal. */
  spring: number;
  crown: number;
  head: WindowArch | 'flat';
}

export interface WindowLayout {
  win: ResolvedWindow;
  arch: WindowArch;
  lights: WindowLight[];
  /** A group's enclosing arch: its intrados span, springing and crown. */
  hood: { span: number; spring: number; crown: number; band: number; arch: WindowArch } | null;
  /** A flat head's lintel: its underside, its top and half its width. */
  lintel: { y0: number; y1: number; half: number } | null;
  /** The transom's height over the floor, when there is one. */
  transom: number | null;
  /** Half the width of the outermost stone. */
  outer: number;
  /** The highest stone over the floor. */
  top: number;
}

/** The extrados of a light's head (unit width, springing at y = 0), as the
 *  head mesh builds it, for fitting a group's lights under its arch. */
function lightExtrados(arch: WindowArch): P2[] {
  return archCurve(arch, BAND, 6, 1);
}

/** The intrados height of a group's arch over its springing at x (metres). */
function hoodY(arch: WindowArch, span: number, x: number): number {
  const ax = Math.abs(x);
  if (ax >= span / 2) return 0;
  if (arch === 'round') return Math.sqrt((span / 2) ** 2 - ax * ax);
  const r = HOOD_R_POINTED * span;
  const c = span / 2 - r; // the right arc's centre (left of the axis)
  return Math.sqrt(Math.max(0, r * r - (ax - c) ** 2));
}

/**
 * Lay a window out in its face: x along the face from the window's centre,
 * y over the storey floor. The storey views cut from the same numbers.
 *
 * `head` is the crown of the window's OUTERMOST arch: a single light's own
 * (its springing head - w/2 round, head - 0.87 w pointed), and for a group
 * (two_light, great) the ENCLOSING arch's — which springs from the lights'
 * impost, its intrados spanning the outer lights' surrounds (hood.span, a
 * little over `w`): round lights spring with it, each outer one HOOD_GAP
 * inside it; pointed lancets are fitted under it, stepped. A light too short for its
 * head, or a group too wide for its arch, narrows until MIN_SHAFT of
 * straight jamb stays under the springing.
 */
export function windowLayout(win: ResolvedWindow, arch: WindowArch): WindowLayout {
  const { kind, sill, head } = win;
  let w = win.w;
  const out: WindowLayout = { win, arch, lights: [], hood: null, lintel: null, transom: null, outer: 0, top: head };
  if (kind === 'slit' || kind === 'square') {
    out.lights.push({ x: 0, w, spring: head, crown: head, head: 'flat' });
    const half = kind === 'slit' ? w / 2 + SLIT_JAMB + 0.03 : w * (0.5 + BAND) + 0.03;
    out.lintel = { y0: head, y1: head + LINTEL_H, half };
    out.outer = half;
    out.top = head + LINTEL_H;
    return out;
  }
  if (kind === 'single') {
    const k = RISE[arch];
    // A light too short for its head narrows until its shaft fits.
    const lw = Math.max(0.2, Math.min(w, (head - sill - MIN_SHAFT) / k));
    const spring = head - lw * k;
    out.lights.push({ x: 0, w: lw, spring, crown: head, head: arch });
    out.outer = lw * (0.5 + BAND);
    out.top = spring + extradosRise(arch) * lw;
    return out;
  }
  // A group: n lights whose surrounds meet over the piers between them, under
  // an arch whose intrados spans the outer lights' surrounds and crowns at
  // the served head.
  const n = win.lights === 2 ? 2 : 3;
  const per = n + 2 * BAND * (n - 1); // w in light widths
  const riseH = arch === 'round' ? 0.5 : HOOD_RISE_POINTED; // per metre of span
  // The group narrows until its arch springs over a shaft.
  const maxSpan = (head - sill - MIN_SHAFT) / riseH;
  // (a hand's breadth of wall between the outer lights' surrounds and the
  // arch: touching, the two stood within a centimetre of one another round
  // the springing — the zfight bench's static scan, 2026-09-24)
  const spanOf = (ww: number) => ww + 2 * BAND * (ww / per) + 2 * HOOD_GAP;
  if (spanOf(w) > maxSpan) w = (maxSpan - 2 * HOOD_GAP) / (1 + (2 * BAND) / per);
  const lw = w / per;
  const g = 2 * BAND * lw;
  const span = spanOf(w);
  const hs = head - riseH * span;
  const hoodBand = HOOD_BAND * span;
  out.hood = { span, spring: hs, crown: head, band: hoodBand, arch };
  const ext = lightExtrados(arch);
  for (let i = 0; i < n; i++) {
    const x = -w / 2 + lw / 2 + i * (lw + g);
    let spring = hs;
    if (arch === 'pointed') {
      // Stepped lancets: each rises until its surround meets the arch.
      let best = Infinity;
      for (const [px, py] of ext) {
        if (py < 0.3) continue; // its flanks run beside the arch's legs
        const ax = x + px * lw;
        best = Math.min(best, hs + hoodY(arch, span, ax) - HOOD_CLEAR - py * lw);
      }
      if (Number.isFinite(best)) spring = Math.max(hs, best);
    }
    spring = Math.max(spring, sill + MIN_SHAFT);
    out.lights.push({ x, w: lw, spring, crown: spring + RISE[arch] * lw, head: arch });
  }
  if (win.transom) {
    const low = Math.min(...out.lights.map((l) => l.spring));
    if (low - sill > 1.2) out.transom = sill + (low - sill) * 0.55;
  }
  out.outer = span / 2 + hoodBand;
  out.top = head + HOOD_CROWN_BAND[arch] * span;
  return out;
}

/** The enclosing arch's band over its crown, per metre of span (a drop
 *  arch's concentric extrados stands a little higher at the crown than its
 *  band is wide). */
const HOOD_CROWN_BAND: Record<WindowArch, number> = {
  round: HOOD_BAND,
  pointed:
    Math.sqrt((HOOD_R_POINTED + HOOD_BAND) ** 2 - (0.5 - HOOD_R_POINTED) ** 2) -
    Math.sqrt(HOOD_R_POINTED ** 2 - (0.5 - HOOD_R_POINTED) ** 2),
};

/** The half-width of a window's stone with its sill (windowLayout's
 *  `outer` and the sill's pad past it). */
export const stoneHalfWidth = (L: WindowLayout): number => L.outer + SILL_PAD;

/** One served window, as fitWindowSpacing reads it: its point on the
 *  OUTWARD face it is drawn on (any frame, metres — the same frame for every
 *  window of the call), its outward normal, its storey's floor over grade
 *  and its resolved record. */
export interface SpacedWindow {
  x: number;
  y: number;
  nx: number;
  ny: number;
  fy: number;
  win: ResolvedWindow;
  /** Its window group (the served `group`), when it has one: two windows of
   *  one group are drawn as ONE piece (CastleWindows.addGroup) and never
   *  narrowed against each other. */
  group?: string | null;
}

/**
 * NEIGHBOURS NEVER SHARE STONE: the served list spaces its windows by their
 * OPENINGS (a façade bay, ~3.6 m, sometimes less on a short line), and a
 * great window's surround and enclosing arch stand 0.3-0.4 m past its
 * opening each side — two great windows 3 m apart laid their arches and
 * sills through one another, in one plane (the zfight bench, 2026-09-24).
 * Each window's stone is a rectangle in plan — its half-width along its
 * face, from the wall to the sill's front across it — and where two of them
 * (heights overlapping) come within GAP_BETWEEN, both narrow to the widest
 * half-width that clears: neighbours on one face share the distance equally,
 * and two windows either side of a corner stop short of it (their sills met
 * there in one plane). Pure and deterministic on the served list, so the
 * settlement tier and the storey views narrow the same windows by the same
 * amount. Returns the records in order (the untouched ones as given).
 */
export function fitWindowSpacing(items: readonly SpacedWindow[], arch: WindowArch): ResolvedWindow[] {
  const GAP_BETWEEN = 0.06;
  const lays = items.map((it) => windowLayout(it.win, arch));
  const halves = lays.map((L) => stoneHalfWidth(L));
  const allow = items.map(() => Infinity);
  const unit = (it: SpacedWindow) => {
    const l = Math.hypot(it.nx, it.ny) || 1;
    return [it.nx / l, it.ny / l] as const;
  };
  // A window's stone rectangle for half-width h: centre, its face's tangent
  // and normal, and its half extents along them (grown by half the gap).
  const rect = (it: SpacedWindow, h: number) => {
    const [nx, ny] = unit(it);
    const mid = (SILL_OUT - EMBED) / 2;
    return {
      c: [it.x + nx * mid, it.y + ny * mid] as const,
      axes: [[-ny, nx], [nx, ny]] as const,
      ext: [h + GAP_BETWEEN / 2, (SILL_OUT + EMBED) / 2 + GAP_BETWEEN / 2] as const,
    };
  };
  type R = ReturnType<typeof rect>;
  const meets = (A: R, B: R): boolean => {
    for (const ax of [...A.axes, ...B.axes]) {
      const proj = (r: R) => Math.abs(r.axes[0][0] * ax[0] + r.axes[0][1] * ax[1]) * r.ext[0] + Math.abs(r.axes[1][0] * ax[0] + r.axes[1][1] * ax[1]) * r.ext[1];
      const d = Math.abs((B.c[0] - A.c[0]) * ax[0] + (B.c[1] - A.c[1]) * ax[1]);
      if (d > proj(A) + proj(B)) return false;
    }
    return true;
  };
  for (let i = 0; i < items.length; i++) {
    const a = items[i];
    for (let j = i + 1; j < items.length; j++) {
      const b = items[j];
      // One group's windows share one piece of stone by design (addGroup).
      if (a.group && a.group === b.group) continue;
      if (Math.hypot(b.x - a.x, b.y - a.y) > halves[i] + halves[j] + 1.5) continue;
      const a0 = a.fy + a.win.sill - SILL_H;
      const a1 = a.fy + lays[i].top;
      const b0 = b.fy + b.win.sill - SILL_H;
      const b1 = b.fy + lays[j].top;
      if (a1 <= b0 || b1 <= a0) continue;
      if (!meets(rect(a, halves[i]), rect(b, halves[j]))) continue;
      // The widest common cap on both half-widths that clears.
      let lo = 0.1;
      let hi = Math.max(halves[i], halves[j]);
      for (let k = 0; k < 20; k++) {
        const mid = (lo + hi) / 2;
        if (meets(rect(a, Math.min(halves[i], mid)), rect(b, Math.min(halves[j], mid)))) hi = mid;
        else lo = mid;
      }
      allow[i] = Math.min(allow[i], lo);
      allow[j] = Math.min(allow[j], lo);
    }
  }
  return items.map((it, i) => {
    if (stoneHalfWidth(lays[i]) <= allow[i]) return it.win;
    // Narrow by bisection on the opening (the stone grows with it).
    let lo = 0.1;
    let hi = it.win.w;
    for (let k = 0; k < 18; k++) {
      const mid = (lo + hi) / 2;
      if (stoneHalfWidth(windowLayout({ ...it.win, w: mid }, arch)) <= allow[i]) lo = mid;
      else hi = mid;
    }
    return { ...it.win, w: lo };
  });
}

/** A light head's extrados rise over its springing, per metre of width. */
function extradosRise(arch: WindowArch): number {
  const e = lightExtrados(arch);
  return Math.max(...e.map((p) => p[1]));
}

// ---------------------------------------------------------------------------
// THE GROUP PIECE — a group of windows drawn as ONE composed window
// ---------------------------------------------------------------------------

/*
 * The user (2026-09-25), of a great hall's crowded windows: "the squished
 * windows actually look great from the inside ... these should appear like a
 * single window piece from the outside (maybe all in the same window frame
 * or something) — less squashed and more intentional." The backend tags a
 * run of one room's crowded windows as a GROUP (castle_windows: `group`,
 * `group_i`, `group_n`; at most four); the storey views ignore the tag, and
 * the massing views draw the group as one piece:
 *
 *   the ARCADE    each window keeps its outermost arch — a two-light's or a
 *                 great window's enclosing arch, a round single light's
 *                 label ring (a pointed lancet's own head is its arch) — and
 *                 two neighbours' arches spring from ONE pier between them:
 *                 a pilaster filling the stone between them, a slim shaft on
 *                 a base engaged on its face, and a capital (bell and abacus)
 *                 that carries both feet (a foot springing higher stands on a
 *                 short stilt), in place of the two jambs and the strip of
 *                 plain wall that stood there; the outer feet keep jambs;
 *   the SURROUND  ONE band round the whole arcade, in the lights' own
 *                 section (a flat front band and a chamfer back to the wall);
 *   the PANEL     (GROUP_PANEL) inside the surround, a dressed field recessed
 *                 GROUP_PANEL_RECESS behind it, laid round every light's
 *                 opening as the storey views' embrasure is (strips between,
 *                 a spandrel over each head) — off, the wall is the field;
 *   the SILL      ONE, under the whole piece;
 *   the LABEL     pointed castles: ONE square label over the surround's
 *                 head, a stop hanging at each end, over the grouped lancets;
 *                 round castles: the arcade is the label.
 *
 * Each window's LIGHTS are drawn exactly as `add` draws them — the same
 * openings, jambs, heads, colonnettes, transoms, glass, glazing and glow; only
 * its own sill and its enclosing arch's inner jambs give way to the piece's.
 * Every piece is an instance of a shared unit source (the surround one new
 * source, `frame`), so the piece binds no buffer the windows did not.
 */

/**
 * THE ROUND-ARCHED GROUP A/B (the user chooses). 'frame': the pier-and-
 * surround piece below, as the pointed castles keep it. 'arcade': no box and
 * no band of piers — every light of the group keeps its own round arch, ONE
 * slim column (a shaft on a base under a cushion capital) stands between each
 * two neighbouring lights, ONE sill course runs under the whole group, and
 * ONE label moulding runs over it: round over each light's extrados, stepping
 * down between them to run on at the springing, stopped at each end (a
 * continuous arcaded label). A two-light's or a great window's own enclosing
 * arch is left off: the arcade is its frame. Pointed castles are not asked.
 * Fallback when a castle's style has no group_round roll.
 */
export const GROUP_ROUND = 'arcade' as 'frame' | 'arcade';
/** The arcade: its label ring's clearance past a light's surround, the run
 *  and the stops' drop, the column's front, its base's and capital's
 *  heights and the sill's front. */
const ARCADE_GAP = 0.03;
/** Wall wider than this between two lights' label rings is laid out as blind
 *  arches (metres). */
const ARCADE_BLIND_MIN = 0.35;
const ARCADE_STOP = 0.4;
const ARCADE_COL_Z = 0.16;
const ARCADE_BASE_H = 0.1;
const ARCADE_CAP_H = 0.16;
const ARCADE_SILL_OUT = 0.3;

/** The dressed PANEL inside the surround (false: the wall is the field). */
const GROUP_PANEL: boolean = false;
/** The surround: its band (along the face) and its front off the wall; the
 *  panel's face stands GROUP_PANEL_RECESS behind that front. */
const GROUP_FRAME_B = 0.22;
const GROUP_FRAME_Z = 0.3;
const GROUP_PANEL_RECESS = 0.12;
const GROUP_PANEL_Z = GROUP_FRAME_Z - GROUP_PANEL_RECESS;
/** The field past the windows' own stone at the ends, and over their highest
 *  stone under the surround's head. */
const GROUP_SIDE = 0.06;
const GROUP_TOP_GAP = 0.14;
/** The piece's sill's front (clear of every stone that stands on it). */
const GROUP_SILL_OUT = 0.4;
/** The pointed label: its overhang past the surround, its height, its front
 *  and how far its stops hang. */
const GROUP_LABEL_OV = 0.12;
const GROUP_LABEL_H = 0.15;
const GROUP_LABEL_Z = 0.42;
const GROUP_LABEL_STOP = 0.5;
/** A pier: its pilaster's front, its engaged shaft's and its capital's (a
 *  capital under arches' feet stands clear of their front), off the wall;
 *  the capital's and the shaft's base's heights. */
const GROUP_PIER_Z = 0.08;
const GROUP_SHAFT_Z = 0.28;
const GROUP_CAP_Z = 0.31;
const GROUP_CAP_H = 0.2;
/** The pilaster's shade under the dressing. */
const GROUP_PIER_SHADE = 0.86;
const GROUP_BASE_H = 0.14;
/** The panel stands this far clear of each opening (inside the light's own
 *  dressed reveal, which stands in front of it): no face of the panel lies in
 *  the plane of a reveal. */
const PANEL_LIP = 0.012;

/** A member of a window group: its centre along the face from the group's
 *  origin (metres, `add`'s along axis) and its resolved record. */
export interface GroupMember {
  along: number;
  win: ResolvedWindow;
  /** Its own small shade of glass (1 = none). */
  glassShade?: number;
}

/** A member's arch in the arcade: its intrados span, springing, band and
 *  shape. */
export interface GroupArc {
  span: number;
  spring: number;
  band: number;
  shape: WindowArch;
}

/** What stands under one foot of an arch: nothing (the capital it springs
 *  from), a stilt down to the capital, or a jamb down to the sill. */
export type GroupFoot = 'capital' | 'stilt' | 'jamb' | null;

/** A group laid out in its face: x along the face from the group's origin, y
 *  over the storey floor. */
export interface GroupPiece {
  arch: WindowArch;
  /** 'frame' (the surround and piers) or 'arcade' (GROUP_ROUND). */
  style: 'frame' | 'arcade';
  /** The arcade: its label rings in order along the face — over every light,
   *  and the blind arches between two windows (`blind`) — each by its centre
   *  along the face, intrados span, springing and band; and a column under
   *  each junction of two rings (its centre, shaft width and capital's
   *  top). Empty for a frame. */
  arcs: { x: number; span: number; spring: number; band: number; blind: boolean }[];
  columns: { x: number; w: number; capTop: number }[];
  members: {
    along: number;
    L: WindowLayout;
    glassShade: number;
    /** Its arch in the arcade (null: a pointed lancet, its head its arch). */
    arc: GroupArc | null;
    /** Its stone's half-width in the piece, and its highest stone. */
    half: number;
    top: number;
    /** What stands under its arch's left and right feet. */
    feet: [GroupFoot, GroupFoot];
  }[];
  /** The group's sill (its lowest member's). */
  sill: number;
  /** The field: its edges (the surround's reveals) and its top (the head's
   *  underside). */
  x0: number;
  x1: number;
  top: number;
  /** The surround's band at each end (narrower, or 0 — no jamb — where a
   *  neighbour stands close: `room`), and the sill's and label's reach past
   *  it there. */
  bandL: number;
  bandR: number;
  padL: number;
  padR: number;
  /** The head is a square label (pointed castles), else the surround's
   *  own band. */
  label: boolean;
  /** The piers between members: the pilaster's edges along the face, its
   *  shaft's width, its capital's top, and whether the capital carries
   *  arches (it then stands out under their front). */
  piers: { x0: number; x1: number; shaft: number; capTop: number; carries: boolean }[];
  /** The whole piece's stone: along the face (with its sill's pad and the
   *  label's stops) and over the floor (the sill's foot to the highest
   *  stone). */
  outer0: number;
  outer1: number;
  bottom: number;
  stoneTop: number;
}

/**
 * Lay a window group out as ONE piece (see the section's header). Members in
 * any order (they are sorted along the face). `maxTop`: the highest the
 * piece's stone may reach over the storey floor (under the wall head) — the
 * surround's head is lowered onto the members' stone to fit; null when even
 * that stands too high (the caller draws the windows one by one). `room`:
 * how far along the face (from the group's origin) its stone may reach
 * either way — the midpoint to a neighbouring window or group on the same
 * face: the surround's band, the sill's pad and the label's stop give way
 * there, so two pieces never lay their stone through each other.
 */
export function groupPiece(
  members: readonly GroupMember[], arch: WindowArch, maxTop = Infinity, room: { lo?: number; hi?: number } = {},
  roundStyle: 'frame' | 'arcade' = GROUP_ROUND,
): GroupPiece | null {
  if (members.length === 0) return null;
  const ms = [...members]
    .sort((a, b) => a.along - b.along)
    .map((m) => {
      const L = windowLayout(m.win, arch);
      let arc: GroupArc | null = null;
      let top = 0;
      if (L.hood) {
        arc = { span: L.hood.span, spring: L.hood.spring, band: L.hood.band, shape: L.hood.arch };
        top = L.top;
      } else if (L.lights.length === 1 && L.lights[0].head === 'round') {
        // a round single light's label ring, a hand clear of its surround
        const l = L.lights[0];
        const span = l.w * (1 + 2 * BAND) + 2 * HOOD_GAP;
        arc = { span, spring: l.spring, band: HOOD_BAND * span, shape: 'round' };
        top = l.spring + (0.5 + HOOD_BAND) * span;
      }
      let half = arc ? arc.span / 2 + arc.band : 0;
      if (!arc) {
        for (const l of L.lights) {
          half = Math.max(half, Math.abs(l.x) + l.w * (0.5 + BAND));
          top = Math.max(top, l.head === 'flat' ? l.crown : l.spring + extradosRise(arch) * l.w);
        }
      }
      const feet: [GroupFoot, GroupFoot] = arc ? ['jamb', 'jamb'] : [null, null];
      return { along: m.along, L, glassShade: m.glassShade ?? 1, arc, half, top, feet };
    });
  const sill = Math.min(...ms.map((m) => m.L.win.sill));
  if (arch === 'round' && roundStyle === 'arcade') return arcadePiece(ms, arch, sill, maxTop);
  // The surround's head: a pointed castle's is its label (a square label
  // over the grouped lancets, its stops hanging past the jambs); a round
  // castle's the surround's own band.
  const label = arch === 'pointed';
  // Each end: the field's margin, the surround's band and the pad past it
  // (the label's stop, or the sill's) that fit before `room` runs out.
  const end = (roomW: number) => {
    const pad = label ? GROUP_LABEL_OV : SILL_PAD;
    if (roomW >= GROUP_SIDE + GROUP_FRAME_B + pad) return { side: GROUP_SIDE, band: GROUP_FRAME_B, pad };
    const side = Math.min(GROUP_SIDE, Math.max(0.01, roomW * 0.2));
    const band = Math.min(GROUP_FRAME_B, roomW - side);
    return { side, band: band >= 0.06 ? band : 0, pad: 0 };
  };
  const s0 = Math.min(...ms.map((m) => m.along - m.half));
  const s1 = Math.max(...ms.map((m) => m.along + m.half));
  const eL = end(s0 - (room.lo ?? -Infinity));
  const eR = end((room.hi ?? Infinity) - s1);
  const x0 = s0 - eL.side;
  const x1 = s1 + eR.side;
  const stoneMax = Math.max(...ms.map((m) => m.top));
  const headH = label ? GROUP_LABEL_H : GROUP_FRAME_B;
  let gap = GROUP_TOP_GAP;
  if (stoneMax + gap + headH > maxTop) gap = Math.max(0.03, maxTop - stoneMax - headH);
  if (stoneMax + gap + headH > maxTop + 1e-6) return null;
  const top = stoneMax + gap;

  // The piers: between each two members ONE dressed pier — a pilaster
  // filling the stone between them (from an arch's foot, or a lancet's
  // surround, to the next), a shaft engaged on its face, and a capital at
  // the lower of their springings from which both arches spring (the higher
  // foot stilted down to it). It stands where two jambs and a strip of plain
  // wall stood.
  const piers: GroupPiece['piers'] = [];
  for (let i = 0; i + 1 < ms.length; i++) {
    const a = ms[i];
    const b = ms[i + 1];
    const la = a.L.lights[a.L.lights.length - 1];
    const lb = b.L.lights[0];
    const sa = a.arc ? a.arc.spring : la.spring;
    const sb = b.arc ? b.arc.spring : lb.spring;
    const capTop = Math.min(sa, sb);
    let l = a.arc ? a.along + a.arc.span / 2 : a.along + a.half;
    let r = b.arc ? b.along - b.arc.span / 2 : b.along - b.half;
    if (r - l < 0.14) {
      const c = (l + r) / 2;
      l = c - 0.07;
      r = c + 0.07;
    }
    if (a.arc) a.feet[1] = sa > capTop + 0.01 ? 'stilt' : 'capital';
    if (b.arc) b.feet[0] = sb > capTop + 0.01 ? 'stilt' : 'capital';
    piers.push({
      x0: l,
      x1: r,
      shaft: Math.max(0.12, Math.min(0.22, (r - l) * 0.35)),
      capTop,
      carries: !!(a.arc || b.arc),
    });
  }
  return {
    arch,
    style: 'frame',
    arcs: [],
    columns: [],
    members: ms,
    sill,
    x0,
    x1,
    top,
    bandL: eL.band,
    bandR: eR.band,
    padL: eL.pad,
    padR: eR.pad,
    label,
    piers,
    outer0: x0 - eL.band - eL.pad,
    outer1: x1 + eR.band + eR.pad,
    bottom: sill - SILL_H,
    stoneTop: top + headH,
  };
}

/**
 * A round-arched group as an ARCADE (GROUP_ROUND 'arcade'; see its header):
 * every light of every member along the face with a label ring over it (a
 * hand clear of the light's own surround, springing with it). Where the wall
 * between two lights' rings is wider than ARCADE_BLIND_MIN — the pier
 * between two windows — it is laid out as BLIND ARCHES (rings of the
 * lights' own size on the wall, as many as fit), so the arcade runs on in one
 * rhythm instead of a rail of label over a lone column; narrower, the label
 * runs on at the springing between the two rings. A column stands under every
 * junction of two rings (between two lights of one window, at its pier's
 * middle), its capital at the lower springing. null when its label would
 * stand over `maxTop`.
 */
function arcadePiece(ms: GroupPiece['members'], arch: WindowArch, sill: number, maxTop: number): GroupPiece | null {
  const ls = ms
    .flatMap((m) => m.L.lights.map((l) => ({ x: m.along + l.x, w: l.w, spring: l.spring })))
    .sort((p, q) => p.x - q.x);
  const lightArcs = ls.map((l) => {
    const span = l.w * (1 + 2 * BAND) + 2 * ARCADE_GAP;
    return { x: l.x, span, spring: l.spring, band: HOOD_BAND * span, blind: false };
  });
  const arcs: GroupPiece['arcs'] = [];
  const columns: GroupPiece['columns'] = [];
  const colW = (free: number) => Math.max(0.07, Math.min(0.16, free * 0.45));
  lightArcs.forEach((A, k) => {
    arcs.push(A);
    const B = lightArcs[k + 1];
    if (!B) return;
    const l0 = ls[k];
    const l1 = ls[k + 1];
    const lo = Math.min(A.spring, B.spring);
    const r0 = A.x + A.span / 2 + A.band;
    const q1 = B.x - B.span / 2 - B.band;
    const free = q1 - r0;
    if (free < ARCADE_BLIND_MIN) {
      // two lights close: a column in their pier, clear of their front bands
      const fa = l0.x + l0.w * (0.5 + LIGHT_BAND.front);
      const fb = l1.x - l1.w * (0.5 + LIGHT_BAND.front);
      columns.push({ x: (l0.x + l0.w / 2 + l1.x - l1.w / 2) / 2, w: colW(fb - fa), capTop: lo });
      return;
    }
    // a wide pier: blind arches of the lights' size, a column under each
    // junction of two rings
    const unit = (A.span + 2 * A.band + B.span + 2 * B.band) / 2;
    const n = Math.max(1, Math.round(free / unit));
    const bayW = free / n;
    const span = bayW / (1 + 2 * HOOD_BAND);
    for (let j = 0; j < n; j++) {
      arcs.push({ x: r0 + (j + 0.5) * bayW, span, spring: lo, band: HOOD_BAND * span, blind: true });
    }
    for (let j = 0; j <= n; j++) columns.push({ x: r0 + j * bayW, w: 0.13, capTop: lo });
  });
  const stoneTop = Math.max(...arcs.map((c) => c.spring + (0.5 + HOOD_BAND) * c.span));
  if (stoneTop > maxTop + 1e-6) return null;
  const outer0 = Math.min(...arcs.map((c) => c.x - c.span / 2 - c.band)) - SILL_PAD;
  const outer1 = Math.max(...arcs.map((c) => c.x + c.span / 2 + c.band)) + SILL_PAD;
  return {
    arch,
    style: 'arcade',
    arcs,
    columns,
    members: ms,
    sill,
    x0: outer0 + SILL_PAD,
    x1: outer1 - SILL_PAD,
    top: stoneTop,
    bandL: 0,
    bandR: 0,
    padL: SILL_PAD,
    padR: SILL_PAD,
    label: false,
    piers: [],
    outer0,
    outer1,
    bottom: sill - SILL_H,
    stoneTop,
  };
}

// ---------------------------------------------------------------------------
// Unit meshes
// ---------------------------------------------------------------------------

type V3 = [number, number, number];
type P2 = [number, number];

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};

/** Flat-shaded polygons wound for Babylon's front face toward the normal the
 *  caller names (settlementMeshes' Geo, without colours or UVs: nothing here
 *  binds them). */
class Geo {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly idx: number[] = [];
  poly(pts: V3[], out: V3): void {
    let n = norm(cross(sub(pts[1], pts[0]), sub(pts[2], pts[0])));
    if (dot(n, out) < 0) n = [-n[0], -n[1], -n[2]];
    const base = this.pos.length / 3;
    for (const p of pts) {
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0], n[1], n[2]);
    }
    for (let i = 1; i + 1 < pts.length; i++) {
      const a = base;
      const b = base + i;
      const c = base + i + 1;
      const g = dot(cross(sub(pts[i], pts[0]), sub(pts[i + 1], pts[0])), n) * frontWinding();
      if (g >= 0) this.idx.push(a, b, c);
      else this.idx.push(a, c, b);
    }
  }
  mesh(name: string, scene: Scene): Mesh {
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.indices = this.idx;
    vd.applyToMesh(m);
    return m;
  }
  get tris(): number {
    return this.idx.length / 3;
  }
}

// archCurve (the one arch curve, windows and doors): render/castleDoors.ts.

/** The centre an arch curve's segment i turns about (for its normals). */
function curveCentre(arch: WindowArch, r: number, mx: number): P2 {
  if (arch === 'round') return [0, 0];
  const c = 0.5 - r;
  return [mx >= 0 ? c : -c, 0];
}

/** The jambs of a light: unit width, y 0..1 (sill to springing), z 0..1 (the
 *  wall's sunk face to the stone's front). */
function buildJamb(): Geo {
  const g = new Geo();
  const f = 0.5 + LIGHT_BAND.front;
  const c = f + LIGHT_BAND.chamfer;
  for (const s of [-1, 1]) {
    g.poly([[s * 0.5, 0, 0], [s * 0.5, 1, 0], [s * 0.5, 1, 1], [s * 0.5, 0, 1]], [-s, 0, 0]);
    g.poly([[s * 0.5, 0, 1], [s * f, 0, 1], [s * f, 1, 1], [s * 0.5, 1, 1]], [0, 0, 1]);
    g.poly([[s * f, 0, 1], [s * c, 0, 0], [s * c, 1, 0], [s * f, 1, 1]], norm([s * 1, 0, (c - f) * 1]));
  }
  return g;
}

/** A light's head ring: the jamb's section turned round the arch (unit
 *  width; scaled uniformly by the light's width). */
function buildHead(arch: WindowArch): Geo {
  const g = new Geo();
  const seg = 3;
  const A = archCurve(arch, 0, seg, 1);
  const B = archCurve(arch, LIGHT_BAND.front, seg, 1);
  const C = archCurve(arch, BAND, seg, 1);
  for (let i = 0; i + 1 < A.length; i++) {
    const mx = (A[i][0] + A[i + 1][0]) / 2;
    const my = (A[i][1] + A[i + 1][1]) / 2;
    const ctr = curveCentre(arch, 1, mx);
    const inward: V3 = [ctr[0] - mx, ctr[1] - my, 0];
    g.poly([[A[i][0], A[i][1], 0], [A[i + 1][0], A[i + 1][1], 0], [A[i + 1][0], A[i + 1][1], 1], [A[i][0], A[i][1], 1]], inward);
    g.poly([[A[i][0], A[i][1], 1], [A[i + 1][0], A[i + 1][1], 1], [B[i + 1][0], B[i + 1][1], 1], [B[i][0], B[i][1], 1]], [0, 0, 1]);
    const o = norm([-inward[0], -inward[1], 0]);
    g.poly([[B[i][0], B[i][1], 1], [B[i + 1][0], B[i + 1][1], 1], [C[i + 1][0], C[i + 1][1], 0], [C[i][0], C[i][1], 0]],
      norm([o[0], o[1], LIGHT_BAND.chamfer]));
  }
  return g;
}

/** A group's enclosing arch (unit intrados span; scaled uniformly by it): a
 *  square section — intrados, front, extrados — HOOD_BAND wide. */
function buildHood(arch: WindowArch): Geo {
  const g = new Geo();
  const seg = 4;
  const r = arch === 'round' ? 0.5 : HOOD_R_POINTED;
  const A = archCurve(arch, 0, seg, r);
  const B = archCurve(arch, HOOD_BAND, seg, r);
  for (let i = 0; i + 1 < A.length; i++) {
    const mx = (A[i][0] + A[i + 1][0]) / 2;
    const my = (A[i][1] + A[i + 1][1]) / 2;
    const ctr = curveCentre(arch, r, mx);
    const inward: V3 = [ctr[0] - mx, ctr[1] - my, 0];
    g.poly([[A[i][0], A[i][1], 0], [A[i + 1][0], A[i + 1][1], 0], [A[i + 1][0], A[i + 1][1], 1], [A[i][0], A[i][1], 1]], inward);
    g.poly([[A[i][0], A[i][1], 1], [A[i + 1][0], A[i + 1][1], 1], [B[i + 1][0], B[i + 1][1], 1], [B[i][0], B[i][1], 1]], [0, 0, 1]);
    g.poly([[B[i][0], B[i][1], 1], [B[i + 1][0], B[i + 1][1], 1], [B[i + 1][0], B[i + 1][1], 0], [B[i][0], B[i][1], 0]],
      [-inward[0], -inward[1], 0]);
  }
  return g;
}

/** A unit box centred on the origin, its back (-Z, against the wall) left
 *  open. */
function buildBox(): Geo {
  const g = new Geo();
  const [x0, y0, z0, x1, y1, z1] = [-0.5, -0.5, -0.5, 0.5, 0.5, 0.5];
  g.poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1]);
  g.poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], [1, 0, 0]);
  g.poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0]);
  g.poly([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], [0, 1, 0]);
  g.poly([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], [0, -1, 0]);
  return g;
}

/**
 * One side of a group's SURROUND (the group piece): x 0..1 across its band (0
 * its reveal, on the panel's edge; 1 its outer edge), y 0..1 along it, z 0..1
 * (the wall's sunk face to its front) — the reveal, the flat front band and
 * the chamfer back to the wall, in a light jamb's proportions, both ends
 * capped. Scaled by the band in metres (not by the opening, as a light's jamb
 * is), so one source serves every side: a jamb, the other jamb turned half
 * round on the face's normal, the head turned a quarter.
 */
function buildFrame(): Geo {
  const g = new Geo();
  const F = LIGHT_BAND.front / BAND;
  g.poly([[0, 0, 0], [0, 1, 0], [0, 1, 1], [0, 0, 1]], [-1, 0, 0]);
  g.poly([[0, 0, 1], [F, 0, 1], [F, 1, 1], [0, 1, 1]], [0, 0, 1]);
  g.poly([[F, 0, 1], [1, 0, 0], [1, 1, 0], [F, 1, 1]], norm([1, 0, 1 - F]));
  for (const y of [0, 1]) g.poly([[0, y, 0], [0, y, 1], [F, y, 1], [1, y, 0]], [0, y === 1 ? 1 : -1, 0]);
  return g;
}

/** A CLOSED unit box centred on the origin: every face (the storey views'
 *  embrasure piers and fillings stand free in a wall's opening, seen from
 *  both sides). */
function buildSlab(): Geo {
  const g = buildBox();
  g.poly([[-0.5, -0.5, -0.5], [-0.5, 0.5, -0.5], [0.5, 0.5, -0.5], [0.5, -0.5, -0.5]], [0, 0, -1]);
  return g;
}

/**
 * The HEAD OF AN EMBRASURE over one light (the storey views, whose walls are
 * real and cut through): the unit light's bounding rectangle over its
 * springing, [-0.5, 0.5] x [0, rise], LESS the light's arch — its two corner
 * pieces — extruded z 0..1 (through the wall). Its front and back and the
 * arch's intrados are faced; its sides and top abut the opening's edges, a
 * pier or the filling over it, and are left open.
 */
function buildSpandrel(arch: WindowArch): Geo {
  const g = new Geo();
  const A = archCurve(arch, 0, 6, 1);
  const rise = Math.max(...A.map((p) => p[1]));
  const half = Math.floor(A.length / 2);
  // right corner: the curve from the right springing to the crown, and the
  // corner (0.5, rise) it is fanned from; the left mirrors it.
  for (const s of [1, -1]) {
    const pts = (s > 0 ? A.slice(0, half + 1) : A.slice(half)).map((p): P2 => [p[0], p[1]]);
    const corner: P2 = [s * 0.5, rise];
    for (const z of [0, 1]) {
      for (let i = 0; i + 1 < pts.length; i++) {
        g.poly([[corner[0], corner[1], z], [pts[i][0], pts[i][1], z], [pts[i + 1][0], pts[i + 1][1], z]], [0, 0, z === 0 ? -1 : 1]);
      }
    }
  }
  for (let i = 0; i + 1 < A.length; i++) {
    const mx = (A[i][0] + A[i + 1][0]) / 2;
    const my = (A[i][1] + A[i + 1][1]) / 2;
    const ctr = curveCentre(arch, 1, mx);
    g.poly([[A[i][0], A[i][1], 0], [A[i + 1][0], A[i + 1][1], 0], [A[i + 1][0], A[i + 1][1], 1], [A[i][0], A[i][1], 1]],
      [ctr[0] - mx, ctr[1] - my, 0]);
  }
  return g;
}

/** A spandrel's height over its springing, per metre of its width (the
 *  unit light's arch rise, buildSpandrel's rectangle). */
const SPANDREL_RISE: Record<WindowArch, number> = {
  round: Math.max(...archCurve('round', 0, 6, 1).map((p) => p[1])),
  pointed: Math.max(...archCurve('pointed', 0, 6, 1).map((p) => p[1])),
};

/** A light's pane: unit width, y 0..1, in the plane z = 0. */
function buildPane(): Geo {
  const g = new Geo();
  g.poly([[-0.5, 0, 0], [0.5, 0, 0], [0.5, 1, 0], [-0.5, 1, 0]], [0, 0, 1]);
  return g;
}

/** A light head's pane: the intrados of `buildHead`, fanned from its base. */
function buildPaneHead(arch: WindowArch): Geo {
  const g = new Geo();
  const A = archCurve(arch, 0, 3, 1);
  for (let i = 0; i + 1 < A.length; i++) {
    g.poly([[0, 0, 0], [A[i][0], A[i][1], 0], [A[i + 1][0], A[i + 1][1], 0]], [0, 0, 1]);
  }
  return g;
}

type SourceKey = 'jamb' | 'headR' | 'headP' | 'hoodR' | 'hoodP' | 'box' | 'slab' | 'frame' | 'spanR' | 'spanP' | 'pane' | 'paneR' | 'paneP';
const BUILDERS: Record<SourceKey, () => Geo> = {
  jamb: buildJamb,
  frame: buildFrame,
  headR: () => buildHead('round'),
  headP: () => buildHead('pointed'),
  hoodR: () => buildHood('round'),
  hoodP: () => buildHood('pointed'),
  box: buildBox,
  slab: buildSlab,
  spanR: () => buildSpandrel('round'),
  spanP: () => buildSpandrel('pointed'),
  pane: buildPane,
  paneR: () => buildPaneHead('round'),
  paneP: () => buildPaneHead('pointed'),
};
const GLASS_KEYS: ReadonlySet<SourceKey> = new Set<SourceKey>(['pane', 'paneR', 'paneP']);

/** Triangles each unit source carries (the report's arithmetic). */
export function windowSourceTris(): Record<SourceKey, number> {
  const out = {} as Record<SourceKey, number>;
  for (const k of Object.keys(BUILDERS) as SourceKey[]) out[k] = BUILDERS[k]().tris;
  return out;
}

// ---------------------------------------------------------------------------
// The glass — textures (pure CPU painters live in castleWindowsPaint.ts)
// ---------------------------------------------------------------------------

type RGB = [number, number, number];

const PAINTERS = GLASS_PAINTERS;
const glassPixels = new Map<GlassTex, Uint8ClampedArray>();

export const hasAllGlassPixels = (): boolean => GLASS_TEX_KEYS.every((k) => glassPixels.has(k));
export function hydrateGlassPixels(key: GlassTex, data: Uint8ClampedArray): void {
  if (data.byteLength === GLASS_SIZES[key] * GLASS_SIZES[key] * 4 && !glassPixels.has(key)) glassPixels.set(key, data);
}

function glassPixelsOf(key: GlassTex): Uint8ClampedArray {
  let data = glassPixels.get(key);
  if (!data) {
    const t0 = performance.now();
    data = PAINTERS[key]();
    glassPixels.set(key, data);
    console.info(`[windows] painted the ${key} glass in ${Math.round(performance.now() - t0)} ms (once per session)`);
  }
  return data;
}

/** (12-02) The glass's pixels painted a kind a step, once per session, nothing uploaded (a town's backdrop round a
 *  house, castleBackdrop: the first castle window it draws would paint all three in one frame). */
export function* paintGlassSteps(): Generator<void, void> {
  for (const key of Object.keys(PAINTERS) as GlassTex[]) {
    if (glassPixels.has(key)) continue;
    glassPixelsOf(key);
    yield;
  }
}

function glassTexture(scene: Scene, key: GlassTex): DynamicTexture {
  const name = `tex:win:${key}`;
  const had = scene.getTextureByName(name);
  if (had) return had as DynamicTexture;
  const data = glassPixelsOf(key);
  const size = Math.round(Math.sqrt(data.length / 4));
  const tex = new DynamicTexture(name, { width: size, height: size }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(size, size);
  img.data.set(data);
  g.putImageData(img, 0, 0);
  tex.update();
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 8;
  tex.hasAlpha = false;
  selfHealMips(scene, tex);
  return tex;
}

// ---------------------------------------------------------------------------
// The glass — material
// ---------------------------------------------------------------------------

/** Glazing in the instance alpha: 1 + GLAZE + 8 x lit (>= 1, never read as
 *  translucency — the vertex stage puts vColor back to white). */
const GLAZE: Record<Glazing, number> = { leaded: 0, stained: 1, shutter: 2, none: 3 };
export const glassAlpha = (glazing: Glazing, lit: boolean): number => 1 + GLAZE[glazing] + (lit ? 8 : 0);

const f3 = (x: number) => x.toFixed(4);
/** By day from outside: the glass (dark, a little green), the cames (grey
 *  lead), a loop's void. From inside by day: the light through the glass. */
const GLASS_DAY: RGB = [0.08, 0.095, 0.1];
const LEAD_DAY: RGB = [0.22, 0.22, 0.23];
/** Past this distance (metres) the quarries' sheen averages out. */
const QUARRY_FADE = 70;
const VOID_DAY: RGB = [0.018, 0.017, 0.016];
const INSIDE_DAY: RGB = [0.92, 0.94, 0.9];
const v3 = (c: RGB, wgsl: boolean) => `${wgsl ? 'vec3f' : 'vec3'}(${f3(c[0])}, ${f3(c[1])}, ${f3(c[2])})`;

class GlassPlugin extends MaterialPluginBase {
  /** After dark from outside: the ember's colour at this dusk step, on/off. */
  glow: [number, number, number, number] = [0, 0, 0, 0];
  /** The dusk step's scale (stained glass glows in its own colours). */
  level = 0;
  /** From inside: the day's light through the glass, 0..1. */
  day = 1;
  constructor(
    material: Material,
    private readonly tex: [BaseTexture, BaseTexture, BaseTexture],
    readonly inside: boolean,
  ) {
    super(material, 'CastleGlass', 211, { CASTLEGLASS: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'CastleGlassPlugin';
  }
  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return this.tex.every((t) => t.isReady());
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['CASTLEGLASS'] = true;
  }
  override getSamplers(samplers: string[]): void {
    samplers.push('glassTex0', 'glassTex1', 'glassTex2');
  }
  override getActiveTextures(active: BaseTexture[]): void {
    active.push(...this.tex);
  }
  override hasTexture(t: BaseTexture): boolean {
    return this.tex.includes(t);
  }
  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'glassGlow', size: 4, type: 'vec4' },
        { name: 'glassMode', size: 4, type: 'vec4' },
      ],
      vertex: '',
      fragment: 'uniform vec4 glassGlow;\nuniform vec4 glassMode;\n',
    };
  }
  override bindForSubMesh(ubo: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    ubo.updateFloat4('glassGlow', this.glow[0], this.glow[1], this.glow[2], this.glow[3]);
    ubo.updateFloat4('glassMode', this.inside ? 1 : 0, this.day, this.level, 0);
    ubo.setTexture('glassTex0', this.tex[0]);
    ubo.setTexture('glassTex1', this.tex[1]);
    ubo.setTexture('glassTex2', this.tex[2]);
  }
  override getCustomCode(shaderType: string, lang?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    const wgsl = lang === ShaderLanguage.WGSL;
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: 'varying vGlassM: vec2f;\nvarying vGlassT: vec4f;',
          CUSTOM_VERTEX_MAIN_END: `
  {
    let gAx: vec3f = normalize(finalWorld[0].xyz);
    let gC: vec3f = finalWorld[3].xyz;
    vertexOutputs.vGlassM = vec2f(dot(worldPos.xyz - gC, gAx), worldPos.y);
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    vertexOutputs.vGlassT = vec4f(vertexOutputs.vColor.rgb, floor(vertexOutputs.vColor.a - 0.5));
    vertexOutputs.vColor = vec4f(1.0);
#else
    vertexOutputs.vGlassT = vec4f(1.0, 1.0, 1.0, 0.0);
#endif
  }`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec2 vGlassM;\nvarying vec4 vGlassT;',
        CUSTOM_VERTEX_MAIN_END: `
  {
    vec3 gAx = normalize(finalWorld[0].xyz);
    vec3 gC = finalWorld[3].xyz;
    vGlassM = vec2(dot(worldPos.xyz - gC, gAx), worldPos.y);
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    vGlassT = vec4(vColor.rgb, floor(vColor.a - 0.5));
    vColor = vec4(1.0);
#else
    vGlassT = vec4(1.0, 1.0, 1.0, 0.0);
#endif
  }`,
      };
    }
    // ---- fragment ----
    const V = wgsl ? 'vec3f' : 'vec3';
    const [lu, lv] = TILE.leaded;
    const [su, sv] = TILE.stained;
    const [hu, hv] = TILE.shutter;
    const u = wgsl ? 'uniforms.' : '';
    const fi = wgsl ? 'fragmentInputs.' : '';
    const smp = (i: number, tu: number, tv: number) =>
      wgsl
        ? `textureSample(glassTex${i}, glassTex${i}Sampler, vec2f(${fi}vGlassM.x / ${f3(tu)} + 0.5, ${fi}vGlassM.y / ${f3(tv)}))`
        : `texture2D(glassTex${i}, vec2(vGlassM.x / ${f3(tu)} + 0.5, vGlassM.y / ${f3(tv)}))`;
    const decl = (t: string, n: string) => (wgsl ? `let ${n}: ${t === 'float' ? 'f32' : t === 'vec3' ? 'vec3f' : 'vec4f'}` : `${t} ${n}`);
    let body = wgsl ? 'var gGlowC: vec3f = vec3f(0.0);\nvar gGlowA: f32 = 0.0;\n{\n' : 'vec3 gGlowC = vec3(0.0);\nfloat gGlowA = 0.0;\n{\n';
    body += `  ${decl('float', 'gRaw')} = ${fi}vGlassT.a;\n`;
    body += `  ${decl('float', 'gLit')} = floor((gRaw + 0.5) / 8.0);\n`;
    body += `  ${decl('float', 'gK')} = gRaw - 8.0 * gLit;\n`;
    body += `  ${decl('vec4', 'g0')} = ${smp(0, lu, lv)};\n`;
    body += `  ${decl('vec4', 'g1')} = ${smp(1, su, sv)};\n`;
    body += `  ${decl('vec4', 'g2')} = ${smp(2, hu, hv)};\n`;
    body += `  ${decl('float', 'm0')} = 1.0 - smoothstep(0.03, 0.14, max(g0.r, max(g0.g, g0.b)));\n`;
    body += `  ${decl('float', 'm2')} = 1.0 - smoothstep(0.03, 0.14, max(g2.r, max(g2.g, g2.b)));\n`;
    body += `  ${decl('float', 's1')} = step(0.5, gK) * step(gK, 1.5);\n`;
    body += `  ${decl('float', 's2')} = step(1.5, gK) * step(gK, 2.5);\n`;
    body += `  ${decl('float', 's3')} = step(2.5, gK);\n`;
    body += `  ${decl('float', 's0')} = 1.0 - s1 - s2 - s3;\n`;
    // By day, from outside: what the glass is lit as. Each diamond quarry
    // catches the sky its own way (hand-blown glass never lies in one plane):
    // a per-quarry sheen, keyed on the painted lattice's own cells, that
    // fades to the average by QUARRY_FADE (a hash has no mips).
    const [qw, qh] = [lu / 4, lv / 4];
    const P = wgsl ? `${fi}vGlassM` : 'vGlassM';
    const V2 = wgsl ? 'vec2f' : 'vec2';
    body += `  ${decl('float', 'qa')} = floor(${P}.x / ${f3(qw)} + 2.0 + ${P}.y / ${f3(qh)});\n`;
    body += `  ${decl('float', 'qb')} = floor(${P}.x / ${f3(qw)} + 2.0 - ${P}.y / ${f3(qh)});\n`;
    body += `  ${decl('float', 'qr')} = fract(sin(dot(${V2}(qa, qb), ${V2}(127.1, 311.7))) * 43758.5453);\n`;
    body += wgsl
      ? `  let qf: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${QUARRY_FADE.toFixed(1)}, 0.0, 1.0);\n`
      : `  float qf = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${QUARRY_FADE.toFixed(1)}, 0.0, 1.0);\n`;
    body += `  ${decl('float', 'qs')} = mix(1.0, 0.55 + 0.9 * qr, qf);\n`;
    body += `  ${decl('vec3', 'd0')} = mix(${v3(GLASS_DAY, wgsl)} * qs * (0.55 + 0.65 * dot(g0.rgb, ${V}(0.3333))), ${v3(LEAD_DAY, wgsl)}, m0);\n`;
    body += `  ${decl('vec3', 'gDay')} = d0 * s0 + g1.rgb * 0.45 * s1 + g2.rgb * s2 + ${v3(VOID_DAY, wgsl)} * s3;\n`;
    body += wgsl
      ? '  baseColor = vec4f(baseColor.rgb * gDay * fragmentInputs.vGlassT.rgb, baseColor.a);\n'
      : '  baseColor.rgb *= gDay * vGlassT.rgb;\n';
    // after dark, from outside: the room's light through it
    body += `  ${decl('vec3', 'e')} = ${u}glassGlow.rgb;\n`;
    body += `  ${decl('vec3', 'gW')} = g0.rgb * e * 1.35 * s0 + g1.rgb * ${V}(1.0, 0.86, 0.66) * (${u}glassMode.z * 1.5) * s1 + e * (0.55 + 0.45 * m2) * s2 + e * 0.85 * s3;\n`;
    // from inside, by day: the day through it
    body += `  ${decl('vec3', 'gI')} = g0.rgb * 1.2 * s0 + g1.rgb * 1.3 * s1 + (g2.rgb * 0.35 + ${v3(INSIDE_DAY, wgsl)} * m2) * s2 + ${v3(INSIDE_DAY, wgsl)} * s3;\n`;
    body += `  gGlowC = mix(gW, gI * ${u}glassMode.y, ${u}glassMode.x);\n`;
    body += `  gGlowA = mix(${u}glassGlow.a * gLit, ${u}glassMode.y, ${u}glassMode.x);\n}`;
    // After the tone curve (and after the fog, which it takes again): the
    // value picked by looking at it is kept, as the old glow boxes' raw
    // image processing kept it.
    const after = wgsl
      ? `
{
  var gC: vec3f = gGlowC;
#ifdef FOG
  gC = mix(uniforms.vFogColor, gC, fog);
#endif
#ifdef IMAGEPROCESSINGPOSTPROCESS
  gC = toLinearSpaceVec3(gC);
#endif
  color = vec4f(mix(color.rgb, gC, gGlowA), color.a);
}`
      : `
{
  vec3 gC = gGlowC;
#ifdef FOG
  gC = mix(vFogColor, gC, fog);
#endif
#ifdef IMAGEPROCESSINGPOSTPROCESS
  gC = toLinearSpace(gC);
#endif
  color.rgb = mix(color.rgb, gC, gGlowA);
}`;
    const defs = wgsl
      ? 'varying vGlassM: vec2f;\nvarying vGlassT: vec4f;\n' +
        [0, 1, 2].map((i) => `var glassTex${i}Sampler: sampler;\nvar glassTex${i}: texture_2d<f32>;\n`).join('')
      : 'varying vec2 vGlassM;\nvarying vec4 vGlassT;\nuniform sampler2D glassTex0;\nuniform sampler2D glassTex1;\nuniform sampler2D glassTex2;\n';
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_FRAGCOLOR: after,
    };
  }
}

/**
 * THE DUSK STEP every lit window glows by: eighths of the way into the night
 * (the atmosphere's `night` over 0.85), or null where the scene has none.
 * Quantised, so a whole dusk is a handful of writes. The glow is on from the
 * second step at the ember scaled by windowGlowScale — the rule the town's
 * glow boxes (render/settlementGlow.ts) and the castle glass share.
 */
export function windowGlowStep(scene: Scene): number | null {
  const at = atmosphereOf(scene);
  if (!at) return null;
  return Math.round(Math.min(1, at.state.night / 0.85) * 8);
}
export const windowGlowOn = (step: number): boolean => step > 1;
export const windowGlowScale = (step: number): number => 0.35 + (step / 8) * 0.65;

/**
 * A ROOM WINDOW'S LIGHT, as the Keep lot serves it (the room-lighting epic,
 * WP-OUT; backend keep_dims.light_windows): the schedule class of the room
 * behind it (light_state.schedule_class — 'none' for a store, never lit),
 * the rank of the fitting that decides it (always 0: the room's first, the
 * one the schedule keeps burning longest) and, for a chapel with a Sanctuary
 * Lamp, that lamp's name (it burns all night). Absent on a facade-fill light
 * (no room behind it) and from an older backend.
 */
export interface WindowLightRec {
  light_cls?: string | null;
  light_idx?: number | null;
  light_name?: string | null;
}

/**
 * THE ONE RULE every view lights a castle window by after dark — the
 * settlement tier (settlementBuildings litOf), the storey views
 * (InteriorTier's plan windows), so a window seen from the bailey and from
 * the room agree.
 *
 * The user: "if there are light sources in rooms that can be interacted
 * with, then you wouldn't have to guess which lights to have glow from the
 * outside." So a ROOM window follows its room's household schedule
 * (core/sun.ts scheduledLit, the backend's light_state.scheduled_lit): a hall,
 * a guard room, a chapel with its lamp lit late or all night, a chamber dark
 * after bedtime, a store never. A window with no room behind it (the facade
 * fill) — or any window before the clock is known — keeps the nightly dice
 * it always had (`dice`, the caller's roll salted by timeBus.nightSalt).
 *
 * Which windows are lit, only: HOW a lit window glows (the dusk step,
 * windowGlowStep) is untouched. A slit never glows either way (the callers
 * keep that test). A hand on a light indoors (a snuffed candle) is not seen
 * from outside — documented and accepted (build design section 9).
 */
export function windowLit(
  rec: WindowLightRec | null | undefined,
  dice: () => boolean,
  dateKey: string | null,
  minute: number | null,
): boolean {
  const cls = rec?.light_cls;
  if (typeof cls !== 'string' || !cls) return dice();
  if (cls === 'none') return false;
  if (minute === null || !Number.isFinite(minute)) return dice();
  return scheduledLit(cls, rec?.light_idx ?? 0, dateKey, minute, rec?.light_name ?? null);
}

interface GlassState {
  mats: Map<GlassMode, { mat: StandardMaterial; plugin: GlassPlugin }>;
}
const glassStates = new WeakMap<Scene, GlassState>();

/**
 * The glass material of a scene, per mode ('outside': the settlement tier,
 * the roof view, the castle backdrop; 'inside': a storey view's own windows).
 * One clock per scene drives every one of them from the dusk step the old
 * glow boxes used (render/settlementGlow.ts windowGlowStep).
 */
export function windowGlassMaterial(scene: Scene, mode: GlassMode = 'outside'): StandardMaterial {
  let st = glassStates.get(scene);
  if (!st) {
    const state: GlassState = { mats: new Map() };
    st = state;
    glassStates.set(scene, state);
    let last = -2;
    const tick = scene.onBeforeRenderObservable.add(() => {
      const step = windowGlowStep(scene);
      const s = step ?? 0;
      if (s === last) return;
      last = s;
      const on = windowGlowOn(s);
      const k = windowGlowScale(s);
      for (const { plugin } of state.mats.values()) {
        plugin.glow = on ? [PALETTE.ember.r * k, PALETTE.ember.g * k, PALETTE.ember.b * k, 1] : [0, 0, 0, 0];
        plugin.level = on ? k : 0;
        // From inside, the day fades out over the same dusk.
        plugin.day = step === null ? 1 : Math.max(0, 1 - s / 8);
      }
    });
    scene.onDisposeObservable.addOnce(() => {
      scene.onBeforeRenderObservable.remove(tick);
      glassStates.delete(scene);
    });
  }
  const had = st.mats.get(mode);
  if (had) return had.mat;
  const tex: [BaseTexture, BaseTexture, BaseTexture] = [
    glassTexture(scene, 'leaded'),
    glassTexture(scene, 'stained'),
    glassTexture(scene, 'shutter'),
  ];
  const mat = new StandardMaterial(mode === 'inside' ? 'mat:win:glass:inside' : 'mat:win:glass', scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = Color3.Black();
  // The house ambient floor rides ambientColor (palette.flatMat), as on the
  // kit's detail material.
  mat.ambientColor = Color3.White();
  mat.maxSimultaneousLights = 8;
  const plugin = new GlassPlugin(mat, tex, mode === 'inside');
  st.mats.set(mode, { mat, plugin });
  return mat;
}

// ---------------------------------------------------------------------------
// A set of windows — one per view
// ---------------------------------------------------------------------------

/** How a window is dressed where it stands. */
export interface WindowDress {
  /** The dressed stone of its surround, sill and tracery. */
  stone: readonly [number, number, number];
  /** Its room lit after dark (seen from outside). */
  lit: boolean;
  /** A small per-window shade of its glass (1 = none). */
  glassShade?: number;
  /** How far the stone sinks into the wall behind it (metres; never less
   *  than the default 2 cm): a window on a round drum sinks by the drum's
   *  sagitta over its width, or its flat back stands clear of the curve. */
  embed?: number;
  /** Draw its glass alone (a storey view's panes seen from inside the room:
   *  added with the normal turned in, to a set in mode 'inside'). */
  glassOnly?: boolean;
  /** A round-arched group's style, the castle's roll; GROUP_ROUND when absent. */
  roundStyle?: 'frame' | 'arcade';
  /** The caller's RULE for this window's lit state (a small integer, >= 0),
   *  when that state may change while the view stands: its glass is then
   *  re-lit by `CastleWindows.relight` (the settlement tier, as the clock
   *  passes a room's bedtime). Absent: lit as added, for good. */
  lightRule?: number;
}

class Source {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  /** The window each instance belongs to (CastleWindows.show). */
  readonly owner: number[] = [];
  /** The light rule of each instance's window (WindowDress.lightRule), -1
   *  for none (CastleWindows.relight). */
  readonly rule: number[] = [];
  constructor(readonly mesh: Mesh) {
    mesh.isPickable = false;
  }
  /** An instance from its face frame: x along (ax, az), y up, z out (nx, nz);
   *  scales and the local origin's position. */
  put(ax: number, az: number, nx: number, nz: number, sx: number, sy: number, sz: number, px: number, py: number, pz: number, c: readonly number[], owner = -1, rule = -1): void {
    this.mats.push(ax * sx, 0, az * sx, 0, 0, sy, 0, 0, nx * sz, 0, nz * sz, 0, px, py, pz, 1);
    this.cols.push(c[0], c[1], c[2], c[3]);
    this.owner.push(owner);
    this.rule.push(rule);
  }
  /** An instance from its three scaled axes (world) and its origin: a source
   *  turned on the face (a group surround's head). The axes must keep the
   *  handedness of (along, up, out), or its faces turn inside out. */
  putRows(r0: readonly number[], r1: readonly number[], r2: readonly number[], p: readonly number[], c: readonly number[], owner = -1, rule = -1): void {
    this.mats.push(r0[0], r0[1], r0[2], 0, r1[0], r1[1], r1[2], 0, r2[0], r2[1], r2[2], 0, p[0], p[1], p[2], 1);
    this.cols.push(c[0], c[1], c[2], c[3]);
    this.owner.push(owner);
    this.rule.push(rule);
  }
  commit(shown?: (owner: number) => boolean): void {
    let mats = this.mats;
    let cols = this.cols;
    if (shown) {
      mats = [];
      cols = [];
      for (let i = 0; i < this.owner.length; i++) {
        if (!shown(this.owner[i])) continue;
        for (let k = 0; k < 16; k++) mats.push(this.mats[i * 16 + k]);
        for (let k = 0; k < 4; k++) cols.push(this.cols[i * 4 + k]);
      }
    }
    if (mats.length === 0) {
      if (!shown || this.mats.length === 0) {
        this.mesh.setEnabled(false);
        return;
      }
      // Re-posed to nothing: one instance scaled to nothing, so the mesh's
      // enabled state stays its caller's (a storey's show and hide).
      mats = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1e4, 0, 1];
      cols = [0, 0, 0, 1];
    }
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
    this.mesh.thinInstanceSetBuffer('color', new Float32Array(cols), 4);
  }
}

/** A window's frame on its face and the puts its pieces go through
 *  (CastleWindows.placer). */
interface Placer {
  /** The face's along axis and outward normal (world, unit). */
  ax: number;
  az: number;
  nx: number;
  nz: number;
  /** The dressed stone's instance colour. */
  sc: number[];
  src: (k: SourceKey) => {
    put: (...a: Parameters<Source['put']>) => void;
    putRows: (r0: readonly number[], r1: readonly number[], r2: readonly number[], p: readonly number[], c: readonly number[]) => void;
  };
  /** A local (along, up, out) point in the world. */
  at: (a: number, y: number, o: number) => [number, number, number];
  /** A box by its centre along, its height span, its depth span off the
   *  wall and its width. */
  box: (a: number, y0: number, y1: number, o0: number, o1: number, w: number) => void;
  /** How far the stone sinks into the wall. */
  em: number;
}

/**
 * ONE VIEW'S WINDOWS: its sources (made on first use, so a view that draws
 * no pointed window makes no pointed source), filled by `add` and committed
 * once. Stone takes `stoneMat` (default: the settlement kit's untextured
 * detail material); glass the scene's glass material for `mode`.
 *
 * Nothing here is pickable, casts or receives a shadow, and a source left
 * empty at commit is disabled (an enabled thin-instance source with no
 * instances draws its unit shape at the origin).
 */
export class CastleWindows {
  private readonly src = new Map<SourceKey, Source>();
  private readonly stoneMat: Material;
  private readonly glassMat: Material;
  private added = 0;
  constructor(
    private readonly scene: Scene,
    private readonly opts: { name: string; stoneMat?: Material; mode?: GlassMode },
  ) {
    this.stoneMat = opts.stoneMat ?? settlementKit(scene).detailMat;
    this.glassMat = windowGlassMaterial(scene, opts.mode ?? 'outside');
  }

  private get(k: SourceKey): Source {
    let s = this.src.get(k);
    if (!s) {
      const m = BUILDERS[k]().mesh(`${this.opts.name}:${k}`, this.scene);
      m.material = GLASS_KEYS.has(k) ? this.glassMat : this.stoneMat;
      s = new Source(m);
      this.src.set(k, s);
    }
    return s;
  }

  /** Windows added so far. */
  get count(): number {
    return this.added;
  }

  /** Every source made (enabled or not): for a caller that tracks meshes. */
  get meshes(): Mesh[] {
    return [...this.src.values()].map((s) => s.mesh);
  }

  /**
   * A window's frame on its face — (along, up, out) at (px, pz) and floorY —
   * and the puts every piece of it goes through: stone skipped for a
   * glass-only window, each tagged with its window (show).
   */
  private placer(px: number, pz: number, nx: number, nz: number, floorY: number, dress: WindowDress, owner: number): Placer {
    // along = UP x N reversed so that along x UP = N (castleDress pushBox)
    const ax = nz;
    const az = -nx;
    const sc: number[] = [dress.stone[0], dress.stone[1], dress.stone[2], 1];
    const glassOnly = !!dress.glassOnly;
    // (only the glass carries the light: relight rewrites nothing else)
    const rule = dress.lightRule !== undefined && dress.lightRule >= 0 ? dress.lightRule : -1;
    const src = (k: SourceKey) => {
      const s = GLASS_KEYS.has(k) || !glassOnly ? this.get(k) : null;
      const r = GLASS_KEYS.has(k) ? rule : -1;
      return {
        put: (...a: Parameters<Source['put']>) => {
          if (s) s.put(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], a[9], a[10], owner, r);
        },
        putRows: (r0: readonly number[], r1: readonly number[], r2: readonly number[], p: readonly number[], c: readonly number[]) => {
          if (s) s.putRows(r0, r1, r2, p, c, owner, r);
        },
      };
    };
    /** A local (along, up, out) point in the world. */
    const at = (a: number, y: number, o: number): [number, number, number] => [px + ax * a + nx * o, floorY + y, pz + az * a + nz * o];
    const box = (a: number, y0: number, y1: number, o0: number, o1: number, w: number) => {
      const [x, y, z] = at(a, (y0 + y1) / 2, (o0 + o1) / 2);
      src('box').put(ax, az, nx, nz, w, y1 - y0, o1 - o0, x, y, z, sc);
    };
    const em = Math.max(EMBED, dress.embed ?? EMBED);
    return { ax, az, nx, nz, sc, src, at, box, em };
  }

  /**
   * A window's LIGHTS, `along` from the placer's origin: the jambs, heads and
   * glass of each light, a tall group's transom, a flat light's lintel and
   * the colonnettes between the lights — all of a window but its enclosing
   * arch and its sill (`add` lays those; a group piece lays its own).
   */
  private lights(P: Placer, along: number, L: WindowLayout, gc: readonly number[], colonnettes = true): void {
    const { ax, az, nx, nz, sc, src, em } = P;
    const at = (a: number, y: number, o: number) => P.at(along + a, y, o);
    const box = (a: number, y0: number, y1: number, o0: number, o1: number, w: number) => P.box(along + a, y0, y1, o0, o1, w);
    const stoneZ = WINDOW_DEPTH + em;
    const { sill } = L.win;
    for (const l of L.lights) {
      // the jambs, sill to springing (to the lintel on a flat light)
      {
        const [x, y, z] = at(l.x, sill, -em);
        src('jamb').put(ax, az, nx, nz, l.w, l.spring - sill, stoneZ, x, y, z, sc);
      }
      {
        const [x, y, z] = at(l.x, sill, GLASS_Z);
        src('pane').put(ax, az, nx, nz, l.w, l.spring - sill, 1, x, y, z, gc);
      }
      if (l.head !== 'flat') {
        const round = l.head === 'round';
        const [x, y, z] = at(l.x, l.spring, -em);
        src(round ? 'headR' : 'headP').put(ax, az, nx, nz, l.w, l.w, stoneZ, x, y, z, sc);
        const [gx, gy, gz] = at(l.x, l.spring, GLASS_Z);
        src(round ? 'paneR' : 'paneP').put(ax, az, nx, nz, l.w, l.w, 1, gx, gy, gz, gc);
      }
      if (L.transom !== null && L.transom < l.spring - 0.2) {
        // sunk a centimetre into each jamb (no end face in a reveal's plane)
        box(l.x, L.transom - TRANSOM_H / 2, L.transom + TRANSOM_H / 2, -em, WINDOW_DEPTH * 0.7, l.w + 0.02);
      }
    }
    if (L.lintel) box(0, L.lintel.y0, L.lintel.y1, -em, WINDOW_DEPTH + 0.02, L.lintel.half * 2);
    // the colonnettes between a group's lights, and their capitals
    for (let i = 0; colonnettes && i + 1 < L.lights.length; i++) {
      const a = L.lights[i];
      const b = L.lights[i + 1];
      const x = (a.x + a.w / 2 + b.x - b.w / 2) / 2;
      const gap = b.x - b.w / 2 - (a.x + a.w / 2);
      const top = Math.min(a.spring, b.spring);
      // (its top sunk a centimetre into the capital: no two faces in a plane)
      box(x, sill - 0.01, top - CAP_H + 0.01, -em, WINDOW_DEPTH * 0.75, gap * 0.4);
      box(x, top - CAP_H, top, -em, WINDOW_DEPTH * 0.85, gap * 0.75);
    }
  }

  /**
   * One window. (px, pz): the opening's centre ON the wall's outward face
   * (world); (nx, nz): the face's outward unit normal; floorY: its storey's
   * floor (world y). Returns its layout.
   */
  add(px: number, pz: number, nx: number, nz: number, floorY: number, win: ResolvedWindow, arch: WindowArch, dress: WindowDress, owner = -1): WindowLayout {
    const L = windowLayout(win, arch);
    this.added++;
    const P = this.placer(px, pz, nx, nz, floorY, dress, owner);
    const { ax, az, sc, src, at, box, em } = P;
    const sh = dress.glassShade ?? 1;
    const gc: number[] = [sh, sh, sh, glassAlpha(win.glazing, dress.lit)];
    const { sill } = win;

    if (win.kind === 'slit') {
      const l = L.lights[0];
      const half = l.w / 2;
      for (const s of [-1, 1]) box(s * (half + SLIT_JAMB / 2), sill - 0.01, l.crown + 0.01, -em, SLIT_DEPTH, SLIT_JAMB);
      const lt = L.lintel!;
      box(0, lt.y0, lt.y1, -em, SLIT_DEPTH + 0.02, lt.half * 2);
      box(0, sill - SILL_H, sill, -em, SLIT_DEPTH + 0.04, lt.half * 2 + 0.02);
      const [x, y, z] = at(0, sill, GLASS_Z);
      src('pane').put(ax, az, nx, nz, l.w, l.crown - sill, 1, x, y, z, gc);
      return L;
    }

    this.lights(P, 0, L, gc);
    if (L.hood) {
      const h = L.hood;
      const [x, y, z] = at(0, h.spring, -em);
      src(h.arch === 'round' ? 'hoodR' : 'hoodP').put(ax, az, nx, nz, h.span, h.span, HOOD_DEPTH + em, x, y, z, sc);
      // its jambs down to the sill
      for (const s of [-1, 1]) box(s * (h.span / 2 + h.band / 2), sill - 0.01, h.spring, -em, HOOD_DEPTH, h.band);
    }
    // the sill, under everything (its front clear of every jamb's and the
    // enclosing arch's, which stand on it)
    box(0, sill - SILL_H, sill, -em, SILL_OUT, (L.outer + SILL_PAD) * 2);
    return L;
  }

  /**
   * A WINDOW GROUP drawn as ONE piece (groupPiece; see "THE GROUP PIECE").
   * (px, pz): the group's origin ON the wall's outward face (world), each
   * member's `along` measured from it; (nx, nz) and floorY as `add`. Every
   * light of the group is lit or none (`dress.lit`); each member keeps its
   * own glass shade. `maxTop` and `room`: how high and how far along the
   * face its stone may stand (groupPiece). Returns the piece, or null —
   * nothing drawn — when it cannot stand (the caller then draws the members
   * one by one).
   */
  addGroup(
    px: number, pz: number, nx: number, nz: number, floorY: number, members: readonly GroupMember[],
    arch: WindowArch, dress: WindowDress, maxTop = Infinity, room: { lo?: number; hi?: number } = {}, owner = -1,
  ): GroupPiece | null {
    const G = groupPiece(members, arch, maxTop, room, dress.roundStyle ?? GROUP_ROUND);
    if (!G) return null;
    this.added += G.members.length;
    const P = this.placer(px, pz, nx, nz, floorY, dress, owner);
    const { ax, az, sc, src, at, box, em } = P;
    // the members' lights, exactly as `add` draws them
    for (const m of G.members) {
      const sh = m.glassShade;
      this.lights(P, m.along, m.L, [sh, sh, sh, glassAlpha(m.L.win.glazing, dress.lit)], G.style !== 'arcade');
    }
    const { sill, x0, x1, top } = G;
    const B = GROUP_FRAME_B;

    if (G.style === 'arcade') {
      this.arcade(P, G);
      return G;
    }

    // THE PANEL, laid round every light's opening (each opened PANEL_LIP past
    // its own: the light's dressed reveal stands in front of that edge) —
    // strips between the openings, a spandrel over each head, a filling over
    // that to the head of the surround, into which (and into its jambs) the
    // panel runs two centimetres.
    if (GROUP_PANEL) {
      const ops = G.members
        .flatMap((m) => m.L.lights.map((l) => ({ x: m.along + l.x, w: l.w + 2 * PANEL_LIP, spring: l.spring, head: l.head, sill: m.L.win.sill })))
        .sort((p, q) => p.x - q.x);
      const yHead = top + 0.02;
      const strip = (a: number, b: number) => {
        if (b - a > 0.005) box((a + b) / 2, sill - 0.01, yHead, -em, GROUP_PANEL_Z, b - a);
      };
      let prev = x0 - 0.02;
      for (const o of ops) {
        strip(prev, o.x - o.w / 2);
        prev = Math.max(prev, o.x + o.w / 2);
        // under a light that stands higher than the group's sill
        if (o.sill > sill + 0.005) box(o.x, sill - 0.01, o.sill, -em, GROUP_PANEL_Z, o.w);
        let rise = 0;
        if (o.head !== 'flat') {
          const [x, y, z] = at(o.x, o.spring, -em);
          src(o.head === 'round' ? 'spanR' : 'spanP').put(ax, az, P.nx, P.nz, o.w, o.w, GROUP_PANEL_Z + em, x, y, z, sc);
          rise = SPANDREL_RISE[o.head] * o.w;
        }
        if (yHead - (o.spring + rise) > 0.005) box(o.x, o.spring + rise, yHead, -em, GROUP_PANEL_Z, o.w);
      }
      strip(prev, x1 + 0.02);
    }

    // THE SURROUND: a jamb each side from the sill up into the head (the
    // left one the right turned half round on the face's normal); the head a
    // pointed castle's label (below), else the surround's own band between
    // the jambs (turned a quarter: its band rises).
    const fz = GROUP_FRAME_Z + em;
    const jTop = G.label ? top + 0.01 : top + B;
    const jh = jTop - (sill - 0.01);
    if (G.bandR > 0) {
      const [x, y, z] = at(x1, sill - 0.01, -em);
      src('frame').put(ax, az, P.nx, P.nz, G.bandR, jh, fz, x, y, z, sc);
    }
    if (G.bandL > 0) {
      const [x, y, z] = at(x0, jTop, -em);
      src('frame').put(-ax, -az, P.nx, P.nz, G.bandL, -jh, fz, x, y, z, sc);
    }
    if (!G.label) src('frame').putRows([0, B, 0], [-ax * (x1 - x0), 0, -az * (x1 - x0)], [P.nx * fz, 0, P.nz * fz], at(x1, top, -em), sc);

    // THE ARCADE: each member's arch, its feet on the capitals between, on
    // stilts down to them, or on jambs down to the sill.
    for (const m of G.members) {
      const a = m.arc;
      if (!a) continue;
      const [x, y, z] = at(m.along, a.spring, -em);
      src(a.shape === 'round' ? 'hoodR' : 'hoodP').put(ax, az, P.nx, P.nz, a.span, a.span, HOOD_DEPTH + em, x, y, z, sc);
      [-1, 1].forEach((s, k) => {
        const foot = m.feet[k];
        const fx = m.along + s * (a.span / 2 + a.band / 2);
        if (foot === 'jamb') box(fx, sill - 0.01, a.spring, -em, HOOD_DEPTH, a.band);
        else if (foot === 'stilt') {
          const pier = G.piers[k === 0 ? G.members.indexOf(m) - 1 : G.members.indexOf(m)];
          box(fx, pier.capTop - 0.01, a.spring, -em, HOOD_DEPTH, a.band);
        }
      });
    }

    // THE PIERS: a pilaster filling the stone between two windows, a shaft
    // on a base engaged on its face, and a capital across it from which the
    // arches spring.
    // (the pilaster a shade under the dressing, so the shaft reads on it as a
    // recess's shadow would show it: the massing views have no occlusion)
    const pierC = [sc[0] * GROUP_PIER_SHADE, sc[1] * GROUP_PIER_SHADE, sc[2] * GROUP_PIER_SHADE, 1];
    for (const p of G.piers) {
      const cx = (p.x0 + p.x1) / 2;
      const capB = p.capTop - GROUP_CAP_H;
      // (their feet and heads sunk into the sill and the capital by
      // different depths: no two of their end faces in one plane)
      const [x, y, z] = at(cx, (sill - 0.015 + capB + 0.015) / 2, (GROUP_PIER_Z - em) / 2);
      src('box').put(ax, az, P.nx, P.nz, p.x1 - p.x0, capB + 0.03 - sill, GROUP_PIER_Z + em, x, y, z, pierC);
      box(cx, sill - 0.01, capB + 0.01, -em, GROUP_SHAFT_Z, p.shaft);
      box(cx, sill - 0.02, sill + GROUP_BASE_H, -em, GROUP_SHAFT_Z + 0.03, p.shaft * 1.4);
      // the capital: its bell, and the abacus over it the arches spring from
      const capZ = p.carries ? HOOD_DEPTH + 0.05 : GROUP_CAP_Z;
      box(cx, capB, capB + GROUP_CAP_H * 0.55, -em, capZ - 0.02, Math.max(p.shaft * 1.6, p.x1 - p.x0 - 0.02));
      box(cx, capB + GROUP_CAP_H * 0.55 - 0.01, p.capTop, -em, capZ, p.x1 - p.x0 + 0.1);
    }

    // THE SILL, under the whole piece — and under a window whose sill stands
    // higher than the group's, a raised sill block its lights stand on.
    for (const m of G.members) {
      if (m.L.win.sill < sill + 0.02) continue;
      const w = Math.max(...m.L.lights.map((l) => Math.abs(l.x) + l.w * (0.5 + BAND))) * 2 + 0.04;
      box(m.along, sill - 0.01, m.L.win.sill, -em, WINDOW_DEPTH + 0.04, w);
    }
    {
      const s0 = x0 - G.bandL - Math.min(G.padL, SILL_PAD);
      const s1 = x1 + G.bandR + Math.min(G.padR, SILL_PAD);
      box((s0 + s1) / 2, sill - SILL_H, sill, -em, GROUP_SILL_OUT, s1 - s0);
    }

    // THE LABEL (pointed): the surround's head, one square label over the
    // grouped lancets, a stop hanging past each jamb.
    if (G.label) {
      const l0 = x0 - G.bandL - G.padL;
      const l1 = x1 + G.bandR + G.padR;
      box((l0 + l1) / 2, top, top + GROUP_LABEL_H, -em, GROUP_LABEL_Z, l1 - l0);
      for (const [a0, a1] of [[l0, x0 - G.bandL], [x1 + G.bandR, l1]]) {
        if (a1 - a0 > 0.05) box((a0 + a1) / 2, top - GROUP_LABEL_STOP, top + 0.01, -em, GROUP_LABEL_Z - 0.02, a1 - a0);
      }
    }
    return G;
  }

  /**
   * A round-arched group's ARCADE (GROUP_ROUND 'arcade'), its lights already
   * laid: the label ring over each light and each blind arch (every other one
   * a few millimetres back, so two rings whose feet cross never lay a face in
   * one plane); the label run on at the springing between two rings that do
   * not meet, a foot springing higher carried down to it; a stop hanging
   * under each end; a column under each junction (a base, a shaft, a cushion
   * capital and its abacus); and ONE sill course under the whole group, with
   * a raised block under a window whose sill stands higher.
   */
  private arcade(P: Placer, G: GroupPiece): void {
    const { ax, az, sc, src, at, box, em } = P;
    const { sill, arcs, columns } = G;
    const ringZ = (k: number) => HOOD_DEPTH - (k % 2) * 0.006;
    arcs.forEach((a, k) => {
      const [x, y, z] = at(a.x, a.spring, -em);
      src('hoodR').put(ax, az, P.nx, P.nz, a.span, a.span, ringZ(k) + em, x, y, z, sc);
    });
    const runZ = HOOD_DEPTH - 0.012;
    for (let k = 0; k + 1 < arcs.length; k++) {
      const a = arcs[k];
      const b = arcs[k + 1];
      const lo = Math.min(a.spring, b.spring);
      const h = Math.min(a.band, b.band);
      const r0 = a.x + a.span / 2 + a.band;
      const l1 = b.x - b.span / 2 - b.band;
      if (l1 - r0 > 0.005) box((r0 + l1) / 2, lo, lo + h, -em, runZ, l1 - r0);
      // a foot springing higher, carried down to the run
      if (a.spring > lo + 0.01) box(a.x + a.span / 2 + a.band / 2, lo + 0.005, a.spring + 0.005, -em, runZ - 0.004, a.band);
      if (b.spring > lo + 0.01) box(b.x - b.span / 2 - b.band / 2, lo + 0.005, b.spring + 0.005, -em, runZ - 0.004, b.band);
    }
    // the stops, hanging under the label's two ends
    const f = arcs[0];
    const l = arcs[arcs.length - 1];
    box(f.x - f.span / 2 - f.band / 2, f.spring - ARCADE_STOP, f.spring + 0.005, -em, runZ - 0.004, f.band);
    box(l.x + l.span / 2 + l.band / 2, l.spring - ARCADE_STOP, l.spring + 0.005, -em, runZ - 0.004, l.band);
    // the columns (sunk into the sill and the capital by different depths)
    for (const c of columns) {
      const capB = c.capTop - ARCADE_CAP_H;
      box(c.x, sill - 0.02, sill + ARCADE_BASE_H, -em, ARCADE_COL_Z + 0.03, c.w * 1.5);
      box(c.x, sill - 0.01, capB + 0.01, -em, ARCADE_COL_Z, c.w);
      // the cushion: a block that swells from the shaft, and its abacus
      box(c.x, capB, capB + ARCADE_CAP_H * 0.6, -em, ARCADE_COL_Z + 0.025, c.w * 1.45);
      box(c.x, capB + ARCADE_CAP_H * 0.6 - 0.005, c.capTop, -em, ARCADE_COL_Z + 0.045, c.w * 1.85);
    }
    // ONE sill course under the whole group, and a raised block under a
    // window whose sill stands higher
    for (const m of G.members) {
      if (m.L.win.sill < sill + 0.02) continue;
      const w = Math.max(...m.L.lights.map((q) => Math.abs(q.x) + q.w * (0.5 + BAND))) * 2 + 0.04;
      box(m.along, sill - 0.01, m.L.win.sill, -em, WINDOW_DEPTH + 0.04, w);
    }
    box((G.outer0 + G.outer1) / 2, sill - SILL_H, sill, -em, ARCADE_SILL_OUT, G.outer1 - G.outer0);
  }

  /**
   * THE EMBRASURE of a window in a real wall (the storey views): what fills
   * the wall's rectangular opening round the lights, through the wall's whole
   * `depth` inward from its outward face — the piers between the lights, the
   * head over each arched light (buildSpandrel, the light's own arch) and the
   * filling over it up to `top` (the opening's top over the floor). Each
   * light is reduced by `lip` a side, so no face of it lies in the plane of
   * the dressed reveal the outside set lays on the face. (px, pz), (nx, nz)
   * and floorY as `add`; in dressed stone.
   */
  addEmbrasure(
    px: number, pz: number, nx: number, nz: number, floorY: number, L: WindowLayout,
    depth: number, top: number, lip: number, stone: readonly [number, number, number], owner = -1,
  ): void {
    const ax = nz;
    const az = -nx;
    const sc: number[] = [stone[0], stone[1], stone[2], 1];
    const at = (a: number, y: number, o: number): [number, number, number] => [px + ax * a + nx * o, floorY + y, pz + az * a + nz * o];
    const slab = (a0: number, a1: number, y0: number, y1: number) => {
      if (a1 - a0 < 0.005 || y1 - y0 < 0.005) return;
      const [x, y, z] = at((a0 + a1) / 2, (y0 + y1) / 2, -depth / 2);
      this.get('slab').put(ax, az, nx, nz, a1 - a0, y1 - y0, depth, x, y, z, sc, owner);
    };
    const sill = L.win.sill - 0.01;
    const ls = L.lights;
    for (let i = 0; i < ls.length; i++) {
      const l = ls[i];
      const w = l.w - 2 * lip;
      let lt = l.crown;
      if (l.head !== 'flat' && w > 0.02) {
        // the light's own arch, scaled uniformly from its springing, through
        // the wall (the spandrel's z 0..1 runs from the inner face out)
        const round = l.head === 'round';
        const rise = RISE[l.head];
        const [x, y, z] = at(l.x, l.spring, -depth);
        this.get(round ? 'spanR' : 'spanP').put(ax, az, nx, nz, w, w, depth, x, y, z, sc, owner);
        lt = l.spring + rise * w;
      }
      slab(l.x - w / 2, l.x + w / 2, lt, top);
      if (i + 1 < ls.length) {
        const b = ls[i + 1];
        slab(l.x + w / 2, b.x - (b.w - 2 * lip) / 2, sill, top);
      }
    }
  }

  /** Upload every source's instances; disable the empty ones. */
  commit(): void {
    for (const s of this.src.values()) s.commit();
  }

  /** Re-upload with only the windows `shown` passes (by the `owner` each was
   *  added with; untagged pieces always show) — a storey view's cutaway. */
  show(shown: (owner: number) => boolean): void {
    this.shown = shown;
    for (const s of this.src.values()) s.commit((o) => o < 0 || shown(o));
  }

  /** The last `show` filter, which a relight re-uploads through. */
  private shown: ((owner: number) => boolean) | null = null;

  /**
   * RE-LIGHT the windows added with a `lightRule` (WindowDress): `litOf`
   * answers each rule (asked once per rule per call), and every pane whose
   * answer differs from its glass's lit bit (glassAlpha: 1 + glazing + 8 x
   * lit) is rewritten and its source re-uploaded, through the last `show`
   * filter. A handful of writes when the clock passes a boundary, nothing
   * otherwise. Returns the number of panes changed.
   */
  relight(litOf: (rule: number) => boolean): number {
    const memo = new Map<number, boolean>();
    let changed = 0;
    for (const [k, s] of this.src) {
      if (!GLASS_KEYS.has(k)) continue;
      let dirty = false;
      for (let i = 0; i < s.rule.length; i++) {
        const r = s.rule[i];
        if (r < 0) continue;
        let want = memo.get(r);
        if (want === undefined) {
          want = litOf(r);
          memo.set(r, want);
        }
        const a = s.cols[i * 4 + 3];
        if ((a >= 8.5) === want) continue;
        s.cols[i * 4 + 3] = a + (want ? 8 : -8);
        dirty = true;
        changed++;
      }
      if (dirty) {
        const shown = this.shown;
        s.commit(shown ? (o) => o < 0 || shown(o) : undefined);
      }
    }
    return changed;
  }
}
