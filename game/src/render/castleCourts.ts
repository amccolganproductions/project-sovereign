import type { Mesh, Scene } from '@babylonjs/core';
import type { LayoutBuilding, SettlementLayout } from '../net/BackendAPI';
import { PropKit } from '../tiers/interiorProps';
import type { DrawnDoor } from './settlementBuildings';
import { type GroundField, valueNoise } from './settlementGround';

/**
 * A CASTLE'S COURTS SEEN FROM ITS GROUNDS (PLAN_WILD W6; the user 11-17: "If you look in the interior castle
 * view, you will see that courtyard have a cobblestone look, and there are sometimes some furniture too").
 *
 * The Keep lot's served `courts` (backend keep_dims.served_courts: each grade court room's outline and the
 * pieces emit_interior stands in it, PLAN frame) in the world: the ground lays the interior's open-air stone in
 * each ring (GroundField.courtPolygon -> field U's `court` floor, the flags tile wild paints it with, which IS
 * interiorStyles paintStone), and the same pieces stand where they stand indoors, drawn by the interior's own
 * prop kit (interiorProps PropKit: its Well Head, Bench, Barrel, Training Post) - no model of their own.
 */

const DEG = Math.PI / 180;

interface ServedCourt {
  room: string;
  kind: string;
  ring: [number, number][];
  furniture: { name: string; x: number; y: number; yaw: number | null }[];
}

export interface Court {
  room: string;
  kind: string;
  /** The court's outline, world (x, z). */
  ring: [number, number][];
  /** Its pieces, world (x, z), `yaw` the drawn facing (props face +Z). */
  pieces: { name: string; x: number; z: number; yaw: number }[];
}

/** The Keep lot's served courts in the world (none from an older server, or a keep without a court). */
export function servedCourts(layout: SettlementLayout): Court[] {
  const keep = layout.buildings.find((b) => b.name === 'Keep');
  const raw = (keep as (LayoutBuilding & { courts?: unknown }) | undefined)?.courts;
  if (!keep || !Array.isArray(raw)) return [];
  // the lot's frame, as settlementBuildings' Frame(slot.x, slot.z, -angle) carries a served window or light
  const th = -(keep.angle ?? 0) * DEG;
  const c = Math.cos(th);
  const s = Math.sin(th);
  const at = (x: number, y: number): [number, number] => [keep.x + x * c + y * s, keep.z - x * s + y * c];
  const out: Court[] = [];
  for (const q of raw as ServedCourt[]) {
    if (!q || !Array.isArray(q.ring) || q.ring.length < 3) continue;
    const plan = q.ring.map(([x, y]) => [x, y] as [number, number]);
    const pieces = (q.furniture ?? []).filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y)).map((p) => {
      const [x, z] = at(p.x, p.y);
      // no facing served: InteriorTier's own guess (a piece against a wall faces away from it, else the middle)
      return { name: p.name, x, z, yaw: (typeof p.yaw === 'number' ? p.yaw : guessYaw(plan, p.x, p.y)) + th };
    });
    out.push({ room: q.room, kind: q.kind, ring: plan.map(([x, y]) => at(x, y)), pieces });
  }
  return out;
}

/** InteriorTier's yaw for a piece the furnisher sent no facing for (its drawnYaw guess), in the PLAN frame:
 *  within 1.15 m of a wall it faces into the room, square off that wall; else it faces the room's middle. */
function guessYaw(ring: [number, number][], x: number, y: number): number {
  let cx = 0;
  let cy = 0;
  for (const [px, py] of ring) {
    cx += px / ring.length;
    cy += py / ring.length;
  }
  let best = Infinity;
  let yaw = 0;
  for (let i = 0; i < ring.length; i++) {
    const [x1, y1] = ring[i];
    const [x2, y2] = ring[(i + 1) % ring.length];
    const vx = x2 - x1;
    const vy = y2 - y1;
    const l2 = vx * vx + vy * vy;
    if (l2 < 1e-6) continue;
    const t = Math.max(0, Math.min(1, ((x - x1) * vx + (y - y1) * vy) / l2));
    const px = x1 + vx * t;
    const py = y1 + vy * t;
    const d = Math.hypot(px - x, py - y);
    if (d >= best) continue;
    best = d;
    const l = Math.sqrt(l2);
    let nx = vy / l;
    let ny = -vx / l;
    if (nx * (cx - px) + ny * (cy - py) < 0) [nx, ny] = [-nx, -ny];
    yaw = Math.atan2(nx, ny);
  }
  return best < 1.15 ? yaw : Math.atan2(cx - x, cy - y);
}

/**
 * Stand the courts' pieces on the ground with the interior's prop kit, out of doors (the open-sky twins the
 * interior's courts draw). Returns their meshes, for the tier's shadow lists.
 */
