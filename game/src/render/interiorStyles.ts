import {
  Color3,
  DynamicTexture,
  Scene,
  StandardMaterial,
  Texture,
} from '@babylonjs/core';
import { mulberry32 } from '../core/rand';
import { HOUSE_AMBIENT } from './palette';
import { selfHealMips } from './textureHeal';
import type { BuildingRoom, WallKitName } from '../net/BackendAPI';

/**
 * Interior styling — every room gets a floor material, a wall style and a
 * "kind" that drives trim and decor. New rooms carry the style in their blob
 * (written by the backend at generation); old rooms fall back to the same
 * rules mirrored here, so already-materialized buildings improve for free.
 *
 * Floor textures are 256² procedural canvas tiles (planks, flagstones, dirt,
 * rushes, carpet). Drop a PNG at game/public/textures/floor_{style}.png (or
 * wall_{style}.png) to override any of them — missing files fall back to the
 * procedural painters, same pattern as the props GLB manifest.
 */

export type FloorStyle = 'planks' | 'stone' | 'dirt' | 'rushes' | 'carpet' | 'tiles';
export type WallStyle = 'plaster' | 'stone' | 'timber';

export interface RoomStyle {
  floor: FloorStyle;
  wall: WallStyle;
  kind: string;
  /** A WILD scene's room (Open Country): the open-air room of a wilderness
   *  point. Its `floor` is a placeholder (nothing of it draws — the outdoor
   *  renderer's terrain, world/wild, is the ground). */
  wild?: boolean;
  biome?: string;
  /** The wall KIT (render/wallKits.ts) a landmark room is built of — plank,
   *  timber frame, stone below timber. Absent: the legacy `wall` finish,
   *  exactly as ever (castles, towns and every room without one). */
  kit?: WallKitName;
}

const STONE_WALL_SUBS =
  /keep|castle|gatehouse|watchtower|church|chapel|cathedral|monastery|prison|bank|town hall|city hall|guildhall|bathhouse|lighthouse|shrine/i;
const TIMBER_WALL_SUBS =
  /small house|cottage|longhouse|farm|stables|kennel|tavern|inn|tanner|cooper|carpenter|woodcutter|hunter|shepherd|byre|apiary|charcoal/i;

// MIRROR: castle grammar rooms (2026-09-20) — keep in sync with backend/db/poi_generator.py
const ROOM_RULES: [RegExp, string, FloorStyle, FloorStyle, WallStyle | null][] = [
  [/market|plaza|bazaar/i, 'plaza', 'dirt', 'dirt', null],
  [/courtyard|garth|\bcourt\b|bailey|pleasance|herber|\bgarden\b|leads\b/i, 'courtyard', 'stone', 'stone', 'stone'],
  [/stair/i, 'stair', 'stone', 'planks', null],
  [/battlement|parapet|walk\b/i, 'battlements', 'stone', 'stone', 'stone'],
  [/kitchen|buttery|pantry|larder|servery|dairy|bakehouse|brewhouse|still room|scullery/i, 'kitchen', 'stone', 'planks', 'plaster'],
  [/undercroft|cellar|vault|storage|store|granary|loft|attic|lockup|treasury|muniment/i, 'storage', 'dirt', 'planks', null],
  [/sanctuary|chapel|nave|choir|transept|narthex|presbytery|lady|cloister|abbey|prayer hall|mihrab|minbar|bimah|mikveh|musalla|hof\b|blót|kapishche|grove|ovoo|shrine|idol|icon|oratory|chantry/i, 'sacred', 'stone', 'stone', 'stone'],
  [/guard|gaol|cell\b|cells|armor|winch|gateway|watch|porter|barracks|armour/i, 'guard', 'stone', 'stone', 'stone'],
  [/garderobe|privy|bathing|caldarium/i, 'utility', 'stone', 'stone', 'stone'],
  [/forge|smith|workshop|mill|byre|stall|kennel|stable/i, 'workshop', 'dirt', 'planks', null],
  [/chamber|solar|bower|bed|quarters|dormit|study|lodging|closet|nursery/i, 'bedroom', 'planks', 'planks', null],
  [/gallery|passage|ante-?chamber|corridor|screens|wardrobe|landing|lobby/i, 'passage', 'stone', 'planks', null],
  [/great hall|hall$|taproom|mess|parlour|refectory|withdrawing|library|saloon|servants.? ?hall/i, 'hall', 'rushes', 'planks', null],
  [/\bturn\b/i, 'passage', 'stone', 'planks', null],
  [/\bbay\b|\boriel\b/i, 'bedroom', 'planks', 'planks', null],
  [/\blodging\b/i, 'bedroom', 'planks', 'planks', null],
  [/\bgallery\b/i, 'passage', 'stone', 'planks', null],
  [/\bpostern\b/i, 'passage', 'stone', 'planks', null],
  [/\bkeep lobby\b/i, 'passage', 'stone', 'planks', null],
  [/cellar store/i, 'storage', 'dirt', 'planks', null],
];

