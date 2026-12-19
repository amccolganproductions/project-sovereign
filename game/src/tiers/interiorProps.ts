import {
  Color3,
  DynamicTexture,
  type Light,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  SceneLoader,
  StandardMaterial,
  Texture,
  Vector3,
  VertexBuffer,
  VertexData,
} from '@babylonjs/core';
import '@babylonjs/loaders/glTF';
import { HOUSE_AMBIENT } from '../render/palette';
import { FlameField, type FlameKind, type FlameShow, type FlameSource } from '../render/flames';
import { paintArmsToCanvas } from '../render/heraldryCanvas';
import { selfHealMips } from '../render/textureHeal';
import type { ArmsSpec } from '../ui/heraldry/index';
import {
  PAVILION,
  RIDGE,
  campMaterial,
  pavilionCanvas,
  pavilionPennant,
  ridgeTentCanvas,
  type CampMaterialKind,
  type PropGeo,
} from '../render/campProps';
import { WILD_NAME_MAP, WILD_SPECS, WILD_WINTER } from '../render/wildProps';
import { TOWN_BANNER_CHARGE, TOWN_COLOUR_PAIRS, townColourIndex } from '../render/townEmblems';

/**
 * Recognizable low-poly furnishings for the interior tier, assembled from
 * vertex-coloured primitives and thin-instanced per type — a handful of
 * draw calls per building no matter how furnished. Every AssetPoint name
 * poi_generator can spawn maps to a model here (regex table at the bottom).
 *
 * User-supplied 3D assets: drop GLB/glTF files in game/public/props/ and
 * list them in game/public/props/manifest.json as
 *   { "Anvil": { "file": "anvil.glb", "scale": 1.0, "y": 0 } }
 * — the named prop then uses that model instead of the procedural one.
 * Props face +Z; scale is metres-ish (a bed is ~2 long).
 */

type PartKind = 'box' | 'cyl' | 'cone' | 'pyramid' | 'sphere' | 'bowl' | 'ring';

export interface Part {
  k: PartKind;
  x: number;
  y: number;
  z: number;
  sx: number;
  sy: number;
  sz: number;
  c: string;
  ry?: number;
  rz?: number;
  /** Decoration — a guy line, a peg, a strap. Not bulk: the footprint, the
   *  body-contact heights and the cutaway's height test all skip it. */
  d?: boolean;
}

/**
 * A light the prop carries: where its flame stands (a wick's tip, a fire's
 * bed) in the prop's own frame, and what kind of flame burns there
 * (render/flames.ts). They replaced the `glows` — a glowing sphere per light,
 * the same emissive bead at noon and at midnight, lit or snuffed. Every light
 * of one placed prop is ONE source to the flame field (one lit state, one
 * pool): a candle stand's three candles are three tongues of one source.
 */
interface LightDef {
  x: number;
  y: number;
  z: number;
  kind: FlameKind;
  /** Size multiplier for the whole look. Default 1. */
  s?: number;
}

/** A ground rect in a prop's own frame: half-widths about (cx, cz).
 *  Optional `radius` marks a circular body collider (e.g. round council table)
 *  while `hw`/`hl` keep box-based prop de-clip compatible with diagonal chairs. */
export interface FootRect {
  hw: number;
  hl: number;
  cx?: number;
  cz?: number;
  radius?: number;
}

export interface PropSpec {
  parts: Part[];
  /** Where the piece blocks the walk, when that is not the union of its
   *  parts (a tree blocks with its trunk, not its crown; a ring of wall is no
   *  solid block): `null` blocks nothing. Absent: the parts decide. Read by
   *  propFootprint — the nav grid, the de-clip and the floor spiral. */
  foot?: FootRect | null;
  /** The box the camp-style cutaway's eye ray tests, when it is not the
   *  footprint (a tree's crown over its trunk). Open Country's props. */
  sight?: FootRect;
  lights?: LightDef[];
  /** Hung ON a wall, its back at local z = 0: the tier stands it on the
   *  wall's face, and its light lays a splash on the stone behind it. */
  wallMount?: boolean;
  /** A wall fitting's free-standing form, for one placed with no wall near
   *  enough to hang it on (PlaceOpts.standing) — or it would float. */
  standing?: string;
  /** Built geometry merged in with the parts — the shapes a primitive cannot
   *  make (sagging canvas: render/campProps.ts). Built once, on first use. */
  geo?: () => PropGeo[];
  /** A textured camp material instead of the shared `mat:props`. */
  mat?: CampMaterialKind;
}

// Palette (hex) — matches render/palette.ts family.
const WOOD = '#6B4B32';
const WOOD_DARK = '#3E2B1F';
const WOOD_LIGHT = '#8A6A48';
const LINEN = '#E8DCC0';
const WHITE = '#F6F0DE';
const STRAW = '#D9C489';
const IRON = '#4A4A52';
const STONE = '#9C927E';
const STONE_DARK = '#6E6554';
const GOLD = '#C9A227';
const CLOTH_RED = '#8E3B32';
const CLOTH_BLUE = '#3E5A7E';
const WATER = '#57728B';
const COPPER = '#B0703C';
const BURLAP = '#C9B085';
const HERB = '#5F7040';
const SILVER = '#9FB2BC';
const PRODUCE_GREEN = '#7A8C3F';
const PRODUCE_ORANGE = '#C77B33';
const PRODUCE_RED = '#A6392E';
// The lights' own materials.
const WAX = '#EDE3C8';
const WICK = '#2A2420';
const BRASS = '#A8873A';
const BRASS_DARK = '#7A6128';
const HORN = '#C49E5C';
const LEATHER_DARK = '#3B2A20';
const SEALING_RED = '#8A2A22';
const COAL = '#2E1C14';
const PITCH = '#3A2B1F';
const TOW = '#8C6F48';
const RED_GLASS = '#8E2A22';
const CHAIN = '#3A3A40';

const P = (
  k: PartKind,
  x: number,
  y: number,
  z: number,
  sx: number,
  sy: number,
  sz: number,
  c: string,
  ry?: number,
  rz?: number,
): Part => ({ k, x, y, z, sx, sy, sz, c, ry, rz });

/** A wood or cloth tone a shade lighter (k > 1) or darker (k < 1): the grain
 *  of one board against the next, a rail against a top. Pure, and baked into
 *  the vertex colours like any other part's — no new material. */
const tone = (hex: string, k: number): string => {
  const n = parseInt(hex.slice(1), 16);
  const ch = (v: number): string => Math.max(0, Math.min(255, Math.round(v * k))).toString(16).padStart(2, '0');
  return `#${ch((n >> 16) & 255)}${ch((n >> 8) & 255)}${ch(n & 255)}`;
};

/** Where a bedstead's corner posts stand (unscaled): the head pair at z
 *  `headZ`, the foot pair at `footZ`, both at x = +-`x`. `tall` carries all
 *  four up to a tester at that height (the lord's bed). */
interface BedPosts {
  x: number;
  headZ: number;
  footZ: number;
  tall?: number;
}
const BED_POSTS: BedPosts = { x: 0.5, headZ: -0.985, footZ: 0.95 };

/**
 * A joined bedstead (11th-13th c.): four square corner posts, the head pair
 * raised with a panelled headboard and turned finials, a lower footboard,
 * side rails carrying a linen-ticked mattress, a bolster under the pillow and
 * a coverlet in `cover` turned down under a fold of sheet.
 *
 * What a body meets is NOT decoration and is where it always was: the
 * mattress top (0.51 s, the deck) and the pillow (0.615 s, which propSurfaces
 * reads as the edge-sit seat). The pillow lies toward -Z (pose.ts relies on
 * it). The posts' feet and the side rails are bulk, so the footprint is the
 * bedstead's; everything above the rails — the post shafts, the boards, the
 * finials, the coverlet, the bolster — is `deco`, so no seat or deck height
 * moves (propSurfaces) and the coverlet is drawn over a sleeper, not under.
 */
/**
 * A bedstead's DESIGN and its CLOTHS (the design variety: see VARIETY). The
 * design changes only what is drawn above and outside the bulk — the post
 * shafts, the ends, the boards — never the post feet, the side rails, the
 * mattress or the pillow, so every design lies a sleeper at the same deck and
 * blocks the same floor.
 *  - 'joined': square posts to turned finials, a panelled headboard under a
 *    crest rail, a lower footboard (the 8ca4abad bedstead).
 *  - 'box': a boarded box bed: tall framed-and-panelled ends with a moulded
 *    cap, boarded sides down over the rails, no finials.
 *  - 'low': a low post bed: short posts with round knobs, a gallery of turned
 *    spindles at the head, an open foot with a rail only.
 * `trim` is a band of a second colour round the coverlet's foot and down its
 * sides (a bordered coverlet); `stripes` lays bands of it across instead.
 * None of the designs rises higher at the head than the joined bed's finials
 * (backend castle_windows PIECES keeps a window over a bed by that height).
 */
interface BedLook {
  style: 'joined' | 'box' | 'low';
  sheet?: string;
  trim?: string;
  stripes?: boolean;
}

const bedParts = (
  s: number,
  mattress: string,
  cover: string,
  posts: BedPosts = BED_POSTS,
  look: BedLook = { style: 'joined' },
): Part[] => {
  const t = 0.1; // post section, unscaled
  const px = posts.x * s;
  const hz = posts.headZ * s;
  const fz = posts.footZ * s;
  const T = t * s;
  const legTop = 0.36 * s;
  const innerHz = hz + T / 2;
  const innerFz = fz - T / 2;
  const midZ = (innerHz + innerFz) / 2;
  const lenZ = innerFz - innerHz;
  const headTop = posts.tall ?? 0.98 * s;
  const footTop = posts.tall ?? 0.66 * s;
  const span = 2 * px - T; // between the posts' inner faces
  const rail = WOOD_DARK;
  const parts: Part[] = [];
  // The posts: the foot of each is bulk (the footprint), the shaft above the
  // rails decoration.
  for (const sx of [-1, 1]) {
    for (const [z, top] of [[hz, headTop], [fz, footTop]] as const) {
      parts.push(P('box', sx * px, legTop / 2, z, T, legTop, T, rail));
      if (look.style === 'joined') {
        parts.push(deco(P('box', sx * px, (legTop + top) / 2, z, T * 0.9, top - legTop, T * 0.9, rail)));
        if (posts.tall === undefined) {
          parts.push(deco(P('sphere', sx * px, top + 0.04 * s, z, 0.12 * s, 0.1 * s, 0.12 * s, WOOD)));
        }
      }
    }
    // Side rail, post to post: the frame the mattress lies on.
    parts.push(P('box', sx * px, 0.255 * s, midZ, 0.08 * s, 0.15 * s, lenZ, WOOD));
  }
  // End rails, then the design's head and foot.
  parts.push(deco(P('box', 0, 0.255 * s, hz, span, 0.15 * s, 0.07 * s, WOOD)));
  parts.push(deco(P('box', 0, 0.255 * s, fz, span, 0.15 * s, 0.07 * s, WOOD)));
  if (look.style === 'joined') {
    // The headboard (a panel framed by a crest rail) and the footboard.
    parts.push(deco(P('box', 0, 0.64 * s, hz, span, 0.5 * s, 0.04 * s, tone(WOOD, 1.08))));
    parts.push(deco(P('box', 0, 0.905 * s, hz, span, 0.07 * s, 0.075 * s, rail)));
    parts.push(deco(P('box', 0, 0.47 * s, fz, span, 0.26 * s, 0.04 * s, tone(WOOD, 1.08))));
    parts.push(deco(P('box', 0, 0.615 * s, fz, span, 0.05 * s, 0.065 * s, rail)));
  } else if (look.style === 'box') {
    // Tall framed ends: stiles over the posts, a board between, two fielded
    // panels standing proud of it, a moulded cap overhanging the lot.
    const wood = tone(WOOD, 0.9);
    const panel = tone(WOOD, 1.12);
    for (const [z, top, dir] of [[hz, 1.0 * s, 1], [fz, 0.74 * s, -1]] as const) {
      for (const sx of [-1, 1]) {
        parts.push(deco(P('box', sx * px, (legTop + top) / 2, z, T * 0.95, top - legTop, T * 0.95, rail)));
      }
      const lo = 0.33 * s;
      parts.push(deco(P('box', 0, (lo + top) / 2, z, span, top - lo, 0.05 * s, wood)));
      const ph = top - lo - 0.14 * s;
      for (const sx of [-1, 1]) {
        parts.push(deco(P('box', sx * span * 0.245, (lo + top) / 2, z + dir * 0.03 * s, span * 0.4, ph, 0.012 * s, panel)));
      }
      parts.push(deco(P('box', 0, top + 0.02 * s, z, 2 * px + 0.04 * s, 0.05 * s, T + 0.05 * s, rail)));
    }
    // Boarded sides over the rails, under the mattress's top.
    for (const sx of [-1, 1]) {
      parts.push(deco(P('box', sx * (px + 0.02 * s), 0.27 * s, midZ, 0.03 * s, 0.2 * s, lenZ, wood)));
    }
  } else {
    // The low post bed: short head posts and shorter foot posts, each topped
    // with a knob; a gallery of turned spindles between two rails at the head.
    const headT = 0.8 * s;
    const footT = 0.55 * s;
    const wood = tone(WOOD_LIGHT, 0.92);
    for (const sx of [-1, 1]) {
      for (const [z, top] of [[hz, headT], [fz, footT]] as const) {
        parts.push(deco(P('cyl', sx * px, (legTop + top) / 2, z, T * 0.85, top - legTop, T * 0.85, wood)));
        parts.push(deco(P('sphere', sx * px, top + 0.045 * s, z, 0.13 * s, 0.11 * s, 0.13 * s, rail)));
      }
    }
    parts.push(deco(P('box', 0, 0.74 * s, hz, span, 0.06 * s, 0.07 * s, rail)));
    parts.push(deco(P('box', 0, 0.46 * s, hz, span, 0.05 * s, 0.06 * s, wood)));
    for (let i = 0; i < 5; i++) {
      const x = -span / 2 + (span * (i + 1)) / 6;
      parts.push(deco(P('cyl', x, 0.6 * s, hz, 0.04 * s, 0.25 * s, 0.04 * s, wood)));
    }
    parts.push(deco(P('box', 0, 0.5 * s, fz, span, 0.06 * s, 0.06 * s, rail)));
  }
  // The mattress: its top is the sleeping deck (0.51 s).
  parts.push(P('box', 0, 0.42 * s, midZ, 1.0 * s, 0.18 * s, lenZ - 0.01 * s, mattress));
  // The pillow toward -Z, propped on a bolster across the head.
  parts.push(P('box', 0, 0.55 * s, -0.68 * s, 0.72 * s, 0.13 * s, 0.42 * s, WHITE));
  parts.push(deco(P('cyl', 0, 0.565 * s, innerHz + 0.09 * s, 0.17 * s, span - 0.04 * s, 0.17 * s, LINEN, 0, Math.PI / 2)));
  // The coverlet over the lower body, falling over both sides, and the
  // sheet turned back over its head edge.
  const cz0 = -0.27 * s;
  const cz1 = innerFz - 0.01 * s;
  const cLen = cz1 - cz0;
  const cMid = (cz0 + cz1) / 2;
  parts.push(deco(P('box', 0, 0.525 * s, cMid, 1.04 * s, 0.03 * s, cLen, cover)));
  for (const sx of [-1, 1]) {
    parts.push(deco(P('box', sx * 0.52 * s, 0.44 * s, cMid, 0.025 * s, 0.19 * s, cLen, cover)));
  }
  parts.push(deco(P('box', 0, 0.545 * s, cz0 + 0.07 * s, 1.06 * s, 0.03 * s, 0.15 * s, look.sheet ?? WHITE)));
  // A second colour on the coverlet: bands across it (stripes), or a border
  // round its foot and down both falls (trim). Each a few mm proud of the
  // cloth it lies on, so no face of it is shared with the coverlet's.
  if (look.trim) {
    const c = look.trim;
    if (look.stripes) {
      for (const f of [0.2, 0.45, 0.7]) {
        const z = cz0 + 0.15 * s + (cLen - 0.15 * s) * f;
        parts.push(deco(P('box', 0, 0.525 * s, z, 1.045 * s, 0.034 * s, 0.09 * s, c)));
        for (const sx of [-1, 1]) {
          parts.push(deco(P('box', sx * 0.52 * s, 0.44 * s, z, 0.029 * s, 0.186 * s, 0.09 * s, c)));
        }
      }
    } else {
      parts.push(deco(P('box', 0, 0.525 * s, cz1 - 0.07 * s, 1.045 * s, 0.034 * s, 0.06 * s, c)));
      for (const sx of [-1, 1]) {
        parts.push(deco(P('box', sx * 0.52 * s, 0.375 * s, cMid, 0.029 * s, 0.035 * s, cLen + 0.004 * s, c)));
      }
    }
  }
  return parts;
};

/**
 * A trestle table: a board of three planks (a shade apart, a finger's gap
 * between) laid over two T-trestles — an upright on a sole, a bearer under
 * the board, two braces — tied by a stretcher wedged through both uprights.
 *
 * The board's top stays at 0.765 (TABLE_TOP_Y: the dressing and the map
 * overlays stand on it) and the planks are bulk, so the footprint and the
 * work surface are the board's as before. The bearers, braces, stretcher and
 * wedges are `deco`.
 */
/** The board every table design shares: three planks, top at 0.765. Bulk —
 *  the footprint and the work surface are read off it alone. */
const tableBoard = (w: number, l: number, top: string): Part[] => {
  const pw = l / 3;
  // Not a ramp: dark-to-light across the board reads as a bevel, or steps.
  const tones = [tone(top, 1.03), tone(top, 0.95), top];
  return [0, 1, 2].map((i) => P('box', 0, 0.72, -l / 2 + pw * (i + 0.5), w, 0.09, pw - 0.008, tones[i]));
};

/**
 * A joined table: the same board on turned legs (a knop on each) inset from
 * its corners — a middle pair under a long board — framed by aprons under the
 * board and stretchers low between the legs. The legs are bulk and stand
 * inside the board, so the footprint is the board's.
 */
const joinedTableParts = (w: number, l: number, top: string): Part[] => {
  const parts = tableBoard(w, l, top);
  const lx = w / 2 - 0.1;
  const lz = l / 2 - 0.1;
  const xs = w > 2 ? [-lx, 0, lx] : [-lx, lx];
  for (const x of xs) {
    for (const sz of [-1, 1]) {
      parts.push(P('cyl', x, 0.3375, sz * lz, 0.08, 0.675, 0.08, WOOD_DARK));
      parts.push(deco(P('sphere', x, 0.36, sz * lz, 0.12, 0.1, 0.12, WOOD_DARK)));
      parts.push(deco(P('box', x, 0.66, sz * lz, 0.09, 0.03, 0.09, WOOD_DARK)));
    }
    // The end apron and stretcher across each pair.
    parts.push(deco(P('box', x, 0.62, 0, 0.03, 0.08, 2 * lz - 0.08, tone(WOOD, 0.85))));
    parts.push(deco(P('box', x, 0.1, 0, 0.045, 0.05, 2 * lz - 0.08, WOOD_DARK)));
  }
  for (const sz of [-1, 1]) {
    parts.push(deco(P('box', 0, 0.62, sz * lz, 2 * lx - 0.08, 0.08, 0.03, tone(WOOD, 0.85))));
  }
  // One long stretcher down the middle, low.
  parts.push(deco(P('box', 0, 0.1, 0, 2 * lx - 0.06, 0.05, 0.045, WOOD_DARK)));
  return parts;
};

/**
 * A plank table on X-frames: at each end two boards crossed like a saltire
 * under a bearer, the crossings pinned, the frames tied by a stretcher. The
 * crossed boards are bulk, inside the board's ends; the bearers, stretcher
 * and pins are `deco`.
 */
const xTableParts = (w: number, l: number, top: string): Part[] => {
  const parts = tableBoard(w, l, top);
  const tx = w / 2 - (w > 2 ? 0.3 : 0.2);
  const foot = l / 2 - 0.12;
  for (const sx of [-1, 1]) {
    const x = sx * tx;
    parts.push(seg('box', [x, 0.03, -foot], [x, 0.66, foot], 0.06, WOOD_DARK));
    parts.push(seg('box', [x + sx * 0.025, 0.03, foot], [x + sx * 0.025, 0.66, -foot], 0.06, WOOD_DARK));
    parts.push(deco(P('box', x, 0.65, 0, 0.1, 0.05, l - 0.12, WOOD)));
    parts.push(deco(P('cyl', x + sx * 0.06, 0.345, 0, 0.05, 0.03, 0.05, WOOD_LIGHT, 0, Math.PI / 2)));
  }
  parts.push(deco(P('box', 0, 0.345, 0, 2 * tx, 0.06, 0.06, WOOD)));
  return parts;
};

/**
 * THE ROUND COUNCIL TABLE (user, 2026-11-30: "Drum towers, let the council
 * have a round table"): an oak top 2.8 m across (backend room_catalog
 * "Round Table", radius 1.4) at the long board's height, a carved border and a
 * rose at its middle, on a turned pedestal ringed by six turned legs (the
 * joined table's knops) tied to it low by stretchers; the joined board's
 * oak. A 10-sided cylinder is a decagon at this size: four, each turned a
 * quarter of a step (a hair lower each, no shared face), read round.
 */
const roundTableParts = (): Part[] => {
  const R = 1.4;
  const parts: Part[] = [0, 1, 2, 3].map((i) => P('cyl', 0, 0.72 - 0.002 * i, 0, 2 * R, 0.09, 2 * R,
    tone(WOOD, [1, 0.97, 1.02, 0.99][i]), (i * Math.PI) / 20));
  parts.push(deco(P('cyl', 0, 0.766, 0, 2 * R - 0.5, 0.004, 2 * R - 0.5, tone(WOOD, 1.1))));
  parts.push(deco(P('cyl', 0, 0.768, 0, 0.55, 0.004, 0.55, WOOD_DARK)));
  parts.push(deco(P('cyl', 0, 0.62, 0, 2 * R - 0.5, 0.1, 2 * R - 0.5, tone(WOOD, 0.85))));
  parts.push(P('cyl', 0, 0.3, 0, 0.34, 0.6, 0.34, WOOD_DARK));
  parts.push(deco(P('sphere', 0, 0.34, 0, 0.46, 0.16, 0.46, WOOD_DARK)));
  for (let i = 0; i < 6; i++) {
    const a = (i * Math.PI) / 3;
    const x = Math.cos(a) * (R - 0.42);
    const z = Math.sin(a) * (R - 0.42);
    parts.push(P('cyl', x, 0.3375, z, 0.09, 0.675, 0.09, WOOD_DARK));
    parts.push(deco(P('sphere', x, 0.36, z, 0.13, 0.1, 0.13, WOOD_DARK)));
    parts.push(deco(seg('box', [x, 0.1, z], [0, 0.1, 0], 0.05, WOOD_DARK)));
  }
  return parts;
};

const tableParts = (w: number, l: number, top: string): Part[] => {
  const parts = tableBoard(w, l, top);
  const tx = w / 2 - (w > 2 ? 0.32 : 0.22);
  const foot = l / 2 - 0.08;
  for (const sx of [-1, 1]) {
    const x = sx * tx;
    parts.push(P('box', x, 0.375, 0, 0.09, 0.59, 0.12, WOOD_DARK)); // the upright
    parts.push(P('box', x, 0.045, 0, 0.1, 0.09, l - 0.16, WOOD_DARK)); // the sole
    parts.push(deco(P('box', x, 0.65, 0, 0.09, 0.05, l - 0.14, WOOD))); // the bearer
    for (const sz of [-1, 1]) {
      parts.push(deco(seg('box', [x, 0.08, sz * foot * 0.72], [x, 0.42, sz * 0.06], 0.05, WOOD)));
    }
    // The stretcher's wedge, standing proud of the upright's outer face.
    parts.push(deco(P('box', x + sx * 0.075, 0.3, 0, 0.06, 0.1, 0.03, WOOD_LIGHT)));
  }
  parts.push(deco(P('box', 0, 0.3, 0, 2 * tx + 0.12, 0.07, 0.06, WOOD)));
  return parts;
};

// The jambs stand ON the base and stop UNDER the lintel (0.22..1.17): run
// through them, as they were, their outer faces shared the base's and the
// lintel's end planes — a flicker down both sides of every hearth (zfight
// bench, 2026-09-23). The parts' union is unchanged.
const hearthParts = (w: number): Part[] => [
  P('box', 0, 0.11, 0, w, 0.22, 1.0, STONE_DARK),
  P('box', -w / 2 + 0.16, 0.695, -0.12, 0.32, 0.95, 0.72, STONE),
  P('box', w / 2 - 0.16, 0.695, -0.12, 0.32, 0.95, 0.72, STONE),
  P('box', 0, 1.28, -0.12, w, 0.22, 0.76, STONE),
  P('box', 0, 1.85, -0.18, w * 0.7, 0.95, 0.6, STONE_DARK),
];

/** Market stall: four posts, a laden counter and a coloured tent canopy. */
const stallParts = (canopy: string, goodsA: string, goodsB: string): Part[] => [
  P('box', -0.95, 1.0, -0.6, 0.09, 2.0, 0.09, WOOD_DARK),
  P('box', 0.95, 1.0, -0.6, 0.09, 2.0, 0.09, WOOD_DARK),
  P('box', -0.95, 1.0, 0.6, 0.09, 2.0, 0.09, WOOD_DARK),
  P('box', 0.95, 1.0, 0.6, 0.09, 2.0, 0.09, WOOD_DARK),
  P('box', 0, 0.5, 0.42, 2.05, 0.12, 0.8, WOOD),
  P('box', 0, 0.24, 0.78, 2.05, 0.48, 0.07, WOOD_DARK),
  P('box', 0, 0.85, -0.55, 1.9, 0.07, 0.4, WOOD_LIGHT),
  P('pyramid', 0, 2.2, 0, 2.4, 0.55, 1.75, canopy),
  P('box', 0, 1.96, 0, 2.5, 0.07, 1.85, canopy),
  P('sphere', -0.55, 0.66, 0.4, 0.42, 0.22, 0.42, goodsA),
  P('sphere', 0.1, 0.65, 0.45, 0.36, 0.2, 0.36, goodsB),
  P('box', 0.65, 0.63, 0.4, 0.45, 0.14, 0.4, LINEN),
  P('sphere', -0.4, 0.94, -0.55, 0.3, 0.18, 0.3, goodsA),
];

/** Mark a part as decoration (see Part.d). */
const deco = (p: Part): Part => ({ ...p, d: true });

// The drying herbs' own colours (herbsParts).
const HERB_TWINE = '#A08A5C';
const HERB_STEM = '#6B6A3E';
const HERB_SAGE = '#8A9670';
const HERB_SILVER = '#B3B9A0';
const HERB_DARK = '#3F4F2E';
const HERB_MINT = '#5E7A38';
const HERB_DRIED = '#8C8550';
const LAVENDER = '#7A6894';
const TANSY = '#C9A43A';
const YARROW = '#E3DCC4';
const GARLIC = '#E9E1CE';
const GARLIC_STALK = '#C4B07A';
const ONION = '#A8692E';

/**
 * HANGING HERBS (and the wall-flat Herb Bundle, which is these on pegs): a
 * drying rod at 2.02 m with what a cottage dries on it, each tied on with
 * twine at its own length (user, P1 bench 11-01: "those herbs are maybe a bit
 * too simple" — they were three green cones).
 *
 *   a string of garlic, plaited stalks with the heads down it;
 *   bunches hung head-down, tied at the stems with a twine binding, the leaf
 *   splaying below in two or three greens: silvery sage, dark rosemary, mint,
 *   a dried olive bunch gone brown;
 *   flowers among them: lavender spikes, tansy's yellow buttons, white yarrow;
 *   a pale wormwood sprig, long and thin;
 *   a short string of onions.
 *
 * The rod and the hooks stay where the roof cords meet them (HUNG_HOOKS: x
 * +-0.55 at 2.02). Everything hangs clear of a head at 1.42 m but the one
 * bunch in the middle, which reaches 1.38 as the middle cone did, so the
 * floor it keeps clear (propFootprint) is the old one's. Nothing reaches more
 * than 0.1 m either side of the rod (the Herb Bundle stands the rod 0.14 m out).
 */
function herbsParts(): Part[] {
  const ROD = 2.02;
  const out: Part[] = [P('cyl', 0, ROD, 0, 0.06, 1.3, 0.06, WOOD_DARK, 0, Math.PI / 2)];
  /** Twine from the rod down to y, and a turn of it round the rod. */
  const tie = (x: number, z: number, y: number) => {
    out.push(deco(P('cyl', x, (ROD - 0.02 + y) / 2, z, 0.011, ROD - 0.02 - y, 0.011, HERB_TWINE)));
    out.push(deco(P('cyl', x, ROD, 0, 0.07, 0.03, 0.07, HERB_TWINE)));
  };
  /**
   * A bunch hung head-down: tied at `top`, `len` long, `w` across at its
   * fullest. `greens` are its leaf masses top to bottom; `bloom` hangs a
   * cluster of flower heads at its foot.
   */
  const bunch = (x: number, z: number, top: number, len: number, w: number, greens: string[], bloom: string | null = null) => {
    tie(x, z, top);
    out.push(deco(P('cyl', x, top - 0.015, z, w * 0.32, 0.035, w * 0.32, HERB_TWINE)));
    // the stems gathered under the binding, splaying
    out.push(P('cone', x, top - 0.08, z, w * 0.5, 0.12, w * 0.5, HERB_STEM));
    const n = greens.length;
    const body = len - 0.16;
    greens.forEach((c, i) => {
      const t = (i + 0.5) / n;
      const side = i % 2 === 0 ? 1 : -1;
      const ww = w * (0.72 + 0.28 * Math.sin(Math.PI * Math.min(1, t * 1.25)));
      out.push(P('sphere', x + side * w * 0.12, top - 0.12 - t * body, z + side * w * 0.05, ww, (body / n) * 1.7, ww * 0.7, c));
    });
    // the leaf tips, ragged at the foot
    out.push(P('cone', x - w * 0.08, top - len + 0.07, z, w * 0.45, 0.14, w * 0.4, greens[n - 1], 0, Math.PI));
    out.push(deco(P('cone', x + w * 0.16, top - len + 0.1, z + 0.02, w * 0.3, 0.12, w * 0.3, greens[0], 0.6, Math.PI - 0.35)));
    if (bloom) {
      for (const [dx, dy, dz, s] of [[0, 0, 0, 1], [-0.035, 0.04, 0.02, 0.85], [0.04, 0.03, -0.02, 0.9], [0.015, 0.075, 0.035, 0.75], [-0.02, 0.09, -0.03, 0.7]] as const) {
        out.push(deco(P('sphere', x + dx, top - len + 0.03 + dy, z + dz, 0.045 * s, 0.05 * s, 0.045 * s, bloom)));
      }
    }
  };
  /** A string of bulbs on plaited stalks, from the rod down `len`. */
  const string = (x: number, z: number, len: number, bulb: string, n: number, r: number) => {
    const bottom = ROD - 0.03 - len;
    out.push(deco(P('cyl', x, ROD, 0, 0.075, 0.04, 0.075, GARLIC_STALK)));
    out.push(P('cyl', x, (ROD - 0.02 + bottom) / 2, z, 0.028, ROD - 0.02 - bottom, 0.028, GARLIC_STALK));
    for (let i = 0; i < n; i++) {
      const y = ROD - 0.1 - ((i + 0.5) / n) * (len - 0.12);
      const a = i * 2.2;
      const ox = Math.cos(a) * r * 0.75;
      const oz = Math.sin(a) * r * 0.55;
      out.push(P('sphere', x + ox, y, z + oz, r * 2, r * 1.75, r * 2, i % 2 === 0 ? bulb : tone(bulb, 0.9)));
      // the neck up into the plait
      out.push(deco(P('cone', x + ox * 0.55, y + r * 0.95, z + oz * 0.55, r * 0.7, r * 0.8, r * 0.7, tone(bulb, 0.82))));
    }
  };
  string(-0.6, 0.01, 0.52, GARLIC, 6, 0.04);
  bunch(-0.44, -0.015, 1.95, 0.46, 0.17, [HERB_SAGE, HERB_SILVER, HERB_SAGE]);
  bunch(-0.29, 0.015, 1.9, 0.44, 0.12, [HERB_STEM, HERB_SAGE], LAVENDER);
  bunch(-0.13, -0.005, 1.96, 0.5, 0.2, [HERB_DARK, tone(HERB_DARK, 1.2), HERB_DARK]);
  bunch(0.02, 0.01, 1.86, 0.48, 0.19, [HERB_MINT, HERB, HERB_MINT, tone(HERB_MINT, 0.85)]);
  bunch(0.18, -0.015, 1.94, 0.42, 0.15, [HERB_DRIED, tone(HERB_DRIED, 0.85)], TANSY);
  bunch(0.31, 0.01, 1.97, 0.5, 0.09, [HERB_SILVER, tone(HERB_SILVER, 1.08)]);
  bunch(0.44, -0.01, 1.91, 0.45, 0.14, [HERB, HERB_SAGE], YARROW);
  string(0.6, 0.01, 0.4, ONION, 4, 0.05);
  return out;
}

