/**
 * (PLAN_CT2 X3) A wild scene's BRIDGES: where a road crosses a river too wide to ford, db/wild_map serves the
 * crossing as `water[].bridges` (kind timber | stone, its ends `a`, `b` a little on to each bank, the road's width
 * `w`) and no ford there. They are drawn by the town's own builders (settlementBuildings' moatBridge as a river
 * span, B1's stoneBridge), the deck from bank to bank at the ground's height at either end; the walk stands on the
 * deck (`deckAt`), so the river is crossed over it, never waded. A scene with no bridges builds nothing.
 */
import type { AbstractMesh, Mesh, Scene } from '@babylonjs/core';
import type { SettlementLayout } from '../../net/BackendAPI';
import { type MoatShape, moatShape } from '../../render/castleMoat';
import { buildSettlementStructures } from '../../render/settlementBuildings';
import { type RiverBridge, riverDecksAt, riverLevelAt, stoneBridgeOf } from './fromSettlement';
import type { Heightfield } from '../Heightfield';
import { type WildLayout, lineDist } from './layout';

export interface WildBridges {
  /** The deck's top under (x, z), else null. */
  deckAt(x: number, z: number): number | null;
  /** The drawn pieces (thin-instanced: one or two draw calls for every bridge in the scene). */
  meshes: Mesh[];
  dispose(): void;
}

export function buildWildBridges(scene: Scene, L: WildLayout, heightAt: (x: number, z: number) => number): WildBridges | null {
  const spans: { sh: MoatShape; b: RiverBridge }[] = [];
  for (const w of L.water) {
    if (w.kind !== 'river' || !w.line || w.line.length < 2 || !(w.width && w.width > 0) || !w.bridges?.length) continue;
    // the river's stroke, for which end stands on a bank (moatBridge's abutment or pier)
    const sh = moatShape({ moat: { source: 'river', wet: true, closed: false, line: w.line, width: w.width, cuts: [], bridges: [] } } as unknown as SettlementLayout);
    if (!sh) continue;
    for (const c of w.bridges) {
      const b: RiverBridge = { x1: c.a[0], z1: c.a[1], x2: c.b[0], z2: c.b[1], w: Math.max(3, c.w), y1: heightAt(c.a[0], c.a[1]), y2: heightAt(c.b[0], c.b[1]) };
      if (Math.hypot(b.x2 - b.x1, b.z2 - b.z1) < 2) continue;
      if (c.kind === 'stone') stoneBridgeOf(b, riverLevelAt({ line: w.line, level: w.level, levels: w.levels }, (b.x1 + b.x2) / 2, (b.z1 + b.z2) / 2));
      sh.moat.bridges.push({ x1: b.x1, z1: b.z1, x2: b.x2, z2: b.z2, w: b.w });
      spans.push({ sh, b });
    }
  }
  if (!spans.length) return null;
  const before = new Set<AbstractMesh>(scene.meshes);
  // the builders alone: a layout with no lot, no road and no moat draws only the river spans it is handed
  const layout: SettlementLayout = { name: 'wild-bridges', kind: 'wild', size: 0, elevation_type: '', has_coast: false, has_river: true, seed: 0, buildings: [], roads: [] };
  buildSettlementStructures({ scene, layout, doors: {}, groundAt: heightAt, floorAt: heightAt, settlementType: 'Hamlet', riverBridges: spans });
  const meshes: Mesh[] = [];
  for (const m of scene.meshes.filter((x) => !before.has(x)) as Mesh[]) {
    m.isPickable = false;
    // (a source the builder left empty it has disabled: an enabled empty thin-instance source draws its unit box)
    if (m.isEnabled()) meshes.push(m);
    else m.dispose();
  }
  return {
    deckAt: riverDecksAt(spans.map(({ b }) => b)),
    meshes,
    dispose: () => { for (const m of meshes) m.dispose(); },
  };
}

/**
 * The banks under a bridge, before the ground is built: the server stamps every road's bed through the river as a
 * ford's (its banks graded down to the water, wild_map._stamp), and the water's ribbon falls to the lower bank there
 * (water.ts) - a step of white water at the deck's foot. Where a bridge carries the road, the bank strip under it
 * (from the channel's edge to 2.6 m past it, as wild_map holds every other reach) stands 0.1 m over the water
 * again; the channel's bed is left as served. Idempotent (a max), so a rebuild over the same heightfield agrees.
 */
export function seatWildBridges(hf: Heightfield, ox: number, oz: number, cell: number, L: WildLayout): void {
  for (const w of L.water) {
    if (w.kind !== 'river' || !w.line || w.line.length < 2 || !w.width || !w.bridges?.length) continue;
    const hw = w.width / 2;
    for (const c of w.bridges) {
      const len = Math.hypot(c.b[0] - c.a[0], c.b[1] - c.a[1]);
      if (len < 2) continue;
      const [ux, uz] = [(c.b[0] - c.a[0]) / len, (c.b[1] - c.a[1]) / len];
      const half = c.w / 2 + 3;
      const lift = riverLevelAt({ line: w.line, level: w.level, levels: w.levels }, (c.a[0] + c.b[0]) / 2, (c.a[1] + c.b[1]) / 2) + 0.1;
      const [x0, x1] = [Math.min(c.a[0], c.b[0]) - half, Math.max(c.a[0], c.b[0]) + half];
      const [z0, z1] = [Math.min(c.a[1], c.b[1]) - half, Math.max(c.a[1], c.b[1]) + half];
      for (let j = Math.max(0, Math.floor((z0 - oz) / cell)); j <= Math.min(hf.height - 1, Math.ceil((z1 - oz) / cell)); j++) {
        for (let i = Math.max(0, Math.floor((x0 - ox) / cell)); i <= Math.min(hf.width - 1, Math.ceil((x1 - ox) / cell)); i++) {
          const [x, z] = [ox + i * cell, oz + j * cell];
          const t = (x - c.a[0]) * ux + (z - c.a[1]) * uz;
          if (t < -2 || t > len + 2 || Math.abs(-(x - c.a[0]) * uz + (z - c.a[1]) * ux) > half) continue;
          const d = lineDist(x, z, w.line);
          if (d < hw || d > hw + 2.6) continue;
          const k = j * hf.width + i;
          hf.data[k] = Math.max(hf.data[k], lift);
        }
      }
    }
  }
}
