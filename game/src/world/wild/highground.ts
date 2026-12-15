import type { Mesh, Scene, StandardMaterial } from '@babylonjs/core';
import { Mesh as BMesh, Matrix, Quaternion, Vector3, VertexData } from '@babylonjs/core';
import { createRock } from '../../render/triplanarRock';
import type { WildLayout, WildPath, WildRock, XZ } from './layout';
import { hash2, rngOf, smooth01 } from './layout';
import type { SetPieceKit, SetPieceObstacle, V3 } from './setpiece/kit';
import { groupBase, norm, rectAlong, vary, wind } from './setpiece/kit';
import { type WayLine, wayClearance, waysOf } from './ways';

/**
 * THE HIGH GROUND'S PIECES (S2) — what the open country's mountains, mines
 * and crags carry that is neither a building nor a rock of the layout's:
 *
 *   SPOIL      a mine's waste heap (rocks of kind `spoil`): a low cone of
 *              broken grey-brown rock with a flat top where the barrows tip,
 *              its flanks scattered with the bigger lumps that rolled, and
 *              the barrow's plank track run up it from the side toward the
 *              mine;
 *   THE QUARRY the stepped face is the server's heightmap and the ground
 *              shader dresses its risers (groundMaterial wgQuarry); here the
 *              sheerlegs stand at its top edge (two timber legs lashed at the
 *              head, leaning out over the face, a back-stay to a stake, the
 *              tackle and rope hanging), and rubble lies on the benches;
 *   THE EYRIE  on a Griffon's Peak's crag top (layout.site.peak): a great
 *              nest of woven branches, its bowl lined, bones and a few big
 *              feathers about it (the white streaks below are the shader's);
 *   THE COVE PATH  a Smuggler's Cove's switchback down the cliff (a path
 *              `to: "cove"`): log steps where it is steep, and a rope rail on
 *              posts along its outer edge, so the ledge reads as a path a man
 *              goes down, never a smear on the rock.
 *
 * All on the set-piece kit (one draw per kind of thing) and one rock source
 * (the place's own stone), so they take the sun's shadow, the cloud shade and
 * the lying snow like everything else in the place.
 */

export interface HighGround {
  meshes: Mesh[];
  casters: Mesh[];
  obstacles: SetPieceObstacle[];
  dispose(): void;
}

const TIMBER: readonly [number, number, number] = [0.4, 0.33, 0.25];
const ROPE: readonly [number, number, number] = [0.52, 0.45, 0.33];

export function buildHighGround(scene: Scene, kit: SetPieceKit, L: WildLayout, groundAt: (x: number, z: number) => number, rockMat: StandardMaterial): HighGround | null {
  const spoils = L.rocks.filter((r) => r.kind === 'spoil');
  const face = L.site?.face ?? null;
  const peak = L.site?.peak ?? null;
  const cove = L.paths.filter((p) => p.to === 'cove' && p.pts.length >= 2);
  if (!spoils.length && !face && !peak && !cove.length) return null;
  const stones = createRock(scene, 'wild:hg:stones', 'boulder', 17);
  stones.material = rockMat;
  stones.isPickable = false;
  stones.receiveShadows = true;
  const mats: number[] = [];
  const stone = (x: number, y: number, z: number, s: number, r: () => number) => {
    const ta = r() * Math.PI * 2;
    const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.7).multiply(Quaternion.RotationAxis(Vector3.Up(), r() * Math.PI * 2));
    Matrix.Compose(new Vector3(s * (1 + r() * 0.5), s * (0.55 + r() * 0.4), s), q, new Vector3(x, y - s * 0.25, z)).copyToArray(mats, mats.length);
  };
  const obstacles: SetPieceObstacle[] = [];
  const mine = L.landmark ? (L.landmark.massing.find((m) => m.shape === 'adit' || m.shape === 'headframe') ?? null) : null;
  let k = 0;
  for (const sp of spoils) layHeap(kit, sp, mine ? [mine.x, mine.z] : (L.landmark?.door ?? L.center), groundAt, stone, 9100 + k++ * 37);
  if (face) layQuarry(kit, L, groundAt, stone, obstacles);
  if (peak) layEyrie(kit, peak.x, peak.z, Math.max(1.6, (peak.eyrie_r || 2.5) * 1.15), groundAt, 9401);
  for (const p of cove) layCovePath(kit, p, groundAt, 9501 + k++, waysOf(L, p.pts));
  const banks: Mesh[] = [];
  for (const p of cove) {
    const b = buildCoveBanks(scene, p, groundAt);
    if (b) {
      b.material = rockMat;
      banks.push(b);
    }
  }
  kit.commit();
  if (mats.length) {
    stones.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16, true);
    stones.thinInstanceRefreshBoundingInfo(false);
  } else stones.setEnabled(false);
  console.info(`[wild] the high ground's pieces: ${spoils.length} spoil heaps${face ? ', a quarry' : ''}${peak ? ', an eyrie' : ''}${cove.length ? ', the cove path' : ''}; ${mats.length / 16} stones`);
  const own = [...(mats.length ? [stones] : []), ...banks];
  return {
    meshes: own,
    casters: own,
    obstacles,
    dispose() {
      stones.dispose();
      for (const b of banks) b.dispose();
    },
  };
}

