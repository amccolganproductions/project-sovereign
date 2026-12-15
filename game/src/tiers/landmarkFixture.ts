import type { BuildingAsset, BuildingPayload, BuildingRoom, LandmarkRoof, WallKitName } from '../net/BackendAPI';

/**
 * DEV ONLY — contract-shaped P1 landmark data laid into a v1 landmark's
 * payload on the client (logs/poi-p1/CONTRACT.md sections 1-3), so the wall
 * kits, the roof seen from inside and the rafter-hung props can be drawn and
 * benched before the server writes them, as the mill slice did with
 * `?machineFixture=`.
 *
 *   ?landmarkFixture=1             the kind's own kit, roof and props
 *   &landmarkKit=log|wattle|drystone|turf|cob|plank|timber_frame|stone_timber
 *                  |mix (the kind's kit, then drystone, turf, cob room by room)
 *   &landmarkMode=gable|lean_to    the roof's shape over every roofed room
 *   &landmarkRoof=thatch|shingle|slate|turf|tile
 *
 * Built only from what the payload already has: the landmark's own rooms (a
 * roof over each enclosed top-storey room, its ridge along the room's long
 * axis) and asset points added inside them. A payload that already carries
 * `landmark_roofs` is left alone. In a production build the flag does nothing.
 */

const KIND_KIT: Record<string, WallKitName> = {
  "Hunter's Cabin": 'log',
  "Ranger's Outpost": 'log',
  'Alpine Cabin': 'drystone',
  "Shepherd's Hut": 'wattle',
  'Fishing Shack': 'wattle',
  'Ferry Crossing': 'plank',
  "Charcoal Burner's Kiln": 'wattle',
  'Mine Shaft': 'drystone',
  "Swamp Witch's Hut": 'wattle',
  "Smuggler's Cove": 'plank',
  'Bandit Hideout': 'turf',
  'Iron Bog': 'turf',
};
const KIND_ROOF: Record<string, LandmarkRoof['material']> = {
  "Hunter's Cabin": 'shingle',
  "Shepherd's Hut": 'thatch',
  'Fishing Shack': 'thatch',
  'Alpine Cabin': 'slate',
  'Bandit Hideout': 'turf',
  'Iron Bog': 'turf',
};
/** The kinds whose exterior is mono-pitched (world/wild/landmark.ts). */
const LEAN_TO = new Set(['Fishing Shack', 'Ferry Crossing']);
const KITS: WallKitName[] = ['plank', 'timber_frame', 'stone_timber', 'log', 'wattle', 'drystone', 'turf', 'cob'];
const ROOFS: LandmarkRoof['material'][] = ['thatch', 'shingle', 'slate', 'turf', 'tile'];

