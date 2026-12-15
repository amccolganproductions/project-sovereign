import type { CascadedShadowGenerator, Mesh, Observer, Scene, StandardMaterial } from '@babylonjs/core';
import { Color3 } from '@babylonjs/core';
import type { NatureSpecies } from '../../../render/natureTrees';
import type { RockLook } from '../../../render/triplanarRock';
import type { WildLayout, XZ } from '../layout';
import { insidePoly, lineDist, segDist } from '../layout';
import { atmosphereOf } from '../../../render/atmosphere';
import type { FlockPen, FlockRange, WildFlock } from './flock';
import { buildFlock } from './flock';
import type { WalkSurface } from '../waterworks';
import type { WildWaterSet } from '../water';
import { waterMaterial } from '../water';
import { layBoat } from './boat';
import type { SetPieceObstacle, ShapeGroup } from './kit';
import { SetPieceKit } from './kit';
import { layPeatBanks, layPeatStack } from './peat';
import { layRack, netMaterial } from './rack';
import { laySaltPan } from './saltpan';
import { layStoneBlocks } from './stone';
import { layWreck } from './wreck';
import { layBarrow, barrowRadius, layStandingStone } from './barrow';
import { layArms, layBrokenCart, layMounds } from './battle';
import { laySheepfold, layTent } from './fold';
import { layFelled, layLogStack, laySawpit, layStumps, layWoodpile, layChips } from './logging';
import { layRuins, ruinTreeSpot } from './ruins';
import type { MasonryLook } from './masonry';
import { RockSet, layCairn, layFragment, layTumble } from './masonry';
import { layTowerStump } from './tower';
import { VegSet } from './veg';

export type { SetPieceObstacle } from './kit';

/**
 * S3 adds the lowland's OLD PLACES, laid from the server's `site` fields as
 * the scene is built (`laySite`) and dressed by their props as they come:
 *
 *   Burial Mound     the barrow's kerb, passage and capstones (barrow.ts);
 *                    "Standing Stone" props stood in a ring round it,
 *                    "Grave Cairn" heaps (stone.ts)
 *   Watchtower Ruin  the TOWER STUMP on its knoll, its breach and spill
 *                    (tower.ts); "Ruined Wall" as the bailey's broken curtain,
 *                    "Stones" as tumble
 *   Overgrown Ruins  the hall's wall courses on `site.footprint`, the gable,
 *                    ivy, bramble, a young tree inside (ruins.ts); "Ruined
 *                    Wall" props as spills off the nearest wall
 *   Ancient Battlefield  the mounds' markers, "Rusted Arms" in the turf, the
 *                    broken cart and crows (battle.ts; the scene's "Burial
 *                    Mound" prop stands for the cart, its mounds being the
 *                    heightmap's)
 *   Logging Camp     the stumps, a felled tree, chips (laid from
 *                    `site.stumps`); "Sawpit", "Log Stack", "Woodpile"
 *                    (logging.ts)
 *   any camp         "Tent" as a hide tent, "Sheepfold" as a dry-stone fold
 *                    (fold.ts)
 *
 * A name whose context is missing (an older payload with no `site.barrow`,
 * "Stones" at a cave mouth) is left to the prop kit, as before.
 *
 * OPEN COUNTRY'S SET-PIECES — the water scenes' pieces the outdoor renderer
 * draws itself, in place of the game's old props of the same names (which
 * were placeholders: the census showed the Shipwreck as a fork of sticks):
 *
 *   "Wreck Ribs"   a 15-19 m clinker ship broken on the sand (wreck.ts)
 *   "Salt Pan"     a clay pan of brine crusting white (saltpan.ts)
 *   "Rowing Boat"  a clinker faering drawn up, bow to the water (boat.ts)
 *   "Drying Rack"  a trestle rack hung with nets (rack.ts)
 *   "Peat Stack"   a clamp or a wall stack of turves, and with the first of
 *                  them the bog's cut banks (peat.ts)
 *   "Stone Block"  a quarry's squared blocks on their bearers (stone.ts, S2)
 *   "Quarry Face", "Cave Mouth"  NOTHING, when the layout draws the real
 *                  thing (S2: `site.face` is the stepped face in the
 *                  heightmap, `site.cave` the cave in the rock behind the
 *                  site); on an older layout the prop stands as it did
 *
 * The server's prop stays the record (its AssetPoint, its place, its name in
 * the menu); the interior tier hands each one here (`place`) instead of to
 * the prop kit, and takes back the rects the walk must keep out of. Every
 * piece stands on the terrain the renderer draws (never floating, never
 * sunk but where it should be: a wreck's stern in the sand), is lit, shaded,
 * snowed on and casts like the rest of the place, and costs a handful of
 * draws for the whole scene (set-piece kit: one per kind of thing).
 */

