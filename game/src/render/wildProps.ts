import type { Part, PropSpec } from '../tiers/interiorProps';
import type { PropGeo } from './campProps';
import { woodpileData, type PropData } from './settlementProps';

/**
 * THE OPEN COUNTRY'S PROPS — the shapes of a wild scene, as prop specs.
 *
 * A wilderness point is an open-air room the backend fills with AssetPoints
 * (db/open_country.py); the names it uses are the contract (the open-country
 * plan, "The contract between phases 2 and 3"), and every one of them is a
 * spec here, reached by `specKeyFor` through `WILD_NAME_MAP`:
 *
 *   nature            Dead Tree, Boulder, Stones, Fallen Log (a landmark's
 *                     DRESSING and a few rooms' own pieces; the biome's own
 *                     trees, bushes and reeds are the outdoor renderer's)
 *   herding, burial   Sheepfold, Burial Mound, Standing Stone
 *   ruins, wrecks     Ruined Wall, Tower Stump, Wreck Ribs
 *   trades            Salt Pan, Peat Stack, Woodpile, Sawpit, Log Stack,
 *                     Stone Block, Quarry Face
 *   coast, camp       Cave Mouth, Drying Rack, Rowing Boat, Grave Cairn,
 *                     Rusted Arms
 *   landmark rooms    Fishing Net, Stretched Hide, Antler Trophy, Hurdle Pen,
 *                     Rope Coil, Pit Prop, Charcoal Kiln, Great Lamp (the
 *                     purpose-built interiors of db/landmark_plans.py)
 *
 * ALL OF IT VERTEX-COLOURED, on the shared `mat:props` and never a texture:
 * a texture bound there would texture every piece of furniture in the game.
 * Each kind is one thin-instanced source, so a wild scene costs one draw
 * call per KIND of thing standing in it — a hundred trees are one.
 *
 * Built from parts and a little built geometry (a settlement unit mesh, shaped).
 *
 * NONE OF THESE IS FURNITURE. A soul takes a station by its asset's NAME
 * (sim/SpotManager STATION_KINDS: chair, bench, bed, hearth, table…), and none
 * of these names says any of them, so no tree, stump or log is a seat or a
 * bed, whatever `propSurfaces` reads off its parts. The names are chosen to
 * keep it so — check STATION_KINDS before a new one is added here.
 *
 * Their ground footprint is `foot` where a piece is not its bounding box: a
 * tree blocks the walk with its TRUNK, not its crown; a ring of wall or a
 * fold is no solid block; stones are not in the way at all.
 * `sight` is the box the camp-style cutaway tests against (the crown).
 */

type V3 = [number, number, number];

const P = (
  k: Part['k'],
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

/** A piece that is not bulk (see Part.d): left out of the footprint and the heights. */
const deco = (p: Part): Part => ({ ...p, d: true });

/**
 * A box or cylinder laid from `a` to `b` (the same solve as interiorProps's
 * `seg`: primitives are built along +Y and turned by roll THEN yaw).
 */
const seg = (k: 'box' | 'cyl', a: V3, b: V3, thick: number, c: string): Part => {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const dz = b[2] - a[2];
  const len = Math.hypot(dx, dy, dz) || 1e-6;
  const rz = Math.acos(Math.max(-1, Math.min(1, dy / len)));
  const ry = Math.atan2(dz, -dx);
  return P(k, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, thick, len, thick, c, ry, rz);
};

/** A small deterministic 0..1 from an index — placement that never changes. */
const hash = (i: number, salt = 0): number => {
  const n = Math.sin(i * 127.1 + salt * 311.7 + 17.3) * 43758.5453;
  return n - Math.floor(n);
};

// --- stone, wood, earth ----------------------------------------------------
const STONE = '#8A857A';
const STONE_LIGHT = '#A39E90';
const STONE_DARK = '#6E6960';
const LIMESTONE = '#B3AA94';
const MOSS = '#5E7040';
const BARK = '#5A4632';
const BARK_GREY = '#5B4D3C';
const GREY_WOOD = '#7A7466';
const END_GRAIN = '#B89A6E';
const WOOD = '#6B4B32';
const WOOD_DARK = '#3E2B1F';
const WEATHERED = '#5B4A3A';
const EARTH = '#6B5A44';
const RUST = '#7A4A2E';

// --- tree geometry ----------------------------------------------------------


/**
 * A settlement unit mesh as prop geometry: scaled, lifted, its greys dyed by
 * `dye`. A UNIFORM scale keeps the authored normals (a crown shades as one
 * soft mass by them); anything else lets the kit derive its own.
 */
function shaped(d: PropData, sx: number, sy: number, sz: number, lift: number, dye?: V3): PropGeo {
  const n = d.positions.length / 3;
  const positions = new Array<number>(n * 3);
  const colors = new Array<number>(n * 4);
  for (let i = 0; i < n; i++) {
    positions[i * 3] = d.positions[i * 3] * sx;
    positions[i * 3 + 1] = d.positions[i * 3 + 1] * sy + lift;
    positions[i * 3 + 2] = d.positions[i * 3 + 2] * sz;
    for (let k = 0; k < 3; k++) colors[i * 4 + k] = d.colors[i * 4 + k] * (dye ? dye[k] : 1);
    colors[i * 4 + 3] = 1;
  }
  const uniform = Math.abs(sx - sy) < 1e-6 && Math.abs(sy - sz) < 1e-6;
  return {
    positions,
    colors,
    uvs: new Array<number>(n * 2).fill(0),
    indices: d.indices.slice(),
    normals: uniform ? d.normals.slice() : undefined,
  };
}

/** A bare tree: a pale trunk that stops short and a few broken limbs. */
function deadTreeParts(): Part[] {
  const out: Part[] = [];
  const limb = (a: V3, b: V3, t: number) => out.push(seg('cyl', a, b, t, GREY_WOOD));
  limb([0, 2.6, 0], [0.9, 3.9, 0.25], 0.15);
  limb([0.9, 3.9, 0.25], [1.5, 4.5, 0.1], 0.08);
  limb([0.2, 3.1, 0], [-0.9, 4.2, -0.3], 0.13);
  limb([-0.9, 4.2, -0.3], [-1.4, 4.9, -0.2], 0.07);
  limb([-0.1, 3.8, 0.1], [0.3, 5.0, 0.5], 0.1);
  limb([0.5, 2.2, -0.1], [1.3, 2.8, -0.6], 0.09);
  return out;
}

// --- a ring of stones, tangent to a circle ---------------------------------

/**
 * `n` boxes round a circle of radius `r`, each long side along the tangent,
 * `skip` leaving a gap where it answers true (a door, a breach). Heights from
 * `hOf(i)`.
 */
function ring(
  n: number,
  r: number,
  thick: number,
  hOf: (i: number) => number,
  colOf: (i: number) => string,
  skip: (a: number) => boolean = () => false,
  overlap = 1.12,
): Part[] {
  const out: Part[] = [];
  const len = ((Math.PI * 2 * r) / n) * overlap;
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    if (skip(a)) continue;
    const h = hOf(i);
    // a point at angle a (x = r sin a, z = r cos a); its tangent is (cos a, -sin a)
    out.push(P('box', Math.sin(a) * r, h / 2, Math.cos(a) * r, thick, h, len, colOf(i), Math.atan2(Math.cos(a), -Math.sin(a))));
  }
  return out;
}

/** True within `w` radians of the +Z side (angle 0): where a door or gap is cut. */
const atFront = (w: number) => (a: number) => Math.min(a, Math.PI * 2 - a) < w;

const DRYSTONE = [STONE_LIGHT, '#928A78', '#A89E88', STONE];