/**
 * A castle plan room's ROLE (blob `room_role`, the catalog kind emit_interior
 * writes) decides before its name does, for the roles that are open air
 * whatever they are called: the grammar's courts (backend castle_tier
 * OUTDOOR_ROLES). A yard named "Middle Ward", "Upper Ward" or "First Outer
 * Ward" matched no court rule above and fell to the 'hall' default, so the
 * interior floored it as a great room with a hall's trim on the walls round it
 * and no sky over it (the look bench, 2026-09-24). By role, not by adding
 * names: the next yard may be called anything.
 *
 * It wins over the blob's stored `style` too: keeps already materialized
 * carry the name-derived style from before, and are corrected with no doctor.
 *
 * MIRROR: backend/db/poi_generator.py _ROLE_STYLE_RULES.
 */
const ROLE_RULES: ReadonlyMap<string, [string, FloorStyle, FloorStyle, WallStyle | null]> = new Map([
  ['courtyard', ['courtyard', 'stone', 'stone', 'stone']],
  ['kitchen_court', ['courtyard', 'stone', 'stone', 'stone']],
  ['inner_court', ['courtyard', 'stone', 'stone', 'stone']],
  ['pleasance', ['courtyard', 'stone', 'stone', 'stone']],
]);

/**
 * WHICH ROOMS MAKE A STOREY TALL (InteriorTier's storey heights) — a great
 * hall or a chapel, identified POSITIVELY, and nothing else.
 *
 * It used to be "any room whose style kind is 'hall' or 'sacred'", and
 * 'hall' is also resolveRoomStyle's DEFAULT kind (below: a name no rule
 * matches). So "The Star Room", "The Heron Room" — a castle's named guest
 * chambers — each made its whole storey 5.4 m, nearly every storey of a keep
 * came out tall, and the rooms needed a keep taller than the one the
 * settlement tier draws (backend db/keep_dims.py grew ranges to the tower
 * tops). The default kind still picks those rooms' finish and furniture, as
 * it always has; only the height reads this.
 *
 * A castle plan's room carries its catalog role in its blob (`room_role`,
 * castle_grammar/catalog.py; emit_interior writes it): the roles below are
 * the great hall and the chapels — what the storey rule was written for ("a
 * keep's great hall and chapel are tall rooms"). A council chamber or a
 * servants' hall is a chamber-height room; so is an oratory. A room with no
 * role (a keep built before the plan) is tall only by its NAME saying great
 * hall, chapel or chantry.
 *
 * MIRROR: backend/db/keep_dims.py TALL_ROLES / TALL_NAME (keep_dims_probe
 * pins them against this file).
 */
export const TALL_ROLES: ReadonlySet<string> = new Set([
  'great_hall',
  'chapel',
  'chapel_second',
  // A house of worship's nave and its holy rooms (backend db/religious_plan.py, bug batch 11-21 P10): the
  // building's subcategory lets them raise their storey (InteriorTier tallCastle).
  'grounds_chapel',
  'sanctuary',
]);
export const TALL_NAME = /\bgreat hall\b|\bchapel\b|\bchantry\b/i;

/** The room is a great hall or a chapel (see TALL_ROLES). */
export function isTallRoom(room: BuildingRoom): boolean {
  const role = (room.blob as { room_role?: unknown } | null | undefined)?.room_role;
  if (typeof role === 'string' && role) return TALL_ROLES.has(role);
  return TALL_NAME.test(room.name ?? '');
}

const VALID_FLOORS = new Set(['planks', 'stone', 'dirt', 'rushes', 'carpet', 'tiles']);
const VALID_WALLS = new Set(['plaster', 'stone', 'timber']);

/**
 * A WILD SCENE'S ROOM (Open Country: the backend writes `room_role: "wild"` and
 * a `style` of `{kind: "courtyard", floor: <WildFloor>, wall: "stone", wild:
 * true, biome, night: true}`). Open air whatever it is called, so the role
 * decides first — and the stored `floor` is one of the biome grounds, which no
 * floor painter here knows: the room is handed the plain dirt placeholder (its
 * mesh draws nothing, InteriorTier).
 */
function wildStyle(blob: { style?: Record<string, unknown>; room_role?: unknown } | null | undefined): RoomStyle | null {
  const st = blob?.style;
  if (blob?.room_role !== 'wild' && st?.wild !== true) return null;
  const biome = typeof st?.biome === 'string' ? st.biome : undefined;
  return {
    floor: 'dirt',
    wall: 'stone',
    kind: 'courtyard',
    wild: true,
    biome,
  };
}

