import type { WildFields } from './groundField';
import { polyDist } from './groundField';
import type { WildLayout, XZ } from './layout';
import { hash2, lineDist, rngOf } from './layout';
import type { SetPieces, SiteTree } from './setpiece';
import { layCairn } from './setpiece/masonry';
import type { WildTerrain } from './terrain';
import { fbm2 } from './terrain';

/**
 * THE LOWLAND'S DRESSING (S3) — what the four lowland biomes' landforms
 * (`layout.form`, THE S3 CONTRACT) need beyond the server's stands and rocks
 * to read as the country they are, from the road:
 *
 *   Plains     HEDGEROWS where the road runs: a thick, gappy line of thorn
 *              along each verge (a gate gap now and then), a hedgerow oak
 *              standing out of it every so often; on the open form a field
 *              hedge or two running off from the road
 *   Scrubland  GORSE humps over the heath in drifts (yellow with flower from
 *              late winter to early summer), BROOM taller among them; the
 *              gorse hill dense with them
 *   Forest     the GLADE's edge: a ring of big old trees standing round the
 *              open, bracken thick under them; FERNS on the wood's floor; the
 *              RAVINE's sides broken by rock and green with fern
 *   Hills      the CREST: a cairn on the top and a lone wind-bent tree near
 *              it; the long view is the heightmap's
 *
 * Trees go to the stands (`lowlandTrees`, before they are built); the rest is
 * drawn into the set-piece kit's stone and growth (`dressLowland`), so it is
 * shaded, snowed on and cast like the old places.
 */

type Form = string;
const formOf = (L: WildLayout): Form => `${L.form ?? ''}`;

/** Where nothing of the lowland's dressing goes: off the map, the road and paths, water, the building, the site. */
function keepOff(L: WildLayout, terrain: WildTerrain, fields: WildFields, x: number, z: number, roadPad = 1.5): boolean {
  if (!terrain.onMap(x, z)) return true;
  if (fields.roadEdge(x, z) < roadPad) return true;
  if (fields.pathEdge(x, z) < 1) return true;
  if (fields.wetAt(x, z) > 0.6) return true;
  for (const w of L.water) {
    if (w.line && w.width && lineDist(x, z, w.line) < w.width / 2 + 2) return true;
    if (w.poly && w.poly.length > 2 && polyDist(x, z, w.poly) < 2) return true;
  }
  if (L.sea_level !== null && terrain.heightAt(x, z) < L.sea_level + 1) return true;
  const lm = L.landmark;
  if (lm && lm.footprint.length > 2 && polyDist(x, z, lm.footprint) < 6) return true;
  if (lm && Math.hypot(x - lm.door[0], z - lm.door[1]) < 10) return true;
  if (L.site && Math.hypot(x - L.center[0], z - L.center[1]) < L.site.clear_r + 2) return true;
  for (const rk of L.rocks) if (Math.hypot(x - rk.x, z - rk.z) < rk.r + 1.5) return true;
  return false;
}

/** The glade's radius: the open round the centre the server left inside the wood. */
function gladeOf(L: WildLayout): { c: XZ; r: number } | null {
  if (!/forest/i.test(L.biome) || formOf(L) !== 'glade') return null;
  const c = L.center;
  let r = 45;
  for (const s of L.stands) {
    const d = Math.hypot(s.x - c[0], s.z - c[1]) - s.r * 0.85;
    if (d > 8 && d < r) r = d;
  }
  return { c, r: Math.max(16, r) };
}

/** The crest's top: the highest open ground within 70 m of the centre (the Hills' crest form only). */
function crestOf(L: WildLayout, terrain: WildTerrain, fields: WildFields): XZ | null {
  if (!/hill/i.test(L.biome) || formOf(L) !== 'crest') return null;
  const [cx, cz] = L.center;
  let best: XZ | null = null;
  let bestY = -Infinity;
  for (let dz = -70; dz <= 70; dz += 3) {
    for (let dx = -70; dx <= 70; dx += 3) {
      if (dx * dx + dz * dz > 70 * 70) continue;
      const x = cx + dx;
      const z = cz + dz;
      if (keepOff(L, terrain, fields, x, z, 4)) continue;
      const y = terrain.heightAt(x, z);
      if (y > bestY) {
        bestY = y;
        best = [x, z];
      }
    }
  }
  return best;
}