function sheepfoldParts(): Part[] {
  const out = ring(
    24,
    4.4,
    0.5,
    (i) => 0.85 + hash(i, 4) * 0.3,
    (i) => DRYSTONE[i % 4],
    atFront(0.2),
  );
  // flat cap-stones laid along the top, and a few fallen from it
  for (let i = 0; i < 24; i += 2) {
    const a = (i / 24) * Math.PI * 2;
    if (atFront(0.2)(a)) continue;
    out.push(deco(P('box', Math.sin(a) * 4.4, 1.02 + hash(i, 5) * 0.2, Math.cos(a) * 4.4, 0.62, 0.1, 0.7, STONE_LIGHT, Math.atan2(Math.cos(a), -Math.sin(a)) + 0.2)));
  }
  for (let i = 0; i < 5; i++) {
    const a = 0.5 + i * 1.3;
    out.push(deco(P('sphere', Math.sin(a) * 5.0, 0.12, Math.cos(a) * 5.0, 0.45, 0.24, 0.4, STONE, a)));
  }
  return out;
}

function towerStumpParts(): Part[] {
  const hs = [2.6, 2.9, 2.2, 1.4, 0.9, 1.0, 1.7, 2.4, 2.8, 1.9, 1.1, 0.8, 1.3, 2.1];
  const out = ring(14, 2.6, 0.95, (i) => hs[i % hs.length], (i) => (i % 3 === 0 ? STONE_DARK : DRYSTONE[i % 4]), atFront(0.3));
  // rubble outside the ring, and a couple of squared blocks fallen inside
  for (let i = 0; i < 9; i++) {
    const a = 0.7 + i * 0.7;
    const r = 3.3 + hash(i, 6) * 1.1;
    out.push(deco(P('box', Math.sin(a) * r, 0.18, Math.cos(a) * r, 0.5 + hash(i, 7) * 0.4, 0.34, 0.45 + hash(i, 8) * 0.3, DRYSTONE[i % 4], a)));
  }
  out.push(deco(P('box', 0.7, 0.28, -0.4, 0.9, 0.5, 0.6, STONE_LIGHT, 0.5)));
  out.push(deco(P('box', -0.8, 0.22, 0.6, 0.7, 0.4, 0.55, STONE, -0.8)));
  // ivy where a wall-head is broken
  out.push(deco(P('sphere', Math.sin(0.9) * 2.6, 2.7, Math.cos(0.9) * 2.6, 0.9, 0.35, 0.8, '#4E6B3A')));
  out.push(deco(P('sphere', Math.sin(4.2) * 2.6, 2.1, Math.cos(4.2) * 2.6, 0.8, 0.3, 0.7, '#4E6B3A')));
  return out;
}

function ruinedWallParts(): Part[] {
  const out: Part[] = [];
  const hs = [1.9, 1.3, 0.8, 1.6, 0.5];
  hs.forEach((h, i) => {
    out.push(P('box', -2.1 + i * 1.05, h / 2, 0, 1.08, h, 0.7, DRYSTONE[i % 4], 0, 0));
    // a ragged head: one stone proud of the course
    out.push(deco(P('box', -2.1 + i * 1.05 + (hash(i, 9) - 0.5) * 0.4, h + 0.1, 0.05, 0.5, 0.2, 0.5, STONE_LIGHT, hash(i, 10))));
  });
  // a return of wall at one end, and the rubble that came off them
  out.push(P('box', 2.65, 0.7, 0.75, 0.7, 1.4, 1.0, STONE_DARK));
  for (let i = 0; i < 12; i++) {
    const a = i * 1.9;
    out.push(deco(P('box', Math.cos(a) * (0.9 + hash(i, 11) * 1.8), 0.14, Math.sin(a) * 0.9 + 0.4, 0.3 + hash(i, 12) * 0.35, 0.26, 0.28 + hash(i, 13) * 0.3, DRYSTONE[i % 4], a)));
  }
  out.push(deco(P('sphere', -1.0, 0.5, 0.0, 1.0, 0.28, 0.8, MOSS)));
  return out;
}

function burialMoundParts(): Part[] {
  const out: Part[] = [
    // the barrow: a grassed dome, half in the ground
    P('sphere', 0, 0.15, 0, 6.4, 2.6, 5.6, '#6B7A45', 0.3),
    deco(P('sphere', -0.6, 0.55, -0.4, 4.2, 1.8, 3.6, '#5F6E3D', 1.1)),
  ];
  // the kerb: boulders round the foot, open at the doorway
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2;
    if (atFront(0.45)(a)) continue;
    out.push(P('sphere', Math.sin(a) * 3.2, 0.26, Math.cos(a) * 2.8, 1.0, 0.62, 0.85, DRYSTONE[i % 4], a));
  }
  // the doorway: two uprights, a lintel, the dark behind
  out.push(P('box', -0.62, 0.6, 2.55, 0.36, 1.2, 0.55, STONE));
  out.push(P('box', 0.62, 0.6, 2.55, 0.36, 1.2, 0.55, STONE_LIGHT));
  out.push(P('box', 0, 1.28, 2.55, 1.7, 0.3, 0.65, STONE_DARK, 0, 0.03));
  out.push(deco(P('box', 0, 0.55, 2.4, 0.9, 1.1, 0.2, '#0E0C0A')));
  return out;
}

function standingStoneParts(): Part[] {
  return [
    P('box', 0, 1.5, 0, 0.8, 3.0, 0.5, STONE, 0.3, 0.035),
    P('box', 0.04, 3.04, 0, 0.56, 0.32, 0.38, STONE_LIGHT, 0.3, 0.12),
    deco(P('box', 0, 0.4, 0, 0.84, 0.55, 0.54, MOSS, 0.3)),
    deco(P('box', 0.1, 1.9, 0.26, 0.4, 0.5, 0.05, '#B8B58A', 0.3)),
  ];
}

function wreckRibParts(): Part[] {
  const out: Part[] = [P('box', 0, 0.06, 0, 0.28, 0.2, 7.2, '#4F4032')];
  for (let k = 0; k < 7; k++) {
    const z = -2.7 + k * 0.9;
    // the hull narrows and shallows toward both ends; two ribs are broken
    const f = 1 - 0.13 * Math.abs(k - 3);
    const a = 1.7 * f;
    const b = 1.5 * f;
    const broken = k === 1 ? -1 : k === 5 ? 1 : 0;
    const col = k % 2 ? WEATHERED : '#6A5842';
    // a U: the keel buried under the sand (y below the floor is the slab's),
    // the two arms rising and curving out like the ribs of a carcase
    let prev: V3 | null = null;
    for (let j = 0; j <= 8; j++) {
      const phi = -1.25 + (j / 8) * 2.5;
      // a broken rib has lost one arm (the side `broken` names), from the keel up
      if (broken !== 0 && phi * broken > 0.15) {
        prev = null;
        continue;
      }
      const p: V3 = [Math.sin(phi) * a, (1 - Math.cos(phi)) * b * 1.6 - 0.2, z];
      if (prev) out.push(seg('box', prev, p, 0.17, col));
      prev = p;
    }
  }
  // the stem post at one end, and boards come away
  out.push(seg('box', [0, 0.05, 3.6], [0, 1.5, 4.05], 0.22, WEATHERED));
  out.push(deco(P('box', 1.7, 0.06, 1.5, 0.3, 0.05, 2.0, '#6A5842', 0.4)));
  out.push(deco(P('box', -1.9, 0.05, -1.0, 0.26, 0.05, 1.6, WEATHERED, -0.5)));
  return out;
}