const KEY_OF: [RegExp, string][] = [
  [/wreck ribs/i, 'wreck'],
  [/salt pan/i, 'saltpan'],
  [/rowing boat/i, 'boat'],
  [/drying rack/i, 'rack'],
  [/peat stack/i, 'peat'],
  // S3, the lowland's old places and their trades
  [/^burial mound$/i, 'barrow'],
  [/tower stump/i, 'tower'],
  [/ruined wall/i, 'ruinwall'],
  [/^stones$/i, 'stones'],
  [/standing stone/i, 'standing'],
  [/grave cairn/i, 'cairn'],
  [/rusted arms/i, 'arms'],
  [/sawpit/i, 'sawpit'],
  [/log stack/i, 'logstack'],
  [/woodpile/i, 'woodpile'],
  [/sheepfold/i, 'fold'],
  [/^tent$/i, 'tent'],
  [/stone block/i, 'stone'],
  [/quarry face/i, 'quarryface'],
  [/cave mouth/i, 'cavemouth'],
];

/** The set-piece a prop name stands for, or null. */
export function setPieceOf(name: string): string | null {
  const n = name.trim();
  for (const [re, k] of KEY_OF) if (re.test(n)) return k;
  return null;
}

/** A tree a set-piece wants the stands to draw (the young tree in a ruin). */
export interface SiteTree {
  sp: NatureSpecies;
  x: number;
  z: number;
  h: number;
}

/** The trees the site's pieces grow (the stands draw them; the pieces leave them room). */
export function siteTrees(L: WildLayout): SiteTree[] {
  const s = L.site;
  const out: SiteTree[] = [];
  if (!s) return out;
  if (s.footprint && s.footprint.length) {
    const p = ruinTreeSpot(s.footprint);
    if (p) out.push({ sp: 'birch', x: p[0], z: p[1], h: 7.5 });
  }
  if (s.knoll) {
    // a young tree seeded in the tower's floor, its crown just over the head of the wall
    out.push({ sp: 'birch', x: s.knoll.x + 0.6, z: s.knoll.z - 0.4, h: 6.5 });
  }
  return out;
}

/** The turf's green on a wall head, by month. */
function turfOf(month: number): [number, number, number] {
  const m = ((Math.round(month) - 1 + 12) % 12) + 1;
  if (m >= 4 && m <= 8) return [0.42, 0.52, 0.22];
  if (m >= 9 && m <= 10) return [0.5, 0.5, 0.26];
  return [0.5, 0.49, 0.3];
}