export function resolveRoomStyle(room: BuildingRoom, buildingSub: string): RoomStyle {
  const blob = room.blob as { style?: RoomStyle; room_role?: unknown } | null | undefined;
  const wild = wildStyle(blob as { style?: Record<string, unknown>; room_role?: unknown } | null | undefined);
  if (wild) return wild;
  const wall: WallStyle = STONE_WALL_SUBS.test(buildingSub)
    ? 'stone'
    : TIMBER_WALL_SUBS.test(buildingSub)
      ? 'timber'
      : 'plaster';
  const styled = (kind: string, floor0: FloorStyle, floor1: FloorStyle, wallOverride: WallStyle | null): RoomStyle => {
    let floor = room.z_level <= 0 ? floor0 : floor1;
    if (wall === 'stone' && floor === 'dirt') floor = 'stone';
    return { floor, wall: wallOverride ?? wall, kind };
  };
  // An open-air ROLE first (ROLE_RULES), over the stored style as well.
  const role = blob?.room_role;
  const byRole = typeof role === 'string' ? ROLE_RULES.get(role) : undefined;
  if (byRole) return styled(...byRole);
  const fromBlob = blob?.style;
  // THE KIT RIDES BESIDE THE LEGACY TOKENS (the mill slice, CONTRACT v2 E):
  // a room built of planks or a timber frame keeps a valid floor/wall pair
  // for everything that reads them, and the kit is read on its own — kept
  // whichever way the floor and wall resolve (a stored pair, or the name's).
  const kit = kitOf(fromBlob);
  const withKit = (s: RoomStyle): RoomStyle => (kit ? { ...s, kit } : s);
  if (fromBlob && VALID_FLOORS.has(fromBlob.floor) && VALID_WALLS.has(fromBlob.wall)) {
    // The stored style as ever; an unknown kit token must not ride through
    // to the wall builder.
    if (kit) return { ...fromBlob, kit };
    if ('kit' in fromBlob) {
      const { kit: _unknown, ...rest } = fromBlob;
      return rest;
    }
    return fromBlob;
  }
  for (const [rx, kind, floor0, floor1, wallOverride] of ROOM_RULES) {
    if (rx.test(room.name)) return withKit(styled(kind, floor0, floor1, wallOverride));
  }
  return withKit({
    floor: room.z_level > 0 || wall !== 'stone' ? 'planks' : 'stone',
    wall,
    kind: 'hall',
  });
}

const VALID_KITS: ReadonlySet<string> = new Set<WallKitName>([
  'plank', 'timber_frame', 'stone_timber', 'log', 'wattle', 'drystone', 'turf', 'cob',
]);

/** The style's wall kit when it names one this client builds, else undefined. */
function kitOf(style: { kit?: unknown } | null | undefined): WallKitName | undefined {
  const k = style?.kit;
  return typeof k === 'string' && VALID_KITS.has(k) ? (k as WallKitName) : undefined;
}

// ---------------------------------------------------------------------------
// Procedural tile painters (256², seamless-ish, stylized to match the flat
// vertex-colored world).
// ---------------------------------------------------------------------------

type Painter = (g: CanvasRenderingContext2D, size: number, rand: () => number) => void;

function paintPlanks(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  const board = size / 8;
  for (let row = 0; row < 8; row++) {
    const tone = 0.9 + rand() * 0.2;
    g.fillStyle = `rgb(${107 * tone | 0}, ${75 * tone | 0}, ${50 * tone | 0})`;
    g.fillRect(0, row * board, size, board);
    // grain streaks
    g.strokeStyle = 'rgba(40, 26, 16, 0.12)';
    for (let i = 0; i < 5; i++) {
      const y = row * board + rand() * board;
      g.beginPath();
      g.moveTo(0, y);
      g.bezierCurveTo(size * 0.3, y + rand() * 3 - 1.5, size * 0.7, y + rand() * 3 - 1.5, size, y);
      g.stroke();
    }
    // butt joint, staggered per row
    const joint = ((row * 97) % 4) * (size / 4) + rand() * 20;
    g.fillStyle = 'rgba(40, 26, 16, 0.55)';
    g.fillRect(joint, row * board, 2, board);
    // seams
    g.fillRect(0, row * board, size, 2);
  }
  // knots
  for (let i = 0; i < 3; i++) {
    g.fillStyle = 'rgba(40, 26, 16, 0.35)';
    g.beginPath();
    g.ellipse(rand() * size, rand() * size, 3 + rand() * 3, 2 + rand() * 2, rand(), 0, Math.PI * 2);
    g.fill();
  }
}

function paintStone(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  g.fillStyle = '#565045';
  g.fillRect(0, 0, size, size);
  const rows = 4;
  const cell = size / rows;
  for (let r = 0; r < rows; r++) {
    const offset = (r % 2) * (cell / 2);
    for (let c = -1; c < rows + 1; c++) {
      const tone = 0.88 + rand() * 0.24;
      g.fillStyle = `rgb(${140 * tone | 0}, ${133 * tone | 0}, ${116 * tone | 0})`;
      const x = c * cell + offset + 2;
      const y = r * cell + 2;
      g.fillRect(x, y, cell - 4, cell - 4);
      g.fillStyle = 'rgba(255, 250, 235, 0.10)';
      g.fillRect(x, y, cell - 4, 2);
      g.fillRect(x, y, 2, cell - 4);
    }
  }
}

/**
 * Periodic value noise over a square tile: a `px` x `py` lattice of random
 * values, smoothstepped between, wrapping at the tile's edge (both divide the
 * tile), so a floor painted from it never seams.
 */