function saltPanParts(): Part[] {
  return [
    P('box', 0, 0.045, 0, 3.4, 0.09, 2.4, '#D6D2C4'),
    P('box', 0, 0.11, 1.25, 3.7, 0.22, 0.3, EARTH),
    P('box', 0, 0.11, -1.25, 3.7, 0.22, 0.3, EARTH),
    P('box', 1.85, 0.11, 0, 0.3, 0.22, 2.8, EARTH),
    P('box', -1.85, 0.11, 0, 0.3, 0.22, 2.8, EARTH),
    deco(P('sphere', 0.8, 0.12, 0.3, 0.7, 0.3, 0.6, '#F0EEE6')),
    deco(P('sphere', -0.9, 0.1, -0.4, 0.55, 0.24, 0.5, '#E8E5DB')),
    // the wooden rake the salter drags the crust with
    seg('box', [-0.8, 0.5, 0.3], [0.6, 0.1, -0.2], 0.05, WOOD),
    deco(P('box', 0.66, 0.07, -0.22, 0.5, 0.08, 0.06, WOOD_DARK, 0.35)),
  ];
}

function peatStackParts(): Part[] {
  const out: Part[] = [];
  const cols = ['#3A2C20', '#47362A', '#33261B'];
  let n = 0;
  for (let layer = 0; layer < 4; layer++) {
    const count = 6 - layer;
    for (let row = 0; row < 2; row++) {
      for (let i = 0; i < count; i++) {
        const x = (i - (count - 1) / 2) * 0.48 + (layer % 2 ? 0.1 : 0);
        out.push(P('box', x, 0.12 + layer * 0.24, (row - 0.5) * 0.3, 0.46, 0.22, 0.28, cols[n++ % 3], (hash(n, 14) - 0.5) * 0.12));
      }
    }
  }
  return out;
}

function logStackParts(): Part[] {
  const out: Part[] = [];
  const layers: [number, number[]][] = [
    [0.21, [-0.6, -0.2, 0.2, 0.6]],
    [0.55, [-0.4, 0, 0.4]],
    [0.89, [-0.2, 0.2]],
  ];
  let n = 0;
  for (const [y, zs] of layers) {
    for (const z of zs) {
      out.push(seg('cyl', [-1.8, y, z], [1.8, y, z], 0.4, n % 2 ? BARK : BARK_GREY));
      out.push(deco(seg('cyl', [1.8, y, z], [1.83, y, z], 0.38, END_GRAIN)));
      out.push(deco(seg('cyl', [-1.8, y, z], [-1.83, y, z], 0.38, END_GRAIN)));
      n++;
    }
  }
  // the stakes that hold the stack from rolling
  for (const x of [-1.95, 1.95]) {
    for (const z of [-0.8, 0.8]) out.push(P('cyl', x, 0.6, z, 0.1, 1.2, 0.1, WOOD_DARK));
  }
  return out;
}

function sawpitParts(): Part[] {
  return [
    P('box', 0, 0.03, 0, 1.3, 0.06, 3.4, '#2E2218'),
    P('box', -0.75, 0.1, 0, 0.18, 0.2, 3.5, WOOD),
    P('box', 0.75, 0.1, 0, 0.18, 0.2, 3.5, WOOD),
    // the log across the pit on two bearers, half sawn
    P('box', 0, 0.4, -1.2, 1.8, 0.18, 0.2, WOOD_DARK),
    P('box', 0, 0.4, 1.2, 1.8, 0.18, 0.2, WOOD_DARK),
    seg('cyl', [0, 0.62, -1.9], [0, 0.64, 1.9], 0.55, WOOD),
    deco(seg('cyl', [0, 0.62, 1.9], [0, 0.63, 1.93], 0.52, END_GRAIN)),
    // the long saw standing in its kerf, a handle at either end
    deco(P('box', 0, 1.05, 0.3, 0.02, 0.9, 0.14, '#8C8C8C')),
    deco(P('box', 0, 1.55, 0.3, 0.32, 0.06, 0.06, WOOD_DARK)),
    deco(P('sphere', 1.15, 0.06, 0.4, 0.9, 0.15, 0.8, '#CDB88A')),
  ];
}

function stoneBlockParts(): Part[] {
  return [
    P('box', 0, 0.35, 0, 1.2, 0.7, 0.8, LIMESTONE, 0.2),
    P('box', 0.95, 0.22, 0.55, 0.9, 0.44, 0.7, '#A89F8A', -0.4),
    P('box', -0.15, 0.9, 0.05, 0.8, 0.4, 0.6, '#BDB49E', 0.5),
    deco(P('sphere', 1.5, 0.05, -0.3, 0.7, 0.1, 0.6, '#D8D0BC')),
  ];
}

function quarryFaceParts(): Part[] {
  const out: Part[] = [
    P('box', 0, 0.9, -0.4, 6.0, 1.8, 1.4, '#8F8776'),
    P('box', 0.3, 2.2, -0.9, 5.0, 1.6, 1.2, '#9A927F'),
    P('box', 0.6, 3.2, -1.3, 3.8, 1.3, 1.0, '#847C6C'),
  ];
  // the vertical seams the wedges were driven along
  for (const x of [-1.8, -0.4, 1.1, 2.3]) out.push(deco(P('box', x, 1.0, 0.31, 0.07, 1.7, 0.04, '#5B554A')));
  for (const x of [-0.9, 0.9, 2.0]) out.push(deco(P('box', x, 2.25, -0.27, 0.07, 1.4, 0.04, '#5B554A')));
  // the blocks cut and left at its foot
  out.push(P('box', -1.4, 0.3, 1.2, 1.1, 0.6, 0.8, LIMESTONE, 0.3));
  out.push(P('box', 1.2, 0.25, 1.4, 0.9, 0.5, 0.7, '#A89F8A', -0.5));
  out.push(deco(P('sphere', 0.2, 0.08, 1.6, 1.4, 0.18, 1.0, '#9A927F')));
  return out;
}

function caveMouthParts(): Part[] {
  return [
    P('sphere', 0, 1.3, -0.4, 5.2, 3.2, 3.4, STONE, 0.2),
    P('sphere', -2.0, 0.7, 0.5, 1.8, 1.4, 1.6, STONE_DARK, 0.8),
    P('sphere', 2.0, 0.65, 0.55, 1.7, 1.3, 1.5, STONE_LIGHT, -0.6),
    P('box', 0, 2.25, 0.95, 2.3, 0.55, 1.0, STONE_DARK, 0, 0.04),
    P('box', -1.05, 1.0, 0.95, 0.5, 2.0, 0.9, STONE, 0.1),
    P('box', 1.05, 1.0, 0.95, 0.5, 2.0, 0.9, STONE_LIGHT, -0.1),
    deco(P('box', 0, 0.85, 1.05, 1.6, 1.7, 0.5, '#0B0907')),
    deco(P('sphere', 0.3, 2.8, -0.3, 2.0, 0.5, 1.6, MOSS)),
  ];
}

function dryingRackParts(): Part[] {
  const out: Part[] = [];
  for (const x of [-1.35, 1.35]) {
    out.push(seg('cyl', [x, 0, -0.38], [x, 1.75, 0], 0.08, WOOD_DARK));
    out.push(seg('cyl', [x, 0, 0.38], [x, 1.75, 0], 0.08, WOOD_DARK));
  }
  out.push(seg('cyl', [-1.5, 1.72, 0], [1.5, 1.72, 0], 0.07, WOOD));
  out.push(seg('cyl', [-1.3, 1.15, 0], [1.3, 1.15, 0], 0.05, WOOD));
  // split fish hung from the ridge, silver and smoke-brown
  for (let i = 0; i < 9; i++) {
    const x = -1.2 + i * 0.3;
    out.push(deco(P('box', x, 1.45, (i % 2 ? 0.04 : -0.04), 0.11, 0.48, 0.03, i % 3 ? '#9FB2BC' : '#8A6A48')));
  }
  return out;
}