export class SetPieces {
  readonly kit: SetPieceKit;
  readonly rocks: RockSet;
  readonly veg: VegSet;
  private brine: ShapeGroup | null = null;
  private crust: ShapeGroup;
  private heap: ShapeGroup;
  private nets: ShapeGroup | null = null;
  private bank: ShapeGroup;
  private rings: ShapeGroup;
  private hides: ShapeGroup;
  private brineMat: StandardMaterial | null = null;
  private banksLaid = false;
  private n = 0;
  private readonly cast = new Set<Mesh>();
  private enabled = true;
  /** The common bearing of a place's pans (the first pan sets it). */
  private panAlong: [number, number] | null = null;
  /** Walk surfaces the pieces made (a low wall's head, stepped up on). */
  readonly surfaces: WalkSurface[] = [];
  /** The stone of the place's walls (its own rock, weathered). */
  readonly mason: MasonryLook;
  /** The ruin's wall lines, once laid (a "Ruined Wall" prop spills off the nearest). */
  private ruinLines: [XZ, XZ][] = [];
  private towerAt: { x: number; z: number; r: number } | null = null;
  /** THE FLOCK (setpiece/flock.ts): the pens and the grazing it is laid from, a frame after the props come. */
  private readonly flockPens: FlockPen[] = [];
  private readonly flockRanges: FlockRange[] = [];
  private flock: WildFlock | null = null;
  private flockObs: Observer<Scene> | null = null;
  private flockDue = false;
  private flockNight: boolean | null = null;
  private campFlock = false;
  /** Everything stood here (any prop the tier hands over, a piece or not): the grazing keeps off it. */
  private readonly stood: { x: number; z: number; r: number }[] = [];

  constructor(
    private readonly scene: Scene,
    private readonly L: WildLayout,
    private readonly groundAt: (x: number, z: number) => number,
    private readonly water: WildWaterSet | null,
    private readonly shadows: CascadedShadowGenerator | null,
    rockMat: StandardMaterial,
    rockLook: RockLook,
    private readonly month: number,
  ) {
    this.kit = new SetPieceKit(scene);
    this.rocks = new RockSet(scene, rockMat);
    this.veg = new VegSet(scene, month);
    this.crust = this.kit.group('saltcrust', { casts: false });
    this.heap = this.kit.group('saltheap');
    this.bank = this.kit.group('peatbank');
    this.rings = this.kit.group('woodrings', { casts: false });
    this.hides = this.kit.group('hides');
    const t = rockLook.tint;
    // weathered field stone: the place's rock, greyed and darkened by the years
    // (the kit's colours read as painted: a mid-grey stone is ~0.65 here, as the wreck's timbers are)
    const grey = (t.r + t.g + t.b) / 3;
    const lift = Math.max(1, 0.68 / Math.max(0.05, grey));
    const k = Math.min(1.2, lift) * 0.95;
    this.mason = {
      stone: [Math.min(0.9, (t.r * 0.65 + grey * 0.35) * k), Math.min(0.9, (t.g * 0.65 + grey * 0.35) * k), Math.min(0.88, (t.b * 0.65 + grey * 0.35) * k * 0.96)],
      // the core seen through a gap or at a broken end: the same stone, small and shadowed (never black)
      core: [0.5, 0.47, 0.42],
      turf: turfOf(month),
    };
    this.kit.onBuilt = (m, casts) => {
      m.isVisible = this.enabled;
      if (casts && this.shadows) {
        this.cast.add(m);
        this.shadows.addShadowCaster(m, false);
      }
    };
    this.landmarkFlock();
  }

  /** Unit direction from a point to the water: the layout's bearing, else downhill. */
  private toSea(x: number, z: number): [number, number] {
    const b = this.L.water_bearing;
    if (b !== null && b !== undefined && Number.isFinite(b)) {
      const a = (b * Math.PI) / 180;
      return [Math.sin(a), -Math.cos(a)];
    }
    const e = 8;
    const gx = this.groundAt(x + e, z) - this.groundAt(x - e, z);
    const gz = this.groundAt(x, z + e) - this.groundAt(x, z - e);
    const l = Math.hypot(gx, gz);
    return l > 0.05 ? [-gx / l, -gz / l] : [0, 1];
  }

  /** Unit direction from (x, z) toward the way in: the nearest road or path, else the first arrival, else south. */
  private toApproach(x: number, z: number): [number, number] {
    let best = Infinity;
    let at: XZ | null = null;
    for (const l of [...this.L.roads, ...this.L.paths]) {
      for (let i = 0; i + 1 < l.pts.length; i++) {
        const [ax, az] = l.pts[i];
        const [bx, bz] = l.pts[i + 1];
        const { d, t } = segDist(x, z, ax, az, bx, bz);
        if (d < best) {
          best = d;
          at = [ax + (bx - ax) * t, az + (bz - az) * t];
        }
      }
    }
    if (!at && this.L.arrivals && this.L.arrivals.length) at = this.L.arrivals[0].at;
    if (!at) return [0, 1];
    const dx = at[0] - x;
    const dz = at[1] - z;
    const l = Math.hypot(dx, dz);
    return l > 0.5 ? [dx / l, dz / l] : [0, 1];
  }