// ---------------------------------------------------------------------------
// the spoil heap
// ---------------------------------------------------------------------------

function layHeap(kit: SetPieceKit, sp: WildRock, toward: XZ, groundAt: (x: number, z: number) => number, stone: (x: number, y: number, z: number, s: number, r: () => number) => void, seed: number): void {
  const r = rngOf(seed);
  const R = Math.max(2.5, sp.r);
  const H = Math.max(0.8, Math.min(sp.h, R * 0.7));
  const top = R * 0.42;
  const g = kit.group('spoil');
  // the profile: flat top, a tipped flank at the rock's angle of rest, a toe
  const height = (rho: number, a: number): number => {
    const wob = 1 + (hash2(Math.round(a * 4), 3, seed) - 0.5) * 0.14;
    const rr = rho / wob;
    if (rr <= top) return H * (1 - 0.04 * (rr / top));
    const t = Math.min(1, (rr - top) / (R - top));
    return H * 0.96 * (1 - smooth01(0, 1, t)) * (1 - 0.15 * t);
  };
  const NA = 36;
  const NR = 9;
  const b0 = groupBase(g);
  for (let i = 0; i <= NR; i++) {
    const rho = (R * 1.08 * i) / NR;
    for (let j = 0; j < NA; j++) {
      const a = (j / NA) * Math.PI * 2;
      const x = sp.x + Math.cos(a) * rho;
      const z = sp.z + Math.sin(a) * rho;
      const y = groundAt(x, z) + (i === NR ? -0.08 : height(rho, a)) + (i > 0 && i < NR ? (hash2(i, j, seed + 3) - 0.5) * 0.12 : 0);
      g.pos.push(x, y, z);
      // grey-brown broken rock: fresher and greyer on the flank where the last loads ran down
      const c = vary([0.47, 0.43, 0.38], hash2(i, j, seed + 5), 0.16);
      g.col.push(c[0], c[1], c[2], 1);
    }
  }
  for (let i = 0; i < NR; i++) {
    for (let j = 0; j < NA; j++) {
      const a = b0 + i * NA + j;
      const b = b0 + i * NA + ((j + 1) % NA);
      const c = a + NA;
      const d = b + NA;
      wind(g.pos, g.idx, a, c, d, [0, 1, 0]);
      wind(g.pos, g.idx, a, d, b, [0, 1, 0]);
    }
  }
  // the lumps that rolled to the foot, and a scatter over the flanks
  for (let i = 0; i < 26; i++) {
    const a = r() * Math.PI * 2;
    const rho = R * (0.5 + 0.6 * Math.sqrt(r()));
    const x = sp.x + Math.cos(a) * rho;
    const z = sp.z + Math.sin(a) * rho;
    stone(x, groundAt(x, z) + height(rho, a), z, 0.12 + r() * r() * (rho > R * 0.9 ? 0.5 : 0.25), r);
  }
  // the barrow track: planks up the flank from the side toward the mine, onto the top
  const dx = toward[0] - sp.x;
  const dz = toward[1] - sp.z;
  const l = Math.hypot(dx, dz) || 1;
  const ux = dx / l;
  const uz = dz / l;
  const up: V3 = [0, 1, 0];
  let prev: V3 | null = null;
  for (let s = R * 1.1; s > -top * 0.6; s -= 1.6) {
    const x = sp.x + ux * s;
    const z = sp.z + uz * s;
    const y = groundAt(x, z) + height(Math.abs(s), Math.atan2(uz * Math.sign(s), ux * Math.sign(s))) + 0.05;
    const p: V3 = [x, y, z];
    if (prev) kit.beam(prev, p, 0.34, 0.06, up, vary(TIMBER, r(), 0.16));
    prev = p;
  }
}