/** The hedges: lines along the roads (each verge), and on open plains a field hedge or two. */
function hedgeLines(L: WildLayout, terrain: WildTerrain): { pts: XZ[]; off: number }[] {
  if (!/plain/i.test(L.biome)) return [];
  const out: { pts: XZ[]; off: number }[] = [];
  const reach = 190;
  const [cx, cz] = L.center;
  for (const rd of L.roads) {
    const pts = rd.pts.filter((p) => Math.hypot(p[0] - cx, p[1] - cz) < reach + 40);
    if (pts.length < 2) continue;
    for (const sd of [-1, 1]) out.push({ pts, off: sd * (rd.w / 2 + 3.2) });
  }
  // a field boundary or two running off the road, on the open form
  if (formOf(L) === 'open' && L.roads.length) {
    const r = rngOf(7711);
    const rd = L.roads[0];
    for (let k = 0; k < 2; k++) {
      const i = Math.floor(rd.pts.length * (0.3 + 0.4 * r()));
      const p = rd.pts[Math.min(rd.pts.length - 2, i)];
      const q = rd.pts[Math.min(rd.pts.length - 1, i + 1)];
      const tx = q[0] - p[0];
      const tz = q[1] - p[1];
      const tl = Math.hypot(tx, tz) || 1;
      const sd = k === 0 ? 1 : -1;
      const n: XZ = [(-tz / tl) * sd, (tx / tl) * sd];
      // off at an angle, wandering a little, 80-140 m
      const len = 80 + r() * 60;
      const ang = (r() - 0.5) * 0.6;
      const dir: XZ = [n[0] * Math.cos(ang) - n[1] * Math.sin(ang), n[0] * Math.sin(ang) + n[1] * Math.cos(ang)];
      const line: XZ[] = [];
      for (let s = rd.w / 2 + 5; s < len; s += 8) {
        const wob = (fbm2(s / 40, k * 3.1, 7713, 2) - 0.5) * 8;
        line.push([p[0] + dir[0] * s - dir[1] * wob, p[1] + dir[1] * s + dir[0] * wob]);
      }
      if (line.length > 2 && line.every((v) => terrain.onMap(v[0], v[1]))) out.push({ pts: line, off: 0 });
    }
  }
  return out;
}

/** Walk a polyline at a fixed side offset every `step` metres: points and their tangents. */
function along(pts: XZ[], off: number, step: number, f: (x: number, z: number, tx: number, tz: number, s: number) => void): void {
  let s = 0;
  for (let i = 0; i + 1 < pts.length; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[i + 1];
    const l = Math.hypot(bx - ax, bz - az);
    if (l < 1e-3) continue;
    const tx = (bx - ax) / l;
    const tz = (bz - az) / l;
    for (let u = (step - (s % step)) % step; u < l; u += step) {
      f(ax + tx * u - tz * off, az + tz * u + tx * off, tx, tz, s + u);
    }
    s += l;
  }
}

/** The trees the lowland's forms add (hedgerow oaks and the thorn of the hedges; the glade's ring; the crest's lone tree). */
export function lowlandTrees(L: WildLayout, terrain: WildTerrain, fields: WildFields): SiteTree[] {
  const out: SiteTree[] = [];
  // round a settlement the lowland's forms are off (PLAN_WILD W1): its dressing owns where a tree or hedge stands
  if (fields.built) return out;
  const [cx, cz] = L.center;
  // --- hedges: thorn bushes packed close, gaps for gates, an oak now and then
  hedgeLines(L, terrain).forEach((h, hi) => {
    const r = rngOf(8101 + hi * 31);
    let lastOak = -40 - r() * 30;
    along(h.pts, h.off, 1.15, (x, z, _tx, _tz, s) => {
      if (Math.hypot(x - cx, z - cz) > 190) return;
      // gate gaps and the odd stretch grubbed out
      if (hash2(Math.floor(s / 4.5), hi, 8103) < 0.07) return;
      if (fbm2(s / 26, hi * 2.3, 8105, 2) < 0.3) return;
      const jx = x + (r() - 0.5) * 0.5;
      const jz = z + (r() - 0.5) * 0.5;
      if (keepOff(L, terrain, fields, jx, jz, 1.6)) return;
      if (1 - terrain.normalAt(jx, jz, 1.5)[1] > 0.3) return;
      if (s - lastOak > 38 + r() * 30) {
        lastOak = s;
        // stood a pace out of the hedge line, on the field side
        const ox = jx + (h.off === 0 ? 0 : Math.sign(h.off) * -_tz * 1.6);
        const oz = jz + (h.off === 0 ? 0 : Math.sign(h.off) * _tx * 1.6);
        if (!keepOff(L, terrain, fields, ox, oz, 4)) out.push({ sp: 'oak', x: ox, z: oz, h: 11 + r() * 5 });
        return;
      }
      out.push({ sp: 'bush', x: jx, z: jz, h: 2.1 + r() * 1.1 });
    });
  });
  // --- the glade's ring of old trees, a few in from the wood
  const gl = gladeOf(L);
  if (gl) {
    const r = rngOf(8201);
    const n = Math.round((Math.PI * 2 * gl.r) / 9);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + (r() - 0.5) * 0.15;
      const d = gl.r + 2 + r() * 5;
      const x = gl.c[0] + Math.cos(a) * d;
      const z = gl.c[1] + Math.sin(a) * d;
      if (keepOff(L, terrain, fields, x, z, 3)) continue;
      out.push({ sp: r() < 0.75 ? 'oak' : 'lime', x, z, h: 18 + r() * 5 });
      // a hazel or thorn between them, the glade's margin
      const b = a + Math.PI / n;
      const bx = gl.c[0] + Math.cos(b) * (gl.r + 0.5);
      const bz = gl.c[1] + Math.sin(b) * (gl.r + 0.5);
      if (!keepOff(L, terrain, fields, bx, bz, 3)) out.push({ sp: 'bush', x: bx, z: bz, h: 2.6 + r() * 1.2 });
    }
  }
  // --- the crest's lone tree: a thorn grown big in the wind, a little down from the top
  const cr = crestOf(L, terrain, fields);
  if (cr) {
    const r = rngOf(8301);
    for (let k = 0; k < 12; k++) {
      const a = r() * Math.PI * 2;
      const x = cr[0] + Math.cos(a) * (9 + r() * 6);
      const z = cr[1] + Math.sin(a) * (9 + r() * 6);
      if (keepOff(L, terrain, fields, x, z, 4)) continue;
      out.push({ sp: 'oak', x, z, h: 9 + r() * 3 });
      break;
    }
  }
  return out;
}

