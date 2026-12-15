import { TransformNode } from '@babylonjs/core';
import type { Mesh, Scene } from '@babylonjs/core';
import type { HorseLook as ApiHorseLook } from '../net/BackendAPI';
import type { ArmsSpec } from '../ui/heraldry/index';
import { buildRoadHerd, horseLooks, type RiderHorseInput, type RoadHorseSpec } from '../world/road/roadHorse';
import { settlementKit } from './settlementKit';
import { Baker, place, railGeo, type RGB, Shaper, type V3 } from './settlementLifeProps';

/**
 * THE LORD'S MOUNT & PARTY HORSES in a town/village (OI-486, OI-692):
 * tied to a hitching rail with bridle tether ropes at every mounted arrival point
 * (`stables`, `gate`, `castle_gate`, villages). Renders the lord's named mount + up to 4
 * `party_mounts` side-by-side facing the rail in 1 `buildRoadHerd` draw + 1 rail draw.
 */

const SIDE_M = 0.25;          // horse root offset right of arrival centerline
const RAIL_STANDOFF_M = 1.35; // rail bar distance ahead of horse root (muzzle +1.21m)
const BACK_M = 3.4;           // lord's mount distance back along incoming road
const HORSE_GAP_M = 1.22;     // side-by-side spacing along the rail
const MAX_PARTY_MOUNTS = 4;
const TETHER_ROPE: RGB = [0.56, 0.47, 0.32];
const TETHER_KNOT: RGB = [0.42, 0.34, 0.22];

export interface LordsHorseArrival {
  x: number;
  z: number;
  facing: [number, number];
  at?: 'stables' | 'gate' | 'castle_gate' | string;
  mount?: ApiHorseLook | null;
  party_mounts?: ApiHorseLook[];
  /** Optional lord/house heraldic arms or `#rrggbb` tincture hex for saddlecloths. */
  arms?: ArmsSpec | null;
  clothHex?: string | null;
}

export interface LordsHorse {
  mesh: Mesh;
  railMesh: Mesh | null;
  at: [number, number];
  count: number;
  mountName?: string;
}

export function standLordsHorse(
  scene: Scene,
  arrival: LordsHorseArrival,
  groundAt: (x: number, z: number) => number,
  riderId = 'lord',
  arms?: ArmsSpec | null,
): LordsHorse | null {
  const [fx0, fz0] = arrival.facing;
  const n = Math.hypot(fx0, fz0) || 1;
  const fx = fx0 / n;
  const fz = fz0 / n;
  const rx = fz;  // right across the lane from facing (fx, fz)
  const rz = -fx;

  const lordArms = arms ?? arrival.arms ?? null;
  const party = (arrival.party_mounts ?? []).slice(0, MAX_PARTY_MOUNTS);
  const riderInputs: RiderHorseInput[] = [
    {
      id: riderId, leader: true, guard: false, coat: arrival.mount?.coat, tint: arrival.mount?.tint,
      arms: lordArms, clothHex: arrival.clothHex,
    },
    ...party.map((pm, idx) => ({
      id: pm.rider_id ?? pm.item_id ?? `${riderId}:party:${idx}`,
      leader: false, guard: !!pm.guard, coat: pm.coat, tint: pm.tint,
    })),
  ];
  const looks = horseLooks(riderInputs, lordArms);
  const count = looks.length;

  // Hitching rail runs parallel to the incoming lane (-fx, -fz) along the right verge.
  const railSide = SIDE_M + RAIL_STANDOFF_M;
  const railYaw = Math.atan2(fz, -fx);
  const totalLen = Math.max(2.0, (count - 1) * HORSE_GAP_M + 1.6);
  const midBack = BACK_M + ((count - 1) * HORSE_GAP_M) / 2;
  const bays = count <= 2
    ? [{ back: midBack, len: totalLen }]
    : [{ back: midBack - totalLen / 4, len: totalLen / 2 }, { back: midBack + totalLen / 4, len: totalLen / 2 }];

  const railBaker = new Baker();
  const bayHeights: { back: number; barY: number }[] = [];
  for (const bay of bays) {
    const bx = arrival.x + rx * railSide - fx * bay.back;
    const bz = arrival.z + rz * railSide - fz * bay.back;
    const half = bay.len / 2;
    const bayY = Math.min(groundAt(bx, bz), (groundAt(bx + fx * half, bz + fz * half) + groundAt(bx - fx * half, bz - fz * half)) / 2);
    railBaker.add(railGeo(bay.len), place(bx, bayY, bz, railYaw));
    bayHeights.push({ back: bay.back, barY: bayY + 0.96 });
  }
  const railBarYAt = (back: number): number =>
    bayHeights.reduce((a, b) => (Math.abs(back - b.back) < Math.abs(back - a.back) ? b : a)).barY;

  const baseHorseYaw = Math.atan2(rx, rz);
  const roots: TransformNode[] = [];
  const specs: RoadHorseSpec[] = [];
  const tethers = new Shaper();
  let lordX = arrival.x;
  let lordZ = arrival.z;

  for (let i = 0; i < count; i++) {
    const back = BACK_M + i * HORSE_GAP_M;
    const hx = arrival.x + rx * SIDE_M - fx * back;
    const hz = arrival.z + rz * SIDE_M - fz * back;
    const hy = groundAt(hx, hz);
    if (i === 0) { lordX = hx; lordZ = hz; }
    const yaw = baseHorseYaw + (i === 0 ? 0 : (i % 2 === 0 ? 1 : -1) * 0.06);
    const root = new TransformNode(i === 0 ? 'lordHorse:root' : `lordHorse:party:${i}`, scene);
    root.position.set(hx, hy, hz);
    root.rotation.y = yaw;
    roots.push(root);
    specs.push({ id: riderInputs[i].id, root, look: looks[i] });

    const bridle: V3 = [hx + Math.sin(yaw) * 1.12, hy + 1.48, hz + Math.cos(yaw) * 1.12];
    const kx = arrival.x + rx * railSide - fx * back;
    const kz = arrival.z + rz * railSide - fz * back;
    const ky = railBarYAt(back);
    const knot: V3 = [kx, ky, kz];
    const mid: V3 = [(bridle[0] + knot[0]) / 2, (bridle[1] + knot[1]) / 2 - 0.09, (bridle[2] + knot[2]) / 2];
    tethers.beam(bridle, mid, 0.022, TETHER_ROPE);
    tethers.beam(mid, knot, 0.022, TETHER_ROPE);
    tethers.box([kx - 0.055, ky - 0.055, kz - 0.055], [kx + 0.055, ky + 0.055, kz + 0.055], TETHER_KNOT);
  }
  railBaker.add(tethers.geo(), place(0, 0, 0));

  const herd = buildRoadHerd(scene, specs);
  if (!herd) {
    for (const r of roots) r.dispose();
    return null;
  }
  herd.step(groundAt);
  const mesh = herd.mesh;
  mesh.name = 'lordHorse';
  mesh.refreshBoundingInfo();
  mesh.isPickable = true;
  const mountName = arrival.mount?.given_name?.trim() || arrival.mount?.name?.trim() || undefined;
  mesh.metadata = { lordHorse: true, mountName, mount: arrival.mount ?? null, count };

  const railMesh = railBaker.mesh('lordHorse:rail', scene);
  if (railMesh) railMesh.material = settlementKit(scene).detailMat;

  mesh.onDisposeObservable.add(() => {
    for (const r of roots) r.dispose();
    railMesh?.dispose();
  });
  return { mesh, railMesh, at: [lordX, lordZ], count, mountName };
}