function graveCairnParts(): Part[] {
  const out: Part[] = [];
  const stones = [STONE, STONE_LIGHT, STONE_DARK, '#928A78'];
  const layer = (n: number, r: number, y: number, s: number) => {
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + y * 3;
      out.push(P('sphere', Math.sin(a) * r, y, Math.cos(a) * r, s, s * 0.7, s * 0.9, stones[(i + Math.round(y * 10)) % 4], a));
    }
  };
  layer(8, 0.68, 0.14, 0.42);
  layer(5, 0.4, 0.36, 0.4);
  out.push(P('sphere', 0, 0.54, 0, 0.42, 0.3, 0.38, STONE_LIGHT, 0.4));
  return out;
}

function rustedArmsParts(): Part[] {
  return [
    // a spear standing where it fell, a shield and a helm beside it
    seg('cyl', [0.4, 0, 0.2], [0.3, 1.5, 0.15], 0.035, WOOD),
    deco(P('cone', 0.3, 1.6, 0.15, 0.08, 0.22, 0.08, RUST)),
    P('cyl', -0.2, 0.04, 0.1, 0.7, 0.05, 0.7, '#6A4A32', 0.3, 0.12),
    deco(P('sphere', -0.2, 0.1, 0.1, 0.18, 0.1, 0.18, RUST)),
    deco(P('box', 0.1, 0.03, -0.3, 0.06, 0.02, 0.9, RUST, 0.6)),
    deco(P('box', 0.0, 0.035, -0.05, 0.3, 0.02, 0.05, RUST, 0.6)),
    deco(P('sphere', -0.7, 0.12, -0.4, 0.3, 0.24, 0.3, '#5A3E2C')),
  ];
}

function fallenLogParts(): Part[] {
  return [
    seg('cyl', [-1.7, 0.27, 0], [1.7, 0.31, 0.08], 0.54, BARK_GREY),
    deco(seg('cyl', [-1.0, 0.28, 0.01], [0.2, 0.3, 0.04], 0.57, MOSS)),
    deco(seg('cyl', [1.7, 0.31, 0.08], [1.73, 0.31, 0.08], 0.52, END_GRAIN)),
    deco(seg('cyl', [0.4, 0.45, 0.05], [0.8, 0.95, 0.35], 0.1, GREY_WOOD)),
    deco(seg('cyl', [-0.9, 0.45, -0.05], [-1.2, 0.9, -0.4], 0.08, GREY_WOOD)),
  ];
}

function boulderParts(): Part[] {
  return [
    P('sphere', 0, 0.5, 0, 1.9, 1.15, 1.6, STONE, 0.6),
    P('sphere', 0.7, 0.3, 0.45, 1.0, 0.65, 0.9, STONE_DARK, 1.2),
    P('sphere', -0.65, 0.28, -0.4, 0.9, 0.55, 0.8, STONE_LIGHT, 2.1),
    deco(P('sphere', 0.1, 0.95, 0, 0.9, 0.2, 0.8, MOSS, 0.6)),
  ];
}

function stonesParts(): Part[] {
  const out: Part[] = [];
  const cols = [STONE, STONE_LIGHT, STONE_DARK];
  for (let i = 0; i < 6; i++) {
    const a = i * 2.2;
    const r = 0.1 + hash(i, 15) * 0.7;
    const s = 0.22 + hash(i, 16) * 0.26;
    out.push(deco(P('sphere', Math.cos(a) * r, s * 0.25, Math.sin(a) * r, s * 1.2, s * 0.6, s, cols[i % 3], a)));
  }
  return out;
}

// --- the boat ----------------------------------------------------------------

/**
 * A clinker rowing boat's hull, lofted from nine stations: a half-parabola
 * section that narrows to a point at the bow and a narrow transom at the
 * stern, the sheer rising toward both ends. An outer skin of weathered
 * planking and an inner one a hand's breadth inside it, wound the other way,
 * so the boat has an inside to be looked into from above.
 */
function rowingBoatGeo(): PropGeo[] {
  const positions: number[] = [];
  const colors: number[] = [];
  const indices: number[] = [];
  const L = 3.8;
  const stations = 9;
  const across = 7;
  const outer: number[][] = [];
  const inner: number[][] = [];
  const hullAt = (zi: number, u: number, skin: 0 | 1): V3 => {
    const t = zi / (stations - 1);
    const z = -L / 2 + t * L;
    const f = z / (L / 2); // -1 at the transom, +1 at the bow
    const w = f > 0 ? 0.68 * Math.pow(Math.max(0, 1 - f * f), 0.6) : 0.68 * (1 - 0.6 * f * f);
    const sheer = 0.55 + 0.2 * f * f;
    const inset = skin * 0.04;
    const x = u * Math.max(0.01, w - inset);
    const y = 0.05 + (sheer - inset) * u * u + skin * 0.04 + 0.05 * f * f;
    return [x, y, z];
  };
  const wood = [0.35, 0.29, 0.23];
  const inside = [0.24, 0.19, 0.14];
  for (const skin of [0, 1] as const) {
    const rows = skin === 0 ? outer : inner;
    for (let zi = 0; zi < stations; zi++) {
      const row: number[] = [];
      for (let j = 0; j < across; j++) {
        const u = (j / (across - 1)) * 2 - 1;
        const p = hullAt(zi, u, skin);
        // clinker: each strake a shade apart from the next
        const k = skin === 0 ? 0.88 + 0.12 * (j % 2) : 1;
        const base = skin === 0 ? wood : inside;
        positions.push(p[0], p[1], p[2]);
        colors.push(base[0] * k, base[1] * k, base[2] * k, 1);
        row.push(positions.length / 3 - 1);
      }
      rows.push(row);
    }
  }
  /** One triangle, wound front-facing toward `out` (from the hull's axis). */
  const tri = (a: number, b: number, c: number, out: V3) => {
    const ux = positions[b * 3] - positions[a * 3];
    const uy = positions[b * 3 + 1] - positions[a * 3 + 1];
    const uz = positions[b * 3 + 2] - positions[a * 3 + 2];
    const vx = positions[c * 3] - positions[a * 3];
    const vy = positions[c * 3 + 1] - positions[a * 3 + 1];
    const vz = positions[c * 3 + 2] - positions[a * 3 + 2];
    // Babylon's front face is CLOCKWISE: its cross product points AWAY from the viewer
    const nx = uy * vz - uz * vy;
    const ny = uz * vx - ux * vz;
    const nz = ux * vy - uy * vx;
    if (nx * out[0] + ny * out[1] + nz * out[2] <= 0) indices.push(a, b, c);
    else indices.push(a, c, b);
  };
  for (const [rows, sign] of [[outer, 1], [inner, -1]] as [number[][], number][]) {
    for (let zi = 0; zi + 1 < stations; zi++) {
      for (let j = 0; j + 1 < across; j++) {
        const a = rows[zi][j];
        const b = rows[zi][j + 1];
        const c = rows[zi + 1][j + 1];
        const d = rows[zi + 1][j];
        // outward from the hull's axis (x = 0, y = 0.4), by the quad's middle
        const mx = (positions[a * 3] + positions[c * 3]) / 2;
        const my = (positions[a * 3 + 1] + positions[c * 3 + 1]) / 2;
        const out: V3 = [mx * sign, (my - 0.45) * sign, 0];
        tri(a, b, c, out);
        tri(a, c, d, out);
      }
    }
  }
  // the transom: a flat board across the stern
  const stern = outer[0];
  const rim = stern[0];
  for (let j = 1; j + 1 < across; j++) tri(rim, stern[j], stern[j + 1], [0, 0, -1]);
  return [{ positions, colors, uvs: new Array<number>((positions.length / 3) * 2).fill(0), indices }];
}