/**
 * A box or cylinder laid from point `a` to point `b` — a guy line, a leaning
 * log, a rolled flap. Primitives are built along +Y and turned by roll (rz)
 * THEN yaw (ry), which carries +Y to (-sin rz cos ry, cos rz, sin rz sin ry);
 * solve that for the direction a->b.
 */
const seg = (
  k: 'box' | 'cyl',
  a: [number, number, number],
  b: [number, number, number],
  thick: number,
  c: string,
): Part => {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const dz = b[2] - a[2];
  const len = Math.hypot(dx, dy, dz) || 1e-6;
  const rz = Math.acos(Math.max(-1, Math.min(1, dy / len)));
  const ry = Math.atan2(dz, -dx);
  return P(k, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, thick, len, thick, c, ry, rz);
};

// --- the lights (render/flames.ts draws their flames) -----------------------

/** A candle standing on (x, y, z): wax and a wick. */
const candle = (x: number, y: number, z: number, h: number, d = 0.055): Part[] => [
  P('cyl', x, y + h / 2, z, d, h, d, WAX),
  deco(P('cyl', x, y + h + 0.012, z, 0.008, 0.026, 0.008, WICK)),
];
/** Where that candle's flame stands: on the wick's tip. */
const onWick = (x: number, y: number, z: number, h: number, kind: FlameKind = 'candle'): LightDef => (
  { x, y: y + h + 0.02, z, kind }
);

/** Three iron feet splayed from a boss at `y` out to radius `r`. */
const tripod = (y: number, r: number, c: string, thick = 0.035): Part[] => {
  const out: Part[] = [];
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2 + Math.PI / 2;
    out.push(seg('box', [0, y, 0], [Math.cos(a) * r, 0.015, Math.sin(a) * r], thick, c));
  }
  return out;
};

/** A floor pricket stand: tripod, stem with a knop, a bar of three candles. */
function candleStandParts(): Part[] {
  return [
    ...tripod(0.1, 0.24, IRON),
    P('cyl', 0, 0.1, 0, 0.09, 0.08, 0.09, IRON),
    P('cyl', 0, 0.8, 0, 0.045, 1.4, 0.045, IRON),
    P('sphere', 0, 0.62, 0, 0.09, 0.07, 0.09, IRON),
    P('box', 0, 1.5, 0, 0.66, 0.04, 0.04, IRON),
    P('cyl', 0, 1.565, 0, 0.03, 0.11, 0.03, IRON),
    P('cyl', -0.3, 1.535, 0, 0.11, 0.02, 0.11, IRON),
    P('cyl', 0, 1.625, 0, 0.11, 0.02, 0.11, IRON),
    P('cyl', 0.3, 1.535, 0, 0.11, 0.02, 0.11, IRON),
    ...candle(-0.3, 1.545, 0, 0.19),
    ...candle(0, 1.635, 0, 0.23),
    ...candle(0.3, 1.545, 0, 0.16),
  ];
}

/** A rich lord's candelabrum: brass, five candles on a fan of arms. */
const CANDELABRUM_SOCKETS: [number, number, number][] = [
  // x, socket height, candle length
  [-0.36, 1.44, 0.17],
  [-0.18, 1.5, 0.19],
  [0, 1.56, 0.22],
  [0.18, 1.5, 0.19],
  [0.36, 1.44, 0.17],
];
function candelabrumParts(): Part[] {
  const parts: Part[] = [
    ...tripod(0.14, 0.28, BRASS_DARK, 0.04),
    P('cyl', 0, 0.12, 0, 0.14, 0.1, 0.14, BRASS_DARK),
    P('cyl', 0, 0.73, 0, 0.055, 1.22, 0.055, BRASS),
    P('sphere', 0, 0.5, 0, 0.11, 0.09, 0.11, BRASS),
    P('sphere', 0, 1.04, 0, 0.1, 0.08, 0.1, BRASS),
    P('cyl', 0, 1.34, 0, 0.12, 0.05, 0.12, BRASS),
  ];
  for (const [x, y, h] of CANDELABRUM_SOCKETS) {
    if (x !== 0) {
      // Out from the hub, then up to the socket: an elbowed arm.
      parts.push(seg('cyl', [x * 0.15, 1.34, 0], [x, y - 0.12, 0], 0.028, BRASS));
      parts.push(seg('cyl', [x, y - 0.13, 0], [x, y - 0.01, 0], 0.028, BRASS));
    } else {
      parts.push(P('cyl', 0, (1.34 + y) / 2, 0, 0.035, y - 1.34, 0.035, BRASS));
    }
    parts.push(P('cyl', x, y - 0.005, 0, 0.1, 0.022, 0.1, BRASS));
    parts.push(...candle(x, y, 0, h, 0.05));
  }
  return parts;
}

/** Hung from a wall: a back plate on the face (local z 0) and an arm out to
 *  `reach`, braced from below — what a hanging lamp and a lantern hang from. */
const wallArm = (y: number, reach: number): Part[] => [
  P('box', 0, y - 0.08, 0.0125, 0.1, 0.28, 0.025, IRON),
  seg('box', [0, y, 0.02], [0, y, reach + 0.03], 0.03, IRON),
  seg('box', [0, y - 0.2, 0.02], [0, y - 0.005, reach * 0.62], 0.02, IRON),
  deco(P('sphere', 0, y - 0.02, reach, 0.035, 0.035, 0.035, IRON)),
];

/** A lamp on three chains from a wall arm: a brass bowl, a finial under it.
 *  `glass`: a sanctuary lamp's red cup, burning inside the bowl. */
function hangingLampParts(glass: boolean): Part[] {
  const reach = 0.46;
  const rimY = 1.97;
  const parts: Part[] = [...wallArm(2.42, reach)];
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2;
    parts.push(deco(seg('box', [0, 2.39, reach], [Math.cos(a) * 0.1, rimY, reach + Math.sin(a) * 0.1], 0.01, CHAIN)));
  }
  parts.push(
    P('bowl', 0, rimY - 0.05, reach, 0.23, 0.1, 0.23, BRASS),
    P('cone', 0, rimY - 0.13, reach, 0.06, 0.08, 0.06, BRASS, 0, Math.PI),
  );
  if (glass) parts.push(P('cyl', 0, rimY + 0.02, reach, 0.1, 0.11, 0.1, RED_GLASS));
  return parts;
}

/** A horn lantern's body centred at height `y`, `z` out: roof, frame, four
 *  horn panes, and the short chain it hangs by from `hookY`. */
function lanternBody(y: number, z: number, hookY: number): Part[] {
  const parts: Part[] = [
    deco(seg('box', [0, hookY, z], [0, y + 0.24, z], 0.012, CHAIN)),
    P('pyramid', 0, y + 0.19, z, 0.2, 0.11, 0.2, IRON, Math.PI / 4),
    P('box', 0, y + 0.135, z, 0.2, 0.02, 0.2, IRON),
    P('box', 0, y - 0.135, z, 0.21, 0.03, 0.21, IRON),
  ];
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      parts.push(P('box', sx * 0.088, y, z + sz * 0.088, 0.022, 0.25, 0.022, IRON));
    }
    // horn on two faces each pass: front/back, then the sides
    parts.push(P('box', 0, y, z + sx * 0.084, 0.155, 0.24, 0.008, HORN));
    parts.push(P('box', sx * 0.084, y, z, 0.008, 0.24, 0.155, HORN));
  }
  return parts;
}

/** A horn lantern hung from a wall arm. */
const LANTERN_AT = { y: 1.71, z: 0.34 };
function lanternParts(): Part[] {
  return [...wallArm(2.1, LANTERN_AT.z), ...lanternBody(LANTERN_AT.y, LANTERN_AT.z, 2.08)];
}

/** The same lantern with no wall to hang on: from the crook of an iron
 *  standard on three feet (a lantern stood by a door, a stall, a gate). */
const LANTERN_POST_AT = { y: 1.5, z: 0.26 };
function lanternPostParts(): Part[] {
  const { y, z } = LANTERN_POST_AT;
  return [
    ...tripod(0.1, 0.26, IRON, 0.035),
    P('cyl', 0, 0.1, 0, 0.09, 0.08, 0.09, IRON),
    P('cyl', 0, 0.99, 0, 0.045, 1.78, 0.045, IRON),
    seg('box', [0, 1.86, 0], [0, 1.86, z + 0.03], 0.03, IRON),
    deco(P('sphere', 0, 1.88, 0, 0.06, 0.06, 0.06, IRON)),
    ...lanternBody(y, z, 1.85),
  ];
}

/** An iron basket of burning coals on a pole: a cresset. */
function cressetParts(): Part[] {
  const parts: Part[] = [
    ...tripod(0.12, 0.3, IRON, 0.04),
    P('cyl', 0, 0.12, 0, 0.1, 0.08, 0.1, IRON),
    P('cyl', 0, 0.87, 0, 0.05, 1.5, 0.05, IRON),
    P('ring', 0, 1.63, 0, 0.22, 0.2, 0.22, IRON),
    P('ring', 0, 1.87, 0, 0.36, 0.22, 0.36, IRON),
    P('sphere', 0, 1.72, 0, 0.27, 0.12, 0.27, COAL),
  ];
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2;
    parts.push(seg('box', [Math.cos(a) * 0.1, 1.61, Math.sin(a) * 0.1], [Math.cos(a) * 0.18, 1.89, Math.sin(a) * 0.18], 0.018, IRON));
  }
  return parts;
}

/** A brazier: a shallow iron bowl with a heaped coal bed, on three legs. */
function brazierParts(): Part[] {
  const parts: Part[] = [
    P('bowl', 0, 0.72, 0, 0.7, 0.22, 0.7, IRON),
    P('ring', 0, 0.83, 0, 0.7, 0.3, 0.7, IRON),
    P('sphere', 0, 0.81, 0, 0.6, 0.12, 0.6, COAL),
  ];
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2 + Math.PI / 2;
    const c = Math.cos(a);
    const n = Math.sin(a);
    parts.push(seg('box', [c * 0.17, 0.66, n * 0.17], [c * 0.3, 0.02, n * 0.3], 0.045, IRON));
    parts.push(deco(P('sphere', c * 0.3, 0.025, n * 0.3, 0.07, 0.05, 0.07, IRON)));
  }
  return parts;
}

// --- the roadside camp (see render/campProps.ts for the canvas) -------------
const ROPE = '#A8966E';
const PEG = '#6B5236';
const TENT_POLE = '#5A4331';
const CANVAS_ROLL = '#B3A27B';
const BARK = '#4E3C2B';
const HEWN = '#9A7D57';
const END_GRAIN = '#B89A6E';
const BLANKET = '#7A3E2C';
const BLANKET_BAND = '#4A281E';
const CLOAK_ROLL = '#6C6450';
const ASH = '#2A2420';

/** A tent stake, a hand's breadth proud of the ground. */
const peg = (x: number, z: number): Part => deco(P('box', x, 0.06, z, 0.04, 0.14, 0.04, PEG));

/** The ridge tent's wood and rope; its canvas is ridgeTentCanvas(). */
function ridgeTentParts(): Part[] {
  const { W, L, H } = RIDGE;
  const fz = L / 2 + 0.04;
  const top = H + 0.12;
  const parts: Part[] = [
    P('box', 0, top / 2, fz, 0.07, top, 0.07, TENT_POLE),
    P('box', 0, top / 2, -fz, 0.07, top, 0.07, TENT_POLE),
    // The ridge pole runs just under the canvas and shows at either end.
    P('box', 0, H - 0.035, 0, 0.06, 0.06, L + 0.3, TENT_POLE),
    deco(P('sphere', 0, top + 0.03, fz, 0.09, 0.09, 0.09, TENT_POLE)),
    deco(P('sphere', 0, top + 0.03, -fz, 0.09, 0.09, 0.09, TENT_POLE)),
    // What is laid inside, seen through the door.
    P('box', 0, 0.012, 0, W * 0.84, 0.02, L * 0.94, '#4F4431'),
    // The door's right-hand flap, rolled back and tied along the front edge.
    deco(seg('cyl', [0.12, H - 0.26, L / 2 + 0.035], [W / 2 - 0.1, 0.14, L / 2 + 0.035], 0.1, CANVAS_ROLL)),
  ];
  // Guy lines: a V off each pole top, and one off the middle of each side.
  for (const zs of [1, -1]) {
    for (const xs of [1, -1]) {
      const px = xs * 0.8;
      const pz = zs * (L / 2 + 1.25);
      parts.push(deco(seg('box', [0, top - 0.04, zs * fz], [px, 0.05, pz], 0.016, ROPE)));
      parts.push(peg(px, pz));
    }
  }
  for (const xs of [1, -1]) {
    parts.push(deco(seg('box', [xs * 0.56, 0.68, 0], [xs * 1.85, 0.05, 0], 0.016, ROPE)));
    parts.push(peg(xs * 1.85, 0));
    // The hem is pegged at the corners and halfway along.
    for (const z of [-L / 2 + 0.08, 0, L / 2 - 0.08]) parts.push(peg(xs * (W / 2 + 0.06), z));
  }
  return parts;
}

/** The pavilion's pole, finial, door rolls, rug and lines. */
function pavilionParts(): Part[] {
  const { N, R, Rbase, eave, apex, over } = PAVILION;
  const on = (r: number, phi: number, y: number): [number, number, number] => [
    r * Math.sin(phi),
    y,
    r * Math.cos(phi),
  ];
  const half = Math.PI / N;
  const parts: Part[] = [
    P('cyl', 0, (apex + 0.3) / 2, 0, 0.1, apex + 0.3, 0.1, TENT_POLE),
    deco(P('sphere', 0, apex + 0.34, 0, 0.16, 0.16, 0.16, GOLD)),
    P('cyl', 0, 0.011, 0, 3.3, 0.02, 3.3, '#2E1715'),
    deco(seg('cyl', on(R, half, eave - 0.08), on(Rbase, half * 1.15, 0.12), 0.11, CANVAS_ROLL)),
    deco(seg('cyl', on(R, -half, eave - 0.08), on(Rbase, -half * 1.15, 0.12), 0.11, CANVAS_ROLL)),
  ];
  for (let k = 1; k < N; k += 2) {
    const phi = (k * 2 * Math.PI) / N;
    const pegAt = on(3.25, phi, 0.05);
    parts.push(deco(seg('box', on(R + over, phi, eave + 0.03), pegAt, 0.016, ROPE)));
    parts.push(peg(pegAt[0], pegAt[2]));
  }
  return parts;
}

/** A campfire: scorched ground, a ring of stones, a star of logs under a
 *  little teepee, and a bed of coals; the fire itself is its light. */
function campfireParts(): Part[] {
  const parts: Part[] = [
    P('cyl', 0, 0.012, 0, 1.3, 0.02, 1.3, '#352E27'),
    P('cyl', 0, 0.025, 0, 0.82, 0.03, 0.82, ASH),
  ];
  const stones = [STONE, STONE_DARK, '#857B69'];
  for (let i = 0; i < 11; i++) {
    const a = (i / 11) * Math.PI * 2 + 0.2;
    const r = 0.6 + (i % 3) * 0.025;
    const s = 0.2 + ((i * 7) % 5) * 0.02;
    parts.push(P('sphere', Math.cos(a) * r, 0.07, Math.sin(a) * r, s * 1.15, 0.15 + (i % 2) * 0.03, s, stones[i % 3], -a));
  }
  // The star: five logs pushed in to the fire, inner ends burning.
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 + 0.5;
    const cx = Math.cos(a);
    const cz = Math.sin(a);
    parts.push(seg('cyl', [cx * 0.62, 0.07, cz * 0.62], [cx * 0.12, 0.15, cz * 0.12], 0.11, BARK));
    parts.push(deco(seg('cyl', [cx * 0.24, 0.13, cz * 0.24], [cx * 0.1, 0.155, cz * 0.1], 0.115, '#1C1612')));
  }
  // The teepee over them: three split sticks leaning together.
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2 + 1.1;
    parts.push(seg('cyl', [Math.cos(a) * 0.3, 0.08, Math.sin(a) * 0.3], [Math.cos(a) * 0.04, 0.6, Math.sin(a) * 0.04], 0.065, WOOD_DARK));
  }
  // The coals at its heart. The tongues of fire that stood here as three
  // static cones are the flame field's now (render/flames.ts): they move.
  parts.push(P('sphere', 0, 0.13, 0, 0.44, 0.12, 0.44, COAL));
  return parts;
}

// --- the design variety (VARIETY, below SPECS) ------------------------------
// Each design keeps its family's BULK where it was — the seat board, the
// board top, the legs inside them — and changes what is drawn around it, so
// propSurfaces and propFootprint read the same for every design.

/** A turned rod laid along X (a chair's back rail, a stretcher). */
const rodX = (x: number, y: number, z: number, len: number, d: number, c: string): Part =>
  P('cyl', x, y, z, d, len, d, c, 0, Math.PI / 2);
/** A turned rod laid along Z (an arm rail, a side stretcher). */
const rodZ = (x: number, y: number, z: number, len: number, d: number, c: string): Part =>
  P('cyl', x, y, z, d, len, d, c, Math.PI / 2, Math.PI / 2);

/** The pen on a writing desk: an inkhorn with a quill stood in it, a stick
 *  of sealing wax beside. All `deco` — a desk's work surface is its board. */
function deskPenParts(x: number, z: number): Part[] {
  return [
    deco(P('cyl', x, 0.81, z, 0.06, 0.08, 0.06, HORN)),
    deco(P('box', x + 0.02, 0.89, z, 0.012, 0.17, 0.01, WHITE, 0, -0.32)),
    deco(P('box', x - 0.12, 0.775, z + 0.05, 0.1, 0.018, 0.018, SEALING_RED, 0.5)),
  ];
}

/** A writing desk's BULK, the same for every design (VARIETY): the board
 *  (top 0.765 — propSurfaces' workY), four legs inside it, the back board. */
function deskBulk(legs: string): Part[] {
  const parts: Part[] = [P('box', 0, 0.72, 0, 1.25, 0.09, 0.75, WOOD)];
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    parts.push(P('cyl', sx * 0.55, 0.34, sz * 0.27, 0.075, 0.68, 0.075, legs));
  }
  parts.push(P('box', 0, 1.05, -0.32, 1.25, 0.58, 0.1, WOOD_DARK));
  return parts;
}

/** A clerk's desk: square-cut legs and stretchers, and over the back board
 *  a nest of pigeonholes with rolled papers in them; a candlestick to write
 *  by. The bulk is deskBulk's. */
function clerkDeskParts(): Part[] {
  const wood = tone(WOOD, 0.92);
  const dark = tone(WOOD_DARK, 1.05);
  const parts = deskBulk(dark);
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    parts.push(deco(P('box', sx * 0.55, 0.34, sz * 0.27, 0.085, 0.68, 0.085, dark))); // the square-cut leg over the turned one
  }
  parts.push(deco(P('box', 0, 0.13, 0.27, 1.06, 0.05, 0.05, dark)));
  parts.push(deco(P('box', 0, 0.13, -0.27, 1.06, 0.05, 0.05, dark)));
  parts.push(deco(P('box', 0, 0.635, 0.36, 1.18, 0.08, 0.03, wood))); // the front apron
  // The pigeonholes: a frame of two rows of five, a roll of paper in some.
  parts.push(deco(P('box', 0, 1.1, -0.255, 1.18, 0.02, 0.06, wood)));
  parts.push(deco(P('box', 0, 0.94, -0.255, 1.18, 0.02, 0.06, wood)));
  for (let i = 0; i <= 5; i++) {
    parts.push(deco(P('box', -0.575 + i * 0.23, 1.02, -0.255, 0.02, 0.18, 0.06, wood)));
  }
  for (const [i, row] of [[0, 0], [2, 0], [3, 1], [4, 0], [1, 1]] as [number, number][]) {
    parts.push(deco(P('cyl', -0.46 + i * 0.23, 0.99 + row * 0.08, -0.24, 0.035, 0.12, 0.035, WHITE, 0, Math.PI / 2)));
  }
  // A candlestick at the left of the board.
  parts.push(deco(P('cyl', -0.48, 0.79, -0.08, 0.09, 0.03, 0.09, BRASS)));
  parts.push(deco(P('cyl', -0.48, 0.86, -0.08, 0.025, 0.12, 0.025, BRASS_DARK)));
  parts.push(deco(P('cyl', -0.48, 0.97, -0.08, 0.035, 0.12, 0.035, WAX)));
  parts.push(deco(P('box', 0.05, 0.769, 0.06, 0.62, 0.008, 0.42, tone(LEATHER_DARK, 1.15))));
  parts.push(...deskPenParts(0.42, -0.1));
  return parts;
}

/** A chest desk: the board on a closed cupboard of panels with an iron
 *  lock plate, the back board carrying a book stood open on a small stand.
 *  The bulk is deskBulk's (its legs stand inside the panels). */
function chestDeskParts(): Part[] {
  const wood = tone(WOOD, 1.08);
  const dark = tone(WOOD_DARK, 1.15);
  const parts = deskBulk(dark);
  parts.push(deco(P('box', -0.55, 0.34, 0, 0.12, 0.68, 0.66, wood))); // the side panels
  parts.push(deco(P('box', 0.55, 0.34, 0, 0.12, 0.68, 0.66, wood)));
  parts.push(deco(P('box', 0, 0.34, 0.31, 0.98, 0.6, 0.04, tone(wood, 0.9)))); // the front
  parts.push(deco(P('box', 0, 0.34, 0.33, 0.62, 0.42, 0.012, tone(wood, 1.12)))); // its fielded panel
  parts.push(deco(P('box', 0, 0.48, 0.34, 0.08, 0.1, 0.012, IRON))); // the lock plate
  parts.push(deco(P('box', 0, 0.04, 0, 1.24, 0.08, 0.74, dark))); // the plinth
  // A book stood open against the back board on a small stand.
  parts.push(deco(P('box', 0.22, 0.86, -0.22, 0.36, 0.2, 0.03, dark, 0, 0)));
  parts.push(deco(P('box', 0.13, 0.9, -0.2, 0.17, 0.22, 0.012, LINEN, 0.18)));
  parts.push(deco(P('box', 0.31, 0.9, -0.2, 0.17, 0.22, 0.012, LINEN, -0.18)));
  parts.push(deco(P('box', -0.05, 0.769, 0.08, 0.6, 0.008, 0.4, LEATHER_DARK)));
  parts.push(...deskPenParts(-0.45, -0.12));
  return parts;
}

/** A panel-back chair in a darker wood: square legs, a solid panel with a
 *  carved lozenge between a lower rail and an eared crest rail, a round
 *  carved cresting over it. The seat board is the slat-back's. */
function panelChairParts(): Part[] {
  const wood = tone(WOOD, 1.05);
  const dark = tone(WOOD_DARK, 1.1);
  const parts: Part[] = [P('box', 0, 0.46, -0.01, 0.48, 0.05, 0.46, wood)];
  for (const sx of [-1, 1]) {
    parts.push(P('box', sx * 0.2, 0.23, 0.21, 0.06, 0.46, 0.06, dark));
    parts.push(P('box', sx * 0.2, 0.23, -0.215, 0.06, 0.46, 0.06, dark));
    parts.push(deco(P('box', sx * 0.2, 0.75, -0.215, 0.06, 0.57, 0.06, dark)));
    parts.push(deco(P('box', sx * 0.2, 0.39, -0.002, 0.03, 0.07, 0.37, wood)));
    parts.push(deco(P('box', sx * 0.2, 0.09, -0.002, 0.035, 0.04, 0.37, dark)));
  }
  parts.push(deco(P('box', 0, 1.06, -0.215, 0.5, 0.09, 0.05, dark))); // the eared crest rail
  parts.push(deco(P('cyl', 0, 1.1, -0.215, 0.24, 0.035, 0.24, dark, Math.PI / 2, Math.PI / 2))); // the cresting
  parts.push(deco(P('box', 0, 0.6, -0.215, 0.345, 0.06, 0.045, dark)));
  parts.push(deco(P('box', 0, 0.82, -0.215, 0.345, 0.42, 0.025, tone(WOOD, 1.2)))); // the panel
  parts.push(deco(P('box', 0, 0.82, -0.2, 0.12, 0.12, 0.012, tone(WOOD, 0.8), 0, Math.PI / 4))); // the lozenge
  parts.push(deco(P('box', 0, 0.39, 0.21, 0.35, 0.07, 0.03, wood)));
  parts.push(deco(P('box', 0, 0.11, 0.21, 0.35, 0.04, 0.035, dark)));
  return parts;
}

/** A turned ("thrown") chair in a honey wood: every member turned — posts
 *  ringed and knobbed, the front ones rising to carry arm rails, a back of
 *  three rails and four spindles. The seat board is the slat-back's. */
function thrownChairParts(): Part[] {
  const wood = tone(WOOD_LIGHT, 1.12);
  const dark = tone(WOOD_LIGHT, 0.82);
  const parts: Part[] = [P('box', 0, 0.46, -0.01, 0.48, 0.05, 0.46, wood)];
  for (const sx of [-1, 1]) {
    const x = sx * 0.2;
    parts.push(P('cyl', x, 0.23, 0.21, 0.06, 0.46, 0.06, dark));
    parts.push(P('cyl', x, 0.23, -0.215, 0.06, 0.46, 0.06, dark));
    // The front post on up past the seat to the arm, a knob on top.
    parts.push(deco(P('cyl', x, 0.585, 0.21, 0.05, 0.2, 0.05, dark)));
    parts.push(deco(P('sphere', x, 0.7, 0.21, 0.07, 0.06, 0.07, wood)));
    parts.push(deco(rodZ(x, 0.665, -0.005, 0.43, 0.045, wood)));
    // The back post, ringed, a knob finial.
    parts.push(deco(P('cyl', x, 0.775, -0.215, 0.055, 0.58, 0.055, dark)));
    for (const y of [0.6, 0.94]) parts.push(deco(P('sphere', x, y, -0.215, 0.075, 0.035, 0.075, wood)));
    parts.push(deco(P('sphere', x, 1.09, -0.215, 0.08, 0.09, 0.08, wood)));
    parts.push(deco(rodZ(x, 0.11, -0.002, 0.37, 0.035, dark)));
    parts.push(deco(rodZ(x, 0.3, -0.002, 0.37, 0.03, dark)));
  }
  for (const y of [0.62, 0.86, 1.02]) parts.push(deco(rodX(0, y, -0.215, 0.35, 0.04, wood)));
  for (const x of [-0.105, -0.035, 0.035, 0.105]) parts.push(deco(P('cyl', x, 0.74, -0.215, 0.028, 0.22, 0.028, dark)));
  parts.push(deco(rodX(0, 0.13, 0.21, 0.35, 0.035, dark)));
  parts.push(deco(rodX(0, 0.36, 0.21, 0.35, 0.03, dark)));
  return parts;
}

/** A joint stool: a rectangular board on four splayed turned legs, aprons
 *  under it, stretchers low. Seat top 0.455, as the round stool's. */
function jointStoolParts(): Part[] {
  const wood = tone(WOOD, 1.1);
  const parts: Part[] = [P('box', 0, 0.42, 0, 0.42, 0.07, 0.4, wood)];
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      parts.push(seg('cyl', [sx * 0.14, 0.385, sz * 0.13], [sx * 0.17, 0.0, sz * 0.16], 0.05, WOOD_DARK));
    }
    parts.push(deco(P('box', sx * 0.145, 0.355, 0, 0.025, 0.05, 0.24, tone(WOOD, 0.85))));
    parts.push(deco(P('box', sx * 0.16, 0.1, 0, 0.03, 0.035, 0.29, WOOD_DARK)));
  }
  for (const sz of [-1, 1]) parts.push(deco(P('box', 0, 0.355, sz * 0.135, 0.26, 0.05, 0.025, tone(WOOD, 0.85))));
  return parts;
}

/** A joined form (a long stool): the plank seat on four splayed turned
 *  legs, aprons along both edges, a long stretcher low between the pairs. */
function formBenchParts(): Part[] {
  const wood = tone(WOOD, 1.08);
  const parts: Part[] = [P('box', 0, 0.42, 0, 1.6, 0.08, 0.4, wood)];
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      parts.push(seg('cyl', [sx * 0.62, 0.38, sz * 0.11], [sx * 0.68, 0.0, sz * 0.15], 0.06, WOOD_DARK));
    }
    parts.push(deco(P('box', sx * 0.65, 0.12, 0, 0.04, 0.045, 0.28, WOOD_DARK)));
  }
  for (const sz of [-1, 1]) parts.push(deco(P('box', 0, 0.345, sz * 0.13, 1.2, 0.06, 0.03, tone(WOOD, 0.85))));
  parts.push(deco(P('box', 0, 0.12, 0, 1.3, 0.05, 0.05, WOOD_DARK)));
  return parts;
}

/** Medieval rocking cradle (Babies Epic): curved rockers, recessed mattress at
 *  `top = 0.42 m` (sole wide non-deco slab -> `propSurfaces('cradle').seatY`),
 *  bolster & folded coverlet. `hooded=false`: slatted pine; `true`: hooded oak. */
function cradleParts(hooded: boolean, cover: string, sheet = LINEN, trim?: string): Part[] {
  const frame = hooded ? WOOD : tone(WOOD_LIGHT, 0.94);
  const dark = hooded ? WOOD_DARK : tone(WOOD, 0.86);
  const panel = hooded ? tone(WOOD, 1.12) : tone(WOOD_LIGHT, 1.06);
  const parts: Part[] = [
    P('box', 0, 0.34, 0, 0.56, 0.04, 0.92, dark),
    P('box', 0, 0.39, 0.02, 0.50, 0.06, 0.86, sheet), // top=0.420 -> surfaceY
  ];
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      parts.push(P('box', sx * 0.28, 0.36, sz * 0.47, 0.06, 0.52, 0.06, dark));
      if (hooded) parts.push(deco(P('sphere', sx * 0.28, 0.655, sz * 0.47, 0.075, 0.065, 0.075, frame)));
    }
    parts.push(P('box', sx * 0.28, 0.35, 0, 0.04, 0.05, 0.94, frame), P('box', sx * 0.28, 0.60, 0, 0.04, 0.045, 0.94, dark));
  }
  for (const sz of [-1, 1]) {
    parts.push(P('box', 0, 0.35, sz * 0.47, 0.56, 0.05, 0.04, frame), P('box', 0, 0.60, sz * 0.47, 0.56, 0.045, 0.04, dark));
  }
  const xs = [-0.39, -0.234, -0.078, 0.078, 0.234, 0.39];
  const arcY = (x: number): number => 0.030 + 0.105 * (x / 0.39) ** 2;
  for (const rzZ of [-0.36, 0.36]) {
    for (let i = 0; i < 5; i++) {
      const x0 = xs[i], x1 = xs[i + 1], y0 = arcY(x0), y1 = arcY(x1);
      parts.push(deco(P('box', (x0 + x1) / 2, (y0 + y1) / 2, rzZ, Math.hypot(x1 - x0, y1 - y0) + 0.012, 0.055, 0.055, dark, 0, Math.atan2(y1 - y0, x1 - x0))));
    }
    for (const sx of [-1, 1]) parts.push(deco(P('box', sx * 0.24, 0.20, rzZ, 0.05, 0.24, 0.05, frame)));
  }
  if (hooded) {
    for (const sx of [-1, 1]) {
      parts.push(deco(P('box', sx * 0.28, 0.475, 0, 0.028, 0.22, 0.88, frame)));
      for (const pz of [-0.21, 0.21]) parts.push(deco(P('box', sx * 0.296, 0.475, pz, 0.012, 0.15, 0.34, panel)));
    }
    for (const sz of [-1, 1]) {
      parts.push(deco(P('box', 0, 0.475, sz * 0.47, 0.50, 0.22, 0.028, frame)), deco(P('box', 0, 0.475, sz * 0.486, 0.38, 0.14, 0.012, panel)));
    }
    parts.push(deco(P('box', 0, 0.72, -0.47, 0.54, 0.24, 0.032, frame)));
    for (let i = 0; i < 5; i++) {
      const a0 = (Math.PI * i) / 5, a1 = (Math.PI * (i + 1)) / 5;
      const x0 = Math.cos(a0) * 0.295, y0 = 0.61 + Math.sin(a0) * 0.235;
      const x1 = Math.cos(a1) * 0.295, y1 = 0.61 + Math.sin(a1) * 0.235;
      parts.push(deco(P('box', (x0 + x1) / 2, (y0 + y1) / 2, -0.32, Math.hypot(x1 - x0, y1 - y0) + 0.016, 0.032, 0.34, i % 2 === 0 ? frame : panel, 0, Math.atan2(y1 - y0, x1 - x0))));
    }
  } else {
    for (const sx of [-1, 1]) for (let i = -2; i <= 2; i++) parts.push(deco(P('cyl', sx * 0.28, 0.475, i * 0.17, 0.028, 0.22, 0.028, panel)));
    for (const sz of [-1, 1]) parts.push(deco(P('box', 0, 0.475, sz * 0.47, 0.50, 0.22, 0.028, frame)));
    parts.push(deco(P('box', 0, 0.64, -0.47, 0.44, 0.05, 0.035, panel)));
  }
  parts.push(deco(P('cyl', 0, 0.445, -0.35, 0.095, 0.44, 0.095, WHITE, 0, Math.PI / 2)), deco(P('box', 0, 0.44, 0.29, 0.48, 0.045, 0.28, cover)));
  if (trim) parts.push(deco(P('box', 0, 0.445, 0.16, 0.485, 0.042, 0.035, trim)));
  return parts;
}