function tileNoise(size: number, px: number, py: number, rand: () => number): Float32Array {
  const lat = new Float32Array(px * py);
  for (let i = 0; i < lat.length; i++) lat[i] = rand();
  const out = new Float32Array(size * size);
  const cw = size / px;
  const ch = size / py;
  for (let y = 0; y < size; y++) {
    const fy = y / ch;
    const y0 = Math.floor(fy);
    let ty = fy - y0;
    ty = ty * ty * (3 - 2 * ty);
    const r0 = (y0 % py) * px;
    const r1 = ((y0 + 1) % py) * px;
    for (let x = 0; x < size; x++) {
      const fx = x / cw;
      const x0 = Math.floor(fx);
      let tx = fx - x0;
      tx = tx * tx * (3 - 2 * tx);
      const c0 = x0 % px;
      const c1 = (x0 + 1) % px;
      const a = lat[r0 + c0] + (lat[r0 + c1] - lat[r0 + c0]) * tx;
      const b = lat[r1 + c0] + (lat[r1 + c1] - lat[r1 + c0]) * tx;
      out[y * size + x] = a + (b - a) * ty;
    }
  }
  return out;
}

/**
 * A TRODDEN EARTH FLOOR (a hut, a cellar, a store, a den): compacted ground at
 * a hand's distance — fine crumb and grit, small stones pressed into it with
 * a dark ring of earth round each, straw and chaff trodden in, a hairline
 * crack or two, and smoother, darker bands where the feet go.
 *
 * It replaced a fill of big soft ellipses (user, P1 bench 11-01: "it's that
 * odd floor texture again"): at the floor's 2 m repeat those were blotches the
 * size of a dinner plate, and the ones drawn over the tile's edge were cut off
 * square — a seam on every repeat. Everything here wraps (the noise is
 * periodic, the stones and strokes are drawn on both sides of an edge), and
 * nothing slower than a metre carries more than a few percent, so the 2 m
 * repeat does not show across a room. Its mean is the old floor's (#6E5B42),
 * so every lit room keeps its value. Painted at 512 (`FLOOR_SIZE`): ~4 mm a
 * pixel.
 */
function paintDirt(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  const N = size * size;
  const broad = tileNoise(size, 2, 2, rand); // a metre across: barely there
  const mid = tileNoise(size, 8, 8, rand); // a hand's span: dust and damp
  const fine = tileNoise(size, 32, 32, rand); // finger-width crumb
  const grain = tileNoise(size, 128, 128, rand); // grit
  const wear = tileNoise(size, 4, 24, rand); // the feet's way: long one way, narrow the other
  const img = g.createImageData(size, size);
  const d = img.data;
  for (let i = 0; i < N; i++) {
    const w = Math.max(0, Math.min(1, (wear[i] - 0.56) / 0.22));
    const rough = (fine[i] - 0.5) * 0.13 + (grain[i] - 0.5) * 0.15 + (rand() - 0.5) * 0.09;
    const tone = 1 + (broad[i] - 0.5) * 0.05 + (mid[i] - 0.5) * 0.12 + rough * (1 - 0.55 * w) - 0.06 * w;
    const dust = Math.max(0, mid[i] - 0.62) * 1.4;
    const o = i * 4;
    d[o] = 112 * tone + dust * 12;
    d[o + 1] = 93 * tone + dust * 12;
    d[o + 2] = 68 * tone + dust * 14;
    d[o + 3] = 255;
  }
  const mod = (v: number) => ((v % size) + size) % size;
  /** A stone pressed in at (cx, cy): domed, lit from the upper left, a dark
   *  rim of earth round it. Wraps over the tile's edges. */
  const STONES: [number, number, number][] = [[146, 136, 118], [122, 114, 101], [160, 148, 126], [104, 93, 79], [134, 118, 96]];
  const stone = (cx: number, cy: number, r: number, col: [number, number, number]) => {
    const R = Math.ceil(r * 1.45);
    const sq = 0.75 + rand() * 0.5;
    for (let dy = -R; dy <= R; dy++) {
      for (let dx = -R; dx <= R; dx++) {
        const q = Math.hypot(dx, dy * sq) / r;
        if (q > 1.45) continue;
        const o = (mod(cy + dy) * size + mod(cx + dx)) * 4;
        if (q > 1) {
          const k = 1 - 0.16 * (1 - (q - 1) / 0.45);
          d[o] *= k;
          d[o + 1] *= k;
          d[o + 2] *= k;
          continue;
        }
        const dome = Math.sqrt(1 - q * q);
        const lit = 0.78 + 0.28 * dome - 0.22 * ((dx + dy) / (r * 1.6));
        const a = Math.min(1, (1 - q) * r * 0.9 + 0.2);
        d[o] = d[o] * (1 - a) + col[0] * lit * a;
        d[o + 1] = d[o + 1] * (1 - a) + col[1] * lit * a;
        d[o + 2] = d[o + 2] * (1 - a) + col[2] * lit * a;
      }
    }
  };
  for (let i = 0; i < 1800; i++) {
    // grit: single grains, a shade off the earth either way
    const o = ((rand() * N) | 0) * 4;
    const k = rand() < 0.5 ? 0.78 : 1.22;
    d[o] *= k;
    d[o + 1] *= k;
    d[o + 2] *= k;
  }
  for (let i = 0; i < 420; i++) stone((rand() * size) | 0, (rand() * size) | 0, 1.1 + rand() * 1.9, STONES[(rand() * STONES.length) | 0]);
  for (let i = 0; i < 34; i++) stone((rand() * size) | 0, (rand() * size) | 0, 3.2 + rand() * 3.2, STONES[(rand() * STONES.length) | 0]);
  for (let o = 0; o < d.length; o += 4) {
    d[o] = Math.max(0, Math.min(255, d[o]));
    d[o + 1] = Math.max(0, Math.min(255, d[o + 1]));
    d[o + 2] = Math.max(0, Math.min(255, d[o + 2]));
  }
  g.putImageData(img, 0, 0);
  /** Draw a stroke wherever it lands, and again across any edge it reaches over. */
  const wrapped = (x: number, y: number, reach: number, draw: (ox: number, oy: number) => void) => {
    const xs = [0];
    const ys = [0];
    if (x < reach) xs.push(size);
    if (x > size - reach) xs.push(-size);
    if (y < reach) ys.push(size);
    if (y > size - reach) ys.push(-size);
    for (const ox of xs) for (const oy of ys) draw(ox, oy);
  };
  const stroke = (n: number, len0: number, len1: number, width: number, colour: () => string) => {
    for (let i = 0; i < n; i++) {
      const x = rand() * size;
      const y = rand() * size;
      const len = len0 + rand() * (len1 - len0);
      const a = rand() * Math.PI;
      const bend = (rand() - 0.5) * len * 0.25;
      const ex = Math.cos(a) * len;
      const ey = Math.sin(a) * len;
      g.strokeStyle = colour();
      g.lineWidth = width * (0.7 + rand() * 0.6);
      wrapped(x, y, len + 2, (ox, oy) => {
        g.beginPath();
        g.moveTo(x + ox, y + oy);
        g.quadraticCurveTo(x + ox + ex / 2 - ey * bend / len, y + oy + ey / 2 + ex * bend / len, x + ox + ex, y + oy + ey);
        g.stroke();
      });
    }
  };
  g.lineCap = 'round';
  // hairline cracks where it has dried hard: a few faint wandering lines
  for (let i = 0; i < 12; i++) {
    let x = rand() * size;
    let y = rand() * size;
    let a = rand() * Math.PI * 2;
    g.strokeStyle = `rgba(42, 31, 20, ${0.14 + rand() * 0.1})`;
    g.lineWidth = 0.7;
    for (let s = 0; s < 6; s++) {
      const l = 5 + rand() * 9;
      const nx = x + Math.cos(a) * l;
      const ny = y + Math.sin(a) * l;
      const x0 = x;
      const y0 = y;
      wrapped(x0, y0, 16, (ox, oy) => {
        g.beginPath();
        g.moveTo(x0 + ox, y0 + oy);
        g.lineTo(nx + ox, ny + oy);
        g.stroke();
      });
      x = mod(nx);
      y = mod(ny);
      a += (rand() - 0.5) * 1.2;
    }
  }
  // straw trodden in: pale stalks and broken bits, and darker chaff
  stroke(150, 7, 22, 1.3, () => `rgba(${200 + ((rand() * 30) | 0)}, ${172 + ((rand() * 26) | 0)}, ${108 + ((rand() * 22) | 0)}, ${0.45 + rand() * 0.35})`);
  stroke(70, 3, 8, 1.1, () => `rgba(${70 + ((rand() * 25) | 0)}, ${52 + ((rand() * 18) | 0)}, ${33 + ((rand() * 12) | 0)}, ${0.45 + rand() * 0.3})`);
}