function rowingBoatParts(): Part[] {
  return [
    P('box', 0, 0.42, -0.45, 1.0, 0.05, 0.26, '#7B6244'),
    P('box', 0, 0.46, 0.5, 0.82, 0.05, 0.26, '#7B6244'),
    // a pair of oars shipped across the thwarts
    deco(seg('cyl', [-0.7, 0.5, 0.15], [0.95, 0.4, -1.6], 0.045, WOOD)),
    deco(seg('cyl', [0.7, 0.5, 0.15], [-0.95, 0.4, -1.6], 0.045, WOOD)),
    deco(P('box', 0.99, 0.4, -1.72, 0.12, 0.03, 0.4, WOOD_DARK, 0.1)),
    deco(P('box', -0.99, 0.4, -1.72, 0.12, 0.03, 0.4, WOOD_DARK, -0.1)),
  ];
}

// --- winter ------------------------------------------------------------------

/**
 * The summer family -> its winter twin (the kit's PropKit.setWinter draws the
 * twin in place of the summer one). The nature family that had twins (broadleaf,
 * bush, berry bush, conifer) is the outdoor renderer's now, so none is left;
 * the record stays because the kit reads it.
 */
export const WILD_WINTER: Record<string, string> = {};

/** The snow cover above which the wild is dressed for winter. */
export const WINTER_COVER = 0.4;

// --- the landmark rooms' own pieces -------------------------------------------

const WOOD_LIGHT = '#8A6A48';
const HEMP = '#B49A66';
const HEMP_DARK = '#8E7848';
const NET_GREEN = '#46564A';
const NET_DARK = '#34402F';
const CORK = '#C7A56E';
const TAN = '#B98B58';
const TAN_DARK = '#7C5A34';
const HAZEL = '#B59A5E';
const HAZEL_DARK = '#8C7240';
const BONE = '#E6DFCB';
const BRONZE = '#A9772C';
const BRONZE_DARK = '#6F4C1E';
const POLISH = '#DDB866';
const TURF = '#5C5638';
const TURF_GRASS = '#74853C';
const SOOT = '#14110E';

/** Diamond-mesh strands over a w x h rectangle (x about 0, y from y0): two
 *  sets of 45-degree lines clipped to it, laid a shade apart in depth. */
function netStrands(w: number, h: number, y0: number, pitch: number): Part[] {
  const out: Part[] = [];
  const hw = w / 2;
  let n = 0;
  // y = x + c and y = -x + c, in the net's own frame (y measured from its foot)
  for (let c = -hw; c <= h + hw; c += pitch) {
    for (const sign of [1, -1] as const) {
      const lo = sign === 1 ? Math.max(-hw, -c) : Math.max(-hw, c - h);
      const hi = sign === 1 ? Math.min(hw, h - c) : Math.min(hw, c);
      if (hi - lo < 0.05) continue;
      const z = sign === 1 ? 0.012 : -0.012;
      const a: V3 = [lo, y0 + (sign === 1 ? lo + c : c - lo), z];
      const b: V3 = [hi, y0 + (sign === 1 ? hi + c : c - hi), z];
      out.push(seg('box', a, b, 0.022, n++ % 3 ? NET_GREEN : NET_DARK));
    }
  }
  return out;
}

/** A net hung from a headrope by its cork floats: ~1.8 m wide, 1.4 m tall, hung on a wall (back at z = -0.08). */
function fishingNetParts(): Part[] {
  const w = 1.8;
  const h = 1.4;
  const top = 2.05;
  const out: Part[] = [
    // the headrope, the foot rope and the two selvedge ropes
    P('cyl', 0, top, 0, 0.04, w + 0.06, 0.04, HEMP, 0, Math.PI / 2),
    P('cyl', 0, top - h, 0, 0.035, w, 0.035, HEMP_DARK, 0, Math.PI / 2),
    P('cyl', -w / 2, top - h / 2, 0, 0.03, h, 0.03, HEMP_DARK),
    P('cyl', w / 2, top - h / 2, 0, 0.03, h, 0.03, HEMP_DARK),
    ...netStrands(w, h, top - h, 0.2),
  ];
  // the cork floats strung along the headrope
  for (let i = 0; i < 8; i++) {
    out.push(P('sphere', -0.78 + i * 0.223, top - 0.07, 0.02, 0.11, 0.1, 0.09, i % 2 ? CORK : '#B8935A'));
  }
  // a wooden peg through the headrope at each end
  for (const x of [-0.88, 0.88]) out.push(deco(P('cyl', x, top + 0.02, -0.04, 0.05, 0.12, 0.05, WOOD_DARK)));
  return out;
}

/** An animal skin laced into a square frame, 1.2 x 1.4 x ~0.1, standing on a wall (back at z = -0.08). */
function stretchedHideParts(): Part[] {
  const out: Part[] = [
    // the frame: two uprights and two rails, proud of the skin
    P('box', -0.6, 0.74, 0.0, 0.07, 1.4, 0.08, WOOD),
    P('box', 0.6, 0.74, 0.0, 0.07, 1.4, 0.08, WOOD),
    P('box', 0, 1.41, 0.0, 1.2, 0.07, 0.08, WOOD),
    P('box', 0, 0.07, 0.0, 1.2, 0.07, 0.08, WOOD),
    // the skin: a darker rim first, the lighter tanned field a little smaller on it
    P('box', 0, 0.74, -0.012, 1.1, 1.28, 0.02, TAN_DARK),
    P('box', 0, 0.74, 0.006, 0.98, 1.16, 0.02, TAN),
    // the darker patch of the spine side, and a paler one of belly (flat boxes: a
    // flattened sphere reads as a dish on the skin)
    deco(P('box', -0.22, 1.0, 0.017, 0.4, 0.5, 0.008, '#A57945', 0.2)),
    deco(P('box', 0.2, 0.42, 0.017, 0.46, 0.36, 0.008, '#C99D6C', -0.3)),
  ];
  // the lacing: a lashing round the frame every hand's breadth
  for (let i = 0; i < 8; i++) {
    const y = 0.2 + i * 0.16;
    out.push(deco(P('box', -0.57, y, 0.03, 0.06, 0.03, 0.03, HEMP_DARK)));
    out.push(deco(P('box', 0.57, y, 0.03, 0.06, 0.03, 0.03, HEMP_DARK)));
  }
  for (let i = 0; i < 6; i++) {
    const x = -0.45 + i * 0.18;
    out.push(deco(P('box', x, 1.38, 0.03, 0.03, 0.06, 0.03, HEMP_DARK)));
    out.push(deco(P('box', x, 0.1, 0.03, 0.03, 0.06, 0.03, HEMP_DARK)));
  }
  return out;
}

