import type { Mesh, Scene } from '@babylonjs/core';
import { Matrix, Quaternion, Vector3 } from '@babylonjs/core';
import { type NatureSpecies, type NatureTreeMaterial, SPECIES_HEIGHT, SPECIES_WIDTH, treeModel, treeSeason } from '../../render/natureTrees';
import type { WildFields } from './groundField';
import { polyDist } from './groundField';
import type { WildLayout, WildStand } from './layout';
import { altLineOf, hash2, highOf, insidePoly, lineDist, rngOf, smooth01 } from './layout';
import { bankPatch, riverBankSamples } from './riverBank';
import type { WildTerrain } from './terrain';

/**
 * THE STANDS — trees grouped as woods grow, never scattered singly.
 *
 * Every stand of the layout is dart-thrown (clumped, never a grid) at a spacing from
 * its species' crown and its density (a closed oakwood's crowns touch;
 * a thin birch scrub has light between). A tree is kept off the road (2.5 m
 * past its edge), the paths, the water, the cliff and the building, and is
 * smaller and lower at the stand's edge, where bushes come in as the wood's
 * margin. Dead wood is part of a wood: a snag here and there in the old
 * stands, stumps and fallen logs on the floor.
 *
 * ON A COAST no tree stands upright (S1 round 2: a clump of umbrella pines
 * on a shingle plain): near the sea every stand is WIND-BENT SCRUB — the
 * hawthorn and blackthorn kept low and combed landward by the wind, sheared
 * away from the water, wider than tall.
 *
 * ON THE HIGH GROUND (S2) the conifers stand in clumps below the snow line,
 * thinning and stunting as they near it, and none above it; a mountain the
 * server gave few stands gets its spruce and fir clumps here
 * (`withAlpineStands`, before the fields are baked, so the wood's floor and
 * its shade come with them).
 *
 * Drawing: one thin-instanced source per species and per distance (close
 * models within `nearM` of the camera, far ones beyond), re-sorted as the
 * camera moves; every source casts (the trees ARE the shadows of a wood).
 */

interface Tree {
  sp: NatureSpecies;
  m: Float32Array; // 16
  x: number;
  z: number;
}

export interface WildStands {
  meshes: Mesh[];
  casters: Mesh[];
  /** Positions, for the cover and the rocks to keep clear of trunks. */
  trunks: { x: number; z: number; r: number }[];
  update(camX: number, camZ: number): void;
  dispose(): void;
}

/**
 * THE MOUNTAIN'S CLUMPS (S2): spruce and fir (pine in the foothills) in
 * clumps across the band below the snow line (or the foothills' notional
 * one), off the roads, the paths, the steep ground, the landmark and the
 * site, when the server's own stands are few. Returns the layout with them.
 */
export function withAlpineStands(L: WildLayout, terrain: WildTerrain): WildLayout {
  const hk = highOf(L);
  const line = altLineOf(L);
  if (hk <= 0 || line === null) return L;
  const conifers = L.stands.filter((s) => s.species === 'spruce' || s.species === 'fir' || s.species === 'pine').length;
  const want = hk >= 1 ? 16 : 10;
  if (conifers >= want) return L;
  const r = rngOf(7001 + Math.round(Math.abs(L.center[0]) * 3 + Math.abs(L.center[1]) * 5));
  const extra: WildStand[] = [];
  const [cx, cz] = L.center;
  const site = L.site;
  const lm = L.landmark;
  const hasLine = typeof L.snow_line === 'number';
  for (let k = 0; k < 400 && extra.length < want - conifers; k++) {
    const a = r() * Math.PI * 2;
    const d = 45 + Math.sqrt(r()) * 235;
    const x = cx + Math.cos(a) * d;
    const z = cz + Math.sin(a) * d;
    if (!terrain.onMap(x, z)) continue;
    const y = terrain.heightAt(x, z);
    // the band: well below the line (and above any valley floor's mire), never up at it
    if (y > line - (hasLine ? 9 : 14)) continue;
    if (hasLine && y < line - 85) continue;
    if (1 - terrain.normalAt(x, z, 3)[1] > 0.22) continue;
    const rad = 7 + r() * 10;
    if (L.roads.some((rd) => lineDist(x, z, rd.pts) < rd.w / 2 + rad * 0.7 + 3)) continue;
    if (L.paths.some((pa) => lineDist(x, z, pa.pts) < pa.w / 2 + rad * 0.6 + 2)) continue;
    if (site && Math.hypot(x - (site.at ?? L.center)[0], z - (site.at ?? L.center)[1]) < (site.clear_r ?? 0) + rad + 6) continue;
    if (lm && Math.hypot(x - lm.door[0], z - lm.door[1]) < rad + 22) continue;
    if (L.water.some((w) => (w.line && w.width && lineDist(x, z, w.line) < w.width / 2 + rad * 0.5) || (w.poly && w.poly.length > 2 && lineDist(x, z, w.poly) < rad * 0.6))) continue;
    if (extra.some((e) => Math.hypot(e.x - x, e.z - z) < e.r + rad + 14)) continue;
    const pick = r();
    const species = hk < 1 && pick < 0.35 ? 'pine' : pick < 0.62 ? 'spruce' : 'fir';
    extra.push({ species, x, z, r: rad, density: 0.45 + r() * 0.35 });
  }
  if (!extra.length) return L;
  console.info(`[wild] the high ground: ${extra.length} conifer clumps below the line (the server gave ${conifers})`);
  return { ...L, stands: [...L.stands, ...extra] };
}