const blobOf = (r: { blob?: unknown }): Record<string, unknown> => {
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

const ringOf = (r: BuildingRoom): [number, number][] => {
  const p = r.polygon?.[0] ?? [];
  return p.length > 1 && p[0][0] === p[p.length - 1][0] && p[0][1] === p[p.length - 1][1] ? p.slice(0, -1) : p;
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

/**
 * The exterior's kit (`wild_layout.landmark.kit` / `kit_upper`, Argon P1 diff
 * F8.2) as the server will send it, read off the rooms' own `style.kit`
 * where the layout does not name one yet: the grade storey's kit, and the
 * top storey's where it differs.
 */
function fixtureExteriorKit(payload: BuildingPayload): void {
  const lm = payload.wild_layout?.landmark;
  if (!lm || lm.kit) return;
  const kitOf = (r: BuildingRoom): WallKitName | null => {
    const k = (blobOf(r).style as { kit?: unknown } | undefined)?.kit;
    return typeof k === 'string' && KITS.includes(k as WallKitName) ? (k as WallKitName) : null;
  };
  const kitted = payload.rooms.filter((r) => r.z_level >= 0 && kitOf(r));
  if (kitted.length === 0) return;
  const lo = Math.min(...kitted.map((r) => r.z_level));
  const hi = Math.max(...kitted.map((r) => r.z_level));
  const ground = kitOf(kitted.find((r) => r.z_level === lo)!)!;
  const upper = kitOf(kitted.find((r) => r.z_level === hi)!)!;
  lm.kit = ground;
  if (upper !== ground) lm.kit_upper = upper;
  console.info(`[landmark] fixture: exterior kit ${ground}${upper !== ground ? ` / ${upper} above` : ''}`);
}

export function applyLandmarkFixture(payload: BuildingPayload): void {
  if (!import.meta.env.DEV) return;
  const q = new URLSearchParams(location.search);
  if (!q.get('landmarkFixture')) return;
  if (payload.building.landmark_roofs && payload.building.landmark_roofs.length > 0) {
    console.info('[landmark] fixture skipped: the payload carries landmark_roofs of its own');
    fixtureExteriorKit(payload);
    return;
  }
  const kind = payload.scene?.kind ?? payload.building.name;
  const kitQ = q.get('landmarkKit') as WallKitName | null;
  const kit: WallKitName = kitQ && KITS.includes(kitQ) ? kitQ : (KIND_KIT[kind] ?? 'log');
  const roofQ = q.get('landmarkRoof') as LandmarkRoof['material'] | null;
  const material = roofQ && ROOFS.includes(roofQ) ? roofQ : (KIND_ROOF[kind] ?? 'thatch');
  const modeQ = q.get('landmarkMode');
  const mode: LandmarkRoof['mode'] = modeQ === 'gable' || modeQ === 'lean_to' ? modeQ : LEAN_TO.has(kind) ? 'lean_to' : 'gable';

  const isWild = (r: BuildingRoom) => {
    const b = blobOf(r);
    return b.room_role === 'wild' || (b.style as { wild?: unknown } | undefined)?.wild === true;
  };
  const isOpen = (r: BuildingRoom) => {
    const b = blobOf(r);
    const role = String(b.room_role ?? '');
    return /stair|court|yard/i.test(role) || /stair|court|yard|landing/i.test(r.name);
  };
  const rooms = payload.rooms.filter((r) => !isWild(r) && r.z_level >= 0 && ringOf(r).length >= 3);
  // Every enclosed room is built of the kit (beside its legacy tokens).
  const mix: WallKitName[] = [kit, 'drystone', 'turf', 'cob'];
  let nth = 0;
  for (const r of rooms) {
    if (isOpen(r)) continue;
    const b = blobOf(r);
    const st = (b.style && typeof b.style === 'object' ? b.style : {}) as Record<string, unknown>;
    const k = q.get('landmarkKit') === 'mix' ? mix[nth++ % mix.length] : kit;
    b.style = { floor: st.floor ?? 'planks', wall: st.wall ?? 'timber', kind: st.kind ?? 'hall', ...st, kit: k };
    r.blob = b;
  }
  // A roof over every enclosed top-storey room with no room above it.
  const roofs: LandmarkRoof[] = [];
  const roofed: { room: BuildingRoom; roof: LandmarkRoof }[] = [];
  for (const r of rooms) {
    if (isOpen(r)) continue;
    const ring = ringOf(r);
    const cx = ring.reduce((s, p) => s + p[0], 0) / ring.length;
    const cy = ring.reduce((s, p) => s + p[1], 0) / ring.length;
    if (rooms.some((o) => o.z_level > r.z_level && inside(ringOf(o), cx, cy))) continue;
    // the ridge along the room's longest edge
    let ux = 1;
    let uy = 0;
    let best = -1;
    for (let i = 0; i < ring.length; i++) {
      const [x1, y1] = ring[i];
      const [x2, y2] = ring[(i + 1) % ring.length];
      const l = Math.hypot(x2 - x1, y2 - y1);
      if (l > best) {
        best = l;
        ux = (x2 - x1) / l;
        uy = (y2 - y1) / l;
      }
    }
    const vx = -uy;
    const vy = ux;
    let u0 = Infinity;
    let u1 = -Infinity;
    let v0 = Infinity;
    let v1 = -Infinity;
    for (const [x, y] of ring) {
      const u = x * ux + y * uy;
      const v = x * vx + y * vy;
      u0 = Math.min(u0, u);
      u1 = Math.max(u1, u);
      v0 = Math.min(v0, v);
      v1 = Math.max(v1, v);
    }
    const at = (u: number, v: number): [number, number] => [
      Math.round((ux * u + vx * v) * 1000) / 1000,
      Math.round((uy * u + vy * v) * 1000) / 1000,
    ];
    const span = v1 - v0;
    const key = String(blobOf(r).plan_key ?? r.id);
    const roof: LandmarkRoof = {
      room_key: key,
      mode,
      ring: ring.map(([x, y]) => [x, y] as [number, number]),
      ridge: mode === 'gable' ? [at(u0, (v0 + v1) / 2), at(u1, (v0 + v1) / 2)] : null,
      high_edge: mode === 'lean_to' ? [at(u0, v1), at(u1, v1)] : null,
      eave_h: 3.0,
      rise: mode === 'gable' ? Math.min(2.2, span * 0.5) : Math.min(1.6, span * 0.32),
      material,
    };
    // A room the fixture names by id needs that id as its plan key.
    if (!blobOf(r).plan_key) {
      const b = blobOf(r);
      b.plan_key = key;
      r.blob = b;
    }
    roofs.push(roof);
    roofed.push({ room: r, roof });
  }
  payload.building.landmark_roofs = roofs;

  // The contract's new pieces, in the largest roofed room.
  const area = (pts: [number, number][]) => {
    let a = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      a += x1 * y2 - x2 * y1;
    }
    return Math.abs(a) / 2;
  };
  // the living room: the roofed room most furnished (then the largest)
  const furnished = (r: BuildingRoom) => payload.asset_points.filter((p) => p.room_id === r.id).length;
  const host = roofed.sort((a, b) =>
    furnished(b.room) - furnished(a.room) || area(ringOf(b.room)) - area(ringOf(a.room)))[0];
  let added = 0;
  if (host) {
    const r = host.room;
    const ring = ringOf(r);
    const cx = ring.reduce((s, p) => s + p[0], 0) / ring.length;
    const cy = ring.reduce((s, p) => s + p[1], 0) / ring.length;
    const add = (name: string, x: number, y: number, yaw: number, hang = false) => {
      const a: BuildingAsset = {
        id: `fixture:p1:${added++}`,
        name,
        room_id: r.id,
        z_level: r.z_level,
        local_x: x,
        local_y: y,
        yaw,
        ...(hang ? { blob: { hang: true } } : {}),
      };
      payload.asset_points.push(a);
    };
    // Rafter-hung, along the ridge (or the high edge), half a metre off it.
    const line = host.roof.ridge ?? host.roof.high_edge;
    if (line) {
      const [[ax, ay], [bx, by]] = line;
      const lx = bx - ax;
      const ly = by - ay;
      const ll = Math.hypot(lx, ly) || 1;
      const nx = -ly / ll;
      const ny = lx / ll;
      // toward the room's middle
      const s = (cx - ax) * nx + (cy - ay) * ny >= 0 ? 1 : -1;
      const off = host.roof.mode === 'gable' ? 0.7 : 1.1;
      const hung = ['Hung Ham', 'Hanging Herbs', 'Hung Pelts', 'Hung Traps'];
      hung.forEach((name, i) => {
        const t = (i + 1) / (hung.length + 1);
        const side = host.roof.mode === 'gable' ? (i % 2 === 0 ? 1 : -1) : 1;
        add(name, ax + lx * t + nx * s * off * side, ay + ly * t + ny * s * off * side, Math.atan2(lx, ly), true);
      });
    }
    // Wall pieces and floor pieces against the room's edges, facing in.
    const against = (edge: number, t: number, depth: number): [number, number, number] => {
      const [x1, y1] = ring[edge % ring.length];
      const [x2, y2] = ring[(edge + 1) % ring.length];
      const ex = x2 - x1;
      const ey = y2 - y1;
      const el = Math.hypot(ex, ey) || 1;
      let nx = -ey / el;
      let ny = ex / el;
      const px = x1 + ex * t;
      const py = y1 + ey * t;
      if ((cx - px) * nx + (cy - py) * ny < 0) {
        nx = -nx;
        ny = -ny;
      }
      return [px + nx * depth, py + ny * depth, Math.atan2(nx, ny)];
    };
    // depth: off the ring line (a wall's inner face is 0.17 m in)
    const wall: [string, number, number, number][] = [
      ['Cloak Pegs', 0, 0.3, 0.2],
      ['Tally Board', 1, 0.3, 0.2],
      ['Stretched Pelt Frame', 2, 0.35, 0.4],
      ['Cheese Rack', 3, 0.35, 0.41],
      ['Water Butt', 0, 0.82, 0.65],
      ['Butter Churn', 2, 0.75, 0.5],
      ['Grindstone', 3, 0.75, 0.75],
    ];
    for (const [name, edge, t, depth] of wall) {
      const [x, y, yaw] = against(edge, t, depth);
      add(name, x, y, yaw);
    }
  }
  console.info(
    `[landmark] FIXTURE laid in (${kind}): kit ${kit}, ${roofs.length} ${mode} roof(s) of ${material}, ${added} props`,
  );
  fixtureExteriorKit(payload);
}