/** A pair of antlers and the skull plate on a dark board, ~0.8 across x 0.5 tall, wall-hung (back at z = -0.1). */
function antlerTrophyParts(): Part[] {
  const out: Part[] = [
    // the shield-board
    P('box', 0, 1.82, -0.075, 0.34, 0.26, 0.04, WOOD_DARK),
    P('box', 0, 1.7, -0.075, 0.22, 0.1, 0.04, WOOD_DARK),
    // the skull plate and its muzzle
    P('sphere', 0, 1.86, -0.02, 0.2, 0.16, 0.1, BONE),
    P('cone', 0, 1.74, -0.02, 0.1, 0.16, 0.07, BONE, 0, Math.PI),
  ];
  for (const sd of [-1, 1]) {
    const beam: V3[] = [
      [0.06 * sd, 1.9, 0.0],
      [0.2 * sd, 1.97, 0.03],
      [0.31 * sd, 2.1, 0.04],
      [0.38 * sd, 2.24, 0.04],
    ];
    for (let i = 0; i + 1 < beam.length; i++) out.push(seg('cyl', beam[i], beam[i + 1], 0.05 - i * 0.01, BONE));
    // the tines: brow, bez, trez, and the crown's tip
    out.push(seg('cyl', [0.1 * sd, 1.92, 0.01], [0.13 * sd, 2.0, 0.1], 0.03, BONE));
    out.push(seg('cyl', [0.2 * sd, 1.97, 0.03], [0.2 * sd, 2.17, 0.05], 0.03, BONE));
    out.push(seg('cyl', [0.31 * sd, 2.1, 0.04], [0.27 * sd, 2.3, 0.05], 0.025, BONE));
    out.push(seg('cyl', [0.38 * sd, 2.24, 0.04], [0.44 * sd, 2.34, 0.05], 0.025, BONE));
  }
  return out;
}

/** A woven hazel hurdle on edge as a fence section: 2.2 long, 1.0 high, ~0.1 thick (z about 0). */
function hurdlePenParts(): Part[] {
  const out: Part[] = [];
  // the upright stakes the withies are woven round
  for (let i = 0; i < 7; i++) out.push(P('cyl', -1.05 + i * 0.35, 0.53, 0, 0.055, 1.06, 0.055, '#7A5E3A'));
  // the woven courses: each band comes forward of the stakes, then goes behind them
  for (let c = 0; c < 11; c++) {
    const y = 0.07 + c * 0.088;
    for (let s = 0; s < 6; s++) {
      const front = (c + s) % 2 === 0;
      out.push(P('box', -0.875 + s * 0.35, y, front ? 0.035 : -0.035, 0.37, 0.078, 0.035, (c * 3 + s * 5) % 7 < 2 ? HAZEL_DARK : HAZEL));
    }
  }
  return out;
}

/** A flat coil of thick rope on the floor: ~0.8 across, 0.3 high. */
function ropeCoilParts(): Part[] {
  const out: Part[] = [];
  const layers: [number, number[]][] = [
    [0.045, [0.78, 0.62, 0.46]],
    [0.115, [0.7, 0.54, 0.38]],
    [0.185, [0.62, 0.46]],
    [0.255, [0.54, 0.38]],
  ];
  let n = 0;
  for (const [y, ds] of layers) for (const d of ds) out.push(P('ring', 0, y, 0, d, d * 0.75, d, n++ % 2 ? HEMP_DARK : HEMP));
  // the running end, laid out across the boards
  out.push(deco(seg('cyl', [0.34, 0.04, 0.12], [0.62, 0.035, 0.4], 0.06, HEMP)));
  return out;
}

/** A mine timber: a rough upright 0.25 across x 2.1 tall, wedged under a capping board. */
function pitPropParts(): Part[] {
  return [
    P('box', 0, 0.03, 0, 0.42, 0.06, 0.42, WOOD_DARK),
    // the trunk, adzed rough: two overlapping cylinders a shade apart
    P('cyl', 0, 1.03, 0, 0.25, 2.0, 0.25, '#6B5035'),
    P('cyl', 0.02, 1.0, -0.015, 0.2, 1.96, 0.2, '#5C432C'),
    // the capping board across the head, and the wedges that drive it tight
    P('box', 0, 2.05, 0, 0.7, 0.1, 0.3, WOOD_DARK),
    deco(P('box', 0.13, 1.97, 0.1, 0.1, 0.06, 0.06, WOOD_LIGHT)),
    deco(P('box', -0.13, 1.97, -0.1, 0.1, 0.06, 0.06, WOOD_LIGHT)),
    // the bands the axe left
    deco(P('cyl', 0, 1.4, 0, 0.27, 0.05, 0.27, '#4A3724')),
    deco(P('cyl', 0, 0.55, 0, 0.27, 0.05, 0.27, '#4A3724')),
  ];
}

/** A charcoal clamp: a turf-covered dome of stacked logs, 3.4 across x 1.7 high, a vent in the crown, air holes at its foot. */
function charcoalKilnParts(): Part[] {
  const out: Part[] = [
    P('sphere', 0, 0, 0, 3.4, 3.4, 3.4, TURF),
    // the sods laid over it, greener where the grass is taking
    deco(P('sphere', -0.7, 0.86, 0.5, 1.5, 0.8, 1.3, TURF_GRASS, 0.4)),
    deco(P('sphere', 0.8, 0.62, -0.6, 1.3, 0.7, 1.2, '#5A5236', 1.1)),
    deco(P('sphere', 0.5, 0.5, 1.05, 1.1, 0.6, 0.9, TURF_GRASS, 2.0)),
    deco(P('sphere', -0.9, 0.4, -0.8, 1.0, 0.5, 0.9, '#3F3A2A', 2.6)),
    // the vent in the crown: a collar of earth round a black throat
    P('ring', 0, 1.62, 0, 0.62, 0.9, 0.62, '#3A3425'),
    P('cyl', 0, 1.66, 0, 0.34, 0.1, 0.34, SOOT),
  ];
  // the air holes round the foot
  for (let i = 0; i < 7; i++) {
    const a = i * 0.9 + 0.3;
    out.push(P('box', Math.sin(a) * 1.6, 0.13, Math.cos(a) * 1.6, 0.26, 0.17, 0.18, SOOT, Math.atan2(Math.cos(a), -Math.sin(a))));
  }
  // the stakes that hold the turf at the foot
  for (let i = 0; i < 5; i++) {
    const a = 0.4 + i * 1.26;
    out.push(deco(P('cyl', Math.sin(a) * 1.78, 0.2, Math.cos(a) * 1.78, 0.06, 0.4, 0.06, WOOD_DARK)));
  }
  return out;
}

// THE IRON BOG'S WORKS (2026-11-15; db/landmark_plans exterior_of "Iron Bog"). Bog ore (limonite) is a
// rust-brown lumpy stone; the clay of a bloomery bakes from ochre to brick red and soots black at the top.
const ORE = '#6E4632';
const ORE_DARK = '#4C3022';
const ORE_LIGHT = '#8A5E3C';
const CLAY = '#94704E';
const CLAY_BAKED = '#7E4E36';
const BOG_WATER = '#26302B';
const BOG_MUD = '#4A3A28';
const IRON_DARK = '#3A3A40';

/** A bloomery: a squat clay shaft, 1.3 across at the foot tapering to 0.6 at its throat 1.8 up, the clay
 *  baked brick-red low and sooted black at the top, its tapping arch on +Z glowing, a slag cake at its mouth,
 *  and a pair of leather bellows on a trestle on -X blowing through a clay pipe. */