// ---------------------------------------------------------------------------
// the quarry: sheerlegs at the top edge, rubble on the benches
// ---------------------------------------------------------------------------

function layQuarry(kit: SetPieceKit, L: WildLayout, groundAt: (x: number, z: number) => number, stone: (x: number, y: number, z: number, s: number, r: () => number) => void, obstacles: SetPieceObstacle[]): void {
  const face = L.site!.face!;
  const [sx, sz] = L.site?.at ?? L.center;
  const a = (face.bearing * Math.PI) / 180;
  const dx = Math.sin(a);
  const dz = -Math.cos(a);
  const tx = -dz;
  const tz = dx;
  const r = rngOf(9311);
  // the top edge: where the ground stops climbing along the face's centre line
  let sTop = 8 + face.tiers * face.tier_d;
  let best = -Infinity;
  for (let s = 4; s < 8 + face.tiers * face.tier_d + 30; s += 0.5) {
    const y = groundAt(sx + dx * s, sz + dz * s);
    if (y > best + 0.25) {
      best = y;
      sTop = s;
    }
  }
  // the sheerlegs: a little back from the brink, toward one end of the face
  const off = (r() - 0.5) * face.w * 0.4;
  const bx = sx + dx * (sTop + 1.6) + tx * off;
  const bz = sz + dz * (sTop + 1.6) + tz * off;
  const legH = 7 + r() * 1.5;
  const spread = 1.7;
  const feet: V3[] = [-1, 1].map((sd) => {
    const x = bx + tx * sd * spread;
    const z = bz + tz * sd * spread;
    return [x, groundAt(x, z) - 0.1, z] as V3;
  });
  // leaning out over the face
  const head: V3 = [bx - dx * 2.2, (feet[0][1] + feet[1][1]) / 2 + legH, bz - dz * 2.2];
  for (const f of feet) kit.pole(f, head, 0.2, vary(TIMBER, r(), 0.12));
  // the lashing at the head, the back-stay to a stake, the tackle hanging
  kit.pole([head[0] - tx * 0.3, head[1] - 0.2, head[2] - tz * 0.3], [head[0] + tx * 0.3, head[1] - 0.2, head[2] + tz * 0.3], 0.26, ROPE);
  const stakeX = bx + dx * 7;
  const stakeZ = bz + dz * 7;
  const sy = groundAt(stakeX, stakeZ);
  kit.pole([stakeX, sy - 0.3, stakeZ], [stakeX, sy + 0.6, stakeZ], 0.14, TIMBER);
  kit.pole(head, [stakeX, sy + 0.5, stakeZ], 0.04, ROPE);
  const hang: V3 = [head[0], head[1] - 3.2, head[2]];
  kit.pole([head[0], head[1] - 0.25, head[2]], hang, 0.035, ROPE);
  kit.box([hang[0], hang[1] - 0.2, hang[2]], [tx, 0, tz], [0, 1, 0], 0.22, 0.38, 0.16, [0.3, 0.25, 0.2]);
  kit.pole([hang[0], hang[1] - 0.4, hang[2]], [hang[0], groundAt(hang[0], hang[2]) + 0.8, hang[2]], 0.03, ROPE);
  obstacles.push(rectAlong(bx, bz, tx, tz, spread + 0.4, 0.6));
  // rubble on the benches and the floor (the shader paints the dust)
  for (let i = 0; i < 90; i++) {
    const s = 3 + r() * (face.tiers * face.tier_d + 6);
    const u = (r() - 0.5) * face.w;
    const x = sx + dx * s + tx * u;
    const z = sz + dz * s + tz * u;
    // only on the level (a bench, the floor), never on a riser
    const g0 = groundAt(x, z);
    if (Math.abs(groundAt(x + dx * 0.8, z + dz * 0.8) - g0) > 0.45) continue;
    stone(x, g0, z, 0.1 + r() * r() * 0.35, r);
  }
}