/**
 * The bracken thick under the glade's ring (the cover's G channel, refilled in
 * place); true when the cover changed (the caller re-uploads it).
 */
export function gladeBracken(L: WildLayout, fields: WildFields): boolean {
  if (fields.built) return false;
  const gl = gladeOf(L);
  if (!gl) return false;
  const N = fields.vN;
  const R0 = gl.r - 6;
  const R1 = gl.r + 14;
  let changed = false;
  const cov = fields.cover;
  const rect = fields.rect;
  const c0 = Math.max(0, Math.floor(((gl.c[0] - R1 - rect.x0) / rect.span) * N));
  const c1 = Math.min(N - 1, Math.ceil(((gl.c[0] + R1 - rect.x0) / rect.span) * N));
  const w0 = Math.max(0, Math.floor(((gl.c[1] - R1 - rect.z0) / rect.span) * N));
  const w1 = Math.min(N - 1, Math.ceil(((gl.c[1] + R1 - rect.z0) / rect.span) * N));
  for (let w = w0; w <= w1; w++) {
    for (let c = c0; c <= c1; c++) {
      const x = rect.x0 + ((c + 0.5) / N) * rect.span;
      const z = rect.z0 + ((w + 0.5) / N) * rect.span;
      const d = Math.hypot(x - gl.c[0], z - gl.c[1]);
      if (d < R0 || d > R1) continue;
      const o = (w * N + c) * 4;
      // nothing new where nothing grows (the road, the path, rock: the bake's own zero)
      if (!(cov[o] | cov[o + 1] | cov[o + 2])) continue;
      const band = Math.min(1, (d - R0) / 5, (R1 - d) / 8);
      const patch = fbm2(x / 7, z / 7, 8401, 2);
      const v = Math.round(Math.min(1, band * (0.4 + patch * 0.9)) * 255);
      if (v > cov[o + 1]) {
        cov[o + 1] = v;
        cov[o] = Math.round(cov[o] * (1 - v / 400));
        changed = true;
      }
    }
  }
  return changed;
}

/** Does this place's cover want bracken drawn even if the server's weights leave it out (the glade). */
export function wantsBracken(L: WildLayout): boolean {
  return gladeOf(L) !== null;
}