const SPECS: Record<string, PropSpec> = {
  bed: { parts: bedParts(1, LINEN, CLOTH_BLUE) },
  cot: { parts: bedParts(0.82, LINEN, BURLAP) },
  trundlebed: {
    parts: [
      P('box', 0, 0.1, 0, 0.95, 0.16, 1.75, WOOD),
      P('box', 0, 0.24, 0, 0.85, 0.12, 1.6, LINEN),
      // A blanket over the foot, a small pillow at the head (-Z), a dark
      // foot rail.
      deco(P('box', 0, 0.3125, 0.24, 0.87, 0.025, 1.08, BURLAP)),
      deco(P('box', 0, 0.335, -0.6, 0.5, 0.08, 0.3, WHITE)),
      deco(P('box', 0, 0.1, 0.885, 0.97, 0.12, 0.03, WOOD_DARK)),
    ],
  },
  // The lord's bed: a bedstead whose four posts rise to a tester — an open
  // frame of rails hung with a valance, a celure (cloth canopy) over the head
  // and a dosser down behind it, the curtains gathered at the head posts;
  // a blue coverlet under the red hangings. The posts' outer faces are the
  // old tester's edge (0.70 x 1.25): the canopy never overhangs the bed, and
  // the footprint is what it was. Everything above the mattress is
  // decoration: nothing up there is a surface. The tester is an OPEN frame,
  // not a roof, so a sleeper is still seen from the high camera.
  lordbed: {
    parts: [
      ...bedParts(1.2, LINEN, CLOTH_BLUE, { x: 0.64 / 1.2, headZ: -1.19 / 1.2, footZ: 1.19 / 1.2, tall: 1.98 }),
      // The tester frame.
      deco(P('box', -0.64, 1.95, 0, 0.1, 0.08, 2.5, WOOD_DARK)),
      deco(P('box', 0.64, 1.95, 0, 0.1, 0.08, 2.5, WOOD_DARK)),
      deco(P('box', 0, 1.95, -1.19, 1.18, 0.08, 0.1, WOOD_DARK)),
      deco(P('box', 0, 1.95, 1.19, 1.18, 0.08, 0.1, WOOD_DARK)),
      // The celure over the head and the dosser hanging behind it. The
      // celure is shallow (0.3 m) so the high camera still sees the pillow.
      deco(P('box', 0, 1.965, -1.03, 1.18, 0.03, 0.3, CLOTH_RED)),
      deco(P('box', 0, 1.37, -1.215, 1.18, 1.1, 0.02, CLOTH_RED)),
      // The valance round the frame, a gilt band at its hem.
      deco(P('box', -0.675, 1.84, 0, 0.02, 0.2, 2.3, CLOTH_RED)),
      deco(P('box', 0.675, 1.84, 0, 0.02, 0.2, 2.3, CLOTH_RED)),
      deco(P('box', 0, 1.84, 1.225, 1.18, 0.2, 0.02, CLOTH_RED)),
      deco(P('box', -0.678, 1.745, 0, 0.02, 0.03, 2.3, GOLD)),
      deco(P('box', 0.678, 1.745, 0, 0.02, 0.03, 2.3, GOLD)),
      deco(P('box', 0, 1.745, 1.228, 1.18, 0.03, 0.02, GOLD)),
      // The curtains, gathered at the head posts (the foot is left open).
      deco(P('cyl', -0.55, 1.2, -1.1, 0.17, 1.5, 0.17, CLOTH_RED)),
      deco(P('cyl', 0.55, 1.2, -1.1, 0.17, 1.5, 0.17, CLOTH_RED)),
      // Gilt finials on the tester's corners.
      deco(P('sphere', -0.64, 2.03, -1.19, 0.11, 0.1, 0.11, GOLD)),
      deco(P('sphere', 0.64, 2.03, -1.19, 0.11, 0.1, 0.11, GOLD)),
      deco(P('sphere', -0.64, 2.03, 1.19, 0.11, 0.1, 0.11, GOLD)),
      deco(P('sphere', 0.64, 2.03, 1.19, 0.11, 0.1, 0.11, GOLD)),
    ],
  },
  bunkbed: {
    parts: [
      P('box', 0, 0.3, 0, 1.0, 0.14, 2.0, WOOD),
      P('box', 0, 0.42, 0, 0.9, 0.12, 1.9, STRAW),
      P('box', 0, 1.15, 0, 1.0, 0.14, 2.0, WOOD),
      P('box', 0, 1.27, 0, 0.9, 0.12, 1.9, STRAW),
      P('box', -0.46, 0.75, -0.95, 0.09, 1.5, 0.09, WOOD_DARK),
      P('box', 0.46, 0.75, -0.95, 0.09, 1.5, 0.09, WOOD_DARK),
      P('box', -0.46, 0.75, 0.95, 0.09, 1.5, 0.09, WOOD_DARK),
      P('box', 0.46, 0.75, 0.95, 0.09, 1.5, 0.09, WOOD_DARK),
      // A blanket and a pillow (-Z) on each tick; ladder rungs up the foot.
      deco(P('box', 0, 0.4925, 0.32, 0.92, 0.025, 1.22, BURLAP)),
      deco(P('box', 0, 1.3425, 0.32, 0.92, 0.025, 1.22, CLOTH_BLUE)),
      deco(P('box', 0, 0.52, -0.72, 0.5, 0.08, 0.3, WHITE)),
      deco(P('box', 0, 1.37, -0.72, 0.5, 0.08, 0.3, WHITE)),
      deco(P('box', 0, 0.62, 0.97, 0.83, 0.05, 0.05, WOOD)),
      deco(P('box', 0, 0.88, 0.97, 0.83, 0.05, 0.05, WOOD)),
      deco(P('box', 0, 1.46, 0.97, 0.83, 0.05, 0.05, WOOD)),
    ],
  },
  table: { parts: tableParts(1.5, 0.95, WOOD_LIGHT) },
  bigtable: { parts: tableParts(2.4, 1.1, WOOD_LIGHT) },
  // It blocks prop de-clip as the square INSIDE its round top so diagonal chairs
  // stay tucked, while `radius: 1.38` gives body nav/spots the true circular disc.
  roundtable: { parts: roundTableParts(), foot: { hw: 0.99, hl: 0.99, radius: 1.38 } },
  // The solar's map table: a broad board under a parchment map of the realm,
  // marker pins standing on the roads. Journeys are planned here.
  maptable: {
    parts: [
      ...tableParts(2.0, 1.15, WOOD_DARK),
      P('box', 0, 0.78, 0, 1.72, 0.02, 0.92, LINEN),
      P('box', -0.42, 0.79, -0.18, 0.5, 0.01, 0.3, STRAW, 0.31),
      P('box', 0.35, 0.79, 0.2, 0.4, 0.01, 0.26, PRODUCE_GREEN, -0.2),
      P('cyl', -0.3, 0.84, 0.1, 0.06, 0.1, 0.06, CLOTH_RED),
      P('cyl', 0.22, 0.84, -0.25, 0.06, 0.1, 0.06, CLOTH_BLUE),
      P('cyl', 0.55, 0.84, 0.05, 0.06, 0.1, 0.06, GOLD),
      P('box', -0.78, 0.81, 0.35, 0.14, 0.05, 0.14, IRON),
    ],
  },
  butcherblock: {
    parts: [
      P('box', 0, 0.42, 0, 0.7, 0.84, 0.55, WOOD_DARK),
      P('box', 0, 0.88, 0, 0.76, 0.09, 0.6, WOOD),
    ],
  },
  // A ring of stones, a star of logs, embers — the heart of a road camp.
  // The fire itself is FLAME, not a lamp. The first build set a 0.85 m ember
  // glow sphere over the logs, and from the camp camera that read as a
  // glowing orange orb on a plinth (playtest 2026-09-17). Then: a low ember
  // bed, two tapered tongues of flame (an outer orange, a paler core) and a
  // small glow at the heart for the light — set down among real stones and
  // round logs (campfireParts) where the ring used to be two stacked discs.
  // Now the tongues are real flames that move (render/flames.ts, 'campfire').
  campfire: {
    mat: 'wood',
    parts: campfireParts(),
    lights: [{ x: 0, y: 0.15, z: 0, kind: 'campfire' }],
  },
  // A ridge tent: sagging canvas over a ridge pole on two uprights, a door
  // flap down on one side and rolled back on the other, guy lines to pegs.
  // It replaced two canted slabs over a stick (playtest 2026-09-23: "The
  // tent could also do with some graphical work").
  tent: {
    mat: 'canvas',
    parts: ridgeTentParts(),
    geo: () => [ridgeTentCanvas()],
  },
  // The lord's pavilion: round, striped, a dagged valance, a pennant.
  pavilion: {
    mat: 'canvas',
    parts: pavilionParts(),
    geo: () => [pavilionCanvas(), pavilionPennant()],
  },
  washtub: {
    parts: [
      P('cyl', 0, 0.3, 0, 0.95, 0.6, 0.95, WOOD),
      P('cyl', 0, 0.55, 0, 0.82, 0.06, 0.82, WHITE),
    ],
  },
  workpost: {
    parts: [
      P('box', 0, 0.9, 0, 0.22, 1.8, 0.22, WOOD_DARK),
      P('box', 0, 1.45, 0, 0.6, 0.14, 0.14, WOOD),
    ],
  },
  broom: {
    parts: [
      P('box', 0, 0.7, 0.1, 0.06, 1.4, 0.06, WOOD, 0, 0.22),
      P('box', 0, 0.12, 0.16, 0.28, 0.24, 0.1, STRAW, 0, 0.22),
    ],
  },
  // A writing desk: a joined table on turned legs (a knop on each), aprons
  // and a low stretcher, with its tall back board carrying a shelf, two
  // books, a sheet and an inkhorn. The board top is the table's (0.765).
  desk: {
    parts: [
      P('box', 0, 0.72, 0, 1.25, 0.09, 0.75, WOOD),
      P('cyl', -0.55, 0.34, 0.27, 0.075, 0.68, 0.075, WOOD_DARK),
      P('cyl', 0.55, 0.34, 0.27, 0.075, 0.68, 0.075, WOOD_DARK),
      P('cyl', -0.55, 0.34, -0.27, 0.075, 0.68, 0.075, WOOD_DARK),
      P('cyl', 0.55, 0.34, -0.27, 0.075, 0.68, 0.075, WOOD_DARK),
      deco(P('sphere', -0.55, 0.3, 0.27, 0.11, 0.09, 0.11, WOOD_DARK)),
      deco(P('sphere', 0.55, 0.3, 0.27, 0.11, 0.09, 0.11, WOOD_DARK)),
      deco(P('sphere', -0.55, 0.3, -0.27, 0.11, 0.09, 0.11, WOOD_DARK)),
      deco(P('sphere', 0.55, 0.3, -0.27, 0.11, 0.09, 0.11, WOOD_DARK)),
      deco(P('box', 0, 0.615, 0.27, 1.02, 0.11, 0.03, tone(WOOD, 0.85))),
      deco(P('box', -0.55, 0.615, 0, 0.03, 0.11, 0.47, tone(WOOD, 0.85))),
      deco(P('box', 0.55, 0.615, 0, 0.03, 0.11, 0.47, tone(WOOD, 0.85))),
      deco(P('box', -0.55, 0.1, 0, 0.04, 0.05, 0.47, WOOD_DARK)),
      deco(P('box', 0.55, 0.1, 0, 0.04, 0.05, 0.47, WOOD_DARK)),
      deco(P('box', 0, 0.1, 0, 1.06, 0.05, 0.04, WOOD_DARK)),
      P('box', 0, 1.05, -0.32, 1.25, 0.58, 0.1, WOOD_DARK),
      deco(P('box', 0, 1.355, -0.32, 1.25, 0.04, 0.1, WOOD)),
      deco(P('box', 0, 1.0, -0.22, 1.15, 0.03, 0.1, WOOD)),
      deco(P('box', -0.3, 1.075, -0.235, 0.09, 0.12, 0.08, CLOTH_RED)),
      deco(P('box', -0.2, 1.07, -0.235, 0.07, 0.11, 0.08, CLOTH_BLUE)),
      // A leather blotter where the white sheet lay (2026-10-19): the lord's
      // real letters now lie on this desk, and a painted sheet read as one.
      deco(P('box', 0.05, 0.769, 0.06, 0.62, 0.008, 0.42, LEATHER_DARK)),
      ...deskPenParts(0.42, -0.12),
    ],
  },
  // A joined chair: turned front legs with a knop, square back stiles rising
  // to finials, a back of a crest rail, a lower rail and three slats, aprons
  // under the seat and stretchers low between the legs. The seat board is
  // where a body sits (top 0.485); every part above or under it is `deco`.
  chair: {
    parts: [
      P('box', 0, 0.46, -0.01, 0.48, 0.05, 0.46, WOOD_LIGHT),
      P('cyl', -0.2, 0.23, 0.21, 0.06, 0.46, 0.06, WOOD_DARK),
      P('cyl', 0.2, 0.23, 0.21, 0.06, 0.46, 0.06, WOOD_DARK),
      P('box', -0.2, 0.23, -0.215, 0.06, 0.46, 0.06, WOOD_DARK),
      P('box', 0.2, 0.23, -0.215, 0.06, 0.46, 0.06, WOOD_DARK),
      deco(P('sphere', -0.2, 0.27, 0.21, 0.085, 0.07, 0.085, WOOD_DARK)),
      deco(P('sphere', 0.2, 0.27, 0.21, 0.085, 0.07, 0.085, WOOD_DARK)),
      deco(P('box', -0.2, 0.765, -0.215, 0.055, 0.6, 0.055, WOOD_DARK)),
      deco(P('box', 0.2, 0.765, -0.215, 0.055, 0.6, 0.055, WOOD_DARK)),
      deco(P('sphere', -0.2, 1.09, -0.215, 0.075, 0.08, 0.075, WOOD)),
      deco(P('sphere', 0.2, 1.09, -0.215, 0.075, 0.08, 0.075, WOOD)),
      deco(P('box', 0, 1.0, -0.215, 0.345, 0.11, 0.045, WOOD)),
      deco(P('box', 0, 0.66, -0.215, 0.345, 0.05, 0.04, WOOD)),
      deco(P('box', -0.09, 0.82, -0.215, 0.045, 0.27, 0.025, tone(WOOD_LIGHT, 0.92))),
      deco(P('box', 0, 0.82, -0.215, 0.045, 0.27, 0.025, tone(WOOD_LIGHT, 0.92))),
      deco(P('box', 0.09, 0.82, -0.215, 0.045, 0.27, 0.025, tone(WOOD_LIGHT, 0.92))),
      deco(P('box', 0, 0.39, 0.21, 0.35, 0.07, 0.03, WOOD)),
      deco(P('box', -0.2, 0.39, -0.002, 0.03, 0.07, 0.37, WOOD)),
      deco(P('box', 0.2, 0.39, -0.002, 0.03, 0.07, 0.37, WOOD)),
      deco(P('box', 0, 0.11, 0.21, 0.35, 0.04, 0.035, WOOD_DARK)),
      deco(P('box', -0.2, 0.09, -0.002, 0.035, 0.04, 0.37, WOOD_DARK)),
      deco(P('box', 0.2, 0.09, -0.002, 0.035, 0.04, 0.37, WOOD_DARK)),
    ],
  },
  throne: {
    parts: [
      P('box', 0, 0.3, 0, 0.9, 0.6, 0.85, STONE_DARK),
      P('box', 0, 0.62, 0, 0.72, 0.1, 0.66, CLOTH_RED),
      // The back rises from the seat's top and the arms stop at the back's
      // face: sunk into them, the back shared the seat's side planes and the
      // arms the back's (a flicker at both elbows). Same stone, same shape.
      P('box', 0, 1.3125, -0.34, 0.9, 1.425, 0.16, STONE_DARK),
      P('box', 0, 2.06, -0.34, 0.66, 0.14, 0.2, GOLD),
      P('box', -0.38, 0.78, 0.065, 0.14, 0.35, 0.65, STONE),
      P('box', 0.38, 0.78, 0.065, 0.14, 0.35, 0.65, STONE),
    ],
  },
  // ONE row, its seat on the asset's centre line (bug inbox 10-30: the prop
  // drew two rows at z -0.5/+0.5 while SpotManager seats a "Pews Row" on z 0,
  // so a sitter sank into the gap and the second row's back). The chapel
  // places a Pews Row per row it wants.
  pews: {
    parts: [
      P('box', 0, 0.4, 0, 2.0, 0.07, 0.4, WOOD),
      P('box', 0, 0.65, -0.22, 2.0, 0.5, 0.07, WOOD_DARK),
      P('box', -0.85, 0.2, 0, 0.1, 0.4, 0.4, WOOD_DARK),
      P('box', 0.85, 0.2, 0, 0.1, 0.4, 0.4, WOOD_DARK),
    ],
  },
  workbench: {
    parts: [
      P('box', 0, 0.78, 0, 1.7, 0.14, 0.85, WOOD_DARK),
      P('box', -0.7, 0.36, -0.3, 0.14, 0.72, 0.14, WOOD),
      P('box', 0.7, 0.36, -0.3, 0.14, 0.72, 0.14, WOOD),
      P('box', -0.7, 0.36, 0.3, 0.14, 0.72, 0.14, WOOD),
      P('box', 0.7, 0.36, 0.3, 0.14, 0.72, 0.14, WOOD),
      P('box', 0, 1.35, -0.4, 1.7, 0.85, 0.07, WOOD_LIGHT),
      P('box', -0.35, 1.35, -0.36, 0.06, 0.4, 0.04, IRON),
      P('box', 0.1, 1.42, -0.36, 0.3, 0.06, 0.04, IRON),
      P('box', 0.55, 0.9, 0.28, 0.22, 0.1, 0.14, IRON),
    ],
  },
  counter: {
    parts: [
      P('box', 0, 0.98, 0, 2.2, 0.1, 0.75, WOOD_DARK),
      P('box', 0, 0.47, 0.12, 2.2, 0.94, 0.5, WOOD),
      P('box', -0.6, 1.06, 0, 0.4, 0.07, 0.4, WOOD_LIGHT),
      P('cyl', 0.5, 1.14, 0.1, 0.24, 0.2, 0.24, LINEN),
    ],
  },
  hearth: {
    parts: [
      ...hearthParts(1.7),
      // Logs on a bed of coals, for the fire to burn on.
      P('box', 0, 0.235, -0.05, 0.9, 0.03, 0.5, COAL),
      seg('cyl', [-0.36, 0.3, -0.02], [0.3, 0.31, 0.08], 0.1, BARK),
      seg('cyl', [-0.26, 0.31, 0.1], [0.4, 0.3, -0.08], 0.09, WOOD_DARK),
    ],
    lights: [{ x: 0, y: 0.3, z: -0.04, kind: 'hearth' }],
  },
  oven: {
    parts: [
      P('box', 0, 0.35, 0, 1.5, 0.7, 1.3, STONE_DARK),
      P('sphere', 0, 0.85, 0, 1.3, 0.95, 1.2, STONE),
      P('box', 0, 0.62, 0.55, 0.6, 0.5, 0.3, STONE_DARK),
    ],
    // The fire in its mouth.
    lights: [{ x: 0, y: 0.44, z: 0.72, kind: 'oven' }],
  },
  brazier: {
    parts: brazierParts(),
    lights: [{ x: 0, y: 0.85, z: 0, kind: 'brazier' }],
  },
  barrel: {
    parts: [
      P('cyl', 0, 0.45, 0, 0.72, 0.9, 0.72, WOOD),
      P('cyl', 0, 0.18, 0, 0.76, 0.07, 0.76, IRON),
      P('cyl', 0, 0.72, 0, 0.76, 0.07, 0.76, IRON),
    ],
  },
  tub: {
    parts: [
      P('cyl', 0, 0.28, 0, 1.0, 0.56, 1.0, WOOD_DARK),
      P('cyl', 0, 0.53, 0, 0.88, 0.06, 0.88, WATER),
      P('cyl', 0, 0.3, 0, 1.05, 0.07, 1.05, IRON),
    ],
  },
  still: {
    parts: [
      P('cyl', 0, 0.4, 0, 0.66, 0.8, 0.66, COPPER),
      P('sphere', 0, 0.88, 0, 0.6, 0.5, 0.6, COPPER),
      P('cyl', 0.3, 1.05, 0, 0.09, 0.6, 0.09, COPPER, 0, -0.9),
      P('cyl', 0.62, 0.55, 0, 0.09, 0.72, 0.09, COPPER),
      P('cyl', 0.62, 0.16, 0, 0.44, 0.32, 0.44, WOOD),
    ],
  },
  crate: {
    parts: [
      P('box', 0, 0.38, 0, 0.76, 0.76, 0.76, WOOD),
      P('box', 0, 0.75, 0, 0.8, 0.06, 0.8, WOOD_DARK),
      P('box', -0.36, 0.38, -0.36, 0.08, 0.76, 0.08, WOOD_DARK),
      P('box', 0.36, 0.38, -0.36, 0.08, 0.76, 0.08, WOOD_DARK),
      P('box', -0.36, 0.38, 0.36, 0.08, 0.76, 0.08, WOOD_DARK),
      P('box', 0.36, 0.38, 0.36, 0.08, 0.76, 0.08, WOOD_DARK),
    ],
  },
  cratestack: {
    parts: [
      P('box', 0, 0.38, 0, 0.76, 0.76, 0.76, WOOD),
      P('box', 0, 0.75, 0, 0.8, 0.06, 0.8, WOOD_DARK),
      P('box', 0.1, 1.06, -0.06, 0.6, 0.6, 0.6, WOOD_LIGHT, 0.35),
      P('box', 0.7, 0.29, 0.25, 0.58, 0.58, 0.58, WOOD_DARK, -0.2),
    ],
  },
  chest: {
    parts: [
      P('box', 0, 0.28, 0, 0.95, 0.5, 0.6, WOOD_DARK),
      P('box', 0, 0.56, 0, 1.0, 0.14, 0.65, WOOD),
      P('box', 0, 0.42, 0.31, 0.14, 0.3, 0.05, GOLD),
    ],
  },
  shelf: {
    parts: [
      P('box', -0.55, 0.9, 0, 0.09, 1.8, 0.42, WOOD_DARK),
      P('box', 0.55, 0.9, 0, 0.09, 1.8, 0.42, WOOD_DARK),
      P('box', 0, 0.5, 0, 1.02, 0.06, 0.4, WOOD),
      P('box', 0, 1.0, 0, 1.02, 0.06, 0.4, WOOD),
      P('box', 0, 1.5, 0, 1.02, 0.06, 0.4, WOOD),
      P('box', -0.25, 0.62, 0, 0.2, 0.2, 0.24, CLOTH_BLUE),
      P('box', 0.15, 0.64, 0, 0.26, 0.24, 0.2, LINEN),
      P('box', 0.3, 1.12, 0, 0.2, 0.2, 0.2, CLOTH_RED),
      P('cyl', -0.2, 1.14, 0, 0.2, 0.24, 0.2, STRAW),
    ],
  },
  rack: {
    parts: [
      P('box', -0.6, 0.85, 0, 0.1, 1.7, 0.14, WOOD_DARK),
      P('box', 0.6, 0.85, 0, 0.1, 1.7, 0.14, WOOD_DARK),
      P('box', 0, 1.55, 0, 1.3, 0.1, 0.14, WOOD_DARK),
      P('box', 0, 0.25, 0, 1.3, 0.1, 0.3, WOOD_DARK),
      P('box', -0.3, 0.9, 0, 0.06, 1.2, 0.06, IRON),
      P('box', 0, 0.9, 0, 0.06, 1.2, 0.06, IRON),
      P('box', 0.3, 0.9, 0, 0.06, 1.2, 0.06, IRON),
    ],
  },
  // The CHRISTIAN altar: dressed stone, two candles and a standing cross. The
  // last two boxes are the crucifix, and because prop lookup is a name regex
  // this was drawn for every faith's holy room in the game — a Tengrist keep
  // included. Faiths that own no cross get their own meshes below.
  altar: {
    parts: [
      P('box', 0, 0.5, 0, 1.5, 1.0, 0.8, STONE),
      P('box', 0, 1.03, 0, 1.6, 0.07, 0.9, WHITE),
      P('cyl', -0.5, 1.18, 0, 0.07, 0.24, 0.07, LINEN),
      P('cyl', 0.5, 1.18, 0, 0.07, 0.24, 0.07, LINEN),
      deco(P('cyl', -0.5, 1.312, 0, 0.008, 0.026, 0.008, WICK)),
      deco(P('cyl', 0.5, 1.312, 0, 0.008, 0.026, 0.008, WICK)),
      P('box', 0, 1.32, 0, 0.1, 0.42, 0.1, GOLD),
      P('box', 0, 1.32, 0, 0.3, 0.1, 0.1, GOLD),
    ],
    lights: [
      { x: -0.5, y: 1.32, z: 0, kind: 'candle' },
      { x: 0.5, y: 1.32, z: 0, kind: 'candle' },
    ],
  },
  // A pagan altar: rough unhewn stone, no cloth, no cross. The offering bowl
  // catches the light instead.
  altar_stone: {
    parts: [
      P('box', 0, 0.34, 0, 1.4, 0.68, 0.9, STONE_DARK),
      P('box', 0, 0.72, 0, 1.5, 0.12, 1.0, STONE),
      P('cyl', 0, 0.84, 0, 0.42, 0.14, 0.42, STONE_DARK),
    ],
    // A small fire of offering in the bowl.
    lights: [{ x: 0, y: 0.9, z: 0, kind: 'embers', s: 0.55 }],
  },
  // A carved post — Slavic chur, Norse pillar, a Tengri spirit-pole.
  idol_post: {
    parts: [
      P('cyl', 0, 0.12, 0, 0.44, 0.24, 0.44, STONE_DARK),
      P('cyl', 0, 0.95, 0, 0.26, 1.6, 0.26, WOOD_DARK),
      P('box', 0, 1.62, 0, 0.34, 0.3, 0.3, WOOD),
    ],
  },
  // A niche in the wall to face — no image, no idol.
  prayer_niche: {
    parts: [
      P('box', 0, 1.1, 0, 1.1, 2.2, 0.22, STONE),
      P('box', 0, 1.15, 0.06, 0.72, 1.7, 0.16, STONE_DARK),
      P('box', 0, 0.16, 0.2, 1.3, 0.32, 0.5, STONE),
    ],
    // A lamp burning in the niche.
    lights: [{ x: 0, y: 1.46, z: 0.18, kind: 'lamp' }],
  },
  font: {
    parts: [
      P('cyl', 0, 0.1, 0, 0.9, 0.2, 0.9, STONE_DARK),
      P('cyl', 0, 0.5, 0, 0.42, 0.7, 0.42, STONE),
      P('cyl', 0, 0.92, 0, 0.95, 0.28, 0.95, STONE),
      P('cyl', 0, 1.02, 0, 0.78, 0.06, 0.78, WATER),
    ],
  },
  // Wave 2 Rites: draped timber funeral bier, carved stone crypt tomb, and churchyard gravestone.
  bier: {
    parts: [
      P('box', -0.78, 0.3, -0.32, 0.11, 0.6, 0.11, WOOD_DARK), P('box', 0.78, 0.3, -0.32, 0.11, 0.6, 0.11, WOOD_DARK),
      P('box', -0.78, 0.3, 0.32, 0.11, 0.6, 0.11, WOOD_DARK), P('box', 0.78, 0.3, 0.32, 0.11, 0.6, 0.11, WOOD_DARK),
      P('box', 0, 0.64, 0, 1.95, 0.12, 0.88, WOOD), P('box', 0, 0.56, 0, 2.02, 0.32, 0.94, tone(CLOTH_RED, 0.55)),
      P('box', 0, 0.71, 0, 1.88, 0.03, 0.8, LINEN),
      P('cyl', -0.94, 0.82, -0.38, 0.05, 0.22, 0.05, WAX), P('cyl', 0.94, 0.82, 0.38, 0.05, 0.22, 0.05, WAX),
    ],
    lights: [{ x: -0.94, y: 0.95, z: -0.38, kind: 'candle' }, { x: 0.94, y: 0.95, z: 0.38, kind: 'candle' }],
  },
  tomb: {
    parts: [
      P('box', 0, 0.1, 0, 2.25, 0.2, 1.12, STONE_DARK), P('box', 0, 0.48, 0, 2.0, 0.56, 0.88, STONE),
      P('box', 0, 0.82, 0, 2.1, 0.14, 0.96, tone(STONE, 1.08)), P('box', 0, 0.92, 0, 1.65, 0.08, 0.54, tone(STONE, 1.14)),
      P('box', 0, 0.97, 0, 0.08, 0.03, 0.36, BRASS), P('box', 0, 0.97, 0, 0.24, 0.03, 0.08, BRASS),
    ],
  },
  gravestone: {
    parts: [
      P('box', 0, 0.08, 0, 0.74, 0.16, 0.42, STONE_DARK), P('box', 0, 0.58, 0, 0.58, 0.88, 0.14, STONE),
      P('cyl', 0, 1.02, 0, 0.56, 0.14, 0.14, tone(STONE, 0.95), 0, Math.PI / 2),
      P('box', 0, 0.68, 0.075, 0.06, 0.26, 0.02, STONE_DARK), P('box', 0, 0.73, 0.075, 0.18, 0.06, 0.02, STONE_DARK),
    ],
  },
  screen: {
    parts: [
      P('box', 0, 1.05, 0, 2.3, 2.1, 0.14, STONE_DARK),
      P('box', -0.7, 1.0, 0, 0.36, 1.2, 0.18, STONE),
      P('box', 0.7, 1.0, 0, 0.36, 1.2, 0.18, STONE),
      P('box', 0, 2.02, 0, 2.4, 0.16, 0.2, STONE),
    ],
  },
  // THE HOUSES OF WORSHIP's own pieces (bug batch 11-21 P10, backend db/religious_plan.py; sizes there in
  // SIZES). A lectern was drawn as a crate before (no row named it).
  // The reading desk on its post: a turned post on a cross foot, the desk with its book and a lip to hold it.
  lectern: {
    parts: [
      P('box', 0, 0.04, 0, 0.6, 0.08, 0.14, WOOD_DARK),
      P('box', 0, 0.04, 0, 0.14, 0.08, 0.5, WOOD_DARK),
      P('cyl', 0, 0.58, 0, 0.1, 1.0, 0.1, WOOD),
      P('box', 0, 1.12, 0, 0.6, 0.08, 0.46, WOOD_DARK),
      P('box', 0, 1.2, 0.2, 0.6, 0.08, 0.05, WOOD),
      P('box', 0, 1.185, -0.02, 0.44, 0.05, 0.32, LINEN),
      P('box', 0, 1.215, -0.02, 0.02, 0.012, 0.3, CLOTH_RED),
    ],
  },
  // The preacher's pulpit: a panelled wooden drum on a stone foot, its book board to the front, three steps behind.
  pulpit: {
    parts: [
      P('cyl', 0, 0.3, 0, 0.9, 0.6, 0.9, STONE),
      P('cyl', 0, 1.05, 0, 1.0, 0.9, 1.0, WOOD),
      P('cyl', 0, 1.52, 0, 1.08, 0.06, 1.08, WOOD_DARK),
      P('box', 0, 1.5, 0.44, 0.5, 0.06, 0.22, WOOD_DARK),
      P('box', 0, 0.12, -0.72, 0.6, 0.24, 0.34, STONE_DARK),
      P('box', 0, 0.36, -0.62, 0.6, 0.24, 0.3, STONE_DARK),
      P('box', 0, 0.6, -0.54, 0.6, 0.24, 0.24, STONE_DARK),
    ],
  },
  // The minbar: a straight stair of wooden treads rising to the speaker's seat under a little dome, a gate at its foot.
  minbar: {
    parts: [
      P('box', 0, 0.16, 0.9, 0.9, 0.32, 0.5, WOOD),
      P('box', 0, 0.48, 0.45, 0.9, 0.32, 0.5, WOOD),
      P('box', 0, 0.8, 0.0, 0.9, 0.32, 0.5, WOOD),
      P('box', 0, 1.12, -0.45, 0.9, 0.32, 0.5, WOOD),
      P('box', 0, 0.72, -0.72, 0.9, 1.44, 0.8, WOOD_DARK),
      P('box', -0.48, 1.0, 0.1, 0.06, 1.6, 2.4, WOOD_DARK),
      P('box', 0.48, 1.0, 0.1, 0.06, 1.6, 2.4, WOOD_DARK),
      P('box', 0, 2.2, -0.72, 0.8, 0.08, 0.7, GOLD),
      P('sphere', 0, 2.42, -0.72, 0.6, 0.4, 0.6, WOOD),
      P('box', 0, 1.0, 1.22, 0.9, 2.0, 0.08, WOOD_DARK),
    ],
  },
  // A prayer rug laid on the floor: a field, a border and the niche woven at its head (toward -z, the qibla's way
  // when it faces the far wall). Flat: it blocks nothing.
  prayer_rug: {
    foot: null,
    parts: [
      P('box', 0, 0.012, 0, 0.86, 0.024, 1.44, CLOTH_RED),
      P('box', 0, 0.026, 0.02, 0.66, 0.006, 1.2, '#5A2A24'),
      P('box', 0, 0.031, -0.46, 0.3, 0.006, 0.3, GOLD),
    ],
  },
  // One leaf of an Orthodox icon screen (the iconostasis: two flank the royal doors): a dark wooden frame with two
  // tiers of gilded icons, a cornice over them.
  icon_screen: {
    parts: [
      P('box', 0, 1.2, 0, 1.5, 2.4, 0.12, WOOD_DARK),
      P('box', -0.36, 1.75, 0.07, 0.56, 0.8, 0.02, GOLD),
      P('box', 0.36, 1.75, 0.07, 0.56, 0.8, 0.02, GOLD),
      P('box', -0.36, 0.85, 0.07, 0.56, 0.8, 0.02, GOLD),
      P('box', 0.36, 0.85, 0.07, 0.56, 0.8, 0.02, GOLD),
      P('box', -0.36, 1.68, 0.085, 0.36, 0.5, 0.01, CLOTH_RED),
      P('box', 0.36, 1.68, 0.085, 0.36, 0.5, 0.01, CLOTH_BLUE),
      P('box', -0.36, 0.78, 0.085, 0.36, 0.5, 0.01, CLOTH_BLUE),
      P('box', 0.36, 0.78, 0.085, 0.36, 0.5, 0.01, CLOTH_RED),
      P('box', 0, 2.48, 0, 1.62, 0.16, 0.2, WOOD),
    ],
  },
  // A felt mat about the fire (the Tengri lodge): grey-white felt with a dark stitched border.
  felt_mat: {
    foot: null,
    parts: [
      P('box', 0, 0.015, 0, 1.18, 0.03, 1.76, '#B8AE9A'),
      P('box', 0, 0.033, 0, 0.98, 0.006, 1.56, '#6E5B42'),
      P('box', 0, 0.037, 0, 0.86, 0.006, 1.44, '#C9BFA8'),
    ],
  },
  // The bimah: a raised wooden platform with a rail round it and the reading desk at its far side, two steps up.
  bimah: {
    parts: [
      P('box', 0, 0.2, 0, 2.5, 0.4, 1.9, WOOD),
      P('box', 0, 0.41, 0, 2.4, 0.02, 1.8, CLOTH_BLUE),
      P('box', -1.2, 0.85, 0, 0.06, 0.9, 1.9, WOOD_DARK),
      P('box', 1.2, 0.85, 0, 0.06, 0.9, 1.9, WOOD_DARK),
      P('box', 0, 0.85, -0.92, 2.46, 0.9, 0.06, WOOD_DARK),
      P('box', 0, 0.95, -0.5, 1.2, 0.08, 0.6, WOOD_DARK),
      P('box', 0, 0.68, -0.5, 1.1, 0.48, 0.5, WOOD),
      P('box', 0, 0.1, 1.08, 0.9, 0.2, 0.3, WOOD_DARK),
    ],
  },
  fountain: {
    parts: [
      P('cyl', 0, 0.18, 0, 1.6, 0.36, 1.6, STONE),
      P('cyl', 0, 0.36, 0, 1.35, 0.06, 1.35, WATER),
      P('cyl', 0, 0.6, 0, 0.24, 0.9, 0.24, STONE_DARK),
      P('cyl', 0, 1.05, 0, 0.7, 0.14, 0.7, STONE),
    ],
  },
  pool: {
    parts: [
      P('cyl', 0, 0.16, 0, 2.1, 0.32, 2.1, STONE),
      P('cyl', 0, 0.33, 0, 1.85, 0.06, 1.85, WATER),
    ],
  },
  millstone: {
    parts: [
      P('cyl', 0, 0.15, 0, 1.5, 0.3, 1.5, STONE_DARK),
      P('cyl', 0, 0.45, 0, 1.4, 0.3, 1.4, STONE),
      P('box', 0, 0.7, 0, 0.2, 0.24, 0.2, WOOD_DARK),
    ],
  },
  hopper: {
    parts: [
      P('cone', 0, 1.15, 0, 1.2, 0.9, 1.2, WOOD, 0, Math.PI),
      P('box', -0.5, 0.55, -0.5, 0.1, 1.1, 0.1, WOOD_DARK),
      P('box', 0.5, 0.55, -0.5, 0.1, 1.1, 0.1, WOOD_DARK),
      P('box', -0.5, 0.55, 0.5, 0.1, 1.1, 0.1, WOOD_DARK),
      P('box', 0.5, 0.55, 0.5, 0.1, 1.1, 0.1, WOOD_DARK),
      P('box', 0, 0.35, 0, 0.3, 0.7, 0.3, WOOD_LIGHT),
    ],
  },
  axle: {
    parts: [
      P('cyl', 0, 1.0, 0, 0.34, 2.1, 0.34, WOOD, 0, Math.PI / 2),
      P('box', -0.85, 0.5, 0, 0.16, 1.0, 0.5, WOOD_DARK),
      P('box', 0.85, 0.5, 0, 0.16, 1.0, 0.5, WOOD_DARK),
      P('cyl', 0.3, 1.0, 0, 0.8, 0.18, 0.8, WOOD_DARK, 0, Math.PI / 2),
    ],
  },
  winch: {
    parts: [
      P('cyl', 0, 0.85, 0, 0.6, 1.3, 0.6, WOOD, 0, Math.PI / 2),
      P('box', -0.75, 0.45, 0, 0.16, 0.9, 0.55, WOOD_DARK),
      P('box', 0.75, 0.45, 0, 0.16, 0.9, 0.55, WOOD_DARK),
      P('box', 0.85, 0.85, 0.25, 0.08, 0.08, 0.5, IRON),
      P('box', 0, 0.85, 0, 0.06, 1.5, 0.06, IRON, 0, Math.PI / 2),
    ],
  },
  stall: {
    parts: [
      P('box', -0.9, 0.55, 0, 0.1, 1.1, 1.8, WOOD),
      P('box', 0.9, 0.55, 0, 0.1, 1.1, 1.8, WOOD),
      P('box', 0, 0.55, -0.85, 1.9, 1.1, 0.1, WOOD),
      P('box', 0, 0.08, 0.2, 1.6, 0.16, 1.2, STRAW),
    ],
  },
  horse: {
    parts: [
      // Torso / barrel
      P('box', 0, 0.95, 0, 0.62, 0.60, 1.40, WOOD),
      // 4 legs
      P('box', -0.22, 0.44, 0.48, 0.12, 0.88, 0.14, WOOD_DARK),
      P('box', 0.22, 0.44, 0.48, 0.12, 0.88, 0.14, WOOD_DARK),
      P('box', -0.22, 0.44, -0.48, 0.12, 0.88, 0.14, WOOD_DARK),
      P('box', 0.22, 0.44, -0.48, 0.12, 0.88, 0.14, WOOD_DARK),
      // Hooves
      P('box', -0.22, 0.05, 0.48, 0.14, 0.10, 0.16, IRON),
      P('box', 0.22, 0.05, 0.48, 0.14, 0.10, 0.16, IRON),
      P('box', -0.22, 0.05, -0.48, 0.14, 0.10, 0.16, IRON),
      P('box', 0.22, 0.05, -0.48, 0.14, 0.10, 0.16, IRON),
      // Neck (reaching forward and up toward +Z)
      P('box', 0, 1.35, 0.68, 0.26, 0.55, 0.36, WOOD, -0.6),
      // Head
      P('box', 0, 1.52, 0.92, 0.22, 0.30, 0.42, WOOD, 0.2),
      // Ears
      P('cone', -0.08, 1.72, 0.86, 0.08, 0.15, 0.08, WOOD_DARK),
      P('cone', 0.08, 1.72, 0.86, 0.08, 0.15, 0.08, WOOD_DARK),
      // Mane
      P('box', 0, 1.45, 0.62, 0.08, 0.50, 0.22, WOOD_DARK, -0.6),
      // Tail
      P('box', 0, 0.78, -0.74, 0.10, 0.55, 0.10, WOOD_DARK, 0.25),
      // Blanket and saddle
      P('box', 0, 1.05, 0.02, 0.66, 0.42, 0.70, CLOTH_RED),
      P('box', 0, 1.15, 0.02, 0.48, 0.12, 0.48, WOOD_DARK),
    ],
  },
  tapestry: {
    parts: [
      P('cyl', 0, 2.15, 0, 0.08, 1.9, 0.08, WOOD_DARK, 0, Math.PI / 2),
      P('box', 0, 1.2, 0, 1.7, 1.85, 0.05, CLOTH_RED),
      P('box', 0, 1.2, 0.035, 1.2, 1.3, 0.02, CLOTH_BLUE),
      P('box', 0, 1.2, 0.055, 0.6, 0.7, 0.02, GOLD),
    ],
  },
  basin: {
    parts: [
      P('box', 0, 0.42, 0, 0.5, 0.84, 0.5, WOOD),
      P('cyl', 0, 0.9, 0, 0.62, 0.18, 0.62, IRON),
      P('cyl', 0, 0.96, 0, 0.5, 0.05, 0.5, WATER),
    ],
  },
  anvil: {
    parts: [
      P('box', 0, 0.25, 0, 0.55, 0.5, 0.6, WOOD_DARK),
      P('box', 0, 0.62, 0, 0.72, 0.26, 0.36, IRON),
      P('cone', 0.5, 0.62, 0, 0.3, 0.26, 0.26, IRON, 0, -Math.PI / 2),
      P('box', 0, 0.5, 0, 0.4, 0.14, 0.3, IRON),
    ],
  },
  wellhead: {
    parts: [
      P('cyl', 0, 0.3, 0, 1.15, 0.6, 1.15, STONE),
      P('cyl', 0, 0.62, 0, 0.85, 0.06, 0.85, '#20242C'),
      P('box', -0.62, 0.85, 0, 0.11, 1.7, 0.11, WOOD_DARK),
      P('box', 0.62, 0.85, 0, 0.11, 1.7, 0.11, WOOD_DARK),
      P('cyl', 0, 1.45, 0, 0.14, 1.3, 0.14, WOOD, 0, Math.PI / 2),
      P('pyramid', 0, 1.85, 0, 1.3, 0.5, 1.3, WOOD_DARK),
    ],
  },
  dais: {
    parts: [
      P('box', 0, 0.11, 0, 2.8, 0.22, 1.9, WOOD_DARK),
      P('box', 0, 0.055, 1.15, 1.3, 0.11, 0.5, WOOD),
    ],
  },
  kennel: {
    parts: [
      P('box', 0, 0.38, 0, 0.95, 0.76, 1.15, WOOD),
      P('pyramid', 0, 0.95, 0, 1.05, 0.45, 1.25, WOOD_DARK),
      P('box', 0, 0.3, 0.56, 0.45, 0.5, 0.06, '#20242C'),
      P('box', 0, 0.02, 0.85, 1.1, 0.06, 0.5, STRAW),
    ],
  },
  firewood: {
    parts: [
      // Two logs END TO END on one axis (rz turns them along x), meeting at
      // x = 0: they used to run 0.49 m into each other, every facet of the
      // overlap shared by both, and the pile flickered light and dark in every
      // hearth (zfight bench, 2026-09-23). Same length end to end.
      P('cyl', -0.3025, 0.14, 0, 0.26, 0.605, 0.26, WOOD, 0, Math.PI / 2),
      P('cyl', 0.3025, 0.14, 0, 0.26, 0.605, 0.26, WOOD_DARK, 0, Math.PI / 2),
      P('cyl', 0, 0.38, 0, 0.26, 0.8, 0.26, WOOD_LIGHT, 0, Math.PI / 2),
    ],
  },
  celldoor: {
    parts: [
      P('box', -0.55, 1.05, 0, 0.14, 2.1, 0.14, IRON),
      P('box', 0.55, 1.05, 0, 0.14, 2.1, 0.14, IRON),
      P('box', 0, 2.05, 0, 1.25, 0.14, 0.14, IRON),
      P('box', -0.28, 1.0, 0, 0.05, 1.95, 0.05, IRON),
      P('box', 0, 1.0, 0, 0.05, 1.95, 0.05, IRON),
      P('box', 0.28, 1.0, 0, 0.05, 1.95, 0.05, IRON),
      P('box', 0, 1.1, 0, 1.1, 0.06, 0.06, IRON),
    ],
  },
  // A three-legged stool: a thick round seat on splayed legs, a ring of
  // stretchers low between them. The seat top stays at 0.455.
  stool: {
    parts: [
      P('cyl', 0, 0.42, 0, 0.42, 0.07, 0.42, WOOD_LIGHT),
      deco(P('cyl', 0, 0.375, 0, 0.36, 0.02, 0.36, tone(WOOD_LIGHT, 0.85))),
      ...[0, 1, 2].map((i) => {
        const a = (i / 3) * Math.PI * 2 + Math.PI / 2;
        return seg('cyl', [Math.cos(a) * 0.09, 0.39, Math.sin(a) * 0.09], [Math.cos(a) * 0.17, 0.0, Math.sin(a) * 0.17], 0.055, WOOD_DARK);
      }),
      ...[0, 1, 2].map((i) => {
        const a0 = (i / 3) * Math.PI * 2 + Math.PI / 2;
        const a1 = ((i + 1) / 3) * Math.PI * 2 + Math.PI / 2;
        const r = 0.145;
        return deco(seg('cyl', [Math.cos(a0) * r, 0.13, Math.sin(a0) * r], [Math.cos(a1) * r, 0.13, Math.sin(a1) * r], 0.03, WOOD));
      }),
    ],
  },
  // A plank bench on two splayed slab ends, a stretcher wedged through both
  // and an apron under each long edge. The seat plank is the seat (0.46).
  bench: {
    parts: [
      P('box', 0, 0.42, 0, 1.6, 0.08, 0.4, WOOD_LIGHT),
      P('box', -0.62, 0.19, 0, 0.06, 0.38, 0.34, WOOD_DARK, 0, -0.12),
      P('box', 0.62, 0.19, 0, 0.06, 0.38, 0.34, WOOD_DARK, 0, 0.12),
      deco(P('box', 0, 0.345, 0.16, 1.18, 0.07, 0.03, WOOD)),
      deco(P('box', 0, 0.345, -0.16, 1.18, 0.07, 0.03, WOOD)),
      deco(P('box', 0, 0.15, 0, 1.38, 0.06, 0.05, WOOD)),
      deco(P('box', -0.71, 0.15, 0, 0.03, 0.09, 0.025, WOOD_LIGHT)),
      deco(P('box', 0.71, 0.15, 0, 0.03, 0.09, 0.025, WOOD_LIGHT)),
    ],
  },
  // A camp's log bench: a log hewn flat along its top, bedded on two stumps.
  // 1.9 m long, because SpotManager seats a bench's three at -0.85, 0 and
  // +0.85 along it — the 1.6 m plank bench put its two end sitters half off
  // the wood. The hewn slab is the seat (propSurfaces reads 0.47); the round
  // log sits a centimetre under it so the two never fight for the same pixel.
  logbench: {
    mat: 'wood',
    parts: [
      P('cyl', -0.62, 0.15, 0, 0.3, 0.3, 0.3, BARK),
      P('cyl', 0.62, 0.15, 0, 0.3, 0.3, 0.3, BARK),
      P('cyl', 0, 0.3, 0, 0.32, 1.9, 0.32, BARK, 0, Math.PI / 2),
      P('box', 0, 0.43, 0, 1.86, 0.08, 0.24, HEWN),
      deco(P('cyl', -0.951, 0.3, 0, 0.3, 0.012, 0.3, END_GRAIN, 0, Math.PI / 2)),
      deco(P('cyl', 0.951, 0.3, 0, 0.3, 0.012, 0.3, END_GRAIN, 0, Math.PI / 2)),
    ],
  },
  cupboard: {
    parts: [
      P('box', 0, 0.95, 0, 1.15, 1.9, 0.5, WOOD),
      P('box', 0, 1.93, 0, 1.24, 0.08, 0.56, WOOD_DARK),
      P('box', 0, 0.06, 0, 1.24, 0.12, 0.56, WOOD_DARK),
      P('box', 0, 0.98, 0.255, 0.05, 1.72, 0.02, WOOD_DARK),
      P('box', -0.12, 1.0, 0.27, 0.05, 0.16, 0.03, IRON),
      P('box', 0.12, 1.0, 0.27, 0.05, 0.16, 0.03, IRON),
    ],
  },
  dresser: {
    parts: [
      P('box', 0, 0.5, 0, 1.25, 1.0, 0.55, WOOD),
      P('box', 0, 1.02, 0, 1.32, 0.07, 0.62, WOOD_DARK),
      P('box', 0, 0.34, 0.28, 1.12, 0.03, 0.02, WOOD_DARK),
      P('box', 0, 0.67, 0.28, 1.12, 0.03, 0.02, WOOD_DARK),
      P('box', -0.28, 0.5, 0.29, 0.1, 0.06, 0.03, IRON),
      P('box', 0.28, 0.5, 0.29, 0.1, 0.06, 0.03, IRON),
    ],
  },
  spinwheel: {
    parts: [
      P('cyl', -0.25, 0.72, 0, 1.0, 0.09, 1.0, WOOD, 0, Math.PI / 2),
      P('cyl', -0.25, 0.72, 0, 0.18, 0.16, 0.18, WOOD_DARK, 0, Math.PI / 2),
      P('box', 0.22, 0.4, 0, 0.85, 0.07, 0.42, WOOD_LIGHT),
      P('box', 0.02, 0.2, -0.13, 0.07, 0.4, 0.07, WOOD_DARK),
      P('box', 0.5, 0.2, -0.13, 0.07, 0.4, 0.07, WOOD_DARK),
      P('box', 0.26, 0.2, 0.14, 0.07, 0.4, 0.07, WOOD_DARK),
      P('box', 0.52, 0.62, 0, 0.06, 0.4, 0.06, WOOD_DARK),
      P('sphere', 0.52, 0.9, 0, 0.22, 0.26, 0.22, LINEN),
    ],
  },
  loom: {
    parts: [
      P('box', -0.7, 0.8, 0, 0.1, 1.6, 0.12, WOOD_DARK),
      P('box', 0.7, 0.8, 0, 0.1, 1.6, 0.12, WOOD_DARK),
      P('box', 0, 1.52, 0, 1.5, 0.12, 0.14, WOOD),
      P('box', 0, 0.25, 0, 1.5, 0.12, 0.14, WOOD),
      P('box', 0, 0.9, 0, 1.3, 1.14, 0.04, LINEN),
      P('box', 0, 0.52, 0.035, 1.3, 0.4, 0.03, CLOTH_BLUE),
    ],
  },
  cradle: {
    parts: cradleParts(false, CLOTH_BLUE, LINEN),
  },
  // A babe in arms, asleep: bound linen and a small head, and nothing else.
  // A child under two is not a FIGURE in this client — no wisp, no dye, no
  // nameplate, no pick target, nothing that can be walked up to and spoken
  // with. She is a bundle laid on a surface, and the surface she is laid on
  // is what the player right-clicks. Modelled about the origin so it can be
  // dropped straight onto a station's `surfaceY`, cradle or mattress alike.
  swaddle: {
    parts: [
      P('sphere', 0, 0.07, 0, 0.26, 0.13, 0.52, LINEN),
      P('sphere', 0, 0.09, -0.22, 0.17, 0.17, 0.17, LINEN),
      P('box', 0, 0.08, 0.06, 0.24, 0.02, 0.3, CLOTH_BLUE),
    ],
  },
  sack: {
    parts: [
      P('sphere', 0, 0.3, 0, 0.62, 0.58, 0.62, BURLAP),
      P('cyl', 0, 0.6, 0, 0.18, 0.16, 0.18, WOOD_DARK),
    ],
  },
  sackpile: {
    parts: [
      P('sphere', -0.25, 0.28, 0.1, 0.6, 0.55, 0.6, BURLAP),
      P('sphere', 0.3, 0.26, -0.12, 0.55, 0.5, 0.55, STRAW),
      P('sphere', 0.02, 0.66, 0, 0.5, 0.46, 0.5, BURLAP),
      P('cyl', 0.02, 0.92, 0, 0.14, 0.12, 0.14, WOOD_DARK),
    ],
  },
  basket: {
    parts: [
      P('cyl', 0, 0.18, 0, 0.6, 0.36, 0.6, WOOD_LIGHT),
      P('cyl', 0, 0.37, 0, 0.66, 0.07, 0.66, WOOD),
      P('sphere', 0, 0.42, 0, 0.46, 0.2, 0.46, STRAW),
    ],
  },
  cookpot: {
    parts: [
      P('sphere', 0, 0.4, 0, 0.66, 0.5, 0.66, IRON),
      P('cyl', 0, 0.58, 0, 0.5, 0.09, 0.5, IRON),
      P('box', -0.2, 0.12, -0.14, 0.06, 0.24, 0.06, IRON),
      P('box', 0.2, 0.12, -0.14, 0.06, 0.24, 0.06, IRON),
      P('box', 0, 0.12, 0.22, 0.06, 0.24, 0.06, IRON),
    ],
    // Embers under the pot.
    lights: [{ x: 0, y: 0.04, z: 0, kind: 'embers' }],
  },
  herbs: { parts: herbsParts() },
  candlestand: {
    parts: candleStandParts(),
    lights: [onWick(-0.3, 1.545, 0, 0.19), onWick(0, 1.635, 0, 0.23), onWick(0.3, 1.545, 0, 0.16)],
  },
  candelabrum: {
    parts: candelabrumParts(),
    lights: CANDELABRUM_SOCKETS.map(([x, y, h]) => onWick(x, y, 0, h)),
  },
  // A peeled rush in tallow, held in an iron clip on a stand: the poor
  // household's light.
  rushlight: {
    parts: [
      P('box', 0, 0.04, 0, 0.24, 0.08, 0.24, WOOD_DARK),
      P('cyl', 0, 0.56, 0, 0.026, 0.98, 0.026, IRON),
      P('sphere', 0, 1.04, 0, 0.045, 0.045, 0.045, IRON),
      seg('box', [0, 1.05, 0.012], [0.055, 1.1, 0.012], 0.016, IRON),
      seg('box', [0, 1.05, -0.012], [0.055, 1.1, -0.012], 0.016, IRON),
      deco(seg('cyl', [0.03, 1.07, 0], [0.24, 1.33, 0], 0.012, STRAW)),
    ],
    lights: [{ x: 0.245, y: 1.335, z: 0, kind: 'rushlight' }],
  },
  // A heap of loose hay, low and lumpy, its stalks sticking out (two smooth
  // pale balls read as one giant yellow blob in the alpine byre: the
  // orchestrator's look at the P1 bench). The same 1.5 x 1.3 m footprint.
  haypile: {
    parts: [
      P('sphere', 0, 0.08, 0, 1.5, 0.42, 1.3, tone(STRAW, 0.76)),
      P('sphere', 0.3, 0.19, 0.15, 0.92, 0.24, 0.72, tone(STRAW, 0.84)),
      P('sphere', -0.32, 0.17, -0.18, 0.88, 0.22, 0.66, tone(STRAW, 0.7)),
      P('sphere', -0.1, 0.26, 0.12, 0.72, 0.2, 0.56, tone(STRAW, 0.8)),
      P('sphere', 0.2, 0.15, -0.36, 0.62, 0.16, 0.44, tone(STRAW, 0.66)),
      ...([
        [0.62, 0.12, 0.1, 0.4, 0.3], [-0.6, 0.1, -0.15, -0.5, 0.25], [0.1, 0.14, 0.58, 1.3, 0.35],
        [-0.2, 0.13, -0.55, 2.2, 0.3], [0.45, 0.24, -0.05, 0.9, 0.5], [-0.38, 0.24, 0.25, 2.8, 0.45],
        [0.05, 0.33, 0.0, 1.9, 0.4],
      ] as [number, number, number, number, number][]).map(([x, y, z, ry, rz]) =>
        deco(P('box', x, y, z, 0.42, 0.012, 0.012, tone(STRAW, 0.95), ry, rz))),
    ],
  },
  // A traveller's bed on the ground: an oiled hide, a wool blanket with the
  // linen turned down over it, a cloak rolled for a pillow and strapped.
  // THE PILLOW ROLL IS LOAD-BEARING: it is the only part tall enough for
  // propFootprint, and so the nav block and a bed-sitter's foot-edge contact
  // (SpotManager) are measured off it — it keeps the old roll's size and
  // place. The blanket top (0.17) is the deck a sleeper lies at, as the old
  // linen's was (0.175).
  bedroll: {
    mat: 'canvas',
    parts: [
      P('box', 0, 0.02, 0.02, 0.84, 0.04, 1.98, '#5C4A35'),
      P('box', 0, 0.12, 0.22, 0.74, 0.1, 1.5, BLANKET),
      P('box', 0, 0.176, -0.42, 0.76, 0.014, 0.22, LINEN),
      deco(P('box', 0, 0.172, 0.6, 0.745, 0.008, 0.07, BLANKET_BAND)),
      deco(P('box', 0, 0.172, 0.74, 0.745, 0.008, 0.05, BLANKET_BAND)),
      P('cyl', 0, 0.14, -0.72, 0.26, 0.62, 0.26, CLOAK_ROLL, 0, Math.PI / 2),
      deco(P('cyl', -0.18, 0.14, -0.72, 0.275, 0.035, 0.275, PEG, 0, Math.PI / 2)),
      deco(P('cyl', 0.18, 0.14, -0.72, 0.275, 0.035, 0.275, PEG, 0, Math.PI / 2)),
    ],
  },
  // The attendant's pallet by day: rolled and tied — a tidy bundle instead
  // of a bed across the floor. The roll lies along local X; its two burlap
  // ties are bands ROUND it (they stood as plates beside it, 5 cm off its
  // sides, until castle-beds round 4 stacked rolls side by side on a rack).
  palletroll: {
    parts: [
      P('cyl', 0, 0.17, 0, 0.34, 0.8, 0.34, STRAW, 0, Math.PI / 2),
      P('box', -0.22, 0.17, 0, 0.06, 0.37, 0.37, BURLAP),
      P('box', 0.22, 0.17, 0, 0.06, 0.37, 0.37, BURLAP),
    ],
  },
  // THE ROLLS ARE PUT AWAY (backend room_catalog.rack_spot; user 11-05:
  // "a pile on a shelf unit"): an open shelf unit against the wall (back at
  // -Z), 1.3 wide and 0.84 deep, on which a common room's rolled pallets are
  // stacked by day, three to a shelf, front to back (InteriorTier
  // ROLL_RACK_SLOTS). Empty at night, when the pallets are laid out. The
  // rolls are their own palletroll props, not parts of this one.
  rollrack: {
    parts: [
      // four corner posts
      P('box', -0.62, 0.67, -0.38, 0.06, 1.34, 0.06, WOOD_DARK),
      P('box', 0.62, 0.67, -0.38, 0.06, 1.34, 0.06, WOOD_DARK),
      P('box', -0.62, 0.67, 0.38, 0.06, 1.34, 0.06, WOOD_DARK),
      P('box', 0.62, 0.67, 0.38, 0.06, 1.34, 0.06, WOOD_DARK),
      // the bottom board, two shelves and the top (their tops at 0.06,
      // 0.48, 0.90 and 1.32: ROLL_RACK_SLOTS stands the rolls on them)
      P('box', 0, 0.04, 0, 1.3, 0.04, 0.84, WOOD),
      P('box', 0, 0.46, 0, 1.3, 0.04, 0.84, tone(WOOD, 0.94)),
      P('box', 0, 0.88, 0, 1.3, 0.04, 0.84, WOOD),
      P('box', 0, 1.3, 0, 1.3, 0.04, 0.84, tone(WOOD, 0.94)),
      // side and back rails holding it square
      deco(P('box', -0.62, 0.69, 0, 0.04, 0.05, 0.8, WOOD_DARK)),
      deco(P('box', 0.62, 0.69, 0, 0.04, 0.05, 0.8, WOOD_DARK)),
      deco(P('box', 0, 1.1, -0.4, 1.2, 0.05, 0.03, WOOD_DARK)),
      deco(P('box', 0, 0.27, -0.4, 1.2, 0.05, 0.03, WOOD_DARK)),
    ],
  },
  // A candle on an iron bracket, the plate on the wall's face (local z 0).
  sconce: {
    wallMount: true,
    parts: [
      P('box', 0, 1.62, 0.0125, 0.14, 0.44, 0.025, IRON),
      deco(P('sphere', 0, 1.86, 0.02, 0.06, 0.06, 0.03, IRON)),
      seg('box', [0, 1.48, 0.02], [0, 1.575, 0.2], 0.028, IRON),
      P('cyl', 0, 1.585, 0.2, 0.12, 0.022, 0.12, IRON),
      ...candle(0, 1.596, 0.2, 0.2, 0.06),
    ],
    lights: [onWick(0, 1.596, 0.2, 0.2)],
  },
  // An iron ring on a strap holds a wrapped torch, leaning out from the wall.
  torchbracket: {
    wallMount: true,
    parts: [
      P('box', 0, 1.46, 0.015, 0.1, 0.5, 0.03, IRON),
      seg('box', [0, 1.4, 0.03], [0, 1.4, 0.22], 0.035, IRON),
      P('ring', 0, 1.42, 0.235, 0.13, 0.2, 0.13, IRON),
      seg('cyl', [0, 1.14, 0.17], [0, 1.68, 0.3], 0.045, WOOD),
      seg('cyl', [0, 1.635, 0.29], [0, 1.67, 0.298], 0.082, TOW),
      seg('cyl', [0, 1.665, 0.297], [0, 1.79, 0.328], 0.074, PITCH),
    ],
    lights: [{ x: 0, y: 1.8, z: 0.33, kind: 'torch' }],
  },
  hanginglamp: {
    wallMount: true,
    parts: hangingLampParts(false),
    lights: [{ x: 0, y: 1.97, z: 0.46, kind: 'lamp' }],
  },
  sanctuarylamp: {
    wallMount: true,
    parts: hangingLampParts(true),
    lights: [{ x: 0, y: 2.07, z: 0.46, kind: 'sanctuary' }],
  },
  lantern: {
    wallMount: true,
    standing: 'lanternpost',
    parts: lanternParts(),
    lights: [{ x: 0, y: LANTERN_AT.y - 0.06, z: LANTERN_AT.z, kind: 'lantern' }],
  },
  lanternpost: {
    parts: lanternPostParts(),
    lights: [{ x: 0, y: LANTERN_POST_AT.y - 0.06, z: LANTERN_POST_AT.z, kind: 'lantern' }],
  },
  cresset: {
    parts: cressetParts(),
    lights: [{ x: 0, y: 1.76, z: 0, kind: 'cresset' }],
  },
  stallred: { parts: stallParts(CLOTH_RED, PRODUCE_RED, PRODUCE_GREEN) },
  stallblue: { parts: stallParts(CLOTH_BLUE, SILVER, SILVER) },
  stallgreen: { parts: stallParts(HERB, PRODUCE_GREEN, PRODUCE_ORANGE) },
  stallstripe: { parts: stallParts(GOLD, PRODUCE_ORANGE, PRODUCE_RED) },
  producecrate: {
    parts: [
      P('box', 0, 0.3, 0, 0.72, 0.6, 0.6, WOOD),
      P('box', -0.34, 0.3, -0.28, 0.07, 0.6, 0.07, WOOD_DARK),
      P('box', 0.34, 0.3, -0.28, 0.07, 0.6, 0.07, WOOD_DARK),
      P('box', -0.34, 0.3, 0.28, 0.07, 0.6, 0.07, WOOD_DARK),
      P('box', 0.34, 0.3, 0.28, 0.07, 0.6, 0.07, WOOD_DARK),
      P('sphere', -0.15, 0.66, -0.08, 0.26, 0.22, 0.26, PRODUCE_GREEN),
      P('sphere', 0.16, 0.64, 0.1, 0.24, 0.2, 0.24, PRODUCE_RED),
      P('sphere', -0.02, 0.62, 0.16, 0.22, 0.18, 0.22, PRODUCE_ORANGE),
    ],
  },
  // An open crate packed with fish lying side by side, down inside its rim.
  // (Three bright slabs crossed on a lid read as a white Y on every chest
  // in a dim shack: the orchestrator's look at the P1 bench.)
  fishcrate: {
    parts: [
      P('box', 0, 0.19, 0, 0.8, 0.38, 0.6, WOOD),
      P('box', 0, 0.43, -0.28, 0.8, 0.14, 0.04, WOOD_DARK),
      P('box', 0, 0.43, 0.28, 0.8, 0.14, 0.04, WOOD_DARK),
      P('box', -0.38, 0.43, 0, 0.04, 0.14, 0.6, WOOD_DARK),
      P('box', 0.38, 0.43, 0, 0.04, 0.14, 0.6, WOOD_DARK),
      ...([
        [-0.04, -0.19, 0.08, '#7D8A8E', 1],
        [0.05, -0.095, -0.06, '#6C787B', -1],
        [-0.03, 0, 0.1, '#87928F', 1],
        [0.04, 0.095, -0.09, '#737F84', -1],
        [-0.05, 0.19, 0.05, '#7F8B86', 1],
      ] as [number, number, number, string, number][]).flatMap(([x, z, ry, c, dir]) => [
        P('sphere', x, 0.405, z, 0.4, 0.07, 0.1, c, ry),
        deco(P('box', x + dir * 0.22, 0.405, z - dir * 0.22 * Math.sin(ry), 0.07, 0.025, 0.09, tone(c, 0.8), ry)),
      ]),
    ],
  },
  noticeboard: {
    parts: [
      P('box', -0.6, 0.95, 0, 0.11, 1.9, 0.11, WOOD_DARK),
      P('box', 0.6, 0.95, 0, 0.11, 1.9, 0.11, WOOD_DARK),
      P('box', 0, 1.35, 0, 1.5, 0.9, 0.08, WOOD),
      P('box', 0, 1.85, 0, 1.62, 0.12, 0.14, WOOD_DARK),
      P('box', -0.35, 1.4, 0.05, 0.3, 0.4, 0.02, WHITE, 0.04),
      P('box', 0.15, 1.32, 0.05, 0.34, 0.44, 0.02, LINEN, -0.06),
      P('box', 0.5, 1.45, 0.05, 0.24, 0.3, 0.02, WHITE, 0.09),
    ],
  },
  cart: {
    parts: [
      P('box', 0, 0.55, 0, 1.1, 0.12, 1.8, WOOD),
      P('box', -0.52, 0.75, 0, 0.06, 0.3, 1.8, WOOD_LIGHT),
      P('box', 0.52, 0.75, 0, 0.06, 0.3, 1.8, WOOD_LIGHT),
      P('box', 0, 0.75, -0.87, 1.1, 0.3, 0.06, WOOD_LIGHT),
      P('cyl', -0.62, 0.35, 0.3, 0.7, 0.1, 0.7, WOOD_DARK, 0, Math.PI / 2),
      P('cyl', 0.62, 0.35, 0.3, 0.7, 0.1, 0.7, WOOD_DARK, 0, Math.PI / 2),
      P('box', -0.3, 0.6, -1.15, 0.06, 0.06, 0.7, WOOD_DARK),
      P('box', 0.3, 0.6, -1.15, 0.06, 0.06, 0.7, WOOD_DARK),
      P('sphere', 0, 0.72, 0.25, 0.75, 0.3, 0.9, BURLAP),
    ],
  },
};

