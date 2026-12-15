import type { LayoutRoad, SettlementLayout } from '../net/BackendAPI';
import { buildChains, chaikin, junctionStops, weldRoads } from '../world/roads';
import {
  DITCH, ESTATE_SHORE, type MoatShape, moatFlow, moatGrid, moatInside, moatPounds, moatSdf, moatShape, moatStreamArc, servedBenches,
} from './castleMoat';
import type { DrawnDoor } from './settlementBuildings';
import { GroundField, type GroundDisc, type GroundRect, convexHull, rectDistance, valueNoise } from './settlementGround';

/**
 * THE SETTLEMENT'S LAND — the road network, the terrain's base tint and the
 * ground field's composition (lanes, setts, footprints, plazas, the bailey's
 * wear, wells and moats), in one place.
 *
 * Moved out of SettlementTier.build() verbatim so a second drawer can lay the
 * same ground: the interior tier draws a castle's REAL bailey behind the keep
 * (render/castleBackdrop.ts) — the user, 2026-09-23: "It will be a bit odd if
 * you enter a castle that doesn't look like the one you just entered… I'm
 * just looking for consistency between tiers." Two copies of this would drift
 * the first time either was retuned, and the drift is exactly the bug.
 *
 * Every function here is pure layout arithmetic or writes only into the
 * GroundField it is handed; nothing touches a scene.
 */

/** Street ribbon widths by road class — the king's road earns its name. */
export const ROAD_WIDTH: Record<string, number> = {
  kings_road: 5.4,
  arterial: 3.6,
  street: 2.4,
  track: 1.3,
};
export const roadWidth = (type: string) => ROAD_WIDTH[type] ?? 2.2;

/**
 * The settlement's whole road network: the layout's roads plus a spur from
 * each front door to its nearest road (computed first so they join the
 * stamping pass), welded — spur ends and branch points become real
 * junctions, crossings split — so stamping and the ground share connected
 * geometry.
 */
export function settlementRoads(layout: SettlementLayout, doors: Record<string, [number, number]>): LayoutRoad[] {
  // A castle served on its benched ground (PLAN_WILD W5, CA2) lays NO spur: the server's ward network is the way to
  // every door (it passes each door's stand), and doorWays runs it on to the doors as drawn. A spur here was a
  // straight line blind to the buildings and the slope (the user's round-2 notes: "to the wall", "under the corner").
  if (servedBenches(layout)) return weldRoads([...layout.roads]);
  // (E6 review) nor from an estate's castle doors: doorWays runs its ways on to them as drawn
  const fort = new Set(isEstate(layout) ? layout.buildings.flatMap((b, i) => (b.fort_lot ? [b.structure_id || `lot:${i}`] : [])) : []);
  const doorEntries = Object.entries(doors).filter(([k]) => !fort.has(k));
  const spurs: LayoutRoad[] = [];
  // A spur never runs into a moat (render/castleMoat.ts): a door links to
  // the nearest road it can reach on its own side of the water, or to none.
  const moat = moatShape(layout);
  const wet = (ax: number, az: number, bx: number, bz: number): boolean => {
    if (!moat) return false;
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.75));
    for (let k = 0; k <= n; k++) {
      if (moatSdf(moat, ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n) > 0) return true;
    }
    return false;
  };
  for (const [, [dx, dz]] of doorEntries) {
    const cands: { x: number; z: number; d: number }[] = [];
    for (const r of layout.roads) {
      const vx = r.x2 - r.x1;
      const vz = r.z2 - r.z1;
      const lenSq = vx * vx + vz * vz;
      const t = lenSq === 0 ? 0 : Math.max(0, Math.min(1, ((dx - r.x1) * vx + (dz - r.z1) * vz) / lenSq));
      const px = r.x1 + vx * t;
      const pz = r.z1 + vz * t;
      cands.push({ x: px, z: pz, d: (px - dx) * (px - dx) + (pz - dz) * (pz - dz) });
    }
    cands.sort((a, b) => a.d - b.d);
    const best = cands.find((c) => c.d <= 0.8 || !wet(dx, dz, c.x, c.z)) ?? null;
    if (!best) continue;
    if (best.d > 0.8) {
      spurs.push({ x1: dx, z1: dz, x2: best.x, z2: best.z, type: 'track' });
    }
  }
  return weldRoads([...layout.roads, ...spurs]);
}

/** How far from a drawn door's sill the served network may pass and still be its way (its stand is 1.8 m out). */
const DOOR_REACH = 4.0;