/**
 * The OLD earth fill — soft ellipses and specks — kept for the ground a
 * building stands on (`earthTexture`): that is tiled 34 times over a slab
 * hundreds of metres across, so each tile is ~30 m and its blotches are a
 * field's slow unevenness, not a floor's. The trodden-earth floor above is
 * painted for a 2 m repeat and would turn to speckle there.
 */
function paintEarthSlab(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  g.fillStyle = '#6E5B42';
  g.fillRect(0, 0, size, size);
  for (let i = 0; i < 34; i++) {
    const light = rand() > 0.5;
    g.fillStyle = light ? 'rgba(196, 172, 128, 0.09)' : 'rgba(46, 36, 24, 0.10)';
    g.beginPath();
    g.ellipse(rand() * size, rand() * size, 12 + rand() * 30, 8 + rand() * 20, rand() * 3, 0, Math.PI * 2);
    g.fill();
  }
  for (let i = 0; i < 240; i++) {
    g.fillStyle = rand() > 0.5 ? 'rgba(220, 200, 160, 0.16)' : 'rgba(30, 22, 14, 0.18)';
    g.fillRect(rand() * size, rand() * size, 2, 2);
  }
}

function paintRushes(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  g.fillStyle = '#B7A16B';
  g.fillRect(0, 0, size, size);
  for (let i = 0; i < 420; i++) {
    const x = rand() * size;
    const y = rand() * size;
    const len = 10 + rand() * 22;
    const a = (rand() - 0.5) * 0.9;
    g.strokeStyle = rand() > 0.5 ? 'rgba(217, 196, 137, 0.35)' : 'rgba(122, 104, 62, 0.30)';
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(x, y);
    g.lineTo(x + Math.cos(a) * len, y + Math.sin(a) * len);
    g.stroke();
  }
}

