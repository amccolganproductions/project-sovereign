import type { RGB, SetPieceKit, V3 } from './kit';
import { add, cross, norm, scl, sub, vary } from './kit';
import { hash2, smooth01 } from '../layout';

/**
 * A CLINKER HULL — the double-ended, lapstrake boat of the northern seas
 * (1066: the Norse and English build alike), from a rowing boat to a 20 m
 * trader, laid with the set-piece kit: a keel, stem and stern posts rising in
 * a curve, frames (ribs) at every station, and strakes — planks — lapped
 * over one another from the keel to the sheer, each one a shade apart.
 *
 * The hull's frame: `o` the keel's middle (x, z; its y comes from `keelY`),
 * `a` along it (toward the bow), `s` across it; `heel` (radians) lays it over
 * toward +s; `keelY(t)` the keel's height at t in -1 (stern) .. 1 (bow).
 * `damage` says which strakes and how much of each rib survive (a wreck);
 * absent = whole (a boat).
 */
export interface HullSpec {
  o: [number, number];
  a: [number, number];
  len: number;
  beam: number;
  depth: number;
  heel: number;
  keelY: (t: number) => number;
  strakes: number;
  /** Station spacing, metres (a frame at every station). */
  pitch: number;
  plankT: number;
  ribW: number;
  colours: { strake: RGB; rib: RGB; keel: RGB };
  /** Height of the ground under a point: pieces near it are darker (wet, sanded). */
  groundAt: (x: number, z: number) => number;
  seed: number;
  damage?: {
    /** Is strake k (0 = garboard) on side sd (+1 low, -1 high) between stations i and i+1 there? */
    strake(sd: number, k: number, i: number): boolean;
    /** How far up its side (0..1) the rib at station i survives (0 = gone). */
    rib(sd: number, i: number): number;
    /** Is the gunwale there? */
    rail(sd: number, i: number): boolean;
  };
}

export interface Hull {
  /** World point at hull coords: t along (-1..1), c across (m, +s), h up from the keel (m). */
  at(t: number, c: number, h: number): V3;
  /** The section's half-breadth and sheer height at t. */
  halfBeam(t: number): number;
  sheer(t: number): number;
  stations: number;
}