/**
 * THE WAYS TO THE DRAWN DOORS (PLAN_WILD W5) on a benched castle. The served network passes each door's stand
 * (castle_grounds DOOR_STAND, in front of the SERVED door); the door the player sees is the one DRAWN
 * (settlementBuildings' drawnDoors: a house's doorstep, a keep's outermost step, a gate's arch). From the network's
 * nearest point a short way runs on to that sill, square to its face for its last metre, as the way it leaves; one
 * that would come within 0.5 m of anything standing (bar its own door's last 0.8 m) is not laid. And the keep's own
 * door is reached on setts from the king's road (the user, 11-17: "A dirt road going to the door isn't a good look,
 * especially with cobblestone going most of the way there"): the network's shortest way between them is a
 * 'street', which castle grounds pave (layLandField).
 */
export function doorWays(roads: LayoutRoad[], doors: readonly DrawnDoor[], foot: { rects: GroundRect[]; discs: GroundDisc[] }): LayoutRoad[] {
  const clear = (x: number, z: number): number => {
    let d = Infinity;
    for (const r of foot.rects) d = Math.min(d, rectDistance(r, x, z));
    for (const c of foot.discs) d = Math.min(d, Math.hypot(x - c.x, z - c.z) - c.r);
    return d;
  };
  const links: LayoutRoad[] = [];
  let main: [number, number] | null = null;
  for (const d of doors) {
    let best = { x: 0, z: 0, d: Infinity, type: '' };
    for (const r of roads) {
      const vx = r.x2 - r.x1;
      const vz = r.z2 - r.z1;
      const l2 = vx * vx + vz * vz;
      const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((d.x - r.x1) * vx + (d.z - r.z1) * vz) / l2));
      const dd = Math.hypot(r.x1 + vx * t - d.x, r.z1 + vz * t - d.z);
      if (dd < best.d) best = { x: r.x1 + vx * t, z: r.z1 + vz * t, d: dd, type: r.type };
    }
    if (best.d > DOOR_REACH) continue;
    if (d.main) main = [d.x, d.z];
    if (best.d < 0.4) continue;
    const pts: [number, number][] = [[best.x, best.z]];
    if ((best.x - d.x) * d.nx + (best.z - d.z) * d.nz > 1.3) pts.push([d.x + d.nx, d.z + d.nz]);
    pts.push([d.x, d.z]);
    let ok = true;
    for (let i = 0; i + 1 < pts.length; i++) {
      const [[ax, az], [bx, bz]] = [pts[i], pts[i + 1]];
      const n = Math.ceil(Math.hypot(bx - ax, bz - az) / 0.25);
      for (let k = 0; k <= n; k++) {
        const x = ax + ((bx - ax) * k) / n;
        const z = az + ((bz - az) * k) / n;
        if (Math.hypot(x - d.x, z - d.z) > 0.8 && clear(x, z) < 0.5) ok = false;
      }
    }
    if (!ok) continue;
    const type = best.type === 'kings_road' ? 'street' : best.type;
    // (a castle's own way: an estate draws it as the castle's, never as the county's road - fromSettlement.estateWaysOf)
    for (let i = 0; i + 1 < pts.length; i++) links.push({ x1: pts[i][0], z1: pts[i][1], x2: pts[i + 1][0], z2: pts[i + 1][1], type, castle: true });
  }
  const all = weldRoads([...roads, ...links]);
  if (!main || !all.some((r) => r.type === 'kings_road')) return all;
  // the keep's door from the king's road: Dijkstra over the welded nodes, from every node of the king's road
  const key = (x: number, z: number) => `${Math.round(x * 4)}:${Math.round(z * 4)}`;
  const adj = new Map<string, { to: string; i: number; w: number }[]>();
  const at = new Map<string, [number, number]>();
  all.forEach((r, i) => {
    const a = key(r.x1, r.z1);
    const b = key(r.x2, r.z2);
    const w = Math.hypot(r.x2 - r.x1, r.z2 - r.z1);
    at.set(a, [r.x1, r.z1]).set(b, [r.x2, r.z2]);
    adj.set(a, [...(adj.get(a) ?? []), { to: b, i, w }]).set(b, [...(adj.get(b) ?? []), { to: a, i, w }]);
  });
  const dist = new Map<string, number>();
  const via = new Map<string, { from: string; i: number }>();
  for (const r of all) if (r.type === 'kings_road') for (const k of [key(r.x1, r.z1), key(r.x2, r.z2)]) dist.set(k, 0);
  const done = new Set<string>();
  for (;;) {
    let u: string | null = null;
    for (const [k, v] of dist) if (!done.has(k) && (u === null || v < dist.get(u)!)) u = k;
    if (u === null) break;
    done.add(u);
    for (const e of adj.get(u) ?? []) {
      const nd = dist.get(u)! + e.w;
      if (nd < (dist.get(e.to) ?? Infinity)) {
        dist.set(e.to, nd);
        via.set(e.to, { from: u, i: e.i });
      }
    }
  }
  const [mx, mz] = main;
  let tgt: string | null = null;
  let near = DOOR_REACH;
  for (const [k, [x, z]] of at) {
    if (dist.has(k) && Math.hypot(x - mx, z - mz) <= near) [tgt, near] = [k, Math.hypot(x - mx, z - mz)];
  }
  for (let k = tgt; k && via.has(k); k = via.get(k)!.from) {
    const r = all[via.get(k)!.i];
    if (r.type !== 'kings_road') r.type = 'street';
  }
  return all;
}