function paintCarpet(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  g.fillStyle = '#7E3B32';
  g.fillRect(0, 0, size, size);
  g.strokeStyle = '#C9A227';
  g.lineWidth = 7;
  g.strokeRect(13, 13, size - 26, size - 26);
  g.save();
  g.translate(size / 2, size / 2);
  g.rotate(Math.PI / 4);
  g.strokeStyle = 'rgba(201, 162, 39, 0.8)';
  g.lineWidth = 4;
  g.strokeRect(-size * 0.14, -size * 0.14, size * 0.28, size * 0.28);
  g.restore();
  for (let i = 0; i < 260; i++) {
    g.fillStyle = 'rgba(30, 12, 10, 0.08)';
    g.fillRect(rand() * size, rand() * size, 2, 1);
  }
}

/**
 * A SANCTUARY'S PAVEMENT (bug batch 11-21 P10: the chancel, the presbytery, the lady chapel of
 * db/religious_plan.py): glazed earthenware tiles, red and buff in a chequer laid on the diagonal, each
 * tile a shade off its neighbours and some printed with a pale quatrefoil; dark grout between. Four tiles
 * a side wrap the 256 tile seamlessly.
 */
function paintTiles(g: CanvasRenderingContext2D, size: number, rand: () => number): void {
  g.fillStyle = '#3B2C22';
  g.fillRect(0, 0, size, size);
  const n = 4;
  const c = size / n;
  for (let r = 0; r < n; r++) {
    for (let q = 0; q < n; q++) {
      const red = (r + q) % 2 === 0;
      const v = 0.9 + rand() * 0.16;
      const [R, G, B] = red ? [140, 62, 42] : [196, 160, 104];
      g.fillStyle = `rgb(${(R * v) | 0}, ${(G * v) | 0}, ${(B * v) | 0})`;
      g.fillRect(q * c + 2, r * c + 2, c - 4, c - 4);
      if (red && rand() < 0.7) {
        // the slip-printed quatrefoil
        g.fillStyle = 'rgba(214, 186, 128, 0.75)';
        const cx = q * c + c / 2;
        const cy = r * c + c / 2;
        for (const [dx, dy] of [[0, -1], [1, 0], [0, 1], [-1, 0]]) {
          g.beginPath();
          g.arc(cx + dx * c * 0.13, cy + dy * c * 0.13, c * 0.12, 0, Math.PI * 2);
          g.fill();
        }
      }
      // wear: a few pits and a glaze sheen along the top edge
      g.fillStyle = 'rgba(255, 245, 220, 0.08)';
      g.fillRect(q * c + 2, r * c + 2, c - 4, 2);
      for (let i = 0; i < 6; i++) {
        g.fillStyle = 'rgba(30, 20, 14, 0.18)';
        g.fillRect(q * c + 2 + rand() * (c - 6), r * c + 2 + rand() * (c - 6), 1.5, 1.5);
      }
    }
  }
}

const FLOOR_PAINTERS: Record<FloorStyle, Painter> = {
  planks: paintPlanks,
  stone: paintStone,
  dirt: paintDirt,
  rushes: paintRushes,
  carpet: paintCarpet,
  tiles: paintTiles,
};

/**
 * Wall surface, as a GREYSCALE modulation.
 *
 * The note that used to stand here said walls could not be textured because
 * "thin-instance box UVs stretch with segment length". True, but softer than
 * it reads: `addWall` splits every run into `ceil(span / 2.5)` EQUAL chunks,
 * so real segment lengths land between about 1.25m and 2.5m. That is a factor
 * of two of stretch, not an unbounded one — visible on a brick grid, invisible
 * on coursing and mottle at this contrast.
 *
 * Greyscale and low contrast on purpose. The wall material is white with the
 * room's painted wash riding the per-instance colour buffer, so this
 * MULTIPLIES into whatever that room is painted; anything with colour of its
 * own would fight fifty room washes at once, and anything strong would fight
 * a palette that is deliberately flat.
 */