// ---------------------------------------------------------------------------
// the eyrie
// ---------------------------------------------------------------------------

function layEyrie(kit: SetPieceKit, x: number, z: number, R: number, groundAt: (x: number, z: number) => number, seed: number): void {
  const r = rngOf(seed);
  const g0 = groundAt(x, z);
  const BRANCH: readonly [number, number, number] = [0.36, 0.29, 0.21];
  const DRY: readonly [number, number, number] = [0.52, 0.44, 0.32];
  // the woven wall: sticks laid round in courses, each a chord a little across the last
  const courses = 6;
  for (let c = 0; c < courses; c++) {
    const rr = R * (0.72 + 0.07 * c);
    const n = Math.round(22 + R * 7);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + c * 0.37 + (r() - 0.5) * 0.2;
      const span = 0.55 + r() * 0.4;
      const a2 = a + span * (r() < 0.5 ? 1 : -1);
      const p = (ang: number, rad: number): V3 => {
        const px = x + Math.cos(ang) * rad;
        const pz = z + Math.sin(ang) * rad;
        return [px, Math.max(g0 - 0.2, groundAt(px, pz)) + 0.1 + c * 0.13 + (r() - 0.5) * 0.08, pz];
      };
      kit.pole(p(a, rr + (r() - 0.5) * 0.3), p(a2, rr + (r() - 0.5) * 0.3 + 0.2), 0.05 + r() * 0.06, vary(c > 3 && r() < 0.4 ? DRY : BRANCH, r(), 0.2));
    }
  }
  // sticks jutting out of the rim at all angles
  for (let i = 0; i < 26; i++) {
    const a = r() * Math.PI * 2;
    const p0: V3 = [x + Math.cos(a) * R * 0.85, g0 + 0.5 + r() * 0.4, z + Math.sin(a) * R * 0.85];
    const len = 0.8 + r() * 1.4;
    const p1: V3 = [p0[0] + Math.cos(a + (r() - 0.5)) * len, p0[1] + (r() - 0.3) * 0.5, p0[2] + Math.sin(a + (r() - 0.5)) * len];
    kit.pole(p0, p1, 0.04 + r() * 0.04, vary(BRANCH, r(), 0.2));
  }
  // the bowl's lining: a dished floor of dry grass and down
  const gl = kit.group('eyrie');
  const b0 = groupBase(gl);
  const NA = 20;
  const NR = 4;
  for (let i = 0; i <= NR; i++) {
    const rho = (R * 0.8 * i) / NR;
    for (let j = 0; j < NA; j++) {
      const a = (j / NA) * Math.PI * 2;
      const px = x + Math.cos(a) * rho;
      const pz = z + Math.sin(a) * rho;
      gl.pos.push(px, Math.max(g0, groundAt(px, pz)) + 0.22 + 0.25 * (rho / R) * (rho / R), pz);
      const c = vary([0.6, 0.53, 0.4], hash2(i, j, seed), 0.15);
      gl.col.push(c[0], c[1], c[2], 1);
    }
  }
  for (let i = 0; i < NR; i++) {
    for (let j = 0; j < NA; j++) {
      const a = b0 + i * NA + j;
      const b = b0 + i * NA + ((j + 1) % NA);
      wind(gl.pos, gl.idx, a, a + NA, b + NA, [0, 1, 0]);
      wind(gl.pos, gl.idx, a, b + NA, b, [0, 1, 0]);
    }
  }
  // bones: a few long bones and ribs bleached white, in the bowl and fallen below its rim
  const BONE: readonly [number, number, number] = [0.84, 0.81, 0.73];
  for (let i = 0; i < 9; i++) {
    const a = r() * Math.PI * 2;
    const rho = i < 4 ? R * 0.5 * r() : R * (1.05 + r() * 1.6);
    const px = x + Math.cos(a) * rho;
    const pz = z + Math.sin(a) * rho;
    const y = (i < 4 ? Math.max(g0, groundAt(px, pz)) + 0.3 : groundAt(px, pz)) + 0.04;
    const b = r() * Math.PI;
    const len = 0.35 + r() * 0.5;
    if (r() < 0.5) {
      kit.pole([px - Math.cos(b) * len * 0.5, y, pz - Math.sin(b) * len * 0.5], [px + Math.cos(b) * len * 0.5, y + 0.03, pz + Math.sin(b) * len * 0.5], 0.05, vary(BONE, r(), 0.08));
    } else {
      // a rib: a short bent pair
      const m: V3 = [px, y + 0.12, pz];
      kit.pole([px - Math.cos(b) * len * 0.45, y, pz - Math.sin(b) * len * 0.45], m, 0.03, BONE);
      kit.pole(m, [px + Math.cos(b) * len * 0.45, y, pz + Math.sin(b) * len * 0.45], 0.03, BONE);
    }
  }
  // feathers: long and barred brown-gold, caught in the sticks and lying on the rock
  for (let i = 0; i < 7; i++) {
    const a = r() * Math.PI * 2;
    const rho = R * (0.6 + r() * 2.2);
    const px = x + Math.cos(a) * rho;
    const pz = z + Math.sin(a) * rho;
    const y = (rho < R * 1.05 ? Math.max(g0, groundAt(px, pz)) + 0.75 : groundAt(px, pz) + 0.03);
    const b = r() * Math.PI * 2;
    const len = 0.55 + r() * 0.35;
    const ax = norm([Math.cos(b), 0.15 * (r() - 0.5), Math.sin(b)]);
    kit.box([px, y, pz], [-ax[2], 0, ax[0]], [0, 1, 0], 0.11, 0.015, len, vary([0.42, 0.33, 0.2], r(), 0.2));
  }
}