// THE INN'S OWN THINGS (the Living Inn epic). The taproom's table dressing
// (tankard, cups, dicebox) stands ON a table top: its origin is the board's
// surface, and the tier places it there itself (InteriorTier's taproom
// dressing) — no AssetPoint names them, so nothing here is a station, a pick
// target or a nav block. The rest are the inn's AssetPoints ("Cask Rack",
// "Stage Stool", "Hay Rack", "Stall Partition") and a cask for any "Cask".
const PEWTER = '#8F9497';
const ALE = '#6E4A1E';
const BONE_DIE = '#EFE6D0';
const HAY = '#CBB56E';
/** A cask on its side: the staves, an iron hoop near each end, the pale head
 *  and its spigot. Along local X, or (alongZ) front to back with its head and
 *  spigot to the room (+Z) — how a rack holds them. */
const cask = (x: number, y: number, z: number, s = 1, alongZ = false): Part[] => {
  const at = (o: number): [number, number] => (alongZ ? [x, z + o * s] : [x + o * s, z]);
  const ry = alongZ ? Math.PI / 2 : 0;
  const lie = (dx: number, d: number, h: number, c: string): Part => {
    const [px, pz] = at(dx);
    return P('cyl', px, y, pz, d * s, h * s, d * s, c, ry, Math.PI / 2);
  };
  const [sx, sz] = at(0.43);
  return [
    lie(0, 0.56, 0.78, WOOD),
    lie(-0.26, 0.6, 0.05, IRON),
    lie(0.26, 0.6, 0.05, IRON),
    lie(0.395, 0.48, 0.02, WOOD_LIGHT),
    deco(P('box', sx, y - 0.12 * s, sz, 0.05 * s, 0.05 * s, 0.05 * s, WOOD_DARK)),
  ];
};
Object.assign(SPECS, {
  tankard: {
    parts: [
      P('cyl', 0, 0.065, 0, 0.09, 0.13, 0.09, PEWTER),
      P('cyl', 0, 0.128, 0, 0.076, 0.006, 0.076, ALE),
      P('box', 0.056, 0.07, 0, 0.022, 0.085, 0.022, PEWTER),
      P('cyl', 0, 0.006, 0, 0.1, 0.012, 0.1, PEWTER),
    ],
  },
  cups: {
    parts: [
      // A jug and two turned wooden cups.
      P('cyl', 0, 0.1, 0, 0.13, 0.2, 0.13, '#8C5A3A'),
      P('cyl', 0, 0.215, 0, 0.085, 0.04, 0.085, '#8C5A3A'),
      P('box', -0.075, 0.12, 0, 0.025, 0.1, 0.025, '#8C5A3A'),
      P('bowl', 0.16, 0.04, 0.06, 0.08, 0.08, 0.08, WOOD_LIGHT),
      P('bowl', -0.13, 0.04, 0.1, 0.08, 0.08, 0.08, WOOD_LIGHT),
      P('cyl', 0.16, 0.074, 0.06, 0.066, 0.006, 0.066, ALE),
    ],
  },
  dicebox: {
    parts: [
      // A leather cup turned out and the dice it threw.
      P('bowl', 0, 0.045, 0, 0.09, 0.09, 0.09, '#5A3A24', 0, 0),
      P('box', 0.1, 0.012, 0.03, 0.024, 0.024, 0.024, BONE_DIE, 0.4),
      P('box', 0.13, 0.012, -0.04, 0.024, 0.024, 0.024, BONE_DIE, -0.3),
      P('box', -0.02, 0.012, 0.09, 0.024, 0.024, 0.024, BONE_DIE, 0.9),
      // a few coins on the board
      P('cyl', -0.08, 0.004, -0.05, 0.03, 0.008, 0.03, GOLD),
      P('cyl', -0.1, 0.004, -0.02, 0.03, 0.008, 0.03, SILVER),
    ],
  },
  cask: {
    parts: [
      ...cask(0, 0.36, 0),
      // its cradle
      P('box', -0.24, 0.07, 0, 0.08, 0.14, 0.56, WOOD_DARK),
      P('box', 0.24, 0.07, 0, 0.08, 0.14, 0.56, WOOD_DARK),
    ],
  },
  caskrack: {
    parts: [
      // A two-tier rack against the wall (back at -Z), 1.6 long and 0.8
      // deep: three casks below, two above, chocked on the rails.
      P('box', -0.78, 0.6, 0, 0.08, 1.2, 0.7, WOOD_DARK),
      P('box', 0.78, 0.6, 0, 0.08, 1.2, 0.7, WOOD_DARK),
      P('box', 0, 0.06, -0.2, 1.6, 0.08, 0.08, WOOD_DARK),
      P('box', 0, 0.06, 0.2, 1.6, 0.08, 0.08, WOOD_DARK),
      P('box', 0, 0.6, -0.2, 1.6, 0.08, 0.08, WOOD_DARK),
      P('box', 0, 0.6, 0.2, 1.6, 0.08, 0.08, WOOD_DARK),
      // the casks lie front to back, heads and spigots to the room
      ...cask(-0.5, 0.33, 0, 0.62, true),
      ...cask(0, 0.33, 0, 0.62, true),
      ...cask(0.5, 0.33, 0, 0.62, true),
      ...cask(-0.26, 0.88, 0, 0.62, true),
      ...cask(0.26, 0.88, 0, 0.62, true),
    ],
  },
  stagestool: {
    parts: [
      // The musicians' stool: three splayed legs, a round seat and a worn
      // red cushion — the performer's, by the hearth corner.
      P('cyl', 0, 0.4, 0, 0.44, 0.06, 0.44, WOOD_LIGHT),
      P('cyl', 0, 0.445, 0, 0.36, 0.05, 0.36, CLOTH_RED),
      P('cyl', -0.15, 0.19, -0.09, 0.06, 0.4, 0.06, WOOD_DARK, 0, 0.18),
      P('cyl', 0.15, 0.19, -0.09, 0.06, 0.4, 0.06, WOOD_DARK, 0, -0.18),
      P('cyl', 0, 0.19, 0.16, 0.06, 0.4, 0.06, WOOD_DARK),
      P('box', 0, 0.14, 0, 0.3, 0.03, 0.03, WOOD_DARK),
    ],
  },
  stallpartition: {
    parts: [
      // A plank wall between two stalls, run out from the wall (back at -Z)
      // into the yard, a post at its end.
      P('box', 0, 0.62, 0.55, 0.07, 1.15, 1.7, WOOD),
      P('box', 0, 1.22, 0.55, 0.1, 0.07, 1.74, WOOD_DARK),
      P('box', 0, 0.75, 1.42, 0.14, 1.5, 0.14, WOOD_DARK),
      deco(P('box', 0, 0.35, 0.55, 0.075, 0.05, 1.7, WOOD_DARK)),
    ],
  },
  hayrack: {
    parts: [
      // A manger: a slatted hay rack on the wall over a trough.
      P('box', 0, 0.35, 0.12, 1.4, 0.4, 0.42, WOOD_DARK),
      P('box', 0, 0.52, 0.12, 1.3, 0.05, 0.34, HAY),
      P('box', -0.68, 1.15, 0.0, 0.07, 1.0, 0.07, WOOD_DARK),
      P('box', 0.68, 1.15, 0.0, 0.07, 1.0, 0.07, WOOD_DARK),
      P('box', 0, 1.6, 0.16, 1.4, 0.06, 0.06, WOOD_DARK),
      ...[-0.5, -0.3, -0.1, 0.1, 0.3, 0.5].map((x) =>
        deco(P('box', x, 1.25, 0.1, 0.035, 0.7, 0.035, WOOD))),
      P('sphere', 0, 1.28, 0.02, 1.25, 0.6, 0.26, HAY),
    ],
  },
} satisfies Record<string, PropSpec>);