  /**
   * Lay the SITE's own pieces from the layout (S3: the barrow, the tower on its
   * knoll, the ruin's walls, the battlefield's mounds, the logging camp's
   * stumps), before any prop comes; the rects the walk must keep out of.
   */
  laySite(): SetPieceObstacle[] {
    const s = this.L.site;
    if (!s) return [];
    const out: SetPieceObstacle[] = [];
    const g = this.groundAt;
    try {
      if (s.barrow) {
        out.push(...layBarrow(this.kit, this.rocks, this.veg, s.barrow, g, 5101));
      }
      if (s.knoll) {
        const k = s.knoll;
        const door = this.toApproach(k.x, k.z);
        // the breach to one side of the way up: seen from the approach, the tower is a ruin at once
        const side = Math.sin(k.x * 1.7 + k.z * 0.9) > 0 ? 1 : -1;
        const a = Math.atan2(door[1], door[0]) + side * 1.9;
        const rOut = Math.min(3.7, Math.max(2.8, k.r * 0.4));
        this.towerAt = { x: k.x, z: k.z, r: rOut };
        out.push(...layTowerStump(this.kit, this.veg, k.x, k.z, rOut, this.mason, door, [Math.cos(a), Math.sin(a)], g, 5203, this.month));
      }
      if (s.footprint && s.footprint.length) {
        const res = layRuins(this.kit, this.veg, s.footprint, this.mason, g, 5303, this.month);
        out.push(...res.obstacles);
        this.ruinLines = res.lines;
        for (const q of res.low) this.surfaces.push({ x: q.x, z: q.z, ax: q.ax, az: q.az, hl: q.hl, hw: q.hw, y0: q.y, y1: q.y, skirt: null });
      }
      if (s.mounds && s.mounds.length) {
        out.push(...layMounds(this.kit, this.rocks, s.mounds, g, 5401));
      }
      if (s.stumps && s.stumps.length) {
        out.push(...layStumps(this.kit, this.rings, s.stumps, g, 5501));
        // the last tree they felled lies along the clearing from its stump, the outermost
        const c = this.L.center;
        let far = s.stumps[0];
        for (const st of s.stumps) if (Math.hypot(st.x - c[0], st.z - c[1]) > Math.hypot(far.x - c[0], far.z - c[1])) far = st;
        const dx = far.x - c[0];
        const dz = far.z - c[1];
        const l = Math.hypot(dx, dz) || 1;
        // along the clearing's edge, a tangent, so it lies in the open and not through the wood
        out.push(...layFelled(this.kit, this.rings, far, [-dz / l, dx / l], g, 5507));
        for (const st of s.stumps) layChips(this.kit, st.x, st.z, 1.4, 14, g, Math.round(st.x * 7 + st.z * 3));
      }
    } catch (err) {
      // a site that will not build must not take the scene with it
      console.error(`[wild] the ${s.kind}'s site pieces failed:`, err);
    }
    this.commitAll();
    return out;
  }