function bloomeryParts(): Part[] {
  const out: Part[] = [P('cyl', 0, 0.08, 0, 1.55, 0.16, 1.45, STONE_DARK)];
  // the shaft: eight thin slices, each a little narrower, the clay darkening upward
  // (thick slices overlapping, and the colour changing only every few, so it reads as one daubed shaft, not rings)
  const cols = [CLAY_BAKED, CLAY_BAKED, CLAY_BAKED, CLAY, CLAY, CLAY, '#5E4434', '#3A2C24'];
  for (let i = 0; i < 8; i++) {
    const d = 1.3 - i * 0.09;
    out.push(P('cyl', 0, 0.3 + i * 0.19, 0, d, 0.34, d * 0.96, cols[i]));
  }
  out.push(
    P('ring', 0, 1.78, 0, 0.6, 0.5, 0.6, '#2A201A'),
    P('cyl', 0, 1.77, 0, 0.42, 0.04, 0.42, SOOT),
    // the tapping arch at the foot, the fire showing in it, the slag run out before it
    P('box', 0, 0.38, 0.6, 0.44, 0.44, 0.14, SOOT),
    deco(P('box', 0, 0.32, 0.67, 0.3, 0.24, 0.04, '#E0782C')),
    deco(P('sphere', 0.05, 0.06, 1.0, 0.6, 0.14, 0.5, '#3B3532')),
    deco(P('sphere', -0.25, 0.05, 1.25, 0.32, 0.1, 0.28, '#4A403A')),
    // the tuyere: a clay pipe from the bellows into the shaft's side
    seg('cyl', [-1.05, 0.52, 0], [-0.55, 0.42, 0], 0.13, CLAY_BAKED),
    // the bellows: two leather bags on a low trestle, their boards and a handle on top
    P('box', -1.4, 0.25, 0, 0.55, 0.5, 0.95, WOOD_DARK),
    P('sphere', -1.4, 0.62, -0.23, 0.5, 0.28, 0.44, TAN_DARK),
    P('sphere', -1.4, 0.62, 0.23, 0.5, 0.22, 0.44, TAN),
    deco(P('box', -1.4, 0.78, -0.23, 0.44, 0.04, 0.4, WOOD)),
    deco(P('box', -1.4, 0.75, 0.23, 0.44, 0.04, 0.4, WOOD)),
    seg('cyl', [-1.62, 0.8, -0.23], [-2.0, 1.05, -0.23], 0.05, WOOD_LIGHT),
  );
  // lumps of clay daubed on to patch the shaft
  for (let i = 0; i < 6; i++) {
    const a = i * 1.1 + 0.5;
    const y = 0.4 + hash(i, 3) * 1.1;
    const r = (1.3 - (y - 0.26) * 0.45) * 0.5;
    out.push(deco(P('sphere', Math.sin(a) * r, y, Math.cos(a) * r, 0.24, 0.18, 0.2, i % 2 ? CLAY : '#7A5038')));
  }
  return out;
}

/** Bog ore heaped to weather: a low rust-brown heap 1.6 across, lumps tumbled about its foot. */
function oreHeapParts(): Part[] {
  const out: Part[] = [
    P('sphere', 0, 0, 0, 1.7, 0.72, 1.45, ORE),
    deco(P('sphere', 0.3, 0.22, 0.2, 0.8, 0.4, 0.7, ORE_LIGHT)),
    deco(P('sphere', -0.35, 0.18, -0.25, 0.7, 0.36, 0.6, ORE_DARK)),
  ];
  for (let i = 0; i < 9; i++) {
    const a = i * 0.71 + hash(i, 5);
    const d = 0.7 + hash(i, 6) * 0.35;
    const s = 0.08 + hash(i, 7) * 0.09;
    out.push(deco(P('sphere', Math.sin(a) * d, s * 0.3, Math.cos(a) * d * 0.9, s, s * 0.8, s, [ORE, ORE_DARK, ORE_LIGHT][i % 3])));
  }
  return out;
}

/** A pit dug for the ore in the bog margin: dark water in a ragged hole 2 across, the dug spoil heaped on +X
 *  (peat over rusty mud), a spade left standing in it. Walked round, not into. */
function bogPitParts(): Part[] {
  const out: Part[] = [
    // a wide apron of trodden black mud, the pit's dug edge, the water in it
    P('cyl', 0.3, 0.015, 0, 4.4, 0.03, 3.6, '#3A2E22'),
    P('cyl', 0, 0.03, 0, 3.2, 0.04, 2.6, BOG_MUD),
    P('cyl', -0.1, 0.05, 0.05, 2.7, 0.03, 2.1, BOG_WATER),
    deco(P('cyl', 0.45, 0.07, -0.35, 0.9, 0.02, 0.6, '#6A4A26')),   // the rust scum the ore leaves on the water
    deco(P('cyl', -0.6, 0.07, 0.4, 0.5, 0.02, 0.35, '#5C3E22')),
    P('sphere', 2.0, 0.05, 0.1, 1.7, 0.75, 2.3, '#3E3022'),
    deco(P('sphere', 1.8, 0.24, -0.4, 0.9, 0.42, 0.9, ORE_DARK)),
    deco(P('sphere', 2.2, 0.22, 0.6, 0.8, 0.36, 0.8, '#3A2C20')),
    deco(P('sphere', 1.6, 0.18, 0.75, 0.5, 0.26, 0.5, ORE)),
    // the spade: a long ash handle, its iron-shod wooden blade in the spoil
    seg('cyl', [1.9, 0.34, 0.3], [2.08, 1.4, 0.5], 0.05, WOOD_LIGHT),
    deco(P('box', 1.89, 0.3, 0.29, 0.22, 0.28, 0.04, IRON_DARK)),
  ];
  // reed and rush round the far edge, taller than the meadow's
  for (let i = 0; i < 9; i++) {
    const a = Math.PI * 0.55 + i * 0.26;
    out.push(deco(P('cone', Math.cos(a) * 1.5, 0.42, Math.sin(a) * 1.25, 0.14, 0.84 + hash(i, 9) * 0.5, 0.14, i % 3 ? '#6E7A3A' : '#8A7E46')));
  }
  return out;
}

/** A length of plank walk over wet ground: four split boards 4.4 long along Z, a hand's gap between, on
 *  three sleepers that stand out past the boards either side. */
function plankWalkParts(): Part[] {
  const out: Part[] = [];
  for (const z of [-1.8, 0, 1.8]) out.push(seg('cyl', [-0.85, 0.07, z], [0.85, 0.07, z + 0.06], 0.18, BARK));
  for (let i = 0; i < 4; i++) {
    const x = (i - 1.5) * 0.3;
    out.push(P('box', x, 0.19, (hash(i, 11) - 0.5) * 0.25, 0.26, 0.06, 4.4, [WEATHERED, '#4E4032', '#5E4E3C', '#463A2E'][i], (hash(i, 12) - 0.5) * 0.04));
  }
  return out;
}

/**
 * THE LIGHTHOUSE'S GREAT LAMP: a bronze lantern ~0.9 across on a stone
 * pedestal, its flame (the spec's light, a big one) standing between a
 * polished dish below and a polished hood above, in a cage of bronze
 * mullions. Open between the mullions: the flame is a billboard the flame
 * field draws, and an opaque pane would hide it.
 */
function greatLampParts(): Part[] {
  const out: Part[] = [
    // the pedestal
    P('box', 0, 0.07, 0, 0.9, 0.14, 0.9, STONE_DARK),
    P('cyl', 0, 0.5, 0, 0.66, 0.72, 0.66, STONE),
    P('cyl', 0, 0.9, 0, 0.8, 0.1, 0.8, '#B3AA94'),
    // the lantern's foot and the polished dish the flame stands in
    P('cyl', 0, 0.98, 0, 0.9, 0.06, 0.9, BRONZE_DARK),
    P('bowl', 0, 1.03, 0, 0.66, 0.06, 0.66, POLISH),
    P('cyl', 0, 1.06, 0, 0.12, 0.04, 0.12, BRONZE),
    // the cage: two glazing bars and the rim between the mullions
    P('cyl', 0, 1.2, 0, 0.8, 0.025, 0.8, BRONZE),
    P('cyl', 0, 1.42, 0, 0.8, 0.025, 0.8, BRONZE),
    P('cyl', 0, 1.62, 0, 0.9, 0.06, 0.9, BRONZE_DARK),
    // the hood above the flame, then the roof, the vent and the finial
    P('cone', 0, 1.52, 0, 0.62, 0.18, 0.62, POLISH, 0, Math.PI),
    P('cone', 0, 1.76, 0, 1.0, 0.26, 1.0, BRONZE),
    P('cyl', 0, 1.96, 0, 0.16, 0.14, 0.16, BRONZE_DARK),
    P('sphere', 0, 2.06, 0, 0.14, 0.12, 0.14, BRONZE),
  ];
  // eight mullions between the two rings
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2;
    out.push(P('cyl', Math.sin(a) * 0.38, 1.33, Math.cos(a) * 0.38, 0.045, 0.62, 0.045, BRONZE));
  }
  return out;
}

