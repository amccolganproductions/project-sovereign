import type { BuildingPayload, BuildingRoom, MachinePart, WallKitName } from '../../net/BackendAPI';

/**
 * DEV ONLY — a contract-shaped `payload.machine` and room kits laid into a
 * watermill's payload on the client, so the gear train and the wall kits can
 * be drawn and benched before the server writes them (`?machineFixture=
 * watermill`, optionally `&machineDrive=0..1.7`, `&machineKit=plank|
 * timber_frame|stone_timber`, `&machineStones=2`, `&machineSluice=shut`).
 * Built from what the payload already has: the exterior's wheel block (the
 * prime mover) and the mill's own rooms, so every part stands inside them.
 * A payload that already carries a machine is left alone. In a production
 * build the flag does nothing.
 */
export function applyMachineFixture(payload: BuildingPayload): void {
  if (!import.meta.env.DEV) return;
  const q = new URLSearchParams(location.search);
  const want = q.get('machineFixture');
  if (!want) return;
  if (payload.machine) {
    console.info('[machine] fixture skipped: the payload carries a machine of its own');
    return;
  }
  const lm = payload.wild_layout?.landmark ?? null;
  const wheel = (lm?.massing ?? []).find((m) => m.shape === 'wheel') as
    | { x: number; z: number; yaw?: number; r?: number; w?: number }
    | undefined;
  if (!lm || !wheel) {
    console.warn('[machine] fixture: no wheel in the landmark massing — nothing laid in');
    return;
  }
  const blobOf = (r: BuildingRoom): Record<string, unknown> => {
    const b = r.blob as unknown;
    if (typeof b === 'string') {
      try {
        return (JSON.parse(b) as Record<string, unknown>) ?? {};
      } catch {
        return {};
      }
    }
    return b && typeof b === 'object' ? (b as Record<string, unknown>) : {};
  };
  const isWild = (r: BuildingRoom) => {
    const b = blobOf(r);
    return b.room_role === 'wild' || (b.style as { wild?: unknown } | undefined)?.wild === true;
  };
  const ring = (r: BuildingRoom): [number, number][] => {
    const p = r.polygon?.[0] ?? [];
    return p.length > 1 && p[0][0] === p[p.length - 1][0] && p[0][1] === p[p.length - 1][1] ? p.slice(0, -1) : p;
  };
  const area = (pts: [number, number][]) => {
    let a = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      a += x1 * y2 - x2 * y1;
    }
    return Math.abs(a) / 2;
  };
  const inside = (pts: [number, number][], x: number, y: number) => {
    let c = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [xi, yi] = pts[i];
      const [xj, yj] = pts[j];
      if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
    }
    return c;
  };
  /** Distance from (x, y) to the ring's nearest edge. */
  const edgeDist = (pts: [number, number][], x: number, y: number) => {
    let best = Infinity;
    for (let i = 0; i < pts.length; i++) {
      const [ax, ay] = pts[i];
      const [bx, by] = pts[(i + 1) % pts.length];
      const vx = bx - ax;
      const vy = by - ay;
      const t = Math.max(0, Math.min(1, ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy || 1)));
      best = Math.min(best, Math.hypot(x - ax - vx * t, y - ay - vy * t));
    }
    return best;
  };
  const rooms = payload.rooms.filter((r) => !isWild(r) && ring(r).length >= 3);
  const mainOf = (z: number) =>
    rooms.filter((r) => r.z_level === z && !/stair/i.test(r.name)).sort((a, b) => area(ring(b)) - area(ring(a)))[0] ?? null;
  const g0 = mainOf(0);
  const g1 = mainOf(1) ?? g0;
  const g2 = mainOf(2) ?? g1;
  if (!g0 || !g1 || !g2) {
    console.warn('[machine] fixture: the mill has no ground-floor room — nothing laid in');
    return;
  }
  const R0 = ring(g0);
  const cx = R0.reduce((s, p) => s + p[0], 0) / R0.length;
  const cy = R0.reduce((s, p) => s + p[1], 0) / R0.length;
  // the wheel's axle (EX) and the way in through the wall
  const t = (((wheel.yaw ?? lm.yaw) || 0) * Math.PI) / 180;
  let ux = Math.cos(t);
  let uy = Math.sin(t);
  if ((cx - wheel.x) * ux + (cy - wheel.z) * uy < 0) {
    ux = -ux;
    uy = -uy;
  }
  const vx = -uy;
  const vy = ux;
  // where the axle comes through the wall: the first point along it inside the room
  let tw = 0;
  for (let s = 0; s < 30; s += 0.05) {
    if (inside(R0, wheel.x + ux * s, wheel.z + uy * s)) {
      tw = s;
      break;
    }
  }
  const at = (s: number, lat = 0): [number, number] => [wheel.x + ux * s + vx * lat, wheel.z + uy * s + vy * lat];
  const R = Math.max(1.5, Math.min(3.5, wheel.r ?? 2.4));
  // The hub low over the pit floor, as a real mill's is (its lower half in the wheel pit); the plan's hub is
  // where the wheel outside hangs (world/machines/drive.ts wheelHubY), so the server must sink the race to it.
  const hubH = 1.05;
  const pitR = 1.35;
  const sPit = tw + 0.6;
  const [pitX, pitY] = at(sPit);
  const wallR = 0.42;
  const sWal = sPit + 0.25 + wallR - 0.04;
  const [walX, walY] = at(sWal);
  const walH = hubH + pitR - 0.11;
  // the great spur, as big as the room lets it be
  let spurR = 1.25;
  while (spurR > 0.7 && edgeDist(R0, walX, walY) < spurR + 0.35) spurR -= 0.05;
  const nutR = 0.3;
  const nutD = spurR + 0.15 + nutR - 0.05;
  const twoPairs = q.get('machineStones') === '2';
  // a pair of stones each side of the shaft, across the mill (or one, inward)
  const dirs: [number, number][] = twoPairs ? [[vx, vy], [-vx, -vy]] : [[ux, uy]];
  const parts: MachinePart[] = [];
  const P = (o: Partial<MachinePart> & Pick<MachinePart, 'id' | 'part' | 'x' | 'y' | 'z_level' | 'h'>): void => {
    parts.push({ axis: [0, 0, 1], r: 0, len: 0, teeth: 0, from: null, ...o });
  };
  P({ id: 'wheel', part: 'waterwheel', x: wheel.x, y: wheel.z, z_level: 0, h: hubH, axis: [ux, uy, 0], r: R });
  const [shX, shY] = at((sPit + 0) / 2);
  P({ id: 'wheel_shaft', part: 'wheel_shaft', x: shX, y: shY, z_level: 0, h: hubH, axis: [ux, uy, 0], r: 0.2, len: sPit + 0.4, from: 'wheel' });
  P({ id: 'pit', part: 'pit_wheel', x: pitX, y: pitY, z_level: 0, h: hubH, axis: [ux, uy, 0], r: pitR, teeth: 48, from: 'wheel_shaft' });
  P({ id: 'wallower', part: 'wallower', x: walX, y: walY, z_level: 0, h: walH, r: wallR, teeth: 24, from: 'pit' });
  P({ id: 'upright', part: 'upright_shaft', x: walX, y: walY, z_level: 0, h: 2.0, r: 0.2, len: 4.4, from: 'wallower' });
  P({ id: 'spur', part: 'great_spur', x: walX, y: walY, z_level: 0, h: 2.9, r: spurR, teeth: 84, from: 'upright' });
  dirs.forEach(([dx, dy], i) => {
    const nx = walX + dx * nutD;
    const ny = walY + dy * nutD;
    const k = i + 1;
    P({ id: `nut${k}`, part: 'stone_nut', x: nx, y: ny, z_level: 0, h: 2.9, r: nutR, teeth: 16, from: 'spur' });
    P({ id: `runner${k}`, part: 'runner_stone', x: nx, y: ny, z_level: 1, h: 0.98, r: 0.66, from: `nut${k}` });
    P({ id: `bed${k}`, part: 'bed_stone', x: nx, y: ny, z_level: 1, h: 0.7, r: 0.68, from: null });
    P({ id: `hopper${k}`, part: 'hopper', x: nx, y: ny, z_level: 1, h: 1.95, from: null });
    // the spout comes down from under the stones; the bin stands out of the way of the train
    const sx = nx + dx * 0.5 + vx * 0.55;
    const sy = ny + dy * 0.5 + vy * 0.55;
    P({ id: `spout${k}`, part: 'meal_spout', x: sx, y: sy, z_level: 0, h: 3.15, from: null });
    let bx = sx + dx * 1.4;
    let by = sy + dy * 1.4;
    if (!inside(R0, bx, by) || edgeDist(R0, bx, by) < 0.75) {
      bx = sx;
      by = sy;
    }
    P({ id: `bin${k}`, part: 'meal_bin', x: bx, y: by, z_level: 0, h: 0.4, from: null });
  });
  // the sack hoist at the top of the mill, across from the train
  const R2 = ring(g2);
  const hx = R2.reduce((s, p) => s + p[0], 0) / R2.length;
  const hy = R2.reduce((s, p) => s + p[1], 0) / R2.length;
  P({ id: 'hoist', part: 'sack_hoist', x: hx - ux * 0.8, y: hy - uy * 0.8, z_level: g2.z_level, h: 2.55, axis: [vx, vy, 0], r: 0.17, len: 1.0, from: null });

  const drive = Number(q.get('machineDrive') ?? '1');
  payload.machine = {
    kind: want === 'windmill' ? 'windmill' : 'watermill',
    version: 1,
    parts,
    drive: Number.isFinite(drive) ? drive : 1,
    drive_reason: 'fixture',
    sluice: q.get('machineSluice') === 'shut' ? 'shut' : 'open',
    reefed: false,
  };
  // the rooms built of the kit (beside valid legacy tokens, as the server will write them)
  const kitQ = q.get('machineKit');
  const kit: WallKitName = kitQ === 'timber_frame' || kitQ === 'stone_timber' ? kitQ : 'plank';
  for (const r of rooms) {
    const b = blobOf(r);
    b.style = { floor: r.z_level <= 0 ? 'stone' : 'planks', wall: 'timber', kind: 'workshop', kit };
    r.blob = b;
  }
  // the old plan's three stand-ins for the machine (no AssetPoint for a machine part: CONTRACT 2)
  const stand = /^(drive axle|runner millstone|grain hopper|gearing shaft|packing bins)$/i;
  const before = payload.asset_points.length;
  payload.asset_points = payload.asset_points.filter((a) => !stand.test(a.name));
  console.info(
    `[machine] FIXTURE laid in: ${parts.length} parts (${dirs.length} pair${dirs.length > 1 ? 's' : ''} of stones), kit ${kit}, drive ${payload.machine.drive}, ${before - payload.asset_points.length} stand-in props dropped`,
  );
}