export function buildStands(...args: Parameters<typeof buildStandsSteps>): WildStands {
  const steps = buildStandsSteps(...args);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** buildStands a stand (or a few hundred darts) at a time (12-02): a town's backdrop round a house (castleBackdrop,
 *  through buildWildSceneSteps) spreads it over frames. buildStands drains it at once: the same trees, only when. */
export function* buildStandsSteps(
  scene: Scene,
  L: WildLayout,
  terrain: WildTerrain,
  fields: WildFields,
  mat: NatureTreeMaterial,
  month: number,
  quality: 'low' | 'medium' | 'high',
  /** Trees placed by name (S3: a hedge's thorn and oaks, a glade's ring, the young tree in a ruin), each where it is. */
  extra: readonly { sp: NatureSpecies; x: number; z: number; h: number }[] = [],
): Generator<void, WildStands> {
  const t0 = performance.now();
  // THE SNOW LINE (S2): the trees thin out toward it and stand none above it
  const treeLine = fields.snowLine;
  const aboveLine = (x: number, z: number): number => (treeLine === null ? 0 : smooth01(treeLine - 26, treeLine - 2, terrain.heightAt(x, z)));
  const season = treeSeason(month);
  const trees: Tree[] = [];
  const lm = L.landmark;
  const seed0 = 7177;
  const steep = (x: number, z: number) => 1 - terrain.normalAt(x, z, 1.5)[1];
  const blocked = (x: number, z: number, r: number): boolean => {
    if (!terrain.onMap(x, z)) return true;
    if (treeLine !== null && hash2(Math.round(x * 3), Math.round(z * 3), 7211) < aboveLine(x, z)) return true;
    if (fields.roadEdge(x, z) < 2.5 + r * 0.15) return true;
    if (fields.pathEdge(x, z) < 1.2) return true;
    if (steep(x, z) > 0.45) return true;
    if (L.sea_level !== null && terrain.heightAt(x, z) < L.sea_level + 1.2) return true;
    if (fields.wetAt(x, z) > 0.75) return true;
    if (lm && polyDist(x, z, lm.footprint) < 3 + r * 0.3) return true;
    if (lm && Math.hypot(x - lm.door[0], z - lm.door[1]) < 9) return true;
    // built ground (PLAN_WILD W1): no tree of wild's own in a footprint, a court, a plaza or on the setts
    if (fields.built && fields.builtOpenAt(x, z, 2 + r * 0.3) < 0.3) return true;
    for (const w of L.water) {
      if (w.kind === 'river' && w.line && w.width) {
        // a tree may lean over a stream, never stand in it
        // (ct2-braid-islands) scrub may stand on a gravel bar's dry ground, nowhere else in the channel
        if (w.islands && terrain.heightAt(x, z) > w.level + 0.12 && w.islands.some((poly) => insidePoly(x, z, poly))) continue;
        for (let i = 0; i + 1 < w.line.length; i++) {
          const [ax, az] = w.line[i];
          const [bx, bz] = w.line[i + 1];
          const dx = bx - ax;
          const dz = bz - az;
          const l2 = dx * dx + dz * dz || 1;
          let t = ((x - ax) * dx + (z - az) * dz) / l2;
          t = t < 0 ? 0 : t > 1 ? 1 : t;
          if (Math.hypot(x - ax - dx * t, z - az - dz * t) < w.width / 2 + 1.2) return true;
        }
      }
    }
    for (const rk of L.rocks) if (Math.hypot(x - rk.x, z - rk.z) < rk.r + 1) return true;
    return false;
  };
  // the coast: how far inland the wind combs the scrub, and which way
  const seaN = L.sea_level !== null && fields.beachW > 0;
  const wb = L.water_bearing;
  const landward: [number, number] = wb !== null && wb !== undefined && Number.isFinite(wb) ? [-Math.sin((wb * Math.PI) / 180), Math.cos((wb * Math.PI) / 180)] : [0, 0];
  const windswept = (x: number, z: number): number => (seaN ? 1 - smooth01(140, 220, fields.seaDistAt(x, z)) : 0);
  const occ = new Map<string, number>();
  const cellOf = (x: number, z: number) => `${Math.floor(x / 2)}:${Math.floor(z / 2)}`;
  const clearOf = (x: number, z: number, r: number): boolean => {
    const c = Math.ceil(r / 2);
    const cx = Math.floor(x / 2);
    const cz = Math.floor(z / 2);
    for (let i = -c; i <= c; i++) for (let j = -c; j <= c; j++) if (occ.has(`${cx + i}:${cz + j}`)) return false;
    return true;
  };
  const place = (sp: NatureSpecies, x: number, z: number, height: number, r: () => number, trunkR: number) => {
    // A SET-PIECE SITE IS KEPT CLEAR: no bush, snag, stump or log inside its clear_r.
    if (L.site && L.site.clear_r > 0 && (sp === 'bush' || sp === 'dead' || sp === 'stump' || sp === 'log')
      && Math.hypot(x - L.center[0], z - L.center[1]) < L.site.clear_r) return;
    const y = Math.min(terrain.heightAt(x, z), terrain.heightAt(x + 0.6, z), terrain.heightAt(x - 0.6, z), terrain.heightAt(x, z + 0.6), terrain.heightAt(x, z - 0.6)) - 0.05;
    // stunted toward the line: the last trees under it are low and wind-cut
    if (treeLine !== null && sp !== 'log' && sp !== 'stump') height *= 1 - 0.45 * aboveLine(x, z);
    const yaw = r() * Math.PI * 2;
    // a little lean, more for birch and the dead
    const leanMax = sp === 'birch' || sp === 'dead' ? 0.07 : sp === 'log' || sp === 'stump' ? 0 : 0.035;
    const la = r() * Math.PI * 2;
    const lean = Quaternion.RotationAxis(new Vector3(Math.cos(la), 0, Math.sin(la)), (r() - 0.5) * 2 * leanMax);
    const q = lean.multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
    const s = sp === 'log' ? new Vector3(height, height * 0.9, height) : new Vector3(height * (0.9 + 0.2 * r()), height, height * (0.9 + 0.2 * r()));
    let m = Matrix.Compose(s, q, new Vector3(x, sp === 'log' ? terrain.heightAt(x, z) - 0.15 : y, z));
    const ws = sp === 'bush' ? windswept(x, z) : 0;
    if (ws > 0.05) {
      // combed by the wind: low and wide, its crown sheared away from the sea
      // (sunk to its shoulders: a hawthorn's stem under a flattened crown read as an umbrella)
      const k = (0.22 + 0.2 * r()) * ws;
      const flat = Matrix.Compose(new Vector3(1 + 0.25 * ws, 1 - 0.12 * ws, 1 + 0.25 * ws), Quaternion.Identity(), Vector3.Zero());
      const shear = Matrix.Identity();
      shear.setRowFromFloats(1, landward[0] * k, 1, landward[1] * k, 0);
      const local = Matrix.Compose(s, q, Vector3.Zero());
      m = flat.multiply(local).multiply(shear);
      m.setTranslationFromFloats(x, y - height * 0.32 * ws, z);
    }
    const arr = new Float32Array(16);
    m.copyToArray(arr);
    // (PLAN_CT2 X3 follow-up; user 11-18: "a tree right in the way of the ferry crossing on the far side") a ferry's
    // rope ends on each bank: the landing, where the travellers step off, keeps clear of trunks. Refused HERE, after
    // every draw this tree takes, so no other tree's random stream moves (a hedgerow's and the bank's included).
    if (L.ferry_rope) for (const e of L.ferry_rope) if (Math.hypot(x - e[0], z - e[1]) < 9) return;
    trees.push({ sp, m: arr, x, z });
    occ.set(cellOf(x, z), 1);
    void trunkR;
  };

  // (PLAN_CT2 R7b) NO ROWS: a stand was a jittered grid (each crown kept to its own cell) and R7's far woods were laid
  // along rays out of the rim; both read as a plantation's rows from the air ("square and straight lines ... maybe
  // just dot them around"). Now a wood is dart-thrown: a crown keeps a minimum distance from its neighbours that
  // tightens in the clumps and widens in the gaps (a smooth noise), the stand's outline is lobed, the young stand in
  // its gaps. Nothing is aligned to an axis or a ray.
  const vnoise = (x: number, z: number, scale: number, seed: number): number => {
    const gx = x / scale;
    const gz = z / scale;
    const ix = Math.floor(gx);
    const iz = Math.floor(gz);
    const fx = gx - ix;
    const fz = gz - iz;
    const sx = fx * fx * (3 - 2 * fx);
    const sz = fz * fz * (3 - 2 * fz);
    const a = hash2(ix, iz, seed) + (hash2(ix + 1, iz, seed) - hash2(ix, iz, seed)) * sx;
    const b = hash2(ix, iz + 1, seed) + (hash2(ix + 1, iz + 1, seed) - hash2(ix, iz + 1, seed)) * sx;
    return a + (b - a) * sz;
  };
  /** A dart-throwing disc: is a point within `d` of one already kept? */
  const discOf = (cell: number) => {
    const grid = new Map<number, number[]>();
    const key = (i: number, j: number) => i * 131071 + j;
    return {
      near(x: number, z: number, d: number): boolean {
        const ci = Math.floor(x / cell);
        const cj = Math.floor(z / cell);
        const k = Math.ceil(d / cell);
        for (let i = -k; i <= k; i++) {
          for (let j = -k; j <= k; j++) {
            const pts = grid.get(key(ci + i, cj + j));
            if (!pts) continue;
            for (let p = 0; p < pts.length; p += 2) if (Math.hypot(pts[p] - x, pts[p + 1] - z) < d) return true;
          }
        }
        return false;
      },
      add(x: number, z: number) {
        const kk = key(Math.floor(x / cell), Math.floor(z / cell));
        const pts = grid.get(kk);
        if (pts) pts.push(x, z);
        else grid.set(kk, [x, z]);
      },
    };
  };

  let si = 0;
  for (const st of L.stands) {
    yield;
    si++;
    const r = rngOf(seed0 + si * 101);
    const sp = st.species as NatureSpecies;
    const [hMin, hMax] = SPECIES_HEIGHT[sp];
    const crown = SPECIES_WIDTH[sp] * (hMin + hMax) * 0.5;
    const density = Math.max(0.05, Math.min(1, st.density));
    const spacing = Math.max(1.6, crown * (1.3 - 0.62 * density));
    // the stand's outline: lobed and ragged, not a circle (mean 0.97 r, as the grid's ragged edge was)
    const ph = [r() * 6.283, r() * 6.283, r() * 6.283];
    const amp = [0.07 + 0.08 * r(), 0.05 + 0.06 * r(), 0.02 + 0.04 * r()];
    const edgeOf = (x: number, z: number): number => {
      const th = Math.atan2(z - st.z, x - st.x);
      const lobes = amp[0] * Math.sin(2 * th + ph[0]) + amp[1] * Math.sin(3 * th + ph[1]) + amp[2] * Math.sin(5 * th + ph[2]);
      return st.r * (0.91 + lobes + 0.12 * vnoise(x, z, 6, si * 7 + 3));
    };
    const outR = st.r * 1.25;
    // as many trees as the grid stood (its cells inside the edge, thinned by the density): settlement_dress's
    // _trees_in budgets a town's woods by that count
    const want = Math.round(((Math.PI * (0.97 * st.r) ** 2) / (spacing * spacing)) * (0.55 + 0.45 * density));
    const disc = discOf(Math.max(1, spacing * 0.5));
    let kept = 0;
    for (let k = 0; k < want * 14 && kept < want; k++) {
      if (k && !(k & 511)) yield;
      const a = r() * 6.283;
      const rr = outR * Math.sqrt(r());
      const x = st.x + Math.cos(a) * rr;
      const z = st.z + Math.sin(a) * rr;
      const d = rr;
      const edgeR = edgeOf(x, z);
      if (d > edgeR) continue;
      // clumps and gaps: crowns crowd where the noise is high, open out where it is low
      const n = 0.6 * vnoise(x, z, spacing * 2.6, si * 7 + 1) + 0.4 * vnoise(x, z, spacing * 6 + 8, si * 7 + 2);
      if (r() > 0.3 + 0.7 * n) continue;
      if (disc.near(x, z, spacing * (0.5 + 0.45 * (1 - n)))) continue;
      disc.add(x, z);
      kept++;
      {
        const rim = smooth01(edgeR * 0.65, edgeR, d);
        // the margin: bushes and young trees
        let s2: NatureSpecies = sp;
        // on a coast no tree stands upright near the sea: it is scrub, and the dead are gone
        if (sp !== 'bush' && windswept(x, z) > 0.5) {
          if (sp === 'dead' || r() < 0.25) continue;
          s2 = 'bush';
        }
        if (sp !== 'bush' && sp !== 'dead' && rim > 0.2 && r() < 0.45 * rim) s2 = 'bush';
        // dead wood in an old wood
        if (sp !== 'bush' && sp !== 'dead' && s2 !== 'bush' && r() < 0.035) s2 = 'dead';
        const [a, b] = SPECIES_HEIGHT[s2];
        let h = a + (b - a) * r();
        if (s2 !== 'bush' && s2 !== 'dead') h *= 1 - 0.3 * rim;
        // a young tree coming up in the gaps (varied ages, not one even canopy)
        if (s2 !== 'bush' && s2 !== 'dead' && r() < 0.06 + 0.2 * (1 - n)) h *= 0.5 + 0.3 * r();
        const tr = s2 === 'bush' ? h * 0.5 : 0.6;
        if (blocked(x, z, s2 === 'bush' ? h * 0.6 : 1.5)) continue;
        // overlapping stands never double a wood's density: a crown keeps its own room
        if (!clearOf(x, z, s2 === 'bush' ? 1 : Math.max(1.5, SPECIES_WIDTH[s2] * h * 0.3))) continue;
        place(s2, x, z, h, r, tr);
        // the floor: a stump or a fallen log now and then
        if (sp !== 'bush' && r() < 0.06) {
          const fx = x + (r() - 0.5) * spacing;
          const fz = z + (r() - 0.5) * spacing;
          if (!blocked(fx, fz, 2) && clearOf(fx, fz, 1)) {
            const kind: NatureSpecies = r() < 0.5 ? 'stump' : 'log';
            const [la, lb] = SPECIES_HEIGHT[kind];
            place(kind, fx, fz, la + (lb - la) * r(), r, 0.5);
          }
        }
      }
    }
  }

  // --- (PLAN_CT2 R7) a settlement's woods run on past its map -------------------
  // (the user on a town in woods: "lets have the trees go off into the distance too so they don't just end at the
  // edge of the square") A town's or a castle's map ends at its rim, and its far ring is drawn in the ground's own
  // material (no canopy): where a wood reaches the rim, its trees carry on outward over the far ring's ground for
  // 120-260 m, sparser as they go and thinning out at a ragged end, its own species. Far from any walk: only the
  // sea is refused out there.
  if (fields.built) {
    const r = rngOf(seed0 + 9501);
    const woods = L.stands.filter((s) => s.r >= 5 && s.species !== 'bush' && s.species !== 'dead');
    const woodAt = (x: number, z: number) => woods.find((s) => Math.hypot(x - s.x, z - s.z) < s.r * 0.9);
    const edges: [number, number, number, number, number, number][] = [
      // (start x, z; tangent; outward normal) per rim
      [terrain.x0, terrain.z0, 1, 0, 0, -1],
      [terrain.x0, terrain.z1, 1, 0, 0, 1],
      [terrain.x0, terrain.z0, 0, 1, -1, 0],
      [terrain.x1, terrain.z0, 0, 1, 1, 0],
    ];
    // (R7b) dart-thrown over the band, not stepped along rays out of the rim (the rays read as rows from the air):
    // about R7's count (a ray every ~9.5 m of rim, ~12 trees each), clumped by a noise, kept apart by a minimum
    // distance that opens out with the distance, the wood's far end ragged by a smooth noise along the rim
    const disc = discOf(4);
    // (12-02) a loop, not a forEach: a step yields within an edge's darts (buildStandsSteps)
    for (let e = 0; e < edges.length; e++) {
      const [sx, sz, tx, tz, nx, nz] = edges[e];
      const L_ = tx ? terrain.x1 - terrain.x0 : terrain.z1 - terrain.z0;
      const tries = Math.round((L_ / 9.5) * 40);
      // the wood at the rim, every 5 m along it (looked up once, not per dart)
      const STEP = 5;
      const rimWood = Array.from({ length: Math.ceil(L_ / STEP) + 1 }, (_, i) => {
        const qx = sx + tx * i * STEP;
        const qz = sz + tz * i * STEP;
        return woodAt(qx - nx * 22, qz - nz * 22) ?? woodAt(qx - nx * 8, qz - nz * 8);
      });
      const woodNear = (i: number) => (i >= 0 && i < rimWood.length ? rimWood[i] : undefined);
      for (let k = 0; k < tries; k++) {
        if (!(k & 511)) yield;
        const u = 4 + r() * (L_ - 8);
        const qx = sx + tx * u;
        const qz = sz + tz * u;
        const iu = Math.round(u / STEP);
        const st = woodNear(iu);
        if (!st) continue;
        const sp = st.species as NatureSpecies;
        const [hMin, hMax] = SPECIES_HEIGHT[sp];
        // how much of the rim about here the wood reaches: the band's flanks taper to a ragged point, never a
        // straight cut-off square to the rim
        let cov = 0;
        for (const o of [-6, -3, 3, 6]) if (woodNear(iu + o)) cov++;
        const reach = (120 + 140 * vnoise(u, e * 53, 55, 9511)) * (0.25 + 0.75 * (cov / 4));
        const d = 2 + r() * reach;
        const x = qx + nx * d + tx * (r() - 0.5) * 8;
        const z = qz + nz * d + tz * (r() - 0.5) * 8;
        const n = 0.6 * vnoise(x, z, 22, 9513) + 0.4 * vnoise(x, z, 60, 9517);
        if (r() > (1 - 0.5 * (d / reach)) * (1 - smooth01(reach * 0.55, reach, d)) * (0.15 + 0.85 * n)) continue;
        if (disc.near(x, z, 4.5 + 4 * (1 - n) + d * 0.02)) continue;
        if (L.sea_level !== null && terrain.heightAt(x, z) < L.sea_level + 1.2) continue;
        disc.add(x, z);
        let h = hMin + (hMax - hMin) * r();
        if (r() < 0.06 + 0.2 * (1 - n)) h *= 0.5 + 0.3 * r();
        place(sp, x, z, h, r, 0.6);
      }
    }
  }

  // --- the river's own trees: alder-and-willow scrub along the bank -----------
  // (no willow in the species kit: birch stands for the alder, bush for the
  // willow carr). Clumped in patches of the bank, never a row, thinned at a
  // ford and where the road comes down; the inside of a bend is left to its gravel.
  {
    const r = rngOf(seed0 + 9001);
    let bi = 0;
    for (const b of riverBankSamples(L, terrain, 3)) {
      if (++bi % 256 === 0) yield;
      const patch = bankPatch(b.x, b.z, 22, 6301);
      if (patch < 0.5) continue;
      const density = (patch - 0.5) / 0.5;
      if (b.inside > 0.6 || r() > 0.2 + 0.55 * density) continue;
      const alder = r() < 0.4 + 0.2 * density;
      const sp: NatureSpecies = alder ? 'birch' : 'bush';
      const off = b.dw + 1.3 + r() * (alder ? 3.5 : 2.8);
      const x = b.x + b.nx * off + b.tx * (r() - 0.5) * 2.5;
      const z = b.z + b.nz * off + b.tz * (r() - 0.5) * 2.5;
      const [a, c] = SPECIES_HEIGHT[sp];
      // the bank's trees are middling: a leaning alder is not a forest birch
      const h = alder ? a + (c - a) * (0.2 + 0.55 * r()) : a + (c - a) * (0.4 + 0.6 * r());
      if (blocked(x, z, sp === 'bush' ? h * 0.6 : 1.5)) continue;
      if (!clearOf(x, z, sp === 'bush' ? 1 : Math.max(1.5, SPECIES_WIDTH[sp] * h * 0.3))) continue;
      place(sp, x, z, h, r, sp === 'bush' ? h * 0.5 : 0.6);
    }
  }

  // --- trees placed by name: hedgerows, the glade's ring, a ruin's young tree ---
  // (their placer chose the spot; only the map's edge and the water are refused here)
  {
    const r = rngOf(seed0 + 9101);
    for (const e of extra) {
      if (!terrain.onMap(e.x, e.z)) continue;
      if (L.sea_level !== null && terrain.heightAt(e.x, e.z) < L.sea_level + 1.2) continue;
      place(e.sp, e.x, e.z, e.h, r, e.sp === 'bush' ? e.h * 0.5 : 0.6);
    }
  }

  // --- sources: per species, close and far --------------------------------
  const species = [...new Set(trees.map((t) => t.sp))];
  const nearM = quality === 'high' ? 95 : quality === 'low' ? 40 : 70;
  interface Src {
    close: Mesh;
    far: Mesh;
    list: Tree[];
  }
  const srcs = new Map<string, Src>();
  const meshes: Mesh[] = [];
  // the common living species come in two shapes (crown proportions, limbs),
  // split by a hash of where each tree stands
  const twoShapes = new Set<NatureSpecies>(['oak', 'lime', 'birch', 'pine', 'bush']);
  for (const sp of species) {
    const variants = twoShapes.has(sp) ? 2 : 1;
    for (let v = 0; v < variants; v++) {
      yield;
      const list = trees.filter((t) => t.sp === sp && (variants === 1 || (hash2(Math.round(t.x * 7), Math.round(t.z * 7), 61) < 0.5 ? 0 : 1) === v));
      if (!list.length) continue;
      const seed = 900 + species.indexOf(sp) * 37 + v * 1013;
      // a bush in a place by the sea is salt-bitten coastal scrub (its own grey-green, all year)
      // (a sea as water.ts reads one: a `sea` body, or a sea level with no lake to own it)
      const salt = sp === 'bush' && (L.water.some((w) => w.kind === 'sea') || (L.sea_level !== null && !L.water.some((w) => w.kind === 'lake')));
      const close = treeModel(sp, { close: true, season, seed, salt }).toMesh(`wild:tree:${sp}${v}:close`, scene);
      const far = treeModel(sp, { close: false, season, seed, salt }).toMesh(`wild:tree:${sp}${v}:far`, scene);
      for (const m of [close, far]) {
        m.material = mat.mat;
        m.isPickable = false;
        m.receiveShadows = true;
        meshes.push(m);
      }
      srcs.set(`${sp}:${v}`, { close, far, list });
    }
  }

  let lastX = Infinity;
  let lastZ = Infinity;
  const update = (cx: number, cz: number) => {
    if (Math.hypot(cx - lastX, cz - lastZ) < 10) return;
    lastX = cx;
    lastZ = cz;
    for (const s of srcs.values()) {
      const near: number[] = [];
      const far: number[] = [];
      for (const t of s.list) {
        const d = Math.hypot(t.x - cx, t.z - cz);
        const into = d < nearM ? near : far;
        for (let k = 0; k < 16; k++) into.push(t.m[k]);
      }
      for (const [mesh, arr] of [[s.close, near], [s.far, far]] as const) {
        if (arr.length === 0) {
          mesh.thinInstanceCount = 0;
          mesh.setEnabled(false);
          continue;
        }
        mesh.setEnabled(true);
        mesh.thinInstanceSetBuffer('matrix', new Float32Array(arr), 16, true);
        mesh.thinInstanceRefreshBoundingInfo(false);
      }
    }
  };
  yield;
  update(L.center[0], L.center[1]);
  console.info(`[wild] stands: ${trees.length} trees (${species.map((s) => `${s} ${trees.filter((t) => t.sp === s).length}`).join(', ')}) in ${Math.round(performance.now() - t0)} ms`);

  return {
    meshes,
    casters: meshes,
    trunks: trees.filter((t) => t.sp !== 'bush' && t.sp !== 'log').map((t) => ({ x: t.x, z: t.z, r: 0.6 })),
    update,
    dispose() {
      for (const m of meshes) m.dispose();
    },
  };
}