/** Draw the lowland's growth and stone into the set-pieces' kit (gorse, broom, ferns, the ravine's rock, the crest's cairn). */
export function dressLowland(L: WildLayout, terrain: WildTerrain, fields: WildFields, pieces: SetPieces): void {
  if (fields.built) return;
  const t0 = performance.now();
  const veg = pieces.veg;
  const rocks = pieces.rocks;
  const form = formOf(L);
  const [cx, cz] = L.center;
  const g = (x: number, z: number) => terrain.heightAt(x, z);
  let nG = 0;
  let nF = 0;
  let nR = 0;
  // --- scrubland: gorse in drifts, broom among it
  if (/scrub/i.test(L.biome)) {
    const r = rngOf(9101);
    const reach = 140;
    const step = form === 'gorse_hill' ? 2.8 : 3.3;
    for (let z = cz - reach; z <= cz + reach; z += step) {
      for (let x = cx - reach; x <= cx + reach; x += step) {
        const jx = x + (hash2(Math.round(x * 3), Math.round(z * 3), 9103) - 0.5) * step;
        const jz = z + (hash2(Math.round(x * 3), Math.round(z * 3), 9105) - 0.5) * step;
        if (Math.hypot(jx - cx, jz - cz) > reach) continue;
        const drift = fbm2(jx / 24, jz / 24, 9107, 3);
        // on the gorse hill the slopes are covered; on the heath it grows in drifts
        let want = form === 'gorse_hill' ? 0.38 : 0.52;
        if (form === 'gorse_hill') want -= Math.min(0.12, Math.max(0, g(jx, jz) - g(cx, cz)) * 0.012);
        if (drift < want) continue;
        if (keepOff(L, terrain, fields, jx, jz, 1.4)) continue;
        if (1 - terrain.normalAt(jx, jz, 1.5)[1] > 0.4) continue;
        const k = (drift - want) / (1 - want);
        const w = 1.0 + r() * 1.3 + k * 1.2;
        if (r() < 0.12) {
          veg.put('broom', jx, g(jx, jz) - 0.1, jz, 0.9 + r() * 0.6, 1.4 + r() * 0.8);
        } else {
          veg.put('gorse', jx, g(jx, jz) - 0.12, jz, w, w * (0.55 + r() * 0.25));
        }
        nG++;
      }
    }
  }
  // --- forest: ferns on the floor (thickest at the glade's edge and down a ravine)
  if (/forest/i.test(L.biome)) {
    const r = rngOf(9201);
    const reach = 150;
    const gl = gladeOf(L);
    for (let z = cz - reach; z <= cz + reach; z += 2.6) {
      for (let x = cx - reach; x <= cx + reach; x += 2.6) {
        const jx = x + (r() - 0.5) * 2.4;
        const jz = z + (r() - 0.5) * 2.4;
        if (keepOff(L, terrain, fields, jx, jz, 1.2)) continue;
        const forest = fields.forestAt(jx, jz);
        const slope = 1 - terrain.normalAt(jx, jz, 1.5)[1];
        if (slope > 0.55) continue;
        let p = forest * 0.1 * smoothFbm(jx, jz);
        if (gl) {
          const d = Math.hypot(jx - gl.c[0], jz - gl.c[1]);
          if (d > gl.r - 4 && d < gl.r + 12) p += 0.35;
        }
        if (form === 'ravine' && slope > 0.18) p += 0.3;
        if (r() > p) continue;
        const s = 0.8 + r() * 0.7;
        veg.put('fern', jx, g(jx, jz) - 0.05, jz, s * 1.2, s * 0.8);
        nF++;
      }
    }
  }
  // --- the ravine's sides: rock breaking the steep ground
  if (form === 'ravine') {
    const r = rngOf(9301);
    const reach = 160;
    for (let z = cz - reach; z <= cz + reach; z += 3) {
      for (let x = cx - reach; x <= cx + reach; x += 3) {
        const jx = x + (r() - 0.5) * 2.8;
        const jz = z + (r() - 0.5) * 2.8;
        const n = terrain.normalAt(jx, jz, 1.5);
        const slope = 1 - n[1];
        if (slope < 0.25) continue;
        if (keepOff(L, terrain, fields, jx, jz, 2)) continue;
        if (r() > 0.18 + slope * 0.4) continue;
        // a block bedded into the slope, its face to the fall
        const s = 0.9 + r() * r() * 2.6;
        const yaw = -Math.atan2(n[2], n[0]);
        rocks.put(r() < 0.6 ? 'slab' : 'block', Math.floor(r() * 3), jx, g(jx, jz) - s * 0.35, jz, s * 1.4, s * 0.7, s, yaw + (r() - 0.5) * 0.6, slope * 0.6, yaw);
        nR++;
        if (r() < 0.5) {
          const fx = jx + n[0] * 1.2;
          const fz = jz + n[2] * 1.2;
          veg.put('fern', fx, g(fx, fz) - 0.05, fz, 1.0 + r() * 0.5, 0.7 + r() * 0.3);
        }
      }
    }
  }
  // --- the crest: a cairn on the top (the stands draw its lone tree)
  const cr = crestOf(L, terrain, fields);
  if (cr) layCairn(rocks, cr[0], cr[1], 1.6, 1.7, g, 9401);
  pieces.commitDrawn();
  if (nG || nF || nR || cr) console.info(`[wild] lowland (${L.biome}/${form || '-'}): ${nG} gorse/broom, ${nF} ferns, ${nR} ravine rocks${cr ? ', a cairn on the crest' : ''} in ${Math.round(performance.now() - t0)} ms`);
}

const smoothFbm = (x: number, z: number) => Math.max(0, fbm2(x / 13, z / 13, 9203, 2) * 2 - 0.6);