export function layHull(kit: SetPieceKit, H: HullSpec): Hull {
  const ax: V3 = [H.a[0], 0, H.a[1]];
  const sx: V3 = [-H.a[1], 0, H.a[0]];
  const ch = Math.cos(H.heel);
  const sh = Math.sin(H.heel);
  const halfBeam = (t: number) => (H.beam / 2) * Math.pow(Math.max(0, 1 - Math.pow(Math.abs(t), 2.4)), 0.65);
  const sheer = (t: number) => H.depth * (1 + 0.42 * Math.pow(t, 4));
  const at = (t: number, c: number, h: number): V3 => {
    // heel: the +s side goes down
    const c2 = c * ch + h * sh;
    const h2 = h * ch - c * sh;
    const x = H.o[0] + ax[0] * (t * H.len) / 2 + sx[0] * c2;
    const z = H.o[1] + ax[2] * (t * H.len) / 2 + sx[2] * c2;
    return [x, H.keelY(t) + h2, z];
  };
  // THE RAKE: stem and stern lean out as they rise, and the ends of the
  // strakes with them, so the planking closes on the posts
  const reachT = (0.9 + H.depth * 0.25) / (H.len / 2);
  const rake = (t: number, h: number) => Math.sign(t) * reachT * smooth01(0.7, 0.97, Math.abs(t)) * Math.pow(Math.max(0, h / sheer(t)), 1.2);
  /** A point of the skin on side sd at (t, u: 0 keel .. 1 sheer). */
  const skin = (sd: number, t: number, u: number, inset = 0): V3 => {
    const w = halfBeam(t);
    const c = sd * Math.max(0, w * Math.pow(Math.sin((u * Math.PI) / 2), 0.7) - inset);
    const h = sheer(t) * Math.pow(u, 1.4) + inset * 0.5;
    return at(t + rake(t, h), c, h);
  };
  const n = Math.max(4, Math.round(H.len / H.pitch));
  const tOf = (i: number) => -0.97 + (1.94 * i) / n;
  const wetShade = (p: V3, c: RGB): RGB => {
    const above = p[1] - H.groundAt(p[0], p[2]);
    const k = above < 0.5 ? 0.62 + 0.38 * Math.max(0, above / 0.5) : 1;
    return [c[0] * k, c[1] * k, c[2] * k];
  };
  const hs = (a: number, b: number) => hash2(a, b, H.seed);

  // --- the keel, and the stem and stern posts rising from it in a curve
  const keelPts: V3[] = [];
  for (let i = 0; i <= n; i++) keelPts.push(at(tOf(i), 0, -0.1));
  for (let i = 0; i < n; i++) {
    const up = norm(cross(sub(keelPts[i + 1], keelPts[i]), sx));
    kit.beam(keelPts[i], keelPts[i + 1], 0.2 * Math.min(1.6, H.len / 8), 0.3 * Math.min(1.5, H.len / 8), up[1] < 0 ? scl(up, -1) : up, H.colours.keel);
  }
  for (const end of [-1, 1]) {
    if (H.damage && end < 0 && hs(901, 3) < 0.5) continue; // a wreck's stern post is often gone
    let prev = at(end * 0.97, 0, -0.1);
    // the post rises with the rake of the strakes, its head a little above the sheer
    const top = sheer(end) + 0.25 + H.depth * 0.12;
    for (let k = 1; k <= 8; k++) {
      const h = (top * k) / 8;
      const t = end * (0.97 + 0.012 + reachT * Math.pow(h / sheer(end), 1.2));
      const p = at(t, 0, h);
      kit.beam(prev, p, 0.2 * Math.min(1.4, H.len / 8), 0.13 * Math.min(1.4, H.len / 8), sx, H.colours.keel);
      prev = p;
    }
  }

  // --- the strakes: lapped planks, keel to sheer
  const N = H.strakes;
  for (const sd of [1, -1]) {
    for (let k = 0; k < N; k++) {
      const u0 = k / N;
      const u1 = (k + 1) / N;
      const um = (u0 + u1) / 2;
      const tone = vary(H.colours.strake, hs(k * 7 + (sd > 0 ? 1 : 2), 5), 0.16);
      for (let i = 0; i < n; i++) {
        if (H.damage && !H.damage.strake(sd, k, i)) continue;
        const ta = tOf(i);
        const tb = tOf(i + 1);
        // the strake's lower edge stands proud of the one below (the lap): a hand outward
        const lap = 0.012 * k * Math.min(2, H.len / 6);
        const pa = skin(sd, ta, um, -lap);
        const pb = skin(sd, tb, um, -lap);
        const tm = (ta + tb) / 2;
        const e0 = skin(sd, tm, u0);
        const e1 = skin(sd, tm, u1);
        const width = Math.hypot(e1[0] - e0[0], e1[1] - e0[1], e1[2] - e0[2]) * 1.16 + 0.02;
        // the face normal: across the strake (e0->e1) crossed with along (pa->pb), outward
        let nn = norm(cross(sub(e1, e0), sub(pb, pa)));
        const mid = scl(add(pa, pb), 0.5);
        const axis = at(tm, 0, sheer(tm) * 0.5);
        if ((mid[0] - axis[0]) * nn[0] + (mid[1] - axis[1]) * nn[1] + (mid[2] - axis[2]) * nn[2] < 0) nn = scl(nn, -1);
        kit.beam(pa, pb, Math.max(0.04, width), H.plankT, nn, wetShade(mid, tone));
      }
    }
    // the gunwale along the sheer
    for (let i = 0; i < n; i++) {
      if (H.damage && !H.damage.rail(sd, i)) continue;
      const pa = skin(sd, tOf(i), 1, 0.03);
      const pb = skin(sd, tOf(i + 1), 1, 0.03);
      kit.beam(pa, pb, H.plankT * 2.2, H.plankT * 2.0, [0, 1, 0], wetShade(pa, H.colours.rib));
    }
  }

  // --- the frames: a rib at every station, inside the planking, keel to sheer
  for (let i = 1; i < n; i++) {
    const t = tOf(i);
    if (halfBeam(t) < 0.12) continue;
    for (const sd of [1, -1]) {
      const top = H.damage ? H.damage.rib(sd, i) : 1;
      if (top <= 0.02) continue;
      const segs = 6;
      let prev = skin(sd, t, 0, H.plankT + H.ribW * 0.5);
      for (let j = 1; j <= segs; j++) {
        const u = (j / segs) * top;
        const p = skin(sd, t, u, H.plankT + H.ribW * 0.5);
        const along = norm(sub(at(t + 0.05, 0, 0), at(t - 0.05, 0, 0)));
        kit.beam(prev, p, H.ribW, H.ribW * 0.85, along, wetShade(p, H.colours.rib));
        prev = p;
      }
    }
  }
  return { at, halfBeam, sheer, stations: n };
}