// --- the table ---------------------------------------------------------------

/** `foot`: where a piece blocks the walk, when that is not its bounding box;
 *  null = it blocks nothing. `sight`: the box the cutaway's eye ray tests. */
type WildSpec = PropSpec;

export const WILD_SPECS: Record<string, WildSpec> = {
  deadtree: {
    parts: [P('cyl', 0, 1.7, 0, 0.5, 3.4, 0.5, GREY_WOOD), ...deadTreeParts()],
    foot: { hw: 0.28, hl: 0.28 },
    sight: { hw: 1.2, hl: 1.2 },
  },
  boulder: { parts: boulderParts() },
  stones: { parts: stonesParts(), foot: null },
  fallenlog: { parts: fallenLogParts(), foot: { hw: 1.7, hl: 0.3 } },

  sheepfold: { parts: sheepfoldParts(), foot: null },
  burialmound: { parts: burialMoundParts(), foot: { hw: 2.6, hl: 2.3 } },
  standingstone: { parts: standingStoneParts(), foot: { hw: 0.45, hl: 0.32 } },
  ruinedwall: { parts: ruinedWallParts(), foot: { hw: 2.7, hl: 0.5 } },
  towerstump: { parts: towerStumpParts(), foot: null },
  wreckribs: { parts: wreckRibParts(), foot: { hw: 0.4, hl: 3.3 } },

  saltpan: { parts: saltPanParts(), foot: null },
  peatstack: { parts: peatStackParts(), foot: { hw: 1.45, hl: 0.4 } },
  woodpile: {
    parts: [],
    geo: () => [shaped(woodpileData(), 3.2, 1.5, 1.3, 0)],
    foot: { hw: 1.6, hl: 0.65 },
  },
  sawpit: { parts: sawpitParts(), foot: { hw: 0.9, hl: 1.9 } },
  logstack: { parts: logStackParts(), foot: { hw: 1.9, hl: 0.85 } },
  stoneblock: { parts: stoneBlockParts() },
  quarryface: { parts: quarryFaceParts(), foot: { hw: 3.0, hl: 1.3, cz: -0.3 } },

  cavemouth: { parts: caveMouthParts(), foot: { hw: 3.0, hl: 1.9, cz: -0.2 } },
  dryingrack: { parts: dryingRackParts(), foot: { hw: 1.5, hl: 0.45 } },
  rowingboat: { parts: rowingBoatParts(), geo: rowingBoatGeo, foot: { hw: 0.7, hl: 1.9 } },
  gravecairn: { parts: graveCairnParts() },
  rustedarms: { parts: rustedArmsParts(), foot: null },

  // The purpose-built landmarks' own pieces (db/landmark_plans.py NEW_ASSET_NAMES).
  // The first three hang on a wall: their depth is the server's half-depth
  // (DEPTH), so each is modelled about z = 0 within it, facing +Z, as the
  // tapestry is. A rope coil is stepped over, so it blocks nothing.
  fishingnet: { parts: fishingNetParts(), foot: null },
  stretchedhide: { parts: stretchedHideParts() },
  antlertrophy: { parts: antlerTrophyParts(), foot: null },
  hurdlepen: { parts: hurdlePenParts(), foot: { hw: 1.1, hl: 0.12 } },
  ropecoil: { parts: ropeCoilParts(), foot: null },
  pitprop: { parts: pitPropParts(), foot: { hw: 0.2, hl: 0.2 } },
  charcoalkiln: { parts: charcoalKilnParts(), foot: { hw: 1.7, hl: 1.7 } },
  // the Iron Bog's works: the bloomery's fire is a small real light; a pit is walked round, the walk walked on
  bloomery: { parts: bloomeryParts(), lights: [{ x: 0, y: 0.38, z: 0.62, kind: 'brazier', s: 0.45 }], foot: { hw: 1.0, hl: 0.75, cx: -0.3 } },
  oreheap: { parts: oreHeapParts(), foot: { hw: 0.75, hl: 0.65 } },
  bogpit: { parts: bogPitParts(), foot: { hw: 1.6, hl: 1.3 } },
  plankwalk: { parts: plankWalkParts(), foot: null },
  // A LIGHT, not a hanging fitting: it stands on its pedestal where the plan
  // put it (no `wallMount`), and burns as the lamp the lighting model weighs
  // it as — but a beacon's worth of one (`s` scales the flame, its pool and
  // its real light by the root of it).
  greatlamp: {
    parts: greatLampParts(),
    lights: [{ x: 0, y: 1.08, z: 0, kind: 'lamp', s: 3.2 }],
    foot: { hw: 0.45, hl: 0.45 },
  },
};

/**
 * AssetPoint name -> spec key, for `specKeyFor`. Each row is as narrow as its
 * name: the generic rows further down the table would otherwise eat a
 * "Drying Rack" (rack), a "Stone Block" or a "Standing Stone"; and the other
 * way round — nothing here may swallow a name the castle and the inns already
 * use ("Weapon Rack", "Log Bench", "Altar Stone", a wheelbarrow).
 */
export const WILD_NAME_MAP: [RegExp, string][] = [
  // The landmark rooms' own pieces. Each is as narrow as its name: the generic
  // rows further down eat them otherwise (/lamp/ would make the Great Lamp the
  // hanging lamp, /charcoal/ the Charcoal Kiln a crate) — and "Charcoal Bin"
  // stays the crate.
  [/fishing net/i, 'fishingnet'],
  [/stretched hide/i, 'stretchedhide'],
  [/antler trophy/i, 'antlertrophy'],
  [/hurdle pen/i, 'hurdlepen'],
  [/rope coil/i, 'ropecoil'],
  [/pit prop/i, 'pitprop'],
  [/charcoal kiln/i, 'charcoalkiln'],
  [/bloomery/i, 'bloomery'],
  [/ore heap/i, 'oreheap'],
  [/bog pit/i, 'bogpit'],
  [/plank walk/i, 'plankwalk'],
  [/great lamp/i, 'greatlamp'],
  [/dead tree/i, 'deadtree'],
  [/\bboulder\b/i, 'boulder'],
  [/(?<!standing )\bstones\b/i, 'stones'],
  [/tower stump/i, 'towerstump'],
  [/fallen log/i, 'fallenlog'],
  [/sheepfold/i, 'sheepfold'],
  [/burial mound/i, 'burialmound'],
  [/standing stone/i, 'standingstone'],
  [/ruined wall/i, 'ruinedwall'],
  [/wreck ribs/i, 'wreckribs'],
  [/salt pan/i, 'saltpan'],
  [/peat stack/i, 'peatstack'],
  [/\bwood ?pile\b/i, 'woodpile'],
  [/sawpit/i, 'sawpit'],
  [/log stack/i, 'logstack'],
  [/stone block/i, 'stoneblock'],
  [/quarry face/i, 'quarryface'],
  [/cave mouth/i, 'cavemouth'],
  [/drying rack/i, 'dryingrack'],
  [/rowing boat/i, 'rowingboat'],
  [/grave cairn/i, 'gravecairn'],
  [/rusted arms/i, 'rustedarms'],
];