const WALL_PAINTERS: Record<WallStyle, Painter> = {
  plaster: (g, size, rand) => {
    g.fillStyle = '#ffffff';
    g.fillRect(0, 0, size, size);
    // Limewash over daub: a slow, blotchy unevenness, plus the odd trowel
    // scar. Nothing periodic — a repeat you can SEE is worse than no texture.
    for (let i = 0; i < 260; i++) {
      const r = 5 + rand() * 26;
      g.fillStyle = `rgba(${rand() < 0.5 ? '120,112,96' : '255,255,255'},${0.02 + rand() * 0.04})`;
      g.beginPath();
      g.arc(rand() * size, rand() * size, r, 0, Math.PI * 2);
      g.fill();
    }
    for (let i = 0; i < 30; i++) {
      g.strokeStyle = `rgba(140,132,116,${0.03 + rand() * 0.05})`;
      g.lineWidth = 0.6 + rand() * 1.4;
      g.beginPath();
      const x = rand() * size;
      const y = rand() * size;
      g.moveTo(x, y);
      g.lineTo(x + (rand() - 0.5) * 40, y + (rand() - 0.5) * 14);
      g.stroke();
    }
  },
  stone: (g, size, rand) => {
    g.fillStyle = '#ffffff';
    g.fillRect(0, 0, size, size);
    // Ashlar coursing: four courses, staggered, each block shaded a touch off
    // its neighbours so the wall has a grain rather than a pattern.
    const rows = 4;
    const h = size / rows;
    for (let r = 0; r < rows; r++) {
      const offset = (r % 2) * (size / 6);
      for (let c = 0; c < 3; c++) {
        const x = offset + (c * size) / 3;
        const v = 0.86 + rand() * 0.18;
        g.fillStyle = `rgba(255,255,255,0)`;
        g.fillStyle = `rgb(${Math.round(255 * v)},${Math.round(253 * v)},${Math.round(248 * v)})`;
        g.fillRect(x + 1, r * h + 1, size / 3 - 2, h - 2);
      }
      g.fillStyle = 'rgba(120,114,100,0.30)';
      g.fillRect(0, r * h, size, 1.6); // the mortar bed
    }
    for (let i = 0; i < 180; i++) {
      g.fillStyle = `rgba(120,114,100,${0.02 + rand() * 0.05})`;
      g.fillRect(rand() * size, rand() * size, 1 + rand() * 3, 1 + rand() * 2);
    }
  },
  timber: (g, size, rand) => {
    g.fillStyle = '#ffffff';
    g.fillRect(0, 0, size, size);
    // Wattle panel between the studs: a fine woven horizontal grain.
    for (let y = 0; y < size; y += 3) {
      g.fillStyle = `rgba(126,118,100,${0.04 + rand() * 0.06})`;
      g.fillRect(0, y, size, 1);
    }
    for (let i = 0; i < 90; i++) {
      g.fillStyle = `rgba(255,255,255,${0.05 + rand() * 0.08})`;
      g.fillRect(rand() * size, rand() * size, 6 + rand() * 22, 1 + rand() * 2);
    }
  },
};

/**
 * The ground a building STANDS on — its own texture, not the shared floor
 * one, because it is tiled across hundreds of metres and needs its own
 * uScale. A flat untextured plane out there is exactly what made the
 * surroundings read as a photographer's backdrop rather than as country.
 */
export function earthTexture(scene: Scene, tiles: number): DynamicTexture {
  const name = `tex:earth:${tiles}`;
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const t = proceduralTexture(scene, name, paintEarthSlab);
  t.uScale = tiles;
  t.vScale = tiles;
  return t;
}

/**
 * The same floor, out of doors.
 *
 * A courtyard is paved in the same flagstone as the hall beside it, and
 * `floorMaterial` caches one material per style for the whole scene — so the
 * yard was wearing the hall's material and, with it, the hall's ambient
 * floor. That floor is an INDOOR one: the interior dress scales the key to
 * 0.35 because a room is lit by whatever gets in past its walls. A courtyard
 * has no walls over it, and so the middle of a castle ended up dimmer than
 * its own bakehouse.
 *
 * Same texture, separate material, and the tier drives this one's ambient
 * from the OUTDOOR dress for the hour.
 */
export function openAirFloorMaterial(scene: Scene, style: FloorStyle): StandardMaterial {
  const name = `mat:floor:open:${style}`;
  const existing = scene.getMaterialByName(name) as StandardMaterial | null;
  if (existing) return existing;
  const indoor = floorMaterial(scene, style);
  const mat = new StandardMaterial(name, scene);
  mat.specularColor = Color3.Black();
  mat.backFaceCulling = false;
  mat.maxSimultaneousLights = 8;
  mat.diffuseTexture = indoor.diffuseTexture;
  // Overwritten every dress by the tier; this is the noon value so the first
  // frame — drawn behind the transition veil, before any observer runs — is
  // not a black yard.
  mat.ambientColor = new Color3(0.55, 0.54, 0.5);
  return mat;
}

/** Cached per scene. Greyscale, so it multiplies into any room's wash. */
export function wallTexture(scene: Scene, style: WallStyle): DynamicTexture {
  const name = `tex:wall:${style}`;
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  return proceduralTexture(scene, name, WALL_PAINTERS[style]);
}

/** Wall styles also carry tints — the trim colour is geometry, not texture. */
export const WALL_TINTS: Record<WallStyle, { base: Color3; trim: Color3 }> = {
  plaster: { base: Color3.FromHexString('#E3D5B3'), trim: Color3.FromHexString('#6E6554') },
  stone: { base: Color3.FromHexString('#8E8574'), trim: Color3.FromHexString('#565045') },
  timber: { base: Color3.FromHexString('#E8DCC0'), trim: Color3.FromHexString('#3E2B1F') },
};

export interface WallFinish {
  /** Base coat (hex): limewash, painted plaster, or bare stone. */
  base: string;
  /** Painted dado band along the wall base, or null for bare walls. */
  dado: string | null;
}

/** Rooms that stay bare masonry — nobody limewashed the gaol. */
const BARE_STONE_KINDS = new Set(['guard', 'storage', 'utility', 'stair', 'battlements', 'workshop']);

/** Seeded chamber washes: medieval pigment palette (ochres, madder rose,
 *  green earth, lime white) with a darker painted dado. */
const CHAMBER_WASHES: [string, string][] = [
  ['#EAD9BC', '#8B5A3C'], // warm buff / oak-brown dado
  ['#E6C9AE', '#8E4A38'], // rose limewash / madder dado
  ['#E7D5A8', '#8A6D2F'], // pale ochre / deep ochre dado
  ['#DCD8B8', '#5F7040'], // sage wash / green-earth dado
  ['#EDE4CE', '#6E5B42'], // lime white / earth dado
];