// The laid-out attendant pallet keeps its OWN key: the hour-swap clears and
// re-places pallets live (rolled by day, laid at night) and must never sweep
// up generic bedrolls placed from ordinary asset points. It shared the
// bedroll's geometry until the bedroll became a traveller's blanket and
// cloak; a castle pallet is still straw and linen.
SPECS.palletlaid = {
  parts: [
    P('box', 0, 0.06, 0, 0.85, 0.12, 1.9, STRAW),
    P('box', 0, 0.13, 0.25, 0.72, 0.09, 1.2, LINEN),
    P('cyl', 0, 0.18, -0.72, 0.26, 0.55, 0.26, WHITE, 0, Math.PI / 2),
  ],
};

// THE CELL BLOCK (Realm Statecraft 2.4; backend castle_plan's "cell" and
// gaol-passage furnishing). A prisoner's straw: a trodden heap, loose tufts at
// its edges and a coarse grey blanket thrown on it — no frame, no linen. Its
// head (-z) lies to the cell's back wall. The straw slab is the deck a body
// lies at (propSurfaces: long, low).
SPECS.cellstraw = {
  parts: [
    P('box', 0, 0.06, 0, 0.92, 0.12, 1.86, '#BFA765'),
    // loose straw kicked out from the heap: flat, low, a shade darker, and
    // turned off the heap's axis so the edge reads ragged, not boxed
    deco(P('box', -0.47, 0.015, 0.5, 0.3, 0.03, 0.62, '#A8914F', 0.3)),
    deco(P('box', 0.46, 0.015, -0.42, 0.28, 0.03, 0.5, '#A8914F', -0.25)),
    deco(P('box', 0.08, 0.015, 1.0, 0.62, 0.03, 0.24, '#9E8848', 0.15)),
    P('box', 0.06, 0.14, 0.28, 0.7, 0.05, 0.98, '#5E594F', 0.08),
    deco(P('box', -0.18, 0.17, 0.62, 0.32, 0.04, 0.3, '#4F4A42', 0.35)),
  ],
};
// A wooden slop bucket: staves, two iron hoops, a rope-and-iron bail.
SPECS.slopbucket = {
  parts: [
    P('cyl', 0, 0.2, 0, 0.36, 0.4, 0.36, WOOD_DARK),
    P('cyl', 0, 0.08, 0, 0.385, 0.04, 0.385, IRON),
    P('cyl', 0, 0.33, 0, 0.385, 0.04, 0.385, IRON),
    deco(P('cyl', 0, 0.37, 0, 0.31, 0.02, 0.31, '#3E3122')),
    seg('box', [-0.18, 0.38, 0], [-0.12, 0.54, 0], 0.02, IRON),
    seg('box', [-0.12, 0.54, 0], [0.12, 0.54, 0], 0.02, IRON),
    seg('box', [0.12, 0.54, 0], [0.18, 0.38, 0], 0.02, IRON),
  ],
};
// An iron ring stapled into the wall, two chains hanging to a pair of open
// manacles at sitting height. Hung ON the wall: its back at local z = 0.
SPECS.wallshackles = {
  wallMount: true,
  foot: null,
  parts: [
    P('box', 0, 1.3, 0.012, 0.2, 0.2, 0.024, IRON),
    deco(P('sphere', 0, 1.3, 0.035, 0.07, 0.07, 0.05, IRON)),
    P('cyl', 0, 1.22, 0.06, 0.16, 0.035, 0.16, CHAIN, 0, Math.PI / 2),
    seg('cyl', [-0.04, 1.2, 0.06], [-0.24, 0.66, 0.1], 0.024, CHAIN),
    seg('cyl', [0.04, 1.2, 0.06], [0.24, 0.66, 0.1], 0.024, CHAIN),
    P('cyl', -0.24, 0.62, 0.1, 0.13, 0.07, 0.13, IRON),
    P('cyl', 0.24, 0.62, 0.1, 0.13, 0.07, 0.13, IRON),
    deco(P('box', 0, 0.4, 0.012, 0.12, 0.12, 0.024, IRON)),
  ],
};

// OPEN COUNTRY'S PROPS (render/wildProps.ts): the trees, stones, ruins and
// trades of a wild scene — vertex-coloured on the shared material like all of
// the above, never a texture.
Object.assign(SPECS, WILD_SPECS);

// THE LANDMARKS' OWN PIECES (P1; logs/poi-p1/CONTRACT.md section 3): exactly
// the ten new names, each a mesh of its own (never a crate). The micro-clutter
// is composed from the specs above by the server. Three of them hang from the
// rafters (`hang` on the AssetPoint blob; see HOOK_Y and the `~roof` twins
// below), two hang on a wall (Cloak Pegs, Tally Board: their back at local
// z = -0.03, against the face the server stood them on).
const CURED = '#7E3F2C';
const CURED_DARK = '#5A2B1F';
const FAT = '#D9C7A6';
const PELT_A = '#8A6440';
const PELT_B = '#6E5A46';
const PELT_C = '#A08463';
const CHEESE = '#D8B45A';
const CHEESE_RIND = '#B98E3A';
const SANDSTONE = '#A89878';
const CLOAK_A = '#5B5340';
const CLOAK_B = '#6E3A2C';
const CHALK = '#E6E1D3';
const CORD = '#8C7A58';
const HEMP_CORD = '#A08A5C';
const IRON_DARK = '#33333A';

/** The hook height every rafter-hung spec hangs from (its cord's top, local
 *  y): the tier lifts it to the roof frame above it (PlaceOpts.yOffset). */
export const HOOK_Y = 2.4;

/** A cord from the hook down to a hanging thing's top. */
const hookCord = (x: number, z: number, bottom: number): Part[] => [
  deco(P('cyl', x, (HOOK_Y + bottom) / 2, z, 0.014, HOOK_Y - bottom, 0.014, CORD)),
  deco(P('ring', x, HOOK_Y - 0.03, z, 0.05, 0.05, 0.012, IRON)),
];

function hungHamParts(): Part[] {
  const bar = HOOK_Y - 0.06;
  // Two hams, a big and a small, on cords from one hook-bar on one hook.
  const out: Part[] = [
    ...hookCord(0, 0, bar),
    P('box', 0, bar, 0, 0.62, 0.05, 0.05, WOOD_DARK),
  ];
  for (const [x, top, s] of [[-0.18, HOOK_Y - 0.36, 1], [0.2, HOOK_Y - 0.3, 0.8]] as const) {
    out.push(deco(P('cyl', x, (bar + top) / 2, 0, 0.014, bar - top, 0.014, CORD)));
    // the shank, then the ham's body swelling under it
    out.push(P('cone', x, top - 0.08 * s, 0, 0.1 * s, 0.18 * s, 0.1 * s, CURED_DARK, 0, Math.PI));
    out.push(P('sphere', x, top - 0.32 * s, 0, 0.3 * s, 0.42 * s, 0.24 * s, CURED));
    out.push(deco(P('sphere', x + 0.04 * s, top - 0.36 * s, 0.07 * s, 0.18 * s, 0.26 * s, 0.12 * s, FAT)));
  }
  return out;
}

function hungPeltsParts(): Part[] {
  const y = HOOK_Y - 0.12;
  const out: Part[] = [
    // a pole on two cords
    P('cyl', 0, y, 0, 0.05, 1.3, 0.05, WOOD_DARK, 0, Math.PI / 2),
    ...hookCord(-0.55, 0, y),
    ...hookCord(0.55, 0, y),
  ];
  // three skins folded over it, hanging down both sides
  [[-0.38, PELT_A, 0.62], [0.02, PELT_B, 0.7], [0.4, PELT_C, 0.55]].forEach(([x, c, h]) => {
    const xx = x as number;
    const hh = h as number;
    out.push(P('box', xx, y - hh / 2, 0.035, 0.34, hh, 0.025, c as string));
    out.push(P('box', xx, y - hh * 0.32, -0.035, 0.32, hh * 0.64, 0.025, tone(c as string, 0.85)));
    out.push(deco(P('box', xx, y - hh + 0.04, 0.035, 0.12, 0.1, 0.02, tone(c as string, 0.7))));
  });
  return out;
}

function hungTrapsParts(): Part[] {
  const y = HOOK_Y - 0.14;
  const out: Part[] = [
    P('cyl', 0, y, 0, 0.045, 1.0, 0.045, WOOD_DARK, 0, Math.PI / 2),
    ...hookCord(-0.42, 0, y),
    ...hookCord(0.42, 0, y),
  ];
  // two iron jaw traps hung by their chains, and coils of snare cord (the
  // hoops stood upright, facing the room: rolled then turned a quarter)
  const up = Math.PI / 2;
  for (const x of [-0.25, 0.22]) {
    out.push(deco(P('cyl', x, y - 0.12, 0, 0.012, 0.22, 0.012, CHAIN)));
    out.push(P('ring', x, y - 0.38, 0, 0.3, 0.3, 0.3, IRON, up, up));
    out.push(P('box', x, y - 0.38, 0, 0.3, 0.025, 0.03, IRON));
    out.push(P('box', x, y - 0.38, 0, 0.1, 0.06, 0.05, IRON_DARK));
  }
  for (const x of [-0.02, 0.4]) {
    out.push(deco(P('cyl', x, y - 0.06, 0, 0.012, 0.1, 0.012, HEMP_CORD)));
    out.push(P('ring', x, y - 0.2, 0, 0.2, 0.25, 0.2, HEMP_CORD, up, up));
  }
  return out;
}

/** A pelt laced into a free-standing frame, leaning on the wall behind it. */
function stretchedPeltFrameParts(): Part[] {
  const lean = -0.08; // its top leans back onto the wall (local -z)
  const out: Part[] = [
    seg('box', [-0.55, 0, 0.02], [-0.55, 1.6, lean], 0.07, WOOD),
    seg('box', [0.55, 0, 0.02], [0.55, 1.6, lean], 0.07, WOOD),
    seg('box', [-0.6, 1.45, lean * 0.9], [0.6, 1.45, lean * 0.9], 0.06, WOOD),
    seg('box', [-0.6, 0.25, lean * 0.15], [0.6, 0.25, lean * 0.15], 0.06, WOOD),
    // the pelt, a darker rim and its tanned field
    seg('box', [0, 0.32, lean * 0.2 + 0.03], [0, 1.38, lean * 0.86 + 0.03], 1.0, PELT_A),
    seg('box', [0, 0.4, lean * 0.25 + 0.045], [0, 1.3, lean * 0.82 + 0.045], 0.8, '#B48C5E'),
  ];
  for (let i = 0; i < 6; i++) {
    const t = 0.34 + i * 0.2;
    const z = lean * (t / 1.6) + 0.04;
    out.push(deco(P('box', -0.52, t, z, 0.05, 0.025, 0.025, HEMP_CORD)));
    out.push(deco(P('box', 0.52, t, z, 0.05, 0.025, 0.025, HEMP_CORD)));
  }
  return out;
}

/** Open shelves of cheeses ripening, against a wall (its back at z -0.22). */
function cheeseRackParts(): Part[] {
  const out: Part[] = [
    P('box', -0.6, 0.8, 0, 0.08, 1.6, 0.44, WOOD_DARK),
    P('box', 0.6, 0.8, 0, 0.08, 1.6, 0.44, WOOD_DARK),
  ];
  const shelves = [0.3, 0.75, 1.2, 1.58];
  for (const y of shelves) out.push(P('box', 0, y, 0, 1.14, 0.04, 0.42, WOOD));
  shelves.slice(0, 3).forEach((y, k) => {
    for (let i = 0; i < 3; i++) {
      const x = -0.36 + i * 0.36;
      const big = (i + k) % 3 !== 1;
      const d = big ? 0.3 : 0.24;
      const h = big ? 0.12 : 0.1;
      out.push(P('cyl', x, y + 0.02 + h / 2, 0.02, d, h, d, (i + k) % 2 ? CHEESE : CHEESE_RIND));
    }
  });
  return out;
}

/** A plunge churn: a tall hooped staved body, its lid and the dasher's handle. */
function butterChurnParts(): Part[] {
  return [
    P('cyl', 0, 0.42, 0, 0.42, 0.84, 0.42, WOOD),
    P('cyl', 0, 0.15, 0, 0.45, 0.05, 0.45, IRON),
    P('cyl', 0, 0.7, 0, 0.44, 0.05, 0.44, IRON),
    P('cyl', 0, 0.86, 0, 0.34, 0.05, 0.34, WOOD_DARK),
    P('cyl', 0, 1.12, 0, 0.04, 0.52, 0.04, WOOD_LIGHT),
    deco(P('sphere', 0, 1.38, 0, 0.06, 0.05, 0.06, WOOD_LIGHT)),
  ];
}

/** A sandstone wheel on a wooden trestle, a crank on its axle and a trough
 *  of water under it. */
function grindstoneParts(): Part[] {
  return [
    // trestle: two side rails on four splayed legs
    P('box', 0, 0.62, -0.22, 0.9, 0.08, 0.07, WOOD_DARK),
    P('box', 0, 0.62, 0.22, 0.9, 0.08, 0.07, WOOD_DARK),
    seg('box', [-0.38, 0.62, -0.22], [-0.46, 0, -0.3], 0.07, WOOD_DARK),
    seg('box', [0.38, 0.62, -0.22], [0.46, 0, -0.3], 0.07, WOOD_DARK),
    seg('box', [-0.38, 0.62, 0.22], [-0.46, 0, 0.3], 0.07, WOOD_DARK),
    seg('box', [0.38, 0.62, 0.22], [0.46, 0, 0.3], 0.07, WOOD_DARK),
    // the trough under the wheel
    P('box', 0, 0.42, 0, 0.62, 0.16, 0.3, WOOD),
    P('box', 0, 0.49, 0, 0.54, 0.02, 0.22, WATER),
    // the wheel, standing in it (axle across, along z)
    P('cyl', 0, 0.82, 0, 0.78, 0.14, 0.78, SANDSTONE, Math.PI / 2, Math.PI / 2),
    P('cyl', 0, 0.82, 0, 0.05, 0.62, 0.05, IRON, Math.PI / 2, Math.PI / 2),
    // the crank
    P('box', 0, 0.72, 0.33, 0.04, 0.24, 0.03, IRON),
    P('cyl', 0, 0.61, 0.4, 0.04, 0.14, 0.04, WOOD_LIGHT, Math.PI / 2, Math.PI / 2),
  ];
}

/** A peg board on the wall with two cloaks and a hood hung from it. */
function cloakPegsParts(): Part[] {
  const out: Part[] = [P('box', 0, 1.72, -0.015, 1.0, 0.1, 0.03, WOOD_DARK)];
  for (let i = 0; i < 4; i++) {
    out.push(P('cyl', -0.36 + i * 0.24, 1.72, 0.05, 0.03, 0.1, 0.03, WOOD_LIGHT, 0, Math.PI / 2));
  }
  // the cloaks fall from their pegs, wider at the hem
  for (const [x, c, h] of [[-0.36, CLOAK_A, 1.05], [0.12, CLOAK_B, 0.95]] as const) {
    out.push(P('box', x, 1.7 - h / 2, 0.07, 0.3, h, 0.06, c));
    out.push(P('box', x, 1.7 - h + 0.15, 0.08, 0.38, 0.3, 0.07, tone(c, 0.9)));
  }
  out.push(P('sphere', 0.36, 1.6, 0.08, 0.2, 0.26, 0.14, tone(CLOAK_A, 1.15)));
  return out;
}

/** A tally board on the wall: notched sticks hung on pegs, chalked strokes. */
function tallyBoardParts(): Part[] {
  const out: Part[] = [
    P('box', 0, 1.45, -0.015, 0.62, 0.72, 0.03, WOOD),
    P('box', 0, 1.82, -0.005, 0.66, 0.05, 0.05, WOOD_DARK),
  ];
  for (let i = 0; i < 4; i++) {
    const x = -0.2 + i * 0.13;
    out.push(P('box', x, 1.48 - (i % 2) * 0.06, 0.02, 0.035, 0.5 - (i % 3) * 0.08, 0.02, WOOD_LIGHT));
  }
  for (let i = 0; i < 5; i++) out.push(deco(P('box', 0.24, 1.66 - i * 0.05, 0.002, 0.07, 0.008, 0.004, CHALK)));
  return out;
}

/** A great barrel set under the eaves for rain, hooped, its lid half off. */
function waterButtParts(): Part[] {
  return [
    P('cyl', 0, 0.5, 0, 0.84, 1.0, 0.84, WOOD),
    P('cyl', 0, 0.16, 0, 0.88, 0.06, 0.88, IRON),
    P('cyl', 0, 0.5, 0, 0.88, 0.06, 0.88, IRON),
    P('cyl', 0, 0.84, 0, 0.88, 0.06, 0.88, IRON),
    P('cyl', 0, 0.97, 0, 0.74, 0.02, 0.74, WATER),
    P('box', 0.18, 1.02, 0, 0.5, 0.04, 0.8, WOOD_DARK, 0.1),
    seg('cyl', [-0.2, 0.98, 0.15], [-0.3, 1.32, 0.3], 0.03, WOOD_LIGHT),
  ];
}

/** Parts moved back toward the wall (local -z): a hanging's back on the face
 *  the server stands it off (landmark_zones: the wall's clearance plus its depth). */
const toWall = (parts: Part[], dz: number): Part[] => parts.map((p) => ({ ...p, z: p.z + dz }));

Object.assign(SPECS, {
  hungham: { parts: hungHamParts(), foot: null },
  hungpelts: { parts: hungPeltsParts(), foot: null },
  hungtraps: { parts: hungTrapsParts(), foot: null },
  // The wall-flat hangings (the server's WALL_FLAT): hung on the wall, never
  // shoved off it by the de-clip (wallMount), dropping with it (WALL_SET).
  stretchedpeltframe: { parts: stretchedPeltFrameParts(), foot: { hw: 0.62, hl: 0.08 }, wallMount: true },
  cheeserack: { parts: cheeseRackParts(), wallMount: true },
  butterchurn: { parts: butterChurnParts() },
  grindstone: { parts: grindstoneParts() },
  cloakpegs: { parts: toWall(cloakPegsParts(), -0.04), foot: null, wallMount: true },
  // A HERB BUNDLE (the server's wall-flat herbs under a ceiling, where a
  // rafter would be a floor above): the herbs' rod and bunches on two pegs
  // out of the wall, its back on the wall's face; drops with its wall.
  herbbundle: {
    parts: [
      ...toWall(SPECS.herbs.parts, 0.14),
      P('box', -0.55, 2.02, 0.07, 0.04, 0.04, 0.14, WOOD_DARK),
      P('box', 0.55, 2.02, 0.07, 0.04, 0.04, 0.14, WOOD_DARK),
    ],
    foot: null,
    wallMount: true,
  },
  tallyboard: { parts: toWall(tallyBoardParts(), -0.03), foot: null, wallMount: true },
  waterbutt: { parts: waterButtParts() },
} satisfies Record<string, PropSpec>);

/**
 * THE ROOF TWINS of the rafter-hung pieces, drawn when the piece hangs under
 * a landmark roof (PlaceOpts.hang with a yOffset): the same parts, filed
 * under their own key so the storeys drawn under the one on show can leave
 * them out (PropKit roofHung). Under a flat ceiling, or no roof at all, the
 * piece is its own spec at the 2.4 m hook.
 *
 * Their CORDS up to the roof are NOT in the twin (Argon P1 diff F3.1): a
 * baked 3.2 m cord ran on through the one-sided underside into open sky
 * wherever the pitch was low (an eave, a lean-to, a turf roof). The tier
 * draws each cord exactly as long as the gap from its hook to the pitch over
 * it (InteriorTier's roof cords, from `roofHungHooks`).
 */
export const ROOF_HUNG_SUFFIX = '~roof';
const HUNG_HOOKS: Record<string, [number, number][]> = {
  herbs: [[-0.55, 0], [0.55, 0]],
  hungham: [[0, 0]],
  hungpelts: [[-0.55, 0], [0.55, 0]],
  hungtraps: [[-0.42, 0], [0.42, 0]],
};
for (const key of Object.keys(HUNG_HOOKS)) {
  const base = SPECS[key];
  if (!base) continue;
  SPECS[`${key}${ROOF_HUNG_SUFFIX}`] = { ...base, parts: [...base.parts], foot: null };
}

/** The roof twin of a rafter-hung spec, if it has one. */
export function roofHungKey(specKey: string): string | null {
  return HUNG_HOOKS[specKey] ? `${specKey}${ROOF_HUNG_SUFFIX}` : null;
}

/** Where a rafter-hung spec's cords leave it for the roof: each hook's
 *  local (x, z), and the local height they rise from (the herbs' rod hangs
 *  at 2.02; the others' hook rings at HOOK_Y). Null for any other spec. */
export function roofHungHooks(specKey: string): { hooks: [number, number][]; from: number } | null {
  const hooks = HUNG_HOOKS[specKey];
  if (!hooks) return null;
  return { hooks, from: specKey === 'herbs' ? 2.02 : HOOK_Y - 0.03 };
}
/** A roof cord's colour (the hooks' own cord). */
export const ROOF_CORD_COLOUR = CORD;

/** Hung on (or flat against) a WALL, though carrying no light — a rack, a
 *  shelf, a trophy, a hide, a net, the pegs, a tally board: the cutaway lowers
 *  it with the wall piece it stands against (InteriorTier's hungOn; P1 F6).
 *  The lights are isWallFitting's. */
const WALL_SET = new Set([
  'rack', 'shelf', 'antlertrophy', 'stretchedhide', 'fishingnet', 'cloakpegs', 'tallyboard',
  'cheeserack', 'stretchedpeltframe', 'hayrack', 'herbbundle',
  // a tapestry and a banner (a town hall's, 2026-11-11: a hanging stood two
  // metres up over a lowered wall's stub on the look bench). A castle's
  // banners have their own registration (InteriorTier's banner pass).
  'tapestry',
]);
export function isWallSet(specKey: string): boolean {
  return WALL_SET.has(specKey);
}