/** A village, a hamlet or a small place builds and paves humbly. Castle
 *  grounds never do. */
/** (PLAN_ESTATES E6) A lone castle's ESTATE (kind 'estate', served under the fort's id): drawn as a town carrying its
 *  castle on the open country (withTownCastle: its lots are all the castle's), read as castle grounds wherever a
 *  scene asks "is this a castle?" - no signs, stalls or directory, never gated, the keep's door its muster door. */
export const isEstate = (layout: SettlementLayout | null | undefined): boolean => layout?.kind === 'estate';

export function isRuralLand(layout: SettlementLayout, settlementType: string): boolean {
  const isCastleGrounds = layout.kind === 'castle_grounds';
  // (E6) an estate is farmland: its earth ways are a village's, its setts only by the gate (fromSettlement.paveOf)
  if (isEstate(layout)) return true;
  return !isCastleGrounds &&
    (/village|hamlet|farm|croft/i.test(settlementType) || layout.buildings.length < 60);
}

/**
 * The terrain's vertex colour — only the BASE TINT: a slow drift between a
 * lusher and a drier green over tens of metres, stone on the steeps, sand on
 * a coast. The turf, the lanes, the setts, the trodden earth and the dark
 * foot of every wall are drawn over it per pixel by the ground shader
 * (settlementGround.ts). The old per-vertex hash speckle is gone: on a
 * town's 4 m grid it read as blotches.
 */
export function landTint(layout: SettlementLayout): (x: number, z: number, h: number, ny: number) => [number, number, number] {
  const grass: [number, number, number] = [0.47, 0.55, 0.33];
  const grassDeep: [number, number, number] = [0.38, 0.47, 0.27];
  const stone: [number, number, number] = [0.62, 0.58, 0.5];
  const sand: [number, number, number] = [0.8, 0.74, 0.58];
  const hay: [number, number, number] = [0.55, 0.55, 0.34];
  const tintSeed = (layout.seed | 0) ^ 0x5eed;
  const mix = (
    a: readonly [number, number, number],
    b: readonly [number, number, number],
    t: number,
  ): [number, number, number] => [
    a[0] + (b[0] - a[0]) * t,
    a[1] + (b[1] - a[1]) * t,
    a[2] + (b[2] - a[2]) * t,
  ];
  return (x, z, h, ny) => {
    const drift = valueNoise(x / 55, z / 55, tintSeed) * 0.7 + valueNoise(x / 17, z / 17, tintSeed + 1) * 0.3;
    let c = mix(grass, grassDeep, drift);
    c = mix(c, hay, 0.45 * Math.max(0, valueNoise(x / 90, z / 90, tintSeed + 2) - 0.45) / 0.55);
    if (ny < 0.88) c = mix(c, stone, Math.min(1, (0.88 - ny) / 0.12));
    if (layout.has_coast && h < 1.2) c = mix(sand, c, Math.max(0, h / 1.2));
    return c;
  };
}

export interface LandFieldInput {
  layout: SettlementLayout;
  /** settlementRoads(): the welded network, door spurs included. */
  roads: LayoutRoad[];
  /** What stands on the ground (buildSettlementStructures' footprints). */
  footprints: { rects: GroundRect[]; discs: GroundDisc[] };
  /** Market squares the ground paves. */
  plazas: GroundRect[];
  rural: boolean;
  /** Castle grounds (PLAN_CT2 R3) or a town (R4) on the wild renderer: wild's road shader draws the king's road the whole way, in
   *  the square and out, so the field lays it as an earth lane (the dressing keeps off it; field U never paves it). */
  kingsOnWild?: boolean;
  /** (PLAN_CT2 C1) A town castle's feed and overflow (fromSettlement.townLeats): banked as the moat's are. */
  leats?: MoatShape[];
  /** (ct2-water) Ways laid in setts whatever the place (a castle bridge's way on to its door: StructureOutput.landingWays). */
  paved?: readonly { x1: number; z1: number; x2: number; z2: number; w: number }[];
}