  /**
   * The landmark's own pens (the shepherd's hurdle fold, `landmark.pens`): sheep in
   * the fold and a few out on the turf about it. From the constructor: a landmark's
   * layout carries its pens, no prop is needed to know them (and an old world's
   * cached layout has them too).
   */
  private landmarkFlock(): void {
    const lm = this.L.landmark;
    if (!lm?.pens?.length) return;
    let k = 0;
    for (const p of lm.pens) {
      if (!p.poly || p.poly.length < 4) continue;
      const [a, b, c, d] = p.poly;
      const lx = b[0] - a[0];
      const lz = b[1] - a[1];
      const ll = Math.hypot(lx, lz);
      const nx = d[0] - a[0];
      const nz = d[1] - a[1];
      const nl = Math.hypot(nx, nz);
      if (ll < 2 || nl < 2) continue;
      // the server's rect: a -> b its long side, a -> d toward the side the hay rack stands
      // 0.5 m in from (db/landmark_plans.exterior_of): the sheep keep a pace off it
      const back = 0.35;
      const cx = (a[0] + b[0] + c[0] + d[0]) / 4 - (nx / nl) * back;
      const cz = (a[1] + b[1] + c[1] + d[1]) / 4 - (nz / nl) * back;
      const hw = ll / 2;
      const hl = nl / 2 - back;
      const n = Math.max(3, Math.min(8, Math.round((ll * nl) / 13)));
      this.flockPens.push({ x: cx, z: cz, ux: lx / ll, uz: lz / ll, hw, hl, n: n - (k % 2) });
      this.flockRanges.push({ x: cx, z: cz, r0: Math.max(hw, hl) + 3, r1: Math.max(hw, hl) + 17, n: 4 + (k % 2) });
      k++;
    }
    if (this.flockPens.length) this.wantFlock();
  }

  /** A dry-stone "Sheepfold" (the grazing pasture's): its flock in it and out on the pasture. */
  private foldFlock(x: number, z: number, seed: number): void {
    // laySheepfold's wall stands 4.2-5.0 m out: the flock keeps inside 3.1 m of the centre
    const h = 3.1 * Math.SQRT1_2;
    this.flockPens.push({ x, z, ux: 1, uz: 0, hw: h, hl: h, n: 4 + (seed % 2) });
    this.flockRanges.push({ x, z, r0: 7, r1: 24, n: 6 });
    this.stood.push({ x, z, r: 5.8 });
    this.wantFlock();
  }

  /** The drovers' flock about a nomad camp (the county map draws the camp with its sheep). */
  private nomadFlock(): void {
    if (this.campFlock) return;
    this.campFlock = true;
    const [cx, cz] = this.L.center;
    this.flockRanges.push({ x: cx, z: cz, r0: 17, r1: 36, n: 8 });
    this.wantFlock();
  }

  /** Lay the flock on the next frame (the tier hands its props over in one go: all stood by then). */
  private wantFlock(): void {
    if (this.flockDue) return;
    this.flockDue = true;
    this.scene.onBeforeRenderObservable.addOnce(() => {
      this.flockDue = false;
      try {
        this.layFlock();
      } catch (err) {
        console.error('[wild] the flock failed:', err);
      }
    });
  }

  private layFlock(): void {
    this.flock?.dispose();
    this.flock = null;
    const L = this.L;
    const g = this.groundAt;
    const lm = L.landmark;
    const pens = this.flockPens;
    const [ox, oz] = L.center;
    const clear = (x: number, z: number, r: number): boolean => {
      if (Math.abs(x - ox) > L.heart - 3 || Math.abs(z - oz) > L.heart - 3) return false;
      // out of every pen (a penned sheep never asks)
      for (const p of pens) {
        const dx = x - p.x;
        const dz = z - p.z;
        const u = dx * p.ux + dz * p.uz;
        const v = -dx * p.uz + dz * p.ux;
        if (Math.abs(u) < p.hw + 0.9 + r && Math.abs(v) < p.hl + 0.9 + r) return false;
      }
      if (lm) {
        const fp = lm.footprint;
        if (fp.length >= 3 && (insidePoly(x, z, fp) || lineDist(x, z, [...fp, fp[0]]) < 1.6 + r)) return false;
        if (Math.hypot(x - lm.door[0], z - lm.door[1]) < 3.5) return false;
      }
      for (const q of this.stood) if (Math.hypot(x - q.x, z - q.z) < q.r + r) return false;
      for (const s of L.stands) if (s.density > 0.2 && Math.hypot(x - s.x, z - s.z) < s.r * 0.9) return false;
      for (const k of L.rocks) if (Math.hypot(x - k.x, z - k.z) < k.r + r + 0.4) return false;
      if (L.cliff && L.cliff.length > 1 && lineDist(x, z, L.cliff) < 6) return false;
      const y = g(x, z);
      const w = this.water?.waterAt(x, z);
      if (w && w.level > y - 0.3) return false;
      if (L.sea_level !== null && y < L.sea_level + 0.4) return false;
      // turf a sheep would stand on: not a bank or a scar
      const e = 0.8;
      const grade = Math.hypot(g(x + e, z) - g(x - e, z), g(x, z + e) - g(x, z - e)) / (2 * e);
      return grade < 0.6;
    };
    const seed = Math.round(Math.abs(ox) * 7 + Math.abs(oz) * 13) + pens.length * 31 + 5;
    this.flock = buildFlock(this.scene, pens, this.flockRanges, g, clear, seed);
    if (!this.flock) return;
    const m = this.flock.mesh;
    m.isVisible = this.enabled;
    if (this.shadows) this.shadows.addShadowCaster(m, false);
    this.flockNight = null;
    if (!this.flockObs) {
      this.flockObs = this.scene.onBeforeRenderObservable.add(() => {
        const f = this.flock;
        if (!f) return;
        // grazers go in after dark; the penned stay where they stand
        const night = (atmosphereOf(this.scene)?.state.night ?? 0) > 0.6;
        if (night !== this.flockNight) {
          this.flockNight = night;
          f.setNight(night);
        }
        f.step(performance.now() / 1000);
      });
    }
  }