/**
 * THE DESIGN VARIETY (player, 2026-10-18: "seeing as there are simply so
 * many of them in a castle, can we have some variety in types? Same with
 * chairs and tables"; and "different colour sheets for the beds too,
 * especially for the nobles/gentles").
 *
 * A family keeps its ONE name everywhere outside this kit — the backend, the
 * nav, the poses, SpotManager, the cutaway's seat test all say `bed`, `chair`,
 * `table` — and `place` alone picks which of the family's designs to draw,
 * from `PlaceOpts.variety`. Each design is a source of its own (`bed~1.2`,
 * `chair~1`: VAR_SEP), still thin-instanced, so a floor costs a draw call
 * more per design actually in use there. The pick is a pure hash of the room
 * (building and room id) and the family — never the instance, never an rng
 * draw — so a room's beds match, a hall's chairs match its other chairs, and
 * the next room along may differ. Design 0, colourway 0 is the family's own
 * spec: a placement with no `variety` (a dev page, Open Country) draws
 * exactly what it always did.
 *
 * Beds also vary in their CLOTHS: the colourway is a second hash of the same
 * room. A gentle room (NOBLE_ROLES) draws from the dyed cloths; anything
 * else keeps the family's own cloth (a cottage's bed, an inn's). Cots are a
 * servants' dormitory's and draw from the undyed ones only.
 */
const VAR_SEP = '~';

/** A bed's cloths: the coverlet, the sheet turned over it, a second colour. */
interface Cloth {
  cover: string;
  sheet?: string;
  trim?: string;
  stripes?: boolean;
}
const CRIMSON = '#7A2430';
const FOREST = '#3D5A39';
const OCHRE = '#B0852E';
const RUSSET = '#7A4630';
const UNDYED = '#8A7E68';
/** The gentle rooms' coverlets: index 0 is the bed's own (blue). */
const BED_CLOTHS: Cloth[] = [
  { cover: CLOTH_BLUE },
  { cover: CRIMSON, trim: GOLD },
  { cover: FOREST, sheet: LINEN },
  { cover: OCHRE, trim: RUSSET, stripes: true },
];
/** The servants' blankets: index 0 is the cot's own (burlap). */
const COT_CLOTHS: Cloth[] = [{ cover: BURLAP }, { cover: RUSSET, sheet: LINEN }, { cover: UNDYED, sheet: LINEN }];
const BED_STYLES: BedLook['style'][] = ['joined', 'box', 'low'];
const COT_STYLES: BedLook['style'][] = ['joined', 'low'];

/**
 * The castle plan's gentle rooms (blob `room_role`: backend castle_grammar
 * catalog and castle_plan `_room_role`): the lord's family, his officers, his
 * lodgers and guests, the state rooms. A servants' dormitory, a barracks, a
 * guard room or a cell is not one, nor is any room with no role.
 */
const NOBLE_ROLES = new Set([
  'family_chamber', 'officer_chamber', 'lodging', 'guest_chamber', 'solar', 'great_chamber',
  'state_chamber', 'withdrawing_chamber', 'nursery', 'bay', 'closet', 'study',
]);

/** Is this room one of the gentle ones (NOBLE_ROLES), by its plan role? */
export function isGentleRoom(room: { blob?: Record<string, unknown> | null } | null | undefined): boolean {
  const role = room?.blob?.room_role;
  return typeof role === 'string' && NOBLE_ROLES.has(role);
}

/** One family's designs: how many, which hash family they share (a room's
 *  table and bigtable match), and the spec of design `d` in colourway `c`. */
interface Variety {
  designs: number;
  /** Optional explicit design selector (e.g. hooded noble cradle vs modest slatted). */
  designFor?: (gentle: boolean, h: number) => number;
  /** Colourways: for a gentle room, and for any other. 1 = no choice. */
  cloths?: (gentle: boolean) => number;
  group: string;
  build: (d: number, c: number) => Part[];
  /** Never dealt by the room's hash (varietyKey): a design is asked for by
   *  name (PlaceOpts.arms: a town hall's banner in its town's colours). */
  byArms?: boolean;
}

/**
 * A TOWN'S OWN BANNER (town hall variety, 2026-11-11): the civic banner the
 * town hangs over its hall's street door (render/townEmblems paintBanner) —
 * the town's two colours per pale, a gold tower over all, a swallow tail —
 * hung from its rod on a wall inside the hall. Facing +Z (into the room),
 * like the tapestry it stands in for: narrower than it (1.1 m), within its
 * rolled top and footprint, so the banner placement's wall rules hold.
 */
function civicBannerParts(pair: readonly [string, string]): Part[] {
  const [hoist, fly] = pair;
  const OR = TOWN_BANNER_CHARGE;
  const DOOR = '#2a1e14';
  // Stood off the wall on two brackets: a half-timbered wall's studs stand
  // proud of its plaster, and a cloth on the wall line was cut by both (look
  // bench, round 1: the pales half inside the infill).
  const D = 0.12;
  const out: Part[] = [
    P('cyl', 0, 2.15, D, 0.07, 1.36, 0.07, WOOD_DARK, 0, Math.PI / 2),
    P('box', -0.6, 2.15, D / 2, 0.06, 0.06, D + 0.04, WOOD_DARK),
    P('box', 0.6, 2.15, D / 2, 0.06, 0.06, D + 0.04, WOOD_DARK),
    P('box', -0.69, 2.15, D, 0.09, 0.09, 0.09, GOLD),
    P('box', 0.69, 2.15, D, 0.09, 0.09, 0.09, GOLD),
    // the two pales, from under the rod to the tail's fork
    P('box', -0.3, 1.425, D, 0.6, 1.35, 0.04, hoist),
    P('box', 0.3, 1.425, D, 0.6, 1.35, 0.04, fly),
    // the hem under the rod
    P('box', 0, 2.05, D + 0.024, 1.2, 0.07, 0.012, tone(hoist, 0.7)),
  ];
  // the swallow tail: each pale runs on down its outer edge, the fork between
  // stepped up to a point at the middle
  const steps: [number, number, number][] = [[0.675, 0.5, 0.15], [0.525, 0.37, 0.15], [0.375, 0.23, 0.15]];
  for (const [y, w, h] of steps) {
    out.push(P('box', -0.6 + w / 2, y, D, w, h, 0.04, hoist));
    out.push(P('box', 0.6 - w / 2, y, D, w, h, 0.04, fly));
  }
  // the tower over all, high on the cloth (clear of the reeve's chair back):
  // its body, three merlons and its door
  // (a dark edge behind it, so a gold tower reads on a gold pale too)
  out.push(P('box', 0, 1.6, D + 0.022, 0.42, 0.6, 0.006, DOOR));
  out.push(P('box', 0, 1.56, D + 0.026, 0.36, 0.44, 0.012, OR));
  for (const x of [-0.14, 0, 0.14]) out.push(P('box', x, 1.83, D + 0.026, 0.08, 0.1, 0.012, OR));
  out.push(P('box', 0, 1.42, D + 0.034, 0.1, 0.16, 0.01, DOOR));
  return out;
}

/** The design of `tapestry` that draws the town keyed `arms`' banner. */
export function armsKey(arms: string): string {
  return `tapestry${VAR_SEP}${1 + townColourIndex(arms)}.0`;
}

const hasArmsSpec = (a?: ArmsSpec | null): a is ArmsSpec => !!a?.field?.t?.length;
const armsSig = (a: ArmsSpec): string =>
  `${a.field.div}:${a.field.t.join(',')}|${a.ordinary ? `${a.ordinary.kind}:${a.ordinary.t}` : ''}|` +
  `${a.charge ? `${a.charge.kind}:${a.charge.t}:${a.charge.n}:${a.charge.arr}` : ''}`;

/** Rod, brackets & gold finials for a textured heraldic tapestry or wall banner. */
function heraldicHardwareParts(kind: 'tapestry' | 'banner'): Part[] {
  if (kind === 'banner') {
    const D = 0.12;
    return [
      P('cyl', 0, 2.15, D, 0.07, 1.36, 0.07, WOOD_DARK, 0, Math.PI / 2),
      P('box', -0.6, 2.15, D / 2, 0.06, 0.06, D + 0.04, WOOD_DARK),
      P('box', 0.6, 2.15, D / 2, 0.06, 0.06, D + 0.04, WOOD_DARK),
      P('box', -0.69, 2.15, D, 0.09, 0.09, 0.09, GOLD),
      P('box', 0.69, 2.15, D, 0.09, 0.09, 0.09, GOLD),
    ];
  }
  return [
    P('cyl', 0, 2.15, 0, 0.08, 1.9, 0.08, WOOD_DARK, 0, Math.PI / 2),
    P('box', -0.97, 2.15, 0, 0.09, 0.09, 0.09, GOLD),
    P('box', 0.97, 2.15, 0, 0.09, 0.09, 0.09, GOLD),
  ];
}

/** Gently draped cloth panel for a textured heraldic tapestry or swallow-tailed wall banner.
 *  Front (+Z) samples the arms band [0.01..0.99] x [0.07..0.99]; back (-Z) samples the white strip. */
function heraldicHangingGeo(kind: 'tapestry' | 'banner'): PropGeo {
  const isBanner = kind === 'banner';
  const w = isBanner ? 1.2 : 1.7;
  const yTop = isBanner ? 2.1 : 2.125;
  const yBot = isBanner ? 0.3 : 0.275;
  const yNotch = isBanner ? 0.56 : yBot;
  const zBase = isBanner ? 0.12 : 0.025;
  const cols = 8;
  const positions: number[] = [];
  const colors: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];
  const pushSide = (back: boolean) => {
    const base = positions.length / 3;
    const zOff = back ? -0.024 : 0;
    const c = back ? [0.22, 0.19, 0.16, 1] : [1, 1, 1, 1];
    for (let i = 0; i <= cols; i++) {
      const fx = i / cols;
      const x = (fx - 0.5) * w;
      const bot = isBanner ? yNotch - (yNotch - yBot) * Math.abs(2 * fx - 1) : yBot;
      const z = zBase + 0.014 * Math.cos(fx * Math.PI * 5) + zOff;
      const u = back ? 0.5 : 0.01 + (1 - fx) * 0.98;
      const vTop = back ? 0.03 : 0.99;
      const vBot = back ? 0.03 : 0.07 + ((bot - yBot) / (yTop - yBot)) * 0.92;
      positions.push(x, yTop, z, x, bot, z);
      colors.push(...c, ...c);
      uvs.push(u, vTop, u, vBot);
    }
    for (let i = 0; i < cols; i++) {
      const t0 = base + i * 2;
      const b0 = t0 + 1;
      const t1 = t0 + 2;
      const b1 = t0 + 3;
      if (back) indices.push(b0, b1, t1, b0, t1, t0);
      else indices.push(b0, t1, b1, b0, t0, t1);
    }
  };
  pushSide(false);
  pushSide(true);
  return { positions, colors, uvs, indices };
}

const VARIETY: Record<string, Variety> = {
  bed: {
    designs: BED_STYLES.length,
    cloths: (gentle) => (gentle ? BED_CLOTHS.length : 1),
    group: 'bed',
    build: (d, c) => {
      const k = BED_CLOTHS[c];
      return bedParts(1, LINEN, k.cover, BED_POSTS, { style: BED_STYLES[d], sheet: k.sheet, trim: k.trim, stripes: k.stripes });
    },
  },
  cot: {
    designs: COT_STYLES.length,
    cloths: () => COT_CLOTHS.length,
    group: 'cot',
    build: (d, c) => {
      const k = COT_CLOTHS[c];
      return bedParts(0.82, LINEN, k.cover, BED_POSTS, { style: COT_STYLES[d], sheet: k.sheet });
    },
  },
  // Noble nurseries/solars draw the hooded paneled oak cradle (design 1); modest
  // chambers and town homes draw the slatted curved-rocker pine cradle (design 0).
  cradle: {
    designs: 2,
    designFor: (gentle) => (gentle ? 1 : 0),
    cloths: (gentle) => (gentle ? BED_CLOTHS.length : 1),
    group: 'cradle',
    build: (d, c) => {
      const k = BED_CLOTHS[c] ?? BED_CLOTHS[0];
      return cradleParts(d === 1, d === 1 ? k.cover : CLOTH_BLUE, k.sheet ?? LINEN, d === 1 ? k.trim : undefined);
    },
  },
  chair: {
    designs: 3,
    group: 'chair',
    build: (d) => (d === 1 ? panelChairParts() : thrownChairParts()),
  },
  table: {
    designs: 3,
    group: 'table',
    build: (d) => (d === 1 ? joinedTableParts(1.5, 0.95, WOOD) : xTableParts(1.5, 0.95, tone(WOOD_LIGHT, 0.9))),
  },
  bigtable: {
    designs: 3,
    group: 'table',
    build: (d) => (d === 1 ? joinedTableParts(2.4, 1.1, WOOD) : xTableParts(2.4, 1.1, tone(WOOD_LIGHT, 0.9))),
  },
  stool: { designs: 2, group: 'stool', build: () => jointStoolParts() },
  // The writing desk (2026-10-19): its own joined desk, a clerk's desk with
  // pigeonholes, a chest desk. The bulk is the same for all (deskBulk).
  desk: { designs: 3, group: 'desk', build: (d) => (d === 1 ? clerkDeskParts() : chestDeskParts()) },
  bench: { designs: 2, group: 'bench', build: () => formBenchParts() },
  // design 0 is the tapestry's own; 1.. the towns' banners (armsKey)
  tapestry: {
    designs: 1 + TOWN_COLOUR_PAIRS.length,
    group: 'tapestry',
    byArms: true,
    build: (d) => (d === 0 ? (SPECS.tapestry?.parts ?? []) : civicBannerParts(TOWN_COLOUR_PAIRS[d - 1])),
  },
};

/** Variant spec key -> its spec, built on first ask. */
const VARIANT_SPECS = new Map<string, PropSpec>();

/** The key of design `d`, colourway `c` of a family ('' for the family's own). */
const variantKey = (family: string, d: number, c: number): string =>
  d === 0 && c === 0 ? family : `${family}${VAR_SEP}${d}.${c}`;

/** A spec by key: a family's, or one of its designs' (`bed~1.2`). */
function specFor(key: string): PropSpec | undefined {
  const own = SPECS[key];
  if (own) return own;
  const at = key.indexOf(VAR_SEP);
  if (at < 0) return undefined;
  let v = VARIANT_SPECS.get(key);
  if (v) return v;
  const fam = key.slice(0, at);
  const vt = VARIETY[fam];
  const [d, c] = key.slice(at + 1).split('.').map(Number);
  if (!vt || !(d >= 0 && d < vt.designs) || !(c >= 0)) return undefined;
  v = { parts: vt.build(d, c) };
  VARIANT_SPECS.set(key, v);
  return v;
}

/** FNV-1a of a string, as an unsigned int. */
function hash32(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  // A final avalanche, so two keys a letter apart do not pick neighbours.
  h ^= h >>> 15;
  h = Math.imul(h, 0x2c1b3c6d);
  h ^= h >>> 12;
  return h >>> 0;
}

/** Which design (and colourway) of `family` a room draws: its key. */
export function varietyKey(family: string, room: string, gentle: boolean): string {
  const vt = VARIETY[family];
  if (!vt || vt.byArms) return family;
  const h = hash32(`${room}|${vt.group}`);
  const d = vt.designFor ? vt.designFor(gentle, h) : h % vt.designs;
  const n = vt.cloths ? vt.cloths(gentle) : 1;
  const c = n > 1 ? hash32(`${room}|${vt.group}|cloth`) % n : 0;
  return variantKey(family, d, c);
}

/** Every design and colourway key of a family (its own first): the bench's
 *  surfaces/footprint check reads each one with propSurfaces/propFootprint. */
export function varietyKeys(family: string): string[] {
  const vt = VARIETY[family];
  if (!vt) return [family];
  const out: string[] = [];
  const n = vt.cloths ? Math.max(vt.cloths(true), vt.cloths(false)) : 1;
  for (let d = 0; d < vt.designs; d++) for (let c = 0; c < n; c++) out.push(variantKey(family, d, c));
  return out;
}