/**
 * Lay the ground: the streets are chained and corner-rounded as the ribbons
 * were (chains stop AT junctions so Chaikin cannot smooth a chain off its
 * node) and rasterised as signed distances, so junctions merge on their own.
 * A town paves its king's road, arterials and streets; tracks, door spurs
 * and every lane of a village stay earth. Then the foot of everything
 * standing, the paved squares, and on castle grounds the bailey's wear, the
 * wells' and the moats' muddy rims. Returns the bailey's hull (castle grounds
 * with a curtain ring), which the dressing needs for "outside".
 */
export function layLandField(field: GroundField, inp: LandFieldInput): [number, number][] | null {
  const steps = layLandFieldSteps(field, inp);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** layLandField a few chains at a time (12-02): a town's backdrop round a house (castleBackdrop) spreads it over
 *  frames. layLandField drains it at once: the same field, only when. */
export function* layLandFieldSteps(field: GroundField, inp: LandFieldInput): Generator<void, [number, number][] | null> {
  const { layout, roads: allRoads, rural } = inp;
  const isCastleGrounds = layout.kind === 'castle_grounds';
  const cobbled = (type: string) =>
    // (castle grounds: the king's road, and the way doorWays paves on from it to the keep's door)
    // (PLAN_CT2 R4: a town's king's road on wild is wild's too - setts in its heart, earth out in its fields)
    // (E6 review: an estate's keep door is reached on setts as a castle's, its other ways earth)
    isCastleGrounds ? (type === 'kings_road' && !inp.kingsOnWild) || type === 'street'
      : isEstate(layout) ? type === 'street' : !rural && type !== 'track' && !(type === 'kings_road' && inp.kingsOnWild);
  const chains = buildChains(allRoads, junctionStops(allRoads)).map((c) => ({ ...c, pts: chaikin(c.pts) }));
  let ci = 0;
  for (const ch of chains) {
    if (++ci % 8 === 0) yield;
    const hw = roadWidth(ch.type) / 2;
    const target = cobbled(ch.type) ? field.cob : field.dirt;
    const wobble = ch.type === 'track' ? 0.22 : 0.1;
    for (let i = 0; i < ch.pts.length - 1; i++) {
      const [ax, az] = ch.pts[i];
      const [bx, bz] = ch.pts[i + 1];
      field.segment(target, ax, az, bx, bz, hw, wobble, 311);
    }
  }
  yield;
  for (const p of inp.paved ?? []) field.segment(field.cob, p.x1, p.z1, p.x2, p.z2, p.w / 2, 0.1, 311);
  let fi = 0;
  for (const r of inp.footprints.rects) {
    if (++fi % 64 === 0) yield;
    field.footRect(r);
  }
  yield;
  for (const d of inp.footprints.discs) field.footDisc(d);
  for (const q of inp.plazas) {
    field.rect(field.cob, q, 6);
    field.wearRect(q, 0.55, 3);
  }
  let bailey: [number, number][] | null = null;
  if (isCastleGrounds || isEstate(layout)) {
    // The bailey: everything inside the curtain is walked, not grazed. (an estate's: its fort lots' ring, E6 review)
    const ring = layout.buildings.filter((b) => (b.shape === 'wall' || b.shape === 'tower' || b.shape === 'gate') && (isCastleGrounds || b.fort_lot));
    if (ring.length >= 3) {
      const pts: [number, number][] = [];
      for (const b of ring) {
        const yaw = (-b.angle * Math.PI) / 180;
        const c = Math.cos(yaw);
        const s = Math.sin(yaw);
        for (const [ox, oz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]] as const) {
          const lx = (ox * b.w) / 2;
          const lz = (oz * b.l) / 2;
          pts.push([b.x + lx * c + lz * s, b.z - lx * s + lz * c]);
        }
      }
      bailey = convexHull(pts);
      field.wearPolygon(bailey, 0.4, 4);
    }
  }
  if (isCastleGrounds) {
    for (const b of layout.buildings) {
      if (b.shape === 'well') field.wearDisc({ x: b.x, z: b.z, r: Math.max(b.w, b.l) / 2 }, 0.85, 2.5);
      // (a cached layout's old 'moat' lots are no water: layMoat below)
    }
    yield;
    layMoat(field, layout);
  } else if (layout.town_castle) {
    // (PLAN_CT2 T6b) a town carrying its castle: its wells' rims and its moat's banks, as the castle grounds lay theirs
    for (const b of layout.buildings) {
      if (b.fort_lot && b.shape === 'well') field.wearDisc({ x: b.x, z: b.z, r: Math.max(b.w, b.l) / 2 }, 0.85, 2.5);
    }
    yield;
    layMoat(field, layout);
    // (C1) its leats' banks too: earth down to the water, never turf painted on a channel's bed
    for (const sh of inp.leats ?? []) {
      yield;
      layMoat(field, layout, sh);
    }
  }
  return bailey;
}