  /**
   * Lay the set-piece for a prop named `name` at (x, z) (the tier's frame,
   * the layout's), facing `yaw` (the server's, Babylon's sense). Null when the
   * name is not a set-piece (the prop kit draws it); else the rects the walk
   * must keep out of.
   */
  place(name: string, x: number, z: number, yaw: number): SetPieceObstacle[] | null {
    // (every prop of the place comes through here, a piece or not: the flock keeps off them all; a fire's
    // reach covers the bedrolls and benches round it, which the tier lays itself)
    this.stood.push({ x, z, r: /campfire/i.test(name) ? 4.2 : /tent|cart/i.test(name) ? 2.8 : /hurdle/i.test(name) ? 0.8 : 1.4 });
    if (/^tent$/i.test(name.trim()) && /nomad/i.test(`${this.L.kind} ${this.L.site?.kind ?? ''}`)) this.nomadFlock();
    const key = setPieceOf(name);
    if (!key) return null;
    const site = this.L.site ?? null;
    const sk = site?.kind ?? '';
    const ruinish = sk === 'Overgrown Ruins' || sk === 'Watchtower Ruin';
    // names whose piece needs its site (or a ruin to fall from): else the prop kit's, as before
    if (key === 'barrow' && !site?.barrow && !site?.mounds?.length) return null;
    if (key === 'stones' && !ruinish) return null;
    // the real face and the real cave are the layout's: their placeholder props stand down (none on an older layout)
    if (key === 'quarryface') return this.L.site?.face ? [] : null;
    if (key === 'cavemouth') return this.L.site?.cave ? [] : null;
    const seed = 1 + this.n++ * 7919 + Math.round(Math.abs(x) * 13 + Math.abs(z) * 31);
    let out: SetPieceObstacle[] = [];
    const g = this.groundAt;
    try {
      if (key === 'wreck') out = layWreck(this.kit, x, z, this.toSea(x, z), this.groundAt, seed);
      else if (key === 'boat') out = layBoat(this.kit, x, z, this.toSea(x, z), this.groundAt, seed);
      else if (key === 'saltpan') {
        if (!this.panAlong) {
          const s = this.toSea(x, z);
          this.panAlong = [-s[1], s[0]];
        }
        out = laySaltPan(this.kit, { brine: this.brineGroup(), crust: this.crust, heap: this.heap }, x, z, this.panAlong, this.groundAt, seed);
      } else if (key === 'rack') out = layRack(this.kit, this.netGroup(), x, z, yaw, this.groundAt, seed);
      else if (key === 'stone') out = layStoneBlocks(this.kit, x, z, yaw, this.groundAt, seed);
      else if (key === 'peat') {
        out = layPeatStack(this.kit, x, z, yaw, this.groundAt, seed);
        if (!this.banksLaid) {
          this.banksLaid = true;
          out.push(...layPeatBanks(this.kit, this.bank, this.L, this.groundAt, 4211));
        }
      } else if (key === 'barrow') {
        // the barrow itself is the site's (laySite); on a battlefield the prop is the broken cart
        if (!site?.barrow) out = layBrokenCart(this.kit, x, z, g, seed);
      } else if (key === 'tower') {
        // on its knoll it is the site's; an older payload's stump stands where the prop is
        if (!site?.knoll) {
          const door = this.toApproach(x, z);
          const a = Math.atan2(door[1], door[0]) + 2;
          this.towerAt = { x, z, r: 2.9 };
          out = layTowerStump(this.kit, this.veg, x, z, 2.9, this.mason, door, [Math.cos(a), Math.sin(a)], g, seed, this.month);
        }
      } else if (key === 'ruinwall') out = this.ruinWall(x, z, yaw, seed);
      else if (key === 'stones') layTumble(this.kit, x, z, 1.7, 26, this.mason, g, seed);
      else if (key === 'standing') out = this.standingStone(x, z, seed);
      else if (key === 'cairn') out = layCairn(this.rocks, x, z, 1.3 + (seed % 5) * 0.1, 0.75 + (seed % 7) * 0.06, g, seed);
      else if (key === 'arms') layArms(this.kit, x, z, g, seed);
      else if (key === 'sawpit') out = laySawpit(this.kit, this.rings, x, z, yaw, g, seed);
      else if (key === 'logstack') out = layLogStack(this.kit, this.rings, x, z, yaw, g, seed);
      else if (key === 'woodpile') out = layWoodpile(this.kit, x, z, yaw, g, seed);
      else if (key === 'fold') {
        out = laySheepfold(this.kit, x, z, yaw, this.mason, g, seed);
        this.foldFlock(x, z, seed);
      }
      else if (key === 'tent') out = layTent(this.kit, this.hides, x, z, yaw, g, seed);
    } catch (err) {
      // a set-piece that will not build must not take the scene with it; the
      // walk still keeps a body's width off the spot
      console.error(`[wild] set-piece '${name}' failed:`, err);
      out = [{ x, z, hw: 0.6, hl: 0.6, yaw: 0 }];
    }
    this.commitAll();
    return out;
  }