/** AssetPoint name → spec key. First match wins; default is a crate. */
const NAME_MAP: [RegExp, string][] = [
  // The wild scene's names first (each row as narrow as its name): a "Drying
  // Rack", a "Stone Block" and a "Standing Stone" would otherwise be eaten by
  // the generic rack and stone rows below.
  ...WILD_NAME_MAP,
  // The houses of worship's own pieces (bug batch 11-21 P10), before the rows that would eat them (a "High
  // Seat" is a throne; a "Prayer Rug" or "Felt Mat" no other row names).
  [/lectern/i, 'lectern'],
  [/pulpit/i, 'pulpit'],
  [/minbar/i, 'minbar'],
  [/prayer rug/i, 'prayer_rug'],
  [/felt mat/i, 'felt_mat'],
  [/bimah/i, 'bimah'],
  [/icon screen/i, 'icon_screen'],
  [/high seat/i, 'throne'],
  // The landmarks' own pieces (P1, CONTRACT section 3), before every row
  // that would eat them (/rack/, /board/, /barrel/...) or let them fall to a crate.
  [/hung ham/i, 'hungham'],
  [/hung pelts/i, 'hungpelts'],
  [/hung traps/i, 'hungtraps'],
  [/stretched pelt frame/i, 'stretchedpeltframe'],
  [/cheese rack/i, 'cheeserack'],
  [/roll rack/i, 'rollrack'],
  [/butter churn/i, 'butterchurn'],
  [/grindstone/i, 'grindstone'],
  [/cloak pegs/i, 'cloakpegs'],
  [/tally board/i, 'tallyboard'],
  [/water butt/i, 'waterbutt'],
  // The cell block's furniture, before the generic bed, bucket and rack rows
  // ("Straw Bed" would be a bedstead, "Wall Shackles" a crate).
  [/straw bed/i, 'cellstraw'],
  [/bucket/i, 'slopbucket'],
  [/shackle|manacle|fetter/i, 'wallshackles'],
  [/well head|wellhead/i, 'wellhead'],
  [/dais/i, 'dais'],
  [/banner/i, 'tapestry'],
  [/kennel/i, 'kennel'],
  [/firewood/i, 'firewood'],
  [/market stall.*red/i, 'stallred'],
  [/market stall.*blue/i, 'stallblue'],
  [/market stall.*green/i, 'stallgreen'],
  [/market stall/i, 'stallstripe'],
  [/produce/i, 'producecrate'],
  [/fish crate|fish stall/i, 'fishcrate'],
  [/sack pile|grain sacks/i, 'sackpile'],
  [/sack/i, 'sack'],
  [/basket/i, 'basket'],
  // The inn's own props (Living Inn), each its own mesh. BEFORE the generic
  // stool, hay and stall rows below, which would otherwise eat a "Stage
  // Stool", a "Hay Rack" (a hay pile) and a "Stall Partition" (a horse stall).
  [/tankard/i, 'tankard'],
  [/dice box/i, 'dicebox'],
  [/cups and jug|drinking cups/i, 'cups'],
  [/cask rack/i, 'caskrack'],
  [/cask/i, 'cask'],
  [/stage stool/i, 'stagestool'],
  [/hay rack/i, 'hayrack'],
  [/stall partition/i, 'stallpartition'],
  [/stool/i, 'stool'],
  [/cupboard|wardrobe|armoire/i, 'cupboard'],
  [/dresser/i, 'dresser'],
  [/spinning wheel/i, 'spinwheel'],
  [/loom/i, 'loom'],
  // BEFORE the cradle row: "swaddled babe" is placed by the infant pass, not
  // by an AssetPoint, and must not be read as a second crib.
  [/swaddle/i, 'swaddle'],
  [/cradle/i, 'cradle'],
  [/cauldron|cook ?pot/i, 'cookpot'],
  // A wall-flat bundle (P1 fix round: Hanging Herbs under a ceiling) before
  // the rafter-hung herbs.
  [/herb bundle/i, 'herbbundle'],
  [/hanging herbs/i, 'herbs'],
  // THE LIGHTS. Order matters: "Candelabrum" does not contain "candle", so
  // it needs a row of its own before the candle row; a sanctuary lamp is not
  // the bare lamp; a sconce and a torch bracket are both hung on walls but
  // are not the same fitting. MIRROR of the fitting names the furnishers
  // place (backend castle_plan / poi_generator, light_state's weights).
  [/candelabr/i, 'candelabrum'],
  [/rushlight/i, 'rushlight'],
  [/sanctuary lamp/i, 'sanctuarylamp'],
  [/lantern/i, 'lantern'],
  [/cresset/i, 'cresset'],
  [/torch/i, 'torchbracket'],
  [/sconce/i, 'sconce'],
  [/candle|taper/i, 'candlestand'],
  [/lamp/i, 'hanginglamp'],
  [/hay pile|haystack|hay\b/i, 'haypile'],
  [/notice board|noticeboard/i, 'noticeboard'],
  [/hand ?cart|barrow/i, 'cart'],
  [/butcher block/i, 'butcherblock'],
  [/wash tub|salting tub/i, 'washtub'],
  [/training post|watch post/i, 'workpost'],
  [/broom/i, 'broom'],
  [/map table/i, 'maptable'],
  [/campfire|fire ?pit/i, 'campfire'],
  [/pavilion/i, 'pavilion'],
  [/tent/i, 'tent'],
  [/cook's table|dough table/i, 'table'],
  [/counting table/i, 'desk'],
  [/lord's bed|canopy bed/i, 'lordbed'],
  [/bunk|high-density bed/i, 'bunkbed'],
  [/pallet.*\(rolled\)/i, 'palletroll'],
  [/straw pallet/i, 'palletlaid'],
  [/bedroll|bed roll|pallet|sleeping mat/i, 'bedroll'],
  [/trundle bed/i, 'trundlebed'],
  [/\bcot\b/i, 'cot'],
  [/bed/i, 'bed'],
  [/throne/i, 'throne'],
  [/chair/i, 'chair'],
  [/pews/i, 'pews'],
  // A trade bench is a worktable, not a pew (P1: SpotManager's seat row
  // leaves them out too) — before the bench rows below.
  [/workbench|cheese press|steam box|press|skinning bench|fletching bench/i, 'workbench'],
  // Still a seat: SEAT_KEY_RE and SpotManager both match its name on /bench/.
  [/log bench/i, 'logbench'],
  [/bench/i, 'bench'],
  [/desk/i, 'desk'],
  [/round table/i, 'roundtable'],
  [/boardroom|refectory/i, 'bigtable'],
  [/table/i, 'table'],
  [/service bar|counter/i, 'counter'],
  [/oven|furnace/i, 'oven'],
  [/brazier/i, 'brazier'],
  [/hearth/i, 'hearth'],
  [/quench tub|pool.*tub/i, 'tub'],
  [/still|alembic/i, 'still'],
  [/barrel/i, 'barrel'],
  [/crate stack|packing bins/i, 'cratestack'],
  [/chest|reliquary/i, 'chest'],
  [/crate|bin\b|charcoal/i, 'crate'],
  [/cabinet|shelf/i, 'shelf'],
  [/rack/i, 'rack'],
  // ORDER MATTERS: the crossless altars must be matched before the bare
  // /altar/ rule, which is the christian one and carries a gold crucifix.
  [/altar stone|stone altar/i, 'altar_stone'],
  [/idol post|spirit post|chur\b|god ?post/i, 'idol_post'],
  [/prayer niche|mihrab|ark\b/i, 'prayer_niche'],
  [/bier|catafalque/i, 'bier'],
  [/sarcophagus|\btomb\b|sepulchre|crypt slab/i, 'tomb'],
  [/gravestone|headstone|grave marker/i, 'gravestone'],
  [/altar/i, 'altar'],
  [/font/i, 'font'],
  [/screen/i, 'screen'],
  [/fountain/i, 'fountain'],
  [/pool/i, 'pool'],
  [/millstone/i, 'millstone'],
  [/hopper/i, 'hopper'],
  [/axle|shaft/i, 'axle'],
  [/winch/i, 'winch'],
  [/horse stall/i, 'stall'],
  [/\bhorse\b|destrier|palfrey|courser|rouncey/i, 'horse'],
  [/stall/i, 'stall'],
  [/tapestry/i, 'tapestry'],
  [/washbasin|basin/i, 'basin'],
  [/anvil/i, 'anvil'],
  [/cell door/i, 'celldoor'],
];

/** The plain table's board top (tableParts: 0.72 + half its 0.09). */
export const TABLE_TOP_Y = 0.765;
/** Top deck of the draped timber funeral bier (corpseLayer elevates 'bier' corpses here). */
export const BIER_TOP_Y = 0.725;

/**
 * A taproom table's dressing (the Living Inn): what stands on the board and
 * where, in the TABLE's own frame (dx along its 1.5 m length, dz across its
 * 0.95, yaw about its own), keyed on the table's id — the same table is set
 * the same way on every visit, and no two tables alike. Tankards along both
 * long edges (where the benches are), a jug and cups more often than not, a
 * dice cup and its throw now and then. Pure.
 */
export function tavernTableDressing(tableId: string): { name: string; dx: number; dz: number; yaw: number }[] {
  let h = 2166136261;
  for (let i = 0; i < tableId.length; i++) {
    h ^= tableId.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  // mulberry32 off the id's hash
  let st = h >>> 0;
  const rnd = (): number => {
    st = (st + 0x6d2b79f5) >>> 0;
    let t = st;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const out: { name: string; dx: number; dz: number; yaw: number }[] = [];
  const clear = (dx: number, dz: number, r: number): boolean =>
    out.every((o) => Math.hypot(o.dx - dx, o.dz - dz) >= r);
  const put = (name: string, xs: [number, number], zs: [number, number], r: number): void => {
    for (let k = 0; k < 8; k++) {
      const dx = xs[0] + (xs[1] - xs[0]) * rnd();
      const dz = zs[0] + (zs[1] - zs[0]) * rnd();
      if (clear(dx, dz, r)) {
        out.push({ name, dx, dz, yaw: rnd() * Math.PI * 2 });
        return;
      }
    }
  };
  const tankards = 2 + Math.floor(rnd() * 3);
  for (let i = 0; i < tankards; i++) {
    const side = i % 2 === 0 ? 1 : -1;
    put('Tankard', [-0.6, 0.6], side > 0 ? [0.2, 0.33] : [-0.33, -0.2], 0.16);
  }
  if (rnd() < 0.6) put('Cups and Jug', [-0.4, 0.4], [-0.1, 0.1], 0.3);
  if (rnd() < 0.35) put('Dice Box', [-0.45, 0.45], [-0.12, 0.12], 0.28);
  return out;
}

export function specKeyFor(assetName: string): string {
  for (const [re, key] of NAME_MAP) if (re.test(assetName)) return key;
  return 'crate';
}

/** Does this prop carry a light (a flame the flame field draws)? */
export function carriesLight(specKey: string): boolean {
  return (SPECS[specKey]?.lights?.length ?? 0) > 0;
}

/** Is this prop hung on a wall, its back at local z = 0 (a sconce, a torch
 *  bracket, a hanging lamp, a lantern)? The tier stands it on the face. */
export function isWallFitting(specKey: string): boolean {
  return SPECS[specKey]?.wallMount === true;
}

/** The spec a wall fitting takes when there is no wall to hang it on (its
 *  `standing` form), else the spec itself. */
export function standingKeyFor(specKey: string): string {
  return SPECS[specKey]?.standing ?? specKey;
}

/** The flame kind a prop carries, if any. */
export function lightKindOf(specKey: string): FlameKind | null {
  return SPECS[specKey]?.lights?.[0]?.kind ?? null;
}

/**
 * How high a prop stands: the bottom and top of its bulk (decoration left
 * out) and of its flames, in its own frame — what a click box over a light
 * fitting spans, from its foot to the tip of its flame.
 */
export function propHeightRange(specKey: string): { minY: number; maxY: number } {
  const spec = SPECS[specKey];
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of spec?.parts ?? []) {
    if (p.d) continue;
    minY = Math.min(minY, p.y - Math.abs(p.sy) / 2);
    maxY = Math.max(maxY, p.y + Math.abs(p.sy) / 2);
  }
  for (const l of spec?.lights ?? []) maxY = Math.max(maxY, l.y + 0.12);
  if (!Number.isFinite(minY)) return { minY: 0, maxY: 1 };
  return { minY, maxY };
}

/** The XZ footprint of a prop spec, in its local frame — for nav collision. */
export interface PropFootprint {
  cx: number;
  cz: number;
  hw: number;
  hl: number;
  radius?: number;
}

const footprintCache = new Map<string, PropFootprint | null>();

const geoCache = new Map<string, PropGeo[]>();
/** A spec's built geometry (PropSpec.geo), made once per key. */
function specGeo(specKey: string): PropGeo[] {
  let g = geoCache.get(specKey);
  if (!g) geoCache.set(specKey, (g = SPECS[specKey]?.geo?.() ?? []));
  return g;
}

/** The highest point of a prop's bulk — parts and built geometry, decoration
 *  left out. What the cutaway asks: could this hide a standing body? */
function specTop(specKey: string): number {
  let top = 0;
  for (const p of specFor(specKey)?.parts ?? []) if (!p.d) top = Math.max(top, p.y + p.sy / 2);
  for (const g of specGeo(specKey)) {
    if (g.deco) continue;
    for (let i = 1; i < g.positions.length; i += 3) top = Math.max(top, g.positions[i]);
  }
  return top;
}

/** A part must rise this far over the floor to count as bulk in a footprint.
 *  0.25 and no lower: THE PILLOW ROLL IS LOAD-BEARING (see SPECS.palletlaid) -
 *  a pallet's and a bedroll's flat slabs top out under it, and the backend
 *  treats a cell's "Straw Bed" as flat (room_catalog FLAT_PIECES). */
const FOOT_MIN_TOP = 0.25;
/** A part whose underside is above this hangs from the ceiling (a herb
 *  bundle's rod, a hung banner's rod): a head clears it, so it is no floor
 *  obstacle however far its rolled box reaches sideways. */
const FOOT_HANG_BOTTOM = 1.4;

/**
 * Union the ground footprint of a prop's standing parts (rotated AABBs),
 * skipping flat floor-decor (rugs) that a floating wisp glides over. Returns
 * null when the prop has no bulk worth routing around. Cached per spec key.
 * Built geometry (a tent's canvas) counts by its vertices; decoration — a
 * guy line, a peg — does not count at all.
 */
export function propFootprint(specKey: string, withHung = false): PropFootprint | null {
  // `withHung` keeps the ceiling-hung parts in (a light's click box has to
  // cover the candle bar and the lamp bowl; a body walks under them).
  const cacheKey = withHung ? `${specKey}|hung` : specKey;
  const hit = footprintCache.get(cacheKey);
  if (hit !== undefined) return hit;
  const spec = specFor(specKey);
  // A spec that SAYS where it blocks (a tree: its trunk) is not measured.
  if (spec && spec.foot !== undefined) {
    const f = spec.foot;
    const fp: PropFootprint | null = f
      ? { cx: f.cx ?? 0, cz: f.cz ?? 0, hw: f.hw, hl: f.hl, ...(f.radius !== undefined ? { radius: f.radius } : {}) }
      : null;
    footprintCache.set(cacheKey, fp);
    return fp;
  }
  if (!spec || spec.parts.length === 0) {
    footprintCache.set(cacheKey, null);
    return null;
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;
  for (const g of specGeo(specKey)) {
    if (g.deco) continue;
    let gTop = 0;
    for (let i = 1; i < g.positions.length; i += 3) gTop = Math.max(gTop, g.positions[i]);
    if (gTop < 0.25) continue; // flat decor, the same rule as a part's
    for (let i = 0; i < g.positions.length; i += 3) {
      minX = Math.min(minX, g.positions[i]);
      maxX = Math.max(maxX, g.positions[i]);
      minZ = Math.min(minZ, g.positions[i + 2]);
      maxZ = Math.max(maxZ, g.positions[i + 2]);
    }
  }
  for (const p of spec.parts) {
    if (p.d) continue; // decoration: a guy line is not a wall
    // The part's box as it STANDS: rolled about Z (rz) THEN turned about Y
    // (ry) - the order `seg` builds a laid rod in (a banner's 1.9 m top rod
    // is rolled flat: its ends are 0.95 m out, which a yaw-only box read as
    // its own 0.08 m width).
    const hx = Math.abs(p.sx) / 2;
    const hy = Math.abs(p.sy) / 2;
    const hz = Math.abs(p.sz) / 2;
    const rc = Math.abs(Math.cos(p.rz ?? 0));
    const rs = Math.abs(Math.sin(p.rz ?? 0));
    const rolledX = hx * rc + hy * rs;
    const rolledY = hx * rs + hy * rc;
    // flat decor (a mat, a pelt): not an obstacle.
    if (p.y + rolledY < FOOT_MIN_TOP) continue;
    // hung from the ceiling: not a floor obstacle either.
    if (!withHung && p.y - rolledY > FOOT_HANG_BOTTOM) continue;
    const ry = p.ry ?? 0;
    const c = Math.abs(Math.cos(ry));
    const s = Math.abs(Math.sin(ry));
    const ex = rolledX * c + hz * s;
    const ez = rolledX * s + hz * c;
    minX = Math.min(minX, p.x - ex);
    maxX = Math.max(maxX, p.x + ex);
    minZ = Math.min(minZ, p.z - ez);
    maxZ = Math.max(maxZ, p.z + ez);
  }
  if (!Number.isFinite(minX)) {
    footprintCache.set(cacheKey, null);
    return null;
  }
  const fp: PropFootprint = {
    cx: (minX + maxX) / 2,
    cz: (minZ + maxZ) / 2,
    hw: (maxX - minX) / 2,
    hl: (maxZ - minZ) / 2,
  };
  footprintCache.set(cacheKey, fp);
  return fp;
}

/** A prop's whole drawn bulk, in its own frame: half-widths about (cx, cz)
 *  and its bottom and top. */
export interface PropPickBounds extends PropFootprint {
  minY: number;
  maxY: number;
}

const pickBoundsCache = new Map<string, PropPickBounds | null>();

/**
 * The box a CLICK on a prop is tested against (InteriorTier's furniture
 * pick proxies): every non-decoration part and built piece as it stands,
 * the flat ones included, and its flames.
 *
 * Not propFootprint: the footprint leaves out what a body may walk over or
 * under (a pallet's straw slab, a canopy), and those are exactly what the
 * player sees and points at. A laid pallet's footprint is its pillow roll
 * alone. Decoration (`d`: strewn straw, a guy line) stays out, so a click
 * an arm's length from the piece is the floor's (bug 11-15: "my mouse
 * might be far away but it still thinks my mouse is hovering over a bench").
 */
export function propPickBounds(specKey: string): PropPickBounds | null {
  const hit = pickBoundsCache.get(specKey);
  if (hit !== undefined) return hit;
  const spec = specFor(specKey);
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;
  if (spec) {
    for (const g of spec.geo ? specGeo(specKey) : []) {
      if (g.deco) continue;
      for (let i = 0; i < g.positions.length; i += 3) {
        minX = Math.min(minX, g.positions[i]);
        maxX = Math.max(maxX, g.positions[i]);
        minY = Math.min(minY, g.positions[i + 1]);
        maxY = Math.max(maxY, g.positions[i + 1]);
        minZ = Math.min(minZ, g.positions[i + 2]);
        maxZ = Math.max(maxZ, g.positions[i + 2]);
      }
    }
    for (const p of spec.parts) {
      if (p.d) continue;
      // rolled about Z, then turned about Y: propFootprint's own reading
      const hx = Math.abs(p.sx) / 2;
      const hy = Math.abs(p.sy) / 2;
      const hz = Math.abs(p.sz) / 2;
      const rc = Math.abs(Math.cos(p.rz ?? 0));
      const rs = Math.abs(Math.sin(p.rz ?? 0));
      const rolledX = hx * rc + hy * rs;
      const rolledY = hx * rs + hy * rc;
      const c = Math.abs(Math.cos(p.ry ?? 0));
      const s = Math.abs(Math.sin(p.ry ?? 0));
      const ex = rolledX * c + hz * s;
      const ez = rolledX * s + hz * c;
      minX = Math.min(minX, p.x - ex);
      maxX = Math.max(maxX, p.x + ex);
      minY = Math.min(minY, p.y - rolledY);
      maxY = Math.max(maxY, p.y + rolledY);
      minZ = Math.min(minZ, p.z - ez);
      maxZ = Math.max(maxZ, p.z + ez);
    }
    if (Number.isFinite(minX)) for (const l of spec.lights ?? []) maxY = Math.max(maxY, l.y + 0.12);
  }
  const b: PropPickBounds | null = Number.isFinite(minX)
    ? {
        cx: (minX + maxX) / 2,
        cz: (minZ + maxZ) / 2,
        hw: (maxX - minX) / 2,
        hl: (maxZ - minZ) / 2,
        minY: Math.max(0, minY),
        maxY,
      }
    : null;
  pickBoundsCache.set(specKey, b);
  return b;
}

/** The highest point of a prop's standing parts as they STAND - rolled about Z
 *  (rz) as `seg` and the laid rods are, which propHeightRange (a part's own
 *  length up) reads as the rod's whole length standing. Decoration left out. */
export function propRolledTop(specKey: string): number {
  let top = 0;
  for (const p of SPECS[specKey]?.parts ?? []) {
    if (p.d) continue;
    const hx = Math.abs(p.sx) / 2;
    const hy = Math.abs(p.sy) / 2;
    top = Math.max(top, p.y + hx * Math.abs(Math.sin(p.rz ?? 0)) + hy * Math.abs(Math.cos(p.rz ?? 0)));
  }
  return top;
}

/** The heights a body can make contact with on a piece of furniture, in the
 *  prop's own local space (metres above the floor it stands on). */
export interface PropSurfaces {
  /** Top of the seat — a chair, a bench, a pew, a throne. */
  seatY: number | null;
  /** Top of the sleeping surface — a mattress, a pallet, a bedroll. */
  deckY: number | null;
  /** Top of the work surface — a table, a counter, an altar, a workbench. */
  workY: number | null;
}

const surfaceCache = new Map<string, PropSurfaces>();

/**
 * Where a body actually MEETS a prop, derived from the prop's own parts.
 *
 * Derived, never tabulated. A parallel table of "a chair seat is 0.485" drifts
 * away from the mesh the first time someone nudges a spec, and the failure is
 * silent: a soul hovering a few centimetres over a bench looks like a bug in
 * the pose rig, not in a number nobody re-read. Reading it back off the parts
 * means the seat is wherever the seat actually is.
 *
 * The bands are what make each kind identifiable. Sitting height is 0.28..0.72
 * — above a footstool, below a table. A bed deck is anything long enough to
 * lie on (sz >= 1.2) under 0.85, which excludes a canopy overhead. A work
 * surface is 0.55..1.15, so a counter and an altar qualify and a chair does
 * not.
 *
 * Take the HIGHEST deck, not the lowest. The lowest is the bedstead: reading
 * it off `bed` gave 0.330 where the mattress is at 0.615, which would have
 * laid every sleeper in the game inside the frame of their own bed.
 */
export function propSurfaces(specKey: string): PropSurfaces {
  const hit = surfaceCache.get(specKey);
  if (hit !== undefined) return hit;
  const spec = specFor(specKey);
  const out: PropSurfaces = { seatY: null, deckY: null, workY: null };
  if (spec) {
    for (const p of spec.parts) {
      if (p.d) continue; // a strap or a stripe is nowhere a body rests
      // Only real slabs: a bedpost is tall and thin and is not a surface.
      const top = p.y + Math.abs(p.sy) / 2;
      const area = Math.abs(p.sx) * Math.abs(p.sz);
      if (top >= 0.28 && top <= 0.72 && area >= 0.1) {
        if (out.seatY === null || top > out.seatY) out.seatY = top;
      }
      if (top >= 0.1 && top <= 0.85 && Math.abs(p.sz) >= 1.2) {
        if (out.deckY === null || top > out.deckY) out.deckY = top;
      }
      if (top >= 0.55 && top <= 1.15 && area >= 0.4) {
        if (out.workY === null || top > out.workY) out.workY = top;
      }
    }
  }
  surfaceCache.set(specKey, out);
  return out;
}

function primitiveFor(scene: Scene, p: Part): Mesh {
  switch (p.k) {
    case 'cyl':
      return MeshBuilder.CreateCylinder('part', { diameter: 1, height: 1, tessellation: 10 }, scene);
    case 'cone':
      return MeshBuilder.CreateCylinder(
        'part',
        { diameterTop: 0, diameterBottom: 1, height: 1, tessellation: 8 },
        scene,
      );
    case 'pyramid':
      return MeshBuilder.CreateCylinder(
        'part',
        { diameterTop: 0, diameterBottom: 1.4, height: 1, tessellation: 4 },
        scene,
      );
    case 'sphere':
      return MeshBuilder.CreateSphere('part', { diameter: 1, segments: 6 }, scene);
    case 'bowl':
      // A flared bowl: wider at the rim (top) than at the foot.
      return MeshBuilder.CreateCylinder(
        'part',
        { diameterTop: 1, diameterBottom: 0.55, height: 1, tessellation: 12 },
        scene,
      );
    case 'ring':
      // A hoop about Y (a rim, a torch ring, a cresset's band). The tube's
      // thickness scales with the hoop, so a small ring is a thin one.
      return MeshBuilder.CreateTorus('part', { diameter: 1, thickness: 0.12, tessellation: 14 }, scene);
    default:
      return MeshBuilder.CreateBox('part', { size: 1 }, scene);
  }
}

/**
 * THE OPEN-SKY TWIN OF A FAMILY. A bench in a court at grade stands out of
 * doors — under the keep's outdoor rig, lit by its sun and sky and throwing
 * its shadow into the map (render/outdoors.ts) — and the same bench in the
 * hall stands indoors, lit by the hearth and the windows and by NO sun. One
 * source cannot be both: `outdoors.stand()` scopes a MESH to the rig's lights
 * and shuts every other light out of it, so standing the shared source would
 * light every hall bench by the sun. So a placement made with `openSky` goes
 * to a source of its own, keyed `<spec>@sky`, and everything that asks what
 * the family IS (its spec, its height, its footprint, whether it is a seat,
 * whether it is stowed) asks it of the spec (`baseKey`). The indoor source is
 * exactly what it always was.
 */
const SKY_SUFFIX = '@sky';
/** A source key less its open-sky suffix: the spec its parts are built from
 *  (a family's, or one of its designs': VARIETY). */
const partsKey = (key: string): string => (key.endsWith(SKY_SUFFIX) ? key.slice(0, -SKY_SUFFIX.length) : key);
/** A source key's FAMILY: less its open-sky suffix and its design
 *  (`bed~1.2@sky` -> `bed`). What everything that asks what the family IS
 *  (stowed? a seat? its footprint?) asks of. */
const baseKey = (key: string): string => {
  const k = partsKey(key);
  const at = k.indexOf(VAR_SEP);
  return at < 0 ? k : k.slice(0, at);
};
/** A layer no camera draws; a shadow map's explicit caster list still does
 *  (keepShell.ts says why, from Babylon's source). */
const LAYER_SHADOW_ONLY = 0x10000000;

/**
 * What an open-sky mesh is to the outdoor rig: the family's `source` (stand,
 * receive, cast), its see-through `ghost` under the fading cutaway (stand and
 * receive; gauze throws no shadow), or its `shade` — the instances the
 * cutaway has taken out of the view, still in the shadow map on a layer the
 * camera does not draw (cast only), so a well head cut away because it
 * stands between the lens and the room keeps its shadow on the court: a
 * shadow that comes and goes as the camera orbits reads as a bug (the keep
 * shell casts unseen for the same reason — keepShell.ts, 3059c69).
 */
export type SkyRole = 'source' | 'ghost' | 'shade';

/**
 * Placement collector: props are gathered per (spec, floor) and flushed to
 * thin-instance buffers, so an entire furnished floor costs one draw call
 * per distinct prop type. Their lights are flames in one shared flame field
 * (render/flames.ts): two more draws for every flame in the scene, each one
 * keyed by its fitting so it can be lit and put out.
 */
/** Below this, a prop cannot hide a standing figure — tables, chests, kists. */
const CUTAWAY_PROP_MIN_HEIGHT = 0.95;
/** Families a body may be sitting or lying on: never cut, or it floats. */
const SEAT_KEY_RE = /throne|bench|stool|chair|pew|bed|cot|dais|settle|cradle/i;

/**
 * One placed prop as a sight test sees it: where it stands and how it is
 * turned, its own footprint (prop-local, as propFootprint gives it) and how
 * tall it stands. The castle's corridor test ignores all but x and z; the
 * camp's asks whether the eye ray actually passes through this box.
 */
export interface PropBulk {
  x: number;
  z: number;
  yaw: number;
  cx: number;
  cz: number;
  hw: number;
  hl: number;
  /** Its foot (the instance's own floor: an upper storey's, a cellar's) and
   *  top, in world Y (R13). */
  y0: number;
  top: number;
  /** Tall enough to hide a standing figure (CUTAWAY_PROP_MIN_HEIGHT): only
   *  such a prop may fade. */
  tall: boolean;
}

/** What the cutaway does with a prop (R14): leaves it, FADES it to a ghost
 *  (a tall free-standing one in the way: never a seat, never one too short to
 *  hide anybody), or HIDES it (a wall fitting on a lowered wall, a piece
 *  under a hidden pitch: whatever its height, never a seat). */
export type PropCut = 'keep' | 'fade' | 'hide';
/** A cutaway sight test: what becomes of the prop at (x, z)? */
export type PropSightTest = (x: number, z: number, bulk: PropBulk) => PropCut;

/** How see-through a prop in the way turns, under the fading cutaway. */
const GHOST_ALPHA = 0.15;
/** Seconds to fade from solid to GHOST_ALPHA, and the same to come back. */
const GHOST_FADE_S = 0.35;

/** A family's see-through twin: the instances the fading cutaway has taken
 *  off the solid source, drawn translucent. */
interface Ghost {
  mesh: Mesh;
  mat: StandardMaterial;
  alpha: number;
  /** Matrices (16 floats each) drawn here instead of on the source. */
  shown: number[];
  /** Does anything of this family stand in the way right now? */
  wanted: boolean;
}

/** `arr` less every instance of `drop`, matched by position (the matrices are
 *  the same numbers, copied: a translation identifies an instance). */
function withoutMatrices(arr: number[], drop: number[]): number[] {
  if (drop.length === 0) return arr;
  const out: number[] = [];
  for (let i = 0; i < arr.length; i += 16) {
    let gone = false;
    for (let j = 0; j < drop.length; j += 16) {
      if (arr[i + 12] === drop[j + 12] && arr[i + 13] === drop[j + 13] && arr[i + 14] === drop[j + 14]) {
        gone = true;
        break;
      }
    }
    if (!gone) for (let k = 0; k < 16; k++) out.push(arr[i + k]);
  }
  return out;
}

/** Two placement lists as one (either may be absent): `a` itself when `b` adds
 *  nothing, so the common case copies nothing. */
function joined(a: number[] | undefined, b: number[] | undefined): number[] | undefined {
  if (!b || b.length === 0) return a;
  if (!a || a.length === 0) return b;
  return a.concat(b);
}

/** What the tier knows about a light when it asks whether it burns. */
export interface LightInfo {
  /** The fitting's asset id, when the placement named one. */
  assetId: string | null;
  kind: FlameKind;
  /** Standing out of doors (a court's brazier, a wall walk's cresset). */
  outdoor: boolean;
  level: number;
}

/** Extra facts about one placement (`place`). */
export interface PlaceOpts {
  /** The asset id — what a light is lit and snuffed by. */
  id?: string;
  /** The face of the wall the prop stands against: its inward normal and a
   *  point on the face. A light's pool stops there (and a hung light lays a
   *  splash on it). */
  wall?: { nx: number; nz: number; x: number; z: number } | null;
  /** A wall fitting with no wall near enough to hang on: draw its
   *  free-standing form (PropSpec.standing). */
  standing?: boolean;
  /** Out of doors for its LIGHT (any open-air room: a court, a wall walk),
   *  whatever `openSky` says about the outdoor rig: a brazier out there is a
   *  scheduled light, not a kept fire. Defaults to `openSky`. */
  outdoor?: boolean;
  /** Open Country's variety: the prop drawn at this size (a uniform scale,
   *  0.6..1.6 from the server) and dyed by this tint (-1 lush .. 1 dry).
   *  Absent: the spec as it is. See `assetLook`. */
  scale?: number;
  tint?: number;
  /** It stands inside a wild landmark's walls (Open Country): while the
   *  landmark's exterior stands whole (`setShellWhole`) it is not drawn, nor is
   *  the light it carries. See SHELL_SLOT. */
  shell?: boolean;
  /** The room it stands in (any key unique to the room: the building's and
   *  the room's ids) and whether that room is a gentle one (isGentleRoom):
   *  a family with designs (VARIETY) draws the one this room hashes to, and
   *  every piece of that family in the room matches. Absent: the family's
   *  own design. */
  variety?: { room: string; gentle: boolean };
  /** A banner's town (the AssetPoint's `arms`: a town hall's, the settlement
   *  id): drawn as that town's own banner (armsKey), the colours of the one
   *  over its street door. Absent: the tapestry it always was. */
  arms?: string;
  /** Epic 2.5: optional blazoned ArmsSpec for a tapestry, wall banner, or pavilion. */
  armsSpec?: ArmsSpec | null;
  /** Lift the prop this far over its storey's floor (P1: a rafter-hung piece
   *  raised from its 2.4 m hook to the roof frame above it). */
  yOffset?: number;
  /** It hangs from a landmark ROOF (P1): drawn as its roof twin (roofHungKey;
   *  its cords up to the pitch are the tier's) and never with a storey drawn
   *  as structure under the one on show, where its roof is not. */
  hang?: boolean;
}

/** Optional building-level heraldry defaults passed into PropKit. */
export interface PropHeraldry {
  /** Keep/fort lord's arms for interior tapestries, wall banners & camp pavilions. */
  keepArms?: ArmsSpec | null;
  /** County/town civic arms for town-hall wall banners (assets carrying `arms` town key). */
  townArms?: ArmsSpec | null;
}

/**
 * A placement inside a wild landmark's walls (PlaceOpts.shell) is filed under
 * `level + SHELL_SLOT` in the same per-level map, beside the level's own: the
 * level switch draws it with the level unless the landmark's exterior is whole
 * (`PropKit.setShellWhole`). No real storey is anywhere near this number.
 */
const SHELL_SLOT = 10000;

/**
 * HOW ONE PLACED ASSET VARIES — the size and tint an Open Country AssetPoint
 * may carry (net/BackendAPI BuildingAsset: on the asset, or in its blob). Both
 * absent, or not numbers: undefined, and the prop is drawn as its spec has it.
 * Clamped to what the server promises and a little slack (scale 0.3..3, tint
 * -1..1), so a wild value cannot grow a tree through the sky.
 */
export function assetLook(a: {
  scale?: number | null;
  tint?: number | null;
  blob?: { scale?: number | null; tint?: number | null } | null;
}): { scale?: number; tint?: number } {
  const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);
  const scale = num(a.scale) ?? num(a.blob?.scale);
  const tint = num(a.tint) ?? num(a.blob?.tint);
  return {
    scale: scale === undefined ? undefined : Math.max(0.3, Math.min(3, scale)),
    tint: tint === undefined ? undefined : Math.max(-1, Math.min(1, tint)),
  };
}

/**
 * A tint as the instance colour that multiplies a prop's own vertex colours:
 * dry (> 0) leans toward ochre and takes the blue out, lush (< 0) toward a
 * deeper green. It reads on leaf and on grass-stained stone alike, and a tint
 * of 0 is 1 on every channel.
 */
function tintColour(t: number): [number, number, number] {
  if (t >= 0) return [1 + 0.35 * t, 1 + 0.04 * t, 1 - 0.45 * t];
  const u = -t;
  return [1 - 0.3 * u, 1 + 0.06 * u, 1 - 0.06 * u];
}

/** A placed prop's light, as the kit tracks it. */
interface LightAnchor {
  src: FlameSource;
  /** Its family key and storey, and the placement's own translation — to
   *  hide it with its prop when the cutaway takes the prop away. */
  key: string;
  level: number;
  px: number;
  pz: number;
  info: LightInfo;
  /** A kept fire burns whatever the hour: a hearth, an oven, a campfire, the
   *  embers under a pot, a brazier INDOORS (backend light_state's rule). */
  kept: boolean;
  /** Stands inside a wild landmark's walls (PlaceOpts.shell). */
  shell: boolean;
}

/** Smoke blob size per kind (AtmosQuads' old `s`), 0 = no smoke. */
const SMOKE: Partial<Record<FlameKind, number>> = {
  hearth: 0.62,
  oven: 0.36,
  brazier: 0.4,
  cresset: 0.3,
  campfire: 0.28,
  embers: 0.28,
};

const KEPT_KINDS = new Set<FlameKind>(['hearth', 'oven', 'campfire', 'embers']);

/** The winter twins (WILD_WINTER's values): spec keys that take no tint. */
const WINTER_TWINS = new Set<string>(Object.values(WILD_WINTER));

/** The GLB override manifest, asked ONCE per session (seekers-loading C3): there is none
 *  today, and asking on every keep entry cost a 404 each time. Its answer — absence
 *  included — is kept; each scene still imports the GLBs it names into itself. */
type PropManifest = Record<string, { file: string; scale?: number; y?: number }>;
let propManifestOnce: Promise<PropManifest | null> | null = null;
const propManifest = (): Promise<PropManifest | null> =>
  (propManifestOnce ??= (async () => {
    try {
      const res = await fetch('/props/manifest.json');
      if (!res.ok) return null;
      return (await res.json()) as PropManifest;
    } catch {
      return null; // no manifest — procedural props all the way down
    }
  })());

export class PropKit {
  private readonly sources = new Map<string, Mesh>();
  /** specKey -> level -> matrices */
  private readonly placements = new Map<string, Map<number, number[]>>();
  /** specKey -> `x|z` of a placement's translation (as the matrix buffer holds
   *  it) -> its tint. Only the families that were given one are here; they
   *  alone get an instance-colour buffer (showLevels), so everything else is
   *  drawn exactly as it always was. */
  private readonly tints = new Map<string, Map<string, number>>();
  /** Every light a placed prop carries, by source id. */
  private readonly lightAnchors = new Map<string, LightAnchor>();
  private flameField: FlameField | null = null;
  /** Does a (non-kept) light burn? The tier's answer; everything by default. */
  private litOf: (info: LightInfo) => boolean = () => true;
  private propMat: StandardMaterial | null = null;
  /** Prop families currently put away (e.g. bedding stowed for the day). */
  private readonly hiddenKeys = new Set<string>();
  /** The wild is under snow: its broadleaf and bushes are bare, its conifers
   *  frosted (WILD_WINTER). See setWinter. */
  private winter = false;
  /** A wild host's ground under each placement (see setGround); null: flat. */
  private groundDelta: ((x: number, z: number, level: number) => number) | null = null;
  /** A wild landmark's exterior stands whole: what is inside its walls
   *  (PlaceOpts.shell) is not drawn (see setShellWhole). */
  private shellWhole = false;
  private lastLevel: number | null = null;
  private lastBelow: number[] = [];
  /** The tier's sight test, while a cutaway is in force. */
  private cutaway: PropSightTest | null = null;
  /** Fade what is in the way to a ghost instead of dropping it (the camp). */
  private fade = false;
  private readonly ghosts = new Map<string, Ghost>();
  private readonly ghostMats = new Map<StandardMaterial, StandardMaterial>();
  private ghostTicking = false;
  /** specKey -> may this family be culled by the cutaway? Memoised. */
  private readonly cuttableKeys = new Map<string, boolean>();
  /** Keys whose source is a GLB override (no parts to rebuild a ghost from). */
  private readonly glbKeys = new Set<string>();
  /** Outdoor lights these props also stand under (the camp; see setOpenSky). */
  private openSky: Light[] = [];
  /** Told of every open-sky source, ghost and shade as it is made (watchSky). */
  private readonly skyWatchers: ((mesh: Mesh, role: SkyRole) => void)[] = [];
  /** Open-sky key -> its shadow-only twin (SkyRole 'shade'). */
  private readonly shades = new Map<string, Mesh>();
  /** `key|x|z` of every placement hung from a landmark roof (PlaceOpts.hang):
   *  left out of the storeys drawn as structure under the one on show. */
  private readonly roofHung = new Set<string>();
  /** The roofs are not drawn over the storey on show either (a roof view):
   *  its rafter-hung pieces go too (setRoofHungHidden). */
  private roofHungHidden = false;
  /** Epic 2.5: building-level heraldic defaults & per-kit heraldry source specs/materials. */
  private keepArms: ArmsSpec | null = null;
  private townArms: ArmsSpec | null = null;
  private readonly heraldryKeys = new Map<string, string>();
  private readonly heraldryEntries = new Map<string, { kind: 'tapestry' | 'banner' | 'pavilion'; arms: ArmsSpec }>();
  private readonly heraldryMats = new Map<string, StandardMaterial>();

  constructor(private readonly scene: Scene, heraldry?: PropHeraldry) {
    if (heraldry) this.setHeraldry(heraldry);
  }

  /** Set building-level keep/town heraldic arms before placing tapestries, banners, or pavilions. */
  setHeraldry(heraldry: PropHeraldry): void {
    if (heraldry.keepArms !== undefined) this.keepArms = hasArmsSpec(heraldry.keepArms) ? heraldry.keepArms : null;
    if (heraldry.townArms !== undefined) this.townArms = hasArmsSpec(heraldry.townArms) ? heraldry.townArms : null;
  }

  private heraldicKeyFor(spec: 'tapestry' | 'pavilion', kind: 'tapestry' | 'banner' | 'pavilion', arms: ArmsSpec): string {
    const id = `${kind}|${armsSig(arms)}`;
    let key = this.heraldryKeys.get(id);
    if (!key) {
      const tag = kind === 'banner' ? 'hb' : kind === 'pavilion' ? 'hp' : 'ht';
      key = `${spec}${VAR_SEP}${tag}${this.heraldryKeys.size}`;
      this.heraldryKeys.set(id, key);
      this.heraldryEntries.set(key, { kind, arms });
    }
    return key;
  }

  private heraldicMatFor(kind: 'tapestry' | 'banner', arms: ArmsSpec): StandardMaterial {
    const id = `${kind}|${armsSig(arms)}`;
    const hit = this.heraldryMats.get(id);
    if (hit) return hit;
    const S = 256;
    const tex = new DynamicTexture(`tex:prop:${kind}:${this.heraldryMats.size}`, { width: S, height: S }, this.scene, true, Texture.TRILINEAR_SAMPLINGMODE);
    const ctx = tex.getContext() as unknown as CanvasRenderingContext2D;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, S, S);
    paintArmsToCanvas(ctx, arms, S, S - 16, kind, { folds: true, border: kind === 'tapestry' });
    tex.hasAlpha = false;
    tex.wrapU = Texture.CLAMP_ADDRESSMODE;
    tex.wrapV = Texture.CLAMP_ADDRESSMODE;
    tex.anisotropicFilteringLevel = 8;
    tex.update(true);
    selfHealMips(this.scene, tex);
    this.scene.onDisposeObservable.addOnce(() => tex.dispose());
    const mat = new StandardMaterial(`mat:prop:${kind}:${this.heraldryMats.size}`, this.scene);
    mat.diffuseColor = Color3.White();
    mat.specularColor = Color3.Black();
    mat.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
    mat.maxSimultaneousLights = 8;
    mat.diffuseTexture = tex;
    this.heraldryMats.set(id, mat);
    return mat;
  }

  /**
   * THE ROOFS ARE TAKEN AWAY (a building's roof view outside a keep, where
   * every storey is drawn with its roof pitches hidden): what hangs from them
   * goes with them, on the storey on show as on those under it (Argon P1 diff
   * F3.3: they floated over a roofless building). Takes effect at the next
   * `showLevels`; nothing is placed `hang` but under a landmark roof.
   */
  setRoofHungHidden(on: boolean): void {
    this.roofHungHidden = on;
  }

  /**
   * Optional GLB/glTF overrides from game/public/props/manifest.json.
   * Call before the first place(); missing manifest is fine.
   */
  async loadOverrides(): Promise<void> {
    const manifest = await propManifest();
    if (!manifest) return;
    for (const [name, cfg] of Object.entries(manifest)) {
      try {
        const r = await SceneLoader.ImportMeshAsync('', '/props/', cfg.file, this.scene);
        const withGeo = r.meshes.filter((m) => m.getTotalVertices() > 0) as Mesh[];
        for (const m of r.meshes) m.setEnabled(false);
        const merged =
          withGeo.length > 1 ? Mesh.MergeMeshes(withGeo, true, true, undefined, false, true) : withGeo[0];
        if (!merged) continue;
        merged.scaling.setAll(cfg.scale ?? 1);
        merged.position.y = cfg.y ?? 0;
        merged.bakeCurrentTransformIntoVertices();
        merged.setEnabled(false); // showLevel() enables it once it has instances
        merged.isPickable = false;
        merged.name = `prop:${name}:glb`;
        this.sources.set(specKeyFor(name), merged);
        this.glbKeys.add(specKeyFor(name));
        console.info(`[props] '${name}' using ${cfg.file}`);
      } catch (err) {
        console.warn(`[props] override for '${name}' failed — procedural fallback:`, err);
      }
    }
  }

  /**
   * Queue one prop at a floor-local position, facing yaw. `openSky`: it
   * stands out of doors (a court at grade), on its family's open-sky twin
   * (SKY_SUFFIX) — for the tier to hand to the outdoor rig (watchSky).
   */
  place(
    assetName: string,
    level: number,
    x: number,
    baseY: number,
    z: number,
    yaw: number,
    openSky = false,
    opts: PlaceOpts = {},
  ): void {
    // On a wild host's terrain the prop stands on the hill (setGround).
    if (this.groundDelta) baseY += this.groundDelta(x, z, level);
    if (opts.yOffset) baseY += opts.yOffset;
    const named = specKeyFor(assetName);
    const twin = opts.hang ? roofHungKey(named) : null;
    const standing = twin ?? (opts.standing ? standingKeyFor(named) : named);
    // In winter the wild's broadleaf, bushes and conifers are their bare and
    // frosted twins (setWinter): the same footprint, a different dress.
    const spec = this.winter ? (WILD_WINTER[standing] ?? standing) : standing;
    // The room's design of a family that has several (VARIETY) — never over
    // a GLB override, which replaces the family's look whole.
    // A town hall's banner (PlaceOpts.arms) or keep tapestry/pavilion with blazoned ArmsSpec.
    let drawn = spec;
    let isTexturedHeraldic = false;
    if (!this.glbKeys.has(spec)) {
      if (spec === 'tapestry') {
        const civic = !!opts.arms;
        const hArms = hasArmsSpec(opts.armsSpec) ? opts.armsSpec : civic ? this.townArms : this.keepArms;
        if (hArms) {
          drawn = this.heraldicKeyFor('tapestry', civic ? 'banner' : 'tapestry', hArms);
          isTexturedHeraldic = true;
        } else if (opts.arms) {
          drawn = armsKey(opts.arms);
        } else if (opts.variety) {
          drawn = varietyKey(spec, opts.variety.room, opts.variety.gentle);
        }
      } else if (spec === 'pavilion') {
        const hArms = hasArmsSpec(opts.armsSpec) ? opts.armsSpec : this.keepArms;
        drawn = hArms ? this.heraldicKeyFor('pavilion', 'pavilion', hArms) : spec;
      } else if (opts.variety) {
        drawn = varietyKey(spec, opts.variety.room, opts.variety.gentle);
      }
    }
    const key = openSky ? drawn + SKY_SUFFIX : drawn;
    const rot = Quaternion.FromEulerAngles(0, yaw, 0);
    // A size (Open Country) is a uniform scale in the matrix. Everything that
    // reads a matrix back (the cutaway's yaw, the footprints) is taken with
    // it — bulkAt — and the lights it carries are not scaled (none of the
    // wild props carries one).
    const sc = opts.scale ?? 1;
    const mat = Matrix.Compose(sc === 1 ? Vector3.One() : new Vector3(sc, sc, sc), rot, new Vector3(x, baseY, z));

    let byLevel = this.placements.get(key);
    if (!byLevel) this.placements.set(key, (byLevel = new Map()));
    const slot = opts.shell ? level + SHELL_SLOT : level;
    const arr = byLevel.get(slot) ?? [];
    mat.copyToArray(arr, arr.length);
    byLevel.set(slot, arr);
    if (opts.hang) this.roofHung.add(`${key}|${mat.m[12]}|${mat.m[14]}`);
    // (Only the untextured families: a textured camp material binds a UV, and
    // position, normal, colour, UV, the four matrix columns and an instance
    // colour are nine vertex buffers — WebGPU's limit is eight. The shared
    // `mat:props` reads no UV, so it binds seven and the colour makes eight.)
    if (opts.tint && !SPECS[spec]?.mat && !isTexturedHeraldic) {
      let at = this.tints.get(key);
      if (!at) this.tints.set(key, (at = new Map()));
      at.set(`${mat.m[12]}|${mat.m[14]}`, opts.tint);
    }

    const defs = SPECS[spec]?.lights;
    if (defs && defs.length > 0) {
      this.placeLight(defs, spec, key, level, mat, baseY, yaw, opts.outdoor ?? openSky, opts);
    }
  }

  /** One placed prop's light: ONE source, however many tongues. */
  private placeLight(
    defs: LightDef[],
    spec: string,
    key: string,
    level: number,
    mat: Matrix,
    baseY: number,
    yaw: number,
    outdoor: boolean,
    opts: PlaceOpts,
  ): void {
    const pts = defs.map((d) => Vector3.TransformCoordinates(new Vector3(d.x, d.y, d.z), mat));
    const c = new Vector3(0, 0, 0);
    for (const p of pts) c.addInPlace(p);
    c.scaleInPlace(1 / pts.length);
    const kind = defs[0].kind;
    // The placement's translation exactly as the thin-instance buffer holds
    // it (a float32 matrix), so the cutaway's cut can be matched back.
    const m = mat.m;
    const id = opts.id ?? `${key}@${level}:${m[12]},${m[14]}`;
    const w = opts.wall ?? null;
    const d = w ? (c.x - w.x) * w.nx + (c.z - w.z) * w.nz : 0;
    const src: FlameSource = {
      id,
      x: c.x,
      y: c.y,
      z: c.z,
      kind,
      yaw,
      scale: defs[0].s ?? 1,
      tongues: pts.length > 1 ? pts.map((p) => [p.x, p.y, p.z] as const) : undefined,
      floorY: baseY,
      wall: w && d > -0.05 ? { nx: w.nx, nz: w.nz, d: Math.max(0, d), mounted: SPECS[spec]?.wallMount === true } : null,
    };
    const info: LightInfo = { assetId: opts.id ?? null, kind, outdoor, level };
    const kept = KEPT_KINDS.has(kind) || (kind === 'brazier' && !outdoor);
    this.lightAnchors.set(id, { src, key, level, px: m[12], pz: m[14], info, kept, shell: opts.shell === true });
    const field = this.flames();
    field.add(src);
    field.setLit(id, kept || this.litOf(info), true);
    // Nothing shows until the level switch says which storey is on show.
    // This one source only: asking every light placed so far again, for each
    // light placed, made a keep's load quadratic in its fittings.
    field.setShownOne(id, 'hidden');
  }

  /** The flame field every light of this kit burns in (made on first use). */
  flames(): FlameField {
    if (!this.flameField) this.flameField = new FlameField(this.scene, 'flames');
    return this.flameField;
  }

  /**
   * Who decides whether a light burns — the tier's answer (the room's `lit`,
   * else the hour). Kept fires ignore it: they always burn.
   */
  setLitResolver(fn: (info: LightInfo) => boolean): void {
    this.litOf = fn;
  }

  /** Ask the resolver again for every light (after a room read, a light or
   *  snuff act, the hour turning). `instant` skips the catch/die ease. */
  refreshLights(instant = false): void {
    if (!this.flameField) return;
    for (const a of this.lightAnchors.values()) {
      this.flameField.setLit(a.src.id, a.kept || this.litOf(a.info), instant);
    }
  }

  /**
   * The fires burning on a storey that throw SMOKE — hearths, ovens,
   * braziers, a cresset, a campfire — with a smoke size for AtmosQuads.
   *
   * They used to be read off the glow beads (`fires()`), which knew no lit
   * state, so a brazier doused by day went on smoking. A candle smokes too
   * little to draw.
   */
  smokeAt(level: number): { x: number; y: number; z: number; s: number; warm: boolean }[] {
    const out: { x: number; y: number; z: number; s: number; warm: boolean }[] = [];
    if (!this.flameField) return out;
    for (const a of this.lightAnchors.values()) {
      const s = SMOKE[a.src.kind];
      if (!s || a.level !== level || !this.flameField.isLit(a.src.id)) continue;
      if (a.shell && this.shellWhole) continue;
      out.push({ x: a.src.x, y: a.src.y + 0.15, z: a.src.z, s: s * (a.src.scale ?? 1), warm: false });
    }
    return out;
  }

  /** The show state last pushed for a light (see showLevels). */
  private readonly lightShown = new Map<string, FlameShow>();
  private shownOf(id: string): FlameShow {
    return this.lightShown.get(id) ?? 'hidden';
  }

  /**
   * Put away (or bring back) whole prop families. Straw pallets and trundle
   * beds were stowed every morning — bedding only exists at night. A family
   * is its spec key, open-sky twin included (showLevels asks `baseKey`).
   */
  setStowed(keys: string[], stowed: boolean): void {
    let changed = false;
    for (const k of keys) {
      if (stowed && !this.hiddenKeys.has(k)) {
        this.hiddenKeys.add(k);
        changed = true;
      } else if (!stowed && this.hiddenKeys.has(k)) {
        this.hiddenKeys.delete(k);
        changed = true;
      }
    }
    if (changed && this.lastLevel !== null) this.showLevels(this.lastLevel, this.lastBelow);
  }

  /**
   * A WILD HOST'S GROUND (the Open Country look): a prop out of doors stands
   * on the hill, not on the pad. `delta(x, z, level)` is the ground's height
   * above that level's floor at the prop's centre (0 under a roof, and
   * everywhere without a wild host) and `place` lifts every placement by it —
   * the matrix, its footprint and any light it carries alike. Set before the
   * first `place`; null (the default) leaves every interior as it always was.
   */
  setGround(delta: ((x: number, z: number, level: number) => number) | null): void {
    this.groundDelta = delta;
  }

  /**
   * A WILD LANDMARK'S EXTERIOR STANDS WHOLE (the Open Country look): the lord
   * is out of doors and what he sees of the building is the renderer's shell,
   * so the furnishings and fires inside its walls (placed `shell: true`) are
   * not drawn — nor their smoke. Takes effect at the next `showLevels`; the
   * tier's level switch runs it straight after. Nothing is ever placed
   * `shell` on any other building, so this changes nothing there.
   */
  setShellWhole(on: boolean): void {
    this.shellWhole = on;
  }

  /** What of the storeys drawn UNDER the one on show is not drawn, by its
   *  placement's spot: a keep's rooms inside a lower wing standing as its
   *  shell (render/keepCover.ts). Set on a storey change; the filtered lists
   *  (and the flames' answers) are kept until the next, so a camera-driven
   *  setCutaway never asks it again. */
  private belowHidden: ((level: number, x: number, z: number) => boolean) | null = null;
  private readonly belowCache = new Map<string, { a?: number[]; al: number; s?: number[]; sl: number; out: number[] }>();
  private readonly belowFlame = new Map<string, boolean>();
  setBelowHidden(fn: ((level: number, x: number, z: number) => boolean) | null): void {
    this.belowHidden = fn;
    this.belowCache.clear();
    this.belowFlame.clear();
  }
  private belowFlameHidden(id: string, level: number, x: number, z: number): boolean {
    if (!this.belowHidden) return false;
    let v = this.belowFlame.get(id);
    if (v === undefined) this.belowFlame.set(id, (v = this.belowHidden(level, x, z)));
    return v;
  }
  private belowKept(key: string, b: number, arr: number[], a?: number[], sh?: number[]): number[] {
    const hide = this.belowHidden;
    if (!hide) return arr;
    const ck = `${key}|${b}|${this.shellWhole ? 1 : 0}`;
    const c = this.belowCache.get(ck);
    if (c && c.a === a && c.al === (a?.length ?? 0) && c.s === sh && c.sl === (sh?.length ?? 0)) return c.out;
    const out: number[] = [];
    for (let i = 0; i < arr.length; i += 16) {
      if (!hide(b, arr[i + 12], arr[i + 14])) for (let j = 0; j < 16; j++) out.push(arr[i + j]);
    }
    this.belowCache.set(ck, { a, al: a?.length ?? 0, s: sh, sl: sh?.length ?? 0, out });
    return out;
  }

  /**
   * THE WILD IN SNOW (Open Country). Under lying snow the broadleaf crowns and
   * bushes of a wild scene read bare and its conifers frosted: each family has
   * a winter twin (render/wildProps WILD_WINTER) of the same footprint, and
   * from here on `place` queues the twin. Anything already queued is moved
   * across, so the tier can flip it when the snow comes or goes while the
   * lord stands there (the day rolls over) — only ever one of a pair is in a
   * scene, so it is the same number of draw calls in either season. A no-op
   * when the season is the one already in force.
   */
  setWinter(on: boolean): void {
    if (on === this.winter) return;
    this.winter = on;
    let changed = false;
    for (const [summer, bare] of Object.entries(WILD_WINTER)) {
      for (const sfx of ['', SKY_SUFFIX]) {
        const from = (on ? summer : bare) + sfx;
        const to = (on ? bare : summer) + sfx;
        const moved = this.placements.get(from);
        if (!moved) continue;
        const dest = this.placements.get(to) ?? new Map<number, number[]>();
        for (const [level, mats] of moved) dest.set(level, (dest.get(level) ?? []).concat(mats));
        this.placements.set(to, dest);
        this.placements.delete(from);
        const tinted = this.tints.get(from);
        if (tinted) {
          const into = this.tints.get(to) ?? new Map<string, number>();
          for (const [k, v] of tinted) into.set(k, v);
          this.tints.set(to, into);
          this.tints.delete(from);
        }
        this.sources.get(from)?.setEnabled(false);
        this.shades.get(from)?.setEnabled(false);
        const ghost = this.ghosts.get(from);
        if (ghost) this.clearGhost(ghost);
        changed = true;
      }
    }
    if (changed && this.lastLevel !== null) this.showLevels(this.lastLevel, this.lastBelow);
  }

  /**
   * Drop every queued placement of the given spec keys — the pallet
   * hour-swap re-places them fresh. A cleared key's source mesh is disabled
   * here because showLevel() only walks keys that still have placements.
   * A spec key clears its open-sky twin's placements with its own.
   */
  clearKeys(keys: string[]): void {
    let changed = false;
    const families = new Set(keys);
    // Every source of the family: its own, its open-sky twin, its designs.
    for (const kk of [...this.placements.keys()]) {
      if (!families.has(baseKey(kk))) continue;
      this.placements.delete(kk);
      this.sources.get(kk)?.setEnabled(false);
      this.shades.get(kk)?.setEnabled(false);
      changed = true;
    }
    if (changed && this.lastLevel !== null) this.showLevels(this.lastLevel, this.lastBelow);
  }

  /**
   * WALLS WERE NEVER THE ONLY THING IN THE WAY.
   *
   * The cutaway drops masonry and the doors that ride it, and then a candle
   * stand two metres from the lens hides the person you are watching just as
   * completely: "can we make sure it's not just doors that disappear, but
   * props too? Like doors and candles, etc."
   *
   * `blocks(x, z)` is the tier's own sight test — the same one the walls use —
   * and any prop tall enough to hide a body is culled where it answers true.
   * Pass null to put everything back.
   *
   * TWO THINGS ARE DELIBERATELY NOT CULLED. Anything under
   * CUTAWAY_PROP_MIN_HEIGHT cannot hide a standing figure and is mostly
   * tables and chests, whose disappearance would only look like a bug. And
   * SEATS are exempt whatever their height: cutting a bench out from under
   * the man sitting on it leaves him hovering, which is worse than the wall.
   *
   * `fade` (the roadside camp): what is in the way is not dropped but eased
   * to a see-through ghost of itself over GHOST_FADE_S, and eased back when
   * it no longer is. A tent that blinks out of a field reads as the renderer
   * failing; one that turns to gauze while it stands between you and the
   * fire reads as the camera being considerate.
   */
  setCutaway(blocks: PropSightTest | null, opts?: { fade?: boolean }): void {
    this.cutaway = blocks;
    this.fade = !!blocks && !!opts?.fade;
    if (this.lastLevel !== null) this.showLevels(this.lastLevel, this.lastBelow);
  }

  /**
   * Every prop on a storey tall enough to hide a standing figure and free to
   * be cut (never a seat), as the sight test sees it: what the conversation
   * camera's clear-shot test weighs a candidate eye against (cutaway v2, P5).
   */
  tallBulks(level: number): PropBulk[] {
    const out: PropBulk[] = [];
    for (const [key, byLevel] of this.placements) {
      if (this.hiddenKeys.has(baseKey(key)) || SEAT_KEY_RE.test(baseKey(key)) || !this.cuttable(key)) continue;
      const own = this.shellWhole ? byLevel.get(level) : joined(byLevel.get(level), byLevel.get(level + SHELL_SLOT));
      if (!own) continue;
      for (let i = 0; i < own.length; i += 16) out.push(this.bulkAt(key, own, i, true));
    }
    return out;
  }

  /**
   * Stand every prop under these lights as well as the room's own — for a
   * camp, which is out in the field and lit like it. The lights are the
   * grounds' own and are restricted to their meshes (`includedOnlyMeshes`),
   * so this ADDS the props to that list; a light that is not there (no
   * grounds: effects off, the war field) is simply skipped.
   */
  setOpenSky(lights: (Light | null)[]): void {
    this.openSky = lights.filter((l): l is Light => l !== null);
    for (const m of this.sources.values()) this.underOpenSky(m);
    for (const g of this.ghosts.values()) this.underOpenSky(g.mesh);
  }

  private underOpenSky(mesh: Mesh): void {
    for (const l of this.openSky) {
      if (!l.includedOnlyMeshes.includes(mesh)) l.includedOnlyMeshes.push(mesh);
    }
  }

  /**
   * Called with every open-sky mesh (`place(..., openSky)`) made so far and
   * with each one made from now on, and what it is to the outdoor rig
   * (SkyRole). The tier hands them to the rig. Each mesh is reported once.
   */
  watchSky(fn: (mesh: Mesh, role: SkyRole) => void): void {
    this.skyWatchers.push(fn);
    for (const [key, m] of this.sources) if (key.endsWith(SKY_SUFFIX)) fn(m, 'source');
    for (const [key, g] of this.ghosts) if (key.endsWith(SKY_SUFFIX)) fn(g.mesh, 'ghost');
    for (const m of this.shades.values()) fn(m, 'shade');
  }

  private skyMade(key: string, mesh: Mesh, role: SkyRole): void {
    if (!key.endsWith(SKY_SUFFIX)) return;
    for (const fn of this.skyWatchers) fn(mesh, role);
  }

  /** The open-sky family's cut instances, casting unseen (SkyRole 'shade'). */
  private pushShade(key: string, mats: number[]): void {
    let shade = this.shades.get(key);
    if (mats.length === 0) {
      shade?.setEnabled(false);
      return;
    }
    if (!shade) {
      shade = this.buildSource(key);
      shade.name = `prop:${key}:shade`;
      shade.isPickable = false;
      shade.layerMask = LAYER_SHADOW_ONLY;
      shade.material = this.sourceFor(key).material;
      this.shades.set(key, shade);
      this.skyMade(key, shade, 'shade');
    }
    shade.setEnabled(true);
    shade.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
  }

  /** Show only the given floor's props (call from the level switcher). */
  showLevel(level: number): void {
    this.showLevels(level, []);
  }

  /**
   * Show the props of several storeys at once: `level` is the one on show
   * and takes the cutaway; `alsoBelow` are storeys drawn as static structure
   * under it (their instances are never cut). The interior tier shows every
   * storey from grade up to the one on show, so a yard's benches are there
   * when you look down into the yard from a wall walk.
   */
  showLevels(level: number, alsoBelow: number[]): void {
    this.lastLevel = level;
    this.lastBelow = alsoBelow;
    /** `key|x|z` of every instance the cutaway took out of the view (or
     *  eased to a ghost): its light goes with it — a flame hanging in the air
     *  where a candle stand was cut away reads as a bug. */
    const cutAt = new Set<string>();
    for (const [key, byLevel] of this.placements) {
      if (!this.sources.has(key)) {
        let hasVis = (byLevel.get(level)?.length ?? 0) > 0
          || (!this.shellWhole && (byLevel.get(level + SHELL_SLOT)?.length ?? 0) > 0);
        for (let bi = 0; !hasVis && bi < alsoBelow.length; bi++) {
          const b = alsoBelow[bi];
          if ((byLevel.get(b)?.length ?? 0) > 0
            || (!this.shellWhole && (byLevel.get(b + SHELL_SLOT)?.length ?? 0) > 0)) hasVis = true;
        }
        if (!hasVis) continue;
      }
      const source = this.sourceFor(key);
      const ghost = this.ghosts.get(key);
      if (this.hiddenKeys.has(baseKey(key))) {
        source.setEnabled(false);
        if (ghost) this.clearGhost(ghost);
        this.shades.get(key)?.setEnabled(false);
        continue;
      }
      let own = this.shellWhole ? byLevel.get(level) : joined(byLevel.get(level), byLevel.get(level + SHELL_SLOT));
      if (own && this.roofHungHidden) own = this.withoutRoofHung(key, own);
      const fading = this.fade && !this.glbKeys.has(key);
      // An open-sky family's cut instances go on casting (SkyRole 'shade';
      // not a GLB override's, which has no parts to build the twin from).
      const sky = key.endsWith(SKY_SUFFIX) && !this.glbKeys.has(key);
      let shaded: number[] = [];
      if (own && own.length > 0 && this.cutaway && !SEAT_KEY_RE.test(baseKey(key))) {
        const tall = this.cuttable(key);
        const cut: number[] = [];
        const inWay: number[] = [];
        const hidden: number[] = [];
        for (let i = 0; i < own.length; i += 16) {
          // Thin-instance matrices are column-major; the translation is the
          // last column, at 12/13/14.
          let v = this.cutaway(own[i + 12], own[i + 14], this.bulkAt(key, own, i, tall));
          if (v === 'fade' && !tall) v = 'keep';
          if (v === 'fade' && !fading) v = 'hide';
          if (v === 'keep') {
            for (let j = 0; j < 16; j++) cut.push(own[i + j]);
            continue;
          }
          const to = v === 'fade' ? inWay : hidden;
          for (let j = 0; j < 16; j++) to.push(own[i + j]);
          cutAt.add(`${key}|${own[i + 12]}|${own[i + 14]}`);
        }
        // (A family's ghost is built on its first real fade, not for every
        // tall family in the building at the first pose: C6.)
        if (fading && tall && (inWay.length > 0 || ghost)) {
          const g = this.ghostFor(key);
          g.wanted = inWay.length > 0;
          // Whatever stands in the way NOW is the ghost's; when nothing
          // does, the last ones stay on it while they fade back in, and
          // tickGhosts hands them back to the source once they are solid.
          if (g.wanted) g.shown = inWay;
          // ...but only ones that stand on THIS storey: after a level
          // change the old ones have no business fading in here.
          else g.shown = withoutMatrices(g.shown, withoutMatrices(g.shown, own));
          // (what is hidden outright is neither solid nor a ghost)
          g.shown = withoutMatrices(g.shown, hidden);
          own = withoutMatrices(withoutMatrices(own, g.shown), hidden);
          this.pushGhost(key, g);
        } else if (fading && tall) {
          own = cut;
        } else {
          own = cut;
          if (sky) shaded = inWay.concat(hidden);
          if (ghost) this.clearGhost(ghost);
        }
      } else if (ghost) {
        this.clearGhost(ghost);
      }
      if (sky) this.pushShade(key, shaded);
      let arr: number[] | undefined = own && own.length > 0 ? own : undefined;
      for (const b of alsoBelow) {
        let below = this.shellWhole ? byLevel.get(b) : joined(byLevel.get(b), byLevel.get(b + SHELL_SLOT));
        // (a storey drawn under the one on show has no roof: nothing hangs from it)
        if (below) below = this.withoutRoofHung(key, below);
        if (below && this.belowHidden) {
          below = this.belowKept(key, b, below, byLevel.get(b), this.shellWhole ? undefined : byLevel.get(b + SHELL_SLOT));
        }
        if (below && below.length > 0) {
          arr = arr ? arr.concat(below) : below;
        }
      }
      if (arr && arr.length > 0) {
        source.setEnabled(true);
        source.thinInstanceSetBuffer('matrix', new Float32Array(arr), 16);
        this.pushTints(key, source, arr);
      } else {
        source.setEnabled(false);
      }
    }
    // The lights follow their props: the storey on show in full (flames,
    // pools, splashes), the storeys drawn as structure under it by their
    // flames only, a family put away not at all — and an instance the
    // cutaway took out of the view by its LIGHT only: the stand is gone, the
    // pool it throws and the real light on the room stay, or the room would
    // dim and brighten as the camera orbits.
    if (this.flameField) {
      const below = new Set(alsoBelow);
      this.lightShown.clear();
      for (const a of this.lightAnchors.values()) {
        let show: FlameShow = 'hidden';
        if (!this.hiddenKeys.has(baseKey(a.key)) && !(a.shell && this.shellWhole)) {
          if (a.level === level) show = cutAt.has(`${a.key}|${a.px}|${a.pz}`) ? 'pool' : 'full';
          else if (below.has(a.level) && !this.belowFlameHidden(a.src.id, a.level, a.px, a.pz)) show = 'flame';
        }
        this.lightShown.set(a.src.id, show);
      }
      this.flameField.setShown((s) => this.shownOf(s.id));
    }
  }

  /**
   * The instance colours of a family that was given tints (Open Country's
   * trees and stones): one RGBA per instance in the matrix buffer's own order,
   * each the tint of the placement standing at that translation, 1 for one
   * with none. It multiplies the vertex colours (vertexColorMixing), so a dry
   * oak and a lush one are the same source mesh. Pushed beside EVERY matrix
   * buffer of the family — a colour buffer shorter than the matrices would
   * read past its end. A family nobody tinted never gets one.
   */
  /** A matrix list less the placements hung from a landmark roof (roofHung). */
  private withoutRoofHung(key: string, arr: number[]): number[] {
    if (this.roofHung.size === 0) return arr;
    const kept: number[] = [];
    for (let i = 0; i < arr.length; i += 16) {
      if (this.roofHung.has(`${key}|${arr[i + 12]}|${arr[i + 14]}`)) continue;
      for (let j = 0; j < 16; j++) kept.push(arr[i + j]);
    }
    return kept;
  }

  private pushTints(key: string, source: Mesh, arr: number[]): void {
    const at = this.tints.get(key);
    // (A GLB override is a model of its own, textured as likely as not: left alone.)
    if (!at || this.glbKeys.has(key)) return;
    // A winter twin is dyed bare or frosted already: the server's lush/dry tint
    // would only turn a bare crown ochre like autumn's (it is kept, for the
    // summer the twin hands back to).
    if (WINTER_TWINS.has(baseKey(key))) return;
    const n = arr.length / 16;
    const col = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) {
      const [r, g, b] = tintColour(at.get(`${arr[i * 16 + 12]}|${arr[i * 16 + 14]}`) ?? 0);
      col[i * 4] = r;
      col[i * 4 + 1] = g;
      col[i * 4 + 2] = b;
      col[i * 4 + 3] = 1;
    }
    source.thinInstanceSetBuffer('color', col, 4);
  }

  /**
   * May the cutaway cull this family? Tall enough to hide a person, and not
   * something a person is sitting on.
   */
  private cuttable(key: string): boolean {
    const known = this.cuttableKeys.get(key);
    if (known !== undefined) return known;
    const spec = baseKey(key);
    let ok = !SEAT_KEY_RE.test(spec);
    if (ok) {
      // A GLB override has no parts to measure; assume it is worth culling,
      // since the overrides are the detailed set-dressing pieces.
      ok = SPECS[spec] ? specTop(spec) >= CUTAWAY_PROP_MIN_HEIGHT : true;
    }
    this.cuttableKeys.set(key, ok);
    return ok;
  }

  /** The instance at `i` of a matrix buffer, as the sight test sees it. */
  private bulkAt(key: string, arr: number[], i: number, tall: boolean): PropBulk {
    // The design drawn (VARIETY): its own footprint and height (heraldic twins fall back to base family).
    const raw = partsKey(key);
    const spec = specFor(raw) ? raw : baseKey(key);
    // A spec may name the box the eye ray tests apart from where it blocks the
    // walk (a tree: the crown over the trunk).
    const sight = specFor(spec)?.sight;
    const fp = sight ? { cx: sight.cx ?? 0, cz: sight.cz ?? 0, hw: sight.hw, hl: sight.hl } : propFootprint(spec);
    // Compose(s, RotationY(yaw), t): m[0] = s cos yaw, m[8] = s sin yaw, so the
    // scale of a sized prop (PlaceOpts.scale) is the length of that pair — 1
    // for every prop that was never sized.
    const sc = Math.hypot(arr[i], arr[i + 8]) || 1;
    return {
      x: arr[i + 12],
      z: arr[i + 14],
      yaw: Math.atan2(arr[i + 8], arr[i]),
      cx: (fp?.cx ?? 0) * sc,
      cz: (fp?.cz ?? 0) * sc,
      hw: (fp?.hw ?? 0.3) * sc,
      hl: (fp?.hl ?? 0.3) * sc,
      // (its own floor: a camp's ground is 0, so the camp's test is as it was)
      y0: arr[i + 13],
      top: arr[i + 13] + (specTop(spec) || 2) * sc,
      tall,
    };
  }

  /** A family's see-through twin, built on first need from the same parts. */
  private ghostFor(key: string): Ghost {
    let g = this.ghosts.get(key);
    if (g) return g;
    const base = this.sourceFor(key).material as StandardMaterial;
    const mesh = this.buildSource(key);
    mesh.name = `prop:${key}:ghost`;
    mesh.isPickable = false;
    mesh.setEnabled(false);
    const mat = this.ghostMatOf(base);
    mesh.material = mat;
    this.underOpenSky(mesh);
    g = { mesh, mat, alpha: 1, shown: [], wanted: false };
    this.ghosts.set(key, g);
    this.skyMade(key, mesh, 'ghost');
    if (!this.ghostTicking) {
      this.ghostTicking = true;
      this.scene.onBeforeRenderObservable.add(() => this.tickGhosts());
    }
    return g;
  }

  /**
   * The see-through twin of a solid material, ONE per solid material (R17):
   * every untextured family shares the props' one material, so they share
   * one ghost, made with it at scene build rather than mid-frame on the
   * first fade. Each family's fade rides its mesh's `visibility`, so a
   * family's ghosts share one alpha. It SHARES the solid one's texture — a
   * clone would copy the canvas texture, and the copy would have no mip
   * heartbeat.
   */
  private ghostMatOf(base: StandardMaterial): StandardMaterial {
    let mat = this.ghostMats.get(base);
    if (mat) return mat;
    mat = new StandardMaterial(`${base.name}:ghost`, this.scene);
    mat.diffuseColor = base.diffuseColor.clone();
    mat.specularColor = Color3.Black();
    mat.ambientColor = base.ambientColor.clone();
    mat.maxSimultaneousLights = 8;
    mat.diffuseTexture = base.diffuseTexture;
    // Depth first, then colour: only the nearest skin of the canvas blends,
    // so a ghosted tent is one clean veil and not every panel stacked up.
    mat.needDepthPrePass = true;
    this.ghostMats.set(base, mat);
    return mat;
  }

  private pushGhost(key: string, g: Ghost): void {
    if (g.shown.length > 0) {
      g.mesh.setEnabled(true);
      g.mesh.thinInstanceSetBuffer('matrix', new Float32Array(g.shown), 16);
      // (its tints too: a lush oak's ghost is the lush oak's)
      this.pushTints(key, g.mesh, g.shown);
    } else {
      g.mesh.setEnabled(false);
      // emptied mid-fade (a storey change, a wall's hide): the next fade
      // starts from solid, not stuck at the ghost's alpha (C6)
      g.alpha = 1;
      g.mesh.visibility = 1;
    }
  }

  private clearGhost(g: Ghost): void {
    g.shown = [];
    g.wanted = false;
    g.alpha = 1;
    g.mesh.visibility = 1;
    g.mesh.setEnabled(false);
  }

  /** Ease every ghost toward see-through (something in the way) or solid;
   *  a ghost that is solid again and wanted by nothing goes home. */
  private tickGhosts(): void {
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    const step = (dt / GHOST_FADE_S) * (1 - GHOST_ALPHA);
    let home = false;
    for (const g of this.ghosts.values()) {
      if (g.shown.length === 0) continue;
      const target = g.wanted ? GHOST_ALPHA : 1;
      if (g.alpha !== target) {
        g.alpha = g.alpha > target ? Math.max(target, g.alpha - step) : Math.min(target, g.alpha + step);
        g.mesh.visibility = g.alpha;
      }
      if (!g.wanted && g.alpha >= 1) {
        g.shown = [];
        home = true;
      }
    }
    if (home && this.lastLevel !== null) this.showLevels(this.lastLevel, this.lastBelow);
  }

  private sourceFor(key: string): Mesh {
    let source = this.sources.get(key);
    if (source) return source;
    const glb = key !== baseKey(key) && this.glbKeys.has(baseKey(key)) ? this.sources.get(baseKey(key)) : undefined;
    if (glb) {
      // The open-sky twin of a GLB override: the same model on geometry of
      // its own — a thin instance's matrices live on the GEOMETRY
      // (Mesh.setVerticesBuffer), so a shared one would draw whichever
      // family pushed its buffer last in both places.
      source = glb.clone(`prop:${key}:glb`);
      source.makeGeometryUnique();
      source.setEnabled(false);
      source.isPickable = false;
      this.glbKeys.add(key);
      this.underOpenSky(source);
      this.sources.set(key, source);
      this.skyMade(key, source, 'source');
      return source;
    }
    source = this.buildSource(key);
    source.name = `prop:${key}`;
    source.isPickable = false;
    this.underOpenSky(source);
    const hEntry = this.heraldryEntries.get(partsKey(key));
    if (hEntry && hEntry.kind !== 'pavilion') {
      source.material = this.heraldicMatFor(hEntry.kind, hEntry.arms);
      this.sources.set(key, source);
      this.skyMade(key, source, 'source');
      return source;
    }
    const spec = SPECS[baseKey(key)] ?? SPECS.crate;
    if (spec.mat) {
      source.material = campMaterial(this.scene, spec.mat);
      this.sources.set(key, source);
      this.skyMade(key, source, 'source');
      return source;
    }
    if (!this.propMat) {
      this.propMat = new StandardMaterial('mat:props', this.scene);
      this.propMat.diffuseColor = Color3.White();
      this.propMat.specularColor = Color3.Black();
      // Ambient, not emissive, and eight lights not four — the same two
      // corrections floorMaterial needed, for the same two reasons: an
      // emissive lift is a floor no hour can get under, and Babylon walks
      // the scene's lights in ORDER and stops at the cap, so a table beside
      // a window was lit by the courtyard shafts at the far end of the
      // castle and never by the window.
      this.propMat.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
      this.propMat.maxSimultaneousLights = 8;
      this.ghostMatOf(this.propMat);
    }
    source.material = this.propMat;
    this.sources.set(key, source);
    this.skyMade(key, source, 'source');
    return source;
  }

  /** One merged, vertex-coloured mesh of a spec's parts and built geometry. */
  private buildSource(familyKey: string): Mesh {
    const key = partsKey(familyKey);
    const hEntry = this.heraldryEntries.get(key);
    const spec = hEntry ? (SPECS[baseKey(key)] ?? SPECS.crate) : (specFor(key) ?? SPECS.crate);
    const rawParts = hEntry && hEntry.kind !== 'pavilion' ? heraldicHardwareParts(hEntry.kind) : spec.parts;
    const remapWhiteUv = !!hEntry && hEntry.kind !== 'pavilion';
    const parts: Mesh[] = [];
    for (const p of rawParts) {
      const m = primitiveFor(this.scene, p);
      m.scaling.set(p.sx, p.sy, p.sz);
      m.rotation.set(0, p.ry ?? 0, p.rz ?? 0);
      m.position.set(p.x, p.y, p.z);
      m.bakeCurrentTransformIntoVertices();
      const col = Color3.FromHexString(p.c);
      const count = m.getTotalVertices();
      const colors = new Float32Array(count * 4);
      for (let i = 0; i < count; i++) {
        colors[i * 4] = col.r;
        colors[i * 4 + 1] = col.g;
        colors[i * 4 + 2] = col.b;
        colors[i * 4 + 3] = 1;
      }
      m.setVerticesData(VertexBuffer.ColorKind, colors);
      if (remapWhiteUv) {
        const uvs = new Float32Array(count * 2);
        for (let i = 0; i < count; i++) { uvs[i * 2] = 0.5; uvs[i * 2 + 1] = 0.03; }
        m.setVerticesData(VertexBuffer.UVKind, uvs);
      }
      parts.push(m);
    }
    const geos = hEntry
      ? (hEntry.kind === 'pavilion' ? [pavilionCanvas(hEntry.arms), pavilionPennant(hEntry.arms)] : [heraldicHangingGeo(hEntry.kind)])
      : specGeo(specFor(key) ? key : 'crate');
    for (const g of geos) {
      const m = new Mesh('part', this.scene);
      const vd = new VertexData();
      vd.positions = g.positions;
      vd.indices = g.indices;
      vd.uvs = g.uvs;
      vd.colors = g.colors;
      // Authored normals where the piece has them (a crown shades as one soft
      // mass by them); every other built piece's come from its triangles.
      if (g.normals) {
        vd.normals = g.normals;
      } else {
        const normals: number[] = [];
        VertexData.ComputeNormals(g.positions, g.indices, normals);
        vd.normals = normals;
      }
      vd.applyToMesh(m);
      parts.push(m);
    }
    return Mesh.MergeMeshes(parts, true, true, undefined, false, false)!;
  }

}