/**
 * Painted finish for one room, deterministic in the room id. Medieval
 * interiors — even in stone castles — were plastered, limewashed and often
 * painted; bare grey masonry belongs to service and defence rooms.
 */
export function wallFinishFor(kind: string, wall: WallStyle, roomId: string): WallFinish {
  if (BARE_STONE_KINDS.has(kind)) {
    if (wall === 'stone') return { base: '#8E8574', dado: null };
    const t = WALL_TINTS[wall] ?? WALL_TINTS.plaster;
    return { base: t.base.toHexString(), dado: null };
  }
  if (kind === 'sacred') return { base: '#EFE6D2', dado: '#B98A3C' }; // ochre band
  if (kind === 'hall') return { base: '#E9DCC0', dado: '#7E3B32' }; // red-ochre dado
  if (kind === 'kitchen') return { base: '#EBE2CC', dado: '#8E8574' }; // stone splash band
  if (kind === 'passage') return { base: '#EDE4CE', dado: '#6E5B42' };
  if (kind === 'bedroom') {
    let h = 0;
    for (let i = 0; i < roomId.length; i++) h = (h * 31 + roomId.charCodeAt(i)) | 0;
    const [base, dado] = CHAMBER_WASHES[(h >>> 0) % CHAMBER_WASHES.length];
    return { base, dado };
  }
  const tint = WALL_TINTS[wall] ?? WALL_TINTS.plaster;
  return { base: tint.base.toHexString(), dado: null };
}

/** A floor painted finer than the 256 default (the trodden earth's stones and straw). */
const FLOOR_SIZE: Partial<Record<FloorStyle, number>> = { dirt: 512 };

/** Session RAM cache of Canvas2D-painted floor/wall/earth pixels so scene switches never repaint. */
const proceduralPixels = new Map<string, Uint8ClampedArray>();

function proceduralTexture(scene: Scene, name: string, painter: Painter, size = 256): DynamicTexture {
  const tex = new DynamicTexture(name, size, scene, true);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const cacheKey = `${name}:${size}`;
  const cached = proceduralPixels.get(cacheKey);
  if (cached) {
    const img = g.createImageData(size, size);
    img.data.set(cached);
    g.putImageData(img, 0, 0);
  } else {
    painter(g, size, mulberry32(name.length * 7919 + 13));
    if (proceduralPixels.size < 32) {
      try {
        proceduralPixels.set(cacheKey, new Uint8ClampedArray(g.getImageData(0, 0, size, size).data));
      } catch { /* canvas readback unavailable: repaint on next scene */ }
    }
  }
  tex.update();
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  // Floors are the interiors' only mipmapped textures — under VRAM churn
  // their upper mips can zero out (lit near the lens, black beyond), so
  // they re-upload themselves on a heartbeat.
  selfHealMips(scene, tex);
  return tex;
}

/**
 * Floor material for a style — cached per scene. Tries the PNG override
 * first (game/public/textures/floor_{style}.png); procedural until/unless it
 * loads.
 */
export function floorMaterial(scene: Scene, style: FloorStyle): StandardMaterial {
  const name = `mat:floor:${style}`;
  const existing = scene.getMaterialByName(name) as StandardMaterial | null;
  if (existing) return existing;

  const mat = new StandardMaterial(name, scene);
  mat.specularColor = Color3.Black();
  // The floor of a room is the largest single surface in it and the one the
  // light is supposed to POOL on, so both of these matter more here than
  // anywhere else in the building.
  //
  // The lift rides `ambientColor`, not `emissiveColor`. Emissive is a floor
  // NO light can get under — a floor lit to 0.09 of its own albedo whatever
  // the hour, which is the flatness this epic exists to remove and the last
  // surface still carrying it. Ambient lands in the same place in the shader
  // but is multiplied by `scene.ambientColor`, which the clock drives.
  mat.ambientColor = new Color3(0.09, 0.08, 0.07).scale(1 / HOUSE_AMBIENT);
  // And Babylon caps a material at FOUR lights by default, walking the
  // scene's list in ORDER and stopping — it does not pick the nearest. An
  // interior spends one on the ambient fill and one on the hearth before it
  // starts, and a courtyard castle spends two more on its open-air shafts:
  // four, exactly, and every window's sunlight fell off the end. The pools
  // this epic places were landing on nothing but the walls.
  mat.maxSimultaneousLights = 8;
  mat.backFaceCulling = false;
  mat.diffuseTexture = proceduralTexture(scene, `tex:floor:${style}`, FLOOR_PAINTERS[style], FLOOR_SIZE[style]);

  const url = `/textures/floor_${style}.png`;
  const override = new Texture(
    url,
    scene,
    false,
    false,
    Texture.TRILINEAR_SAMPLINGMODE,
    () => {
      override.wrapU = Texture.WRAP_ADDRESSMODE;
      override.wrapV = Texture.WRAP_ADDRESSMODE;
      mat.diffuseTexture?.dispose();
      mat.diffuseTexture = override;
      console.info(`[styles] floor '${style}' using ${url}`);
    },
    () => override.dispose(), // no override file — procedural stays
  );
  return mat;
}