  /** A "Ruined Wall" prop: off a ruin's wall a spill; by a tower a stretch of its broken curtain; else a freestanding run. */
  private ruinWall(x: number, z: number, yaw: number, seed: number): SetPieceObstacle[] {
    const g = this.groundAt;
    if (this.ruinLines.length) {
      // the nearest wall line: its stone lies spilled toward where the prop stands
      let best = Infinity;
      let foot: XZ = [x, z];
      for (const [a, b] of this.ruinLines) {
        const q = segDist(x, z, a[0], a[1], b[0], b[1]);
        if (q.d < best) {
          best = q.d;
          foot = [a[0] + (b[0] - a[0]) * q.t, a[1] + (b[1] - a[1]) * q.t];
        }
      }
      const dx = x - foot[0];
      const dz = z - foot[1];
      const l = Math.hypot(dx, dz) || 1;
      const cx = foot[0] + (dx / l) * Math.min(1.6, best);
      const cz = foot[1] + (dz / l) * Math.min(1.6, best);
      layTumble(this.kit, cx, cz, 1.8, 30, this.mason, g, seed, [dx / l, dz / l]);
      return [];
    }
    let along: [number, number] = [Math.cos(yaw), -Math.sin(yaw)];
    let px = x;
    let pz = z;
    const kn = this.L.site?.knoll;
    const tw = this.towerAt ?? (kn ? { x: kn.x, z: kn.z, r: 3.3 } : null);
    if (tw) {
      // the curtain round the knoll: tangent to the tower, and never into it
      let dx = x - tw.x;
      let dz = z - tw.z;
      let d = Math.hypot(dx, dz) || 1;
      if (d < tw.r + 3) {
        dx = (dx / d) * (tw.r + 3);
        dz = (dz / d) * (tw.r + 3);
        d = tw.r + 3;
      }
      px = tw.x + dx;
      pz = tw.z + dz;
      along = [-dz / d, dx / d];
    }
    const len = 3.5 + (seed % 13) * 0.3;
    const res = layFragment(this.kit, px, pz, along, len, 1.1 + (seed % 7) * 0.12, this.mason, g, seed);
    for (const q of res.low) this.surfaces.push({ x: q.x, z: q.z, ax: q.ax, az: q.az, hl: q.hl, hw: q.hw, y0: q.y, y1: q.y, skirt: null });
    return res.obstacles;
  }