// ---------------------------------------------------------------------------
// the cove path: steps and a rope rail
// ---------------------------------------------------------------------------

/**
 * THE COVE PATH'S BANKS (bug 10-29, "a doubled ledge", the saw teeth beside every leg): the switchback's
 * legs are cut into the cliff 4.2 m apart (wild_map), so between two legs the ground falls 3-4 m across
 * well under a metre. The heightmap's 1 m grid cannot draw a wall that steep running at a slant to it — it
 * drew a row of teeth — and the cliff face mesh, notched away over the stair, no longer covers it. So each
 * bank is built here, in the cliff's own rock: along every leg, on its LOW side a lip and a riser down to
 * the leg below (or a short drop where the face begins), on its HIGH side, where no leg lies above, the cut
 * wall up to the cliff. Each stands just beyond the bed's flat (1.75-2.95 m from the path's line: the walk
 * keeps the 1.4 m between), so the teeth are behind or under it.
 */
function buildCoveBanks(scene: Scene, p: WildPath, groundAt: (x: number, z: number) => number): Mesh | null {
  const S: { x: number; z: number; nx: number; nz: number; s: number; y: number }[] = [];
  let s = 0;
  for (let i = 0; i + 1 < p.pts.length; i++) {
    const [ax, az] = p.pts[i];
    const [bx, bz] = p.pts[i + 1];
    const len = Math.hypot(bx - ax, bz - az);
    if (len < 1e-3) continue;
    const n = Math.max(1, Math.ceil(len / 0.5));
    for (let k = 0; k < n; k++) {
      const t = k / n;
      const x = ax + (bx - ax) * t;
      const z = az + (bz - az) * t;
      S.push({ x, z, nx: -(bz - az) / len, nz: (bx - ax) / len, s: s + len * t, y: groundAt(x, z) });
    }
    s += len;
  }
  if (S.length < 4) return null;
  /** Another leg of the path (not this stretch of it) near (x, z), above or below `y`. */
  const legNear = (x: number, z: number, sAt: number, y: number, above: boolean, within = 1.7): number | null => {
    let best: number | null = null;
    let bd = within;
    for (const q of S) {
      if (Math.abs(q.s - sAt) < 9) continue;
      const d = Math.hypot(q.x - x, q.z - z);
      if (d < bd && (above ? q.y > y + 0.8 : q.y < y - 0.8)) {
        bd = d;
        best = q.y;
      }
    }
    return best;
  };
  type Col = { kind: 'drop' | 'wall'; pts: V3[]; out: V3 };
  const sides: (Col | null)[][] = [[], []];
  for (const q of S) {
    for (let si = 0; si < 2; si++) {
      const sg = si === 0 ? 1 : -1;
      const ox = q.nx * sg;
      const oz = q.nz * sg;
      const at = (d: number, y: number): V3 => [q.x + ox * d, y, q.z + oz * d];
      const g3 = groundAt(q.x + ox * 3.3, q.z + oz * 3.3);
      let col: Col | null = null;
      if (q.s > 1 && q.s < s - 1 && g3 < q.y - 0.8) {
        // the leg below: how far off (the legs converge toward their landings, 4.2-6.6 m apart) and how low
        let D = 0;
        let below: number | null = null;
        for (let d = 3; d <= 8 && below === null; d += 0.25) {
          below = legNear(q.x + ox * d, q.z + oz * d, q.s, q.y, false, 0.6);
          if (below !== null) D = d;
        }
        if (below !== null) {
          // the riser stands past the middle of the gap (where the ground's own step falls), short of the lower walk
          const off = Math.max(2.95, Math.min(Math.max(D / 2 + 0.9, D - 2.0), D - 1.0));
          col = { kind: 'drop', pts: [at(1.75, q.y + 0.03), at(off, q.y + 0.03), at(off, below - 0.25)], out: [ox, 0, oz] };
        } else col = { kind: 'drop', pts: [at(1.75, q.y + 0.03), at(2.35, q.y + 0.03), at(2.35, q.y - 2.4)], out: [ox, 0, oz] };
      } else if (q.s > 1 && q.s < s - 1 && g3 > q.y + 0.8 && legNear(q.x + ox * 4.2, q.z + oz * 4.2, q.s, q.y, true) === null) {
        const top = Math.min(q.y + 3.4, Math.max(g3, groundAt(q.x + ox * 2.6, q.z + oz * 2.6))) + 0.1;
        col = { kind: 'wall', pts: [at(1.9, q.y - 0.25), at(1.9, top), at(2.9, top)], out: [-ox, 0, -oz] };
      }
      sides[si].push(col);
    }
  }
  // a wall's top follows the cliff it meets, read from teeth: even it out along the wall (±1.5 m)
  for (const cols of sides) {
    const tops = cols.map((c) => (c && c.kind === 'wall' ? c.pts[1][1] : null));
    cols.forEach((c, i) => {
      if (!c || c.kind !== 'wall') return;
      let sum = 0;
      let n = 0;
      for (let j = i - 3; j <= i + 3; j++) {
        const t = tops[j];
        if (t !== null && t !== undefined) {
          sum += t;
          n++;
        }
      }
      c.pts[1][1] = c.pts[2][1] = sum / n;
    });
  }
  const pos: number[] = [];
  const idx: number[] = [];
  let quads = 0;
  for (const cols of sides) {
    // each column's three vertices are laid once and shared by the bays either side (smooth along the bank)
    const vi: number[] = [];
    for (let i = 0; i + 1 < cols.length; i++) {
      const a = cols[i];
      const b = cols[i + 1];
      if (!a || !b || a.kind !== b.kind) continue;
      for (const [j, c] of [[i, a], [i + 1, b]] as const) {
        if (vi[j] === undefined) {
          vi[j] = pos.length / 3;
          for (const v of c.pts) pos.push(v[0], v[1], v[2]);
        }
      }
      const A = vi[i];
      const B = vi[i + 1];
      // the first band (cap for a drop, the wall for a wall), then the second
      const firstOut: V3 = a.kind === 'drop' ? [0, 1, 0] : a.out;
      const secondOut: V3 = a.kind === 'drop' ? a.out : [0, 1, 0];
      wind(pos, idx, A, B, B + 1, firstOut);
      wind(pos, idx, A, B + 1, A + 1, firstOut);
      wind(pos, idx, A + 1, B + 1, B + 2, secondOut);
      wind(pos, idx, A + 1, B + 2, A + 2, secondOut);
      quads++;
    }
  }
  if (!idx.length) return null;
  const nrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, nrm);
  const m = new BMesh('wild:hg:coveBanks', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.indices = idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  console.info(`[wild] the cove path's banks: ${quads} bays`);
  return m;
}