/**
 * A moat in the ground field (render/castleMoat.ts): its banks are bare,
 * churned earth running down to the water, wet and dark at the waterline
 * (the field's contact term, as at a wall's foot, which also keeps the
 * dressing's trees and bushes off the bank), and under the water no lane is
 * painted — the king's road goes over on its bridge.
 */
function layMoat(field: GroundField, layout: SettlementLayout, moat: MoatShape | null = moatShape(layout)): void {
  if (!moat) return;
  const t = field.texel;
  const g = moatGrid(moat, t / 2, t / 2, t, field.W, field.H, 3);
  // (E2 moat, review 11-19) a partly wet estate moat's dry pounds are laid as the dry ditch (castleMoat.carveMoat's)
  const pd = moat.moat.dig_max !== undefined ? moatPounds(moat) : null;
  const ditchScarp = Math.min(DITCH.scarp, 0.7 * moat.half);
  // (E2b) no bank laid on a stream's own channel: a ring's stretch over it, a flowing cut's mouths
  const arc = moatStreamArc(moat);
  const flow = moatFlow(moat);
  for (let i = 0; i < g.length; i++) {
    const s = g[i];
    if (s <= -3) continue;
    if (arc || flow) {
      const [x, z] = [(i % field.W + 0.5) * t, (Math.floor(i / field.W) + 0.5) * t];
      if ((arc && arc(x, z) <= 0) || (flow && flow.off(x, z) < 0.5)) continue;
    }
    const pp = pd !== null ? pd((i % field.W + 0.5) * t, (Math.floor(i / field.W) + 0.5) * t) : null;
    const dryHere = moat.dry || !!pp?.dry;
    // (E6 look: "the water tapers to a shallow shore") its shore up to a dry pound is the shallows' pale mud, never the
    // deep bed's dark: the bed's dark eased out over the shore's run (castleMoat ESTATE_SHORE), none at the join
    const shoreK = pp && !pp.dry ? Math.max(0, 1 - pp.join / ESTATE_SHORE) : 0;
    const scarp = moat.dry || !dryHere ? moat.scarp : ditchScarp;
    // the lip rounds over at s = -MOAT.lip and the waterline is ~0.5 in.
    // Bare earth on the far bank runs well up it; on the castle's side the
    // berm is turf (player, 2026-10-18), trodden only down by the water.
    // A DRY ditch (castleMoat DITCH): turf to its lip on both sides, its
    // faces are cut rock (the ground shader, by slope), and its floor is trodden
    // earth and rubble, dark only at the foot of each face, not all over as
    // the wet bed under water is.
    // (K1: the turf runs right to a ditch's lip, the bare cut begins where
    // the ground breaks over; the shader paints its steep part as rock)
    const reachUp = dryHere || (s < 0 && s > -3 && moatInside(moat, (i % field.W + 0.5) * t, (Math.floor(i / field.W) + 0.5) * t)) ? 0.9 : 2.2;
    const w = dryHere
      ? (s > scarp + 0.3 ? 0.9 : 0.97) * Math.min(1, Math.max(0, (s + 0.45) / 0.35))
      : 0.95 * (1 - Math.min(1, Math.max(0, (-s - 0.6) / reachUp)));
    if (w > field.wear[i]) field.wear[i] = w;
    const foot = dryHere && s > 0 ? Math.abs(s - scarp) * 0.8 : Math.max(0.5 - s, shoreK * 2.5);
    if (foot < field.foot[i]) field.foot[i] = foot;
    if (s > 0) {
      field.cob[i] = 8;
      field.dirt[i] = 8;
    }
  }
}

/** Pack the field with the wear a building lends the ground round it, by
 *  the kind of place it is. */
export function packLandField(field: GroundField, layout: SettlementLayout, rural: boolean): Uint8Array {
  const isCastleGrounds = layout.kind === 'castle_grounds';
  // (E6 review: an estate's castle wears as a castle's, not a village's)
  const castle = isCastleGrounds || isEstate(layout);
  return field.pack(castle ? 0.5 : rural ? 0.36 : 0.46, rural && !castle ? 2.6 : 3.2, 1.8);
}