  /** A "Standing Stone": at a barrow, stood in a ring round its ditch at the prop's bearing; else where it is. */
  private standingStone(x: number, z: number, seed: number): SetPieceObstacle[] {
    const b = this.L.site?.barrow;
    if (b) {
      const ang = Math.atan2(z - b.z, x - b.x);
      const d = barrowRadius(b, ang) + 2.4 + 2.6;
      const px = b.x + Math.cos(ang) * d;
      const pz = b.z + Math.sin(ang) * d;
      // set broadside to the mound, as a ring's stones are: its width along the ring's tangent
      return layStandingStone(this.rocks, px, pz, this.groundAt, seed, -Math.atan2(Math.cos(ang), -Math.sin(ang)));
    }
    return layStandingStone(this.rocks, x, z, this.groundAt, seed);
  }

  /** After something else drew into the kit (the landmark's water works, the lowland's dressing): push it and let it cast. */
  commitDrawn(): void {
    this.commitAll();
  }

  private commitAll(): void {
    this.kit.commit();
    this.rocks.commit();
    this.veg.commit();
    for (const m of [...this.rocks.meshes(), ...this.veg.meshes()]) m.isVisible = this.enabled;
    this.castNew();
  }

  private brineGroup(): ShapeGroup {
    if (this.brine) return this.brine;
    let mat: StandardMaterial | undefined;
    if (this.water) {
      const { mat: m, plugin } = waterMaterial(this.scene, 'mat:wild:brine', this.water.tex, 2, this.water.sky, this.water.hRect);
      // brine over grey clay: pale, a little green, holding the sky; salt water does not freeze
      plugin.deep = new Color3(0.33, 0.37, 0.35);
      plugin.shallow = new Color3(0.47, 0.5, 0.46);
      plugin.f0 = 0.05;
      this.brineMat = m;
      mat = m;
    }
    this.brine = this.kit.group('brine', { mat, casts: false });
    return this.brine;
  }

  private netGroup(): ShapeGroup {
    if (!this.nets) this.nets = this.kit.group('nets', { mat: netMaterial(this.scene), casts: false, uvs: true });
    return this.nets;
  }

  /** Everything of the pieces that casts (the kit's, the stones', the humps of growth). */
  casters(): Mesh[] {
    return [...this.kit.casters(), ...this.rocks.meshes(), ...this.veg.casters()];
  }

  private castNew(): void {
    if (!this.shadows) return;
    for (const m of this.casters()) {
      if (this.cast.has(m) || !m.isEnabled(false)) continue;
      this.cast.add(m);
      this.shadows.addShadowCaster(m, false);
    }
  }

  meshes(): Mesh[] {
    return [...this.kit.meshes(), ...this.rocks.meshes(), ...this.veg.meshes()];
  }

  setEnabled(on: boolean): void {
    this.enabled = on;
    // isVisible, not enabled: an empty bucket is kept disabled by the kit
    for (const m of this.meshes()) m.isVisible = on;
    if (this.flock) this.flock.mesh.isVisible = on;
  }

  dispose(): void {
    if (this.flockObs) this.scene.onBeforeRenderObservable.remove(this.flockObs);
    this.flockObs = null;
    this.flock?.dispose();
    this.flock = null;
    this.kit.dispose();
    this.rocks.dispose();
    this.veg.dispose();
    this.brineMat?.dispose();
  }
}