/**
 * The cove path's steps and its rope rail. The rail stands only where there IS a drop beside the path
 * (the lower side at least ~0.9 m below the path's edge), on that side, and it never runs across another
 * way: within 3 m of a road or path (the inland track that ends where the cove path begins) no post is
 * set, and the rope is not carried over the opening — the last post before it and the first after it
 * are its end posts (bug 10-29: the rail was strung straight across the track's end at the cliff top).
 */
function layCovePath(kit: SetPieceKit, p: WildPath, groundAt: (x: number, z: number) => number, seed: number, ways: WayLine[]): void {
  const r = rngOf(seed);
  const hw = Math.max(0.6, p.w / 2);
  // walk the line every 0.5 m
  const pts: { x: number; z: number; tx: number; tz: number }[] = [];
  for (let i = 0; i + 1 < p.pts.length; i++) {
    const [ax, az] = p.pts[i];
    const [bx, bz] = p.pts[i + 1];
    const len = Math.hypot(bx - ax, bz - az);
    if (len < 1e-3) continue;
    const n = Math.max(1, Math.ceil(len / 0.5));
    for (let k = 0; k < n; k++) {
      const t = k / n;
      pts.push({ x: ax + (bx - ax) * t, z: az + (bz - az) * t, tx: (bx - ax) / len, tz: (bz - az) / len });
    }
  }
  if (pts.length < 4) return;
  const up: V3 = [0, 1, 0];
  // steps: a log across the path wherever it drops more than a stride's rise since the last
  let lastY = groundAt(pts[0].x, pts[0].z);
  let lastPost = -999;
  let along = 0;
  let prevRail: V3 | null = null;
  for (let i = 1; i < pts.length - 1; i++) {
    const q = pts[i];
    along += 0.5;
    const y = groundAt(q.x, q.z);
    const grade = Math.abs(groundAt(pts[i + 1].x, pts[i + 1].z) - groundAt(pts[i - 1].x, pts[i - 1].z));
    if (grade > 0.28 && Math.abs(y - lastY) > 0.26) {
      const nx = -q.tz;
      const nz = q.tx;
      kit.pole([q.x - nx * hw, y + 0.04, q.z - nz * hw], [q.x + nx * hw, y + 0.04, q.z + nz * hw], 0.15, vary(TIMBER, r(), 0.15));
      lastY = y;
    } else if (grade <= 0.28) lastY = y;
    // the rail: posts every ~2.8 m on the OUTER (lower) side, a rope between their heads
    if (along - lastPost >= 2.8) {
      lastPost = along;
      const nx = -q.tz;
      const nz = q.tx;
      const gA = groundAt(q.x + nx * (hw + 1.5), q.z + nz * (hw + 1.5));
      const gB = groundAt(q.x - nx * (hw + 1.5), q.z - nz * (hw + 1.5));
      const lo = gA < gB ? 1 : -1;
      const px = q.x + nx * lo * (hw + 0.25);
      const pz = q.z + nz * lo * (hw + 0.25);
      // no drop beside the path here (the cliff top's flat), or a way meets it: no post, and the rope breaks
      if (Math.min(gA, gB) > y - 0.9 || wayClearance(ways, px, pz) < 3) {
        prevRail = null;
        continue;
      }
      const gy = Math.max(groundAt(px, pz), y - 0.3);
      kit.pole([px, gy - 0.35, pz], [px, gy + 1.0, pz], 0.1, vary(TIMBER, r(), 0.15));
      const head: V3 = [px, gy + 0.92, pz];
      if (prevRail && Math.hypot(prevRail[0] - px, prevRail[2] - pz) < 4.5) {
        const mid: V3 = [(prevRail[0] + px) / 2, (prevRail[1] + head[1]) / 2 - 0.12, (prevRail[2] + pz) / 2];
        kit.pole(prevRail, mid, 0.03, ROPE);
        kit.pole(mid, head, 0.03, ROPE);
      }
      prevRail = head;
    }
  }
  void up;
}