export function placeCourtPieces(scene: Scene, courts: Court[], groundAt: (x: number, z: number) => number): Mesh[] {
  const meshes: Mesh[] = [];
  if (!courts.some((q) => q.pieces.length > 0)) return meshes;
  const kit = new PropKit(scene);
  kit.watchSky((m, role) => {
    if (role === 'source') meshes.push(m);
  });
  for (const q of courts) for (const p of q.pieces) kit.place(p.name, 0, p.x, groundAt(p.x, p.z), p.z, p.yaw, true);
  kit.showLevel(0);
  return meshes;
}

/** A court this small (m2) or under is a light well: paved wall to wall, as the interior shows it. */
const LIGHT_WELL = 150;
/** Flags round a door or a gate (m), the drip strip at the foot of the walls, and either side of a way. */
const DOOR_PAVE = 3.5;
const DRIP = 1.5;
const WAY_PAVE = 0.7;

/** A ring's signed distance at (x, z): negative inside (even-odd). */
function ringSd(ring: [number, number][], x: number, z: number): number {
  let d2 = Infinity;
  let inside = false;
  for (let k = 0, j = ring.length - 1; k < ring.length; j = k++) {
    const [ax, az] = ring[j];
    const ex = ring[k][0] - ax;
    const ez = ring[k][1] - az;
    const u = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / (ex * ex + ez * ez || 1)));
    d2 = Math.min(d2, (x - ax - ex * u) ** 2 + (z - az - ez * u) ** 2);
    if (az > z !== az + ez > z && x < ax + ((z - az) * ex) / (ez || 1e-12)) inside = !inside;
  }
  return inside ? -Math.sqrt(d2) : Math.sqrt(d2);
}

/**
 * Lay the courts in the ground field (after the dressing: its yards and carts stand on the ground as it lies);
 * a kitchen garden lot inside one keeps its tilled earth. A MIXED court (PLAN_CT2 R3; the user, round 6: "The WHOLE
 * courtyard being tiled is a bit monolithic ... grass sections?"): the flags round each door and the gate, along the
 * ways that cross it and in a drip strip at the walls' foot; between them turf, beaten to earth near the ways.
 */
export function layCourts(field: GroundField, courts: Court[], layout: SettlementLayout, doors: readonly DrawnDoor[] = []): void {
  if (courts.length === 0) return;
  const gates = layout.buildings.filter((b) => b.shape === 'gate').map((b) => [b.x, b.z] as [number, number]);
  const t = field.texel;
  for (const q of courts) {
    if (Math.abs(ringArea(q.ring)) <= LIGHT_WELL) {
      field.courtPolygon(q.ring);
      continue;
    }
    const mark = (field.court ??= new Uint8Array(field.W * field.H));
    const at = [...doors.map((d) => [d.x, d.z] as [number, number]).filter(([x, z]) => ringSd(q.ring, x, z) < DRIP), ...gates.filter(([x, z]) => ringSd(q.ring, x, z) < 4)];
    const xs = q.ring.map((p) => p[0]);
    const zs = q.ring.map((p) => p[1]);
    const c0 = Math.max(0, Math.floor(Math.min(...xs) / t));
    const c1 = Math.min(field.W - 1, Math.floor(Math.max(...xs) / t));
    const r0 = Math.max(0, Math.floor(Math.min(...zs) / t));
    const r1 = Math.min(field.H - 1, Math.floor(Math.max(...zs) / t));
    for (let r = r0; r <= r1; r++) {
      const z = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const x = (c + 0.5) * t;
        const sd = ringSd(q.ring, x, z);
        if (sd >= 0) continue;
        const i = r * field.W + c;
        // the paving's edge (negative: paved), ragged by a metre-scale noise so it is laid, not ruled
        let p = Math.min(-sd - DRIP, Math.min(field.cob[i], field.dirt[i]) - WAY_PAVE);
        for (const [dx, dz] of at) p = Math.min(p, Math.hypot(x - dx, z - dz) - DOOR_PAVE);
        p += (valueNoise(x / 2.3, z / 2.3, 977) - 0.5) * 0.7;
        // the flags (the interior's court stone) where the court is paved; a road's setts stay setts
        if (p < 0 && field.cob[i] >= 0) mark[i] = 1;
        field.cob[i] = Math.min(field.cob[i], Math.max(-4, p));
        // the turf between: trodden bare near the ways and doors, grass in the middle (the bailey's even wear lifted)
        const near = 1 - Math.min(1, Math.max(0, p / 5));
        const w = (0.1 + 0.55 * near * near) * (0.7 + 0.6 * valueNoise(x / 6.5, z / 6.5, 978));
        field.wear[i] = Math.max(w, field.wear[i] - 0.3);
      }
    }
  }
  for (const b of layout.buildings) {
    if (b.shape !== 'garden' || b.dropped) continue;
    const yaw = -(b.angle ?? 0) * DEG;
    const [c, s] = [Math.cos(yaw), Math.sin(yaw)];
    field.unpaveRect({ x: b.x, z: b.z, ux: c, uz: -s, vx: s, vz: c, hw: b.w / 2, hl: b.l / 2 });
  }
}

function ringArea(r: [number, number][]): number {
  let a = 0;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) a += r[j][0] * r[i][1] - r[i][0] * r[j][1];
  return a / 2;
}
