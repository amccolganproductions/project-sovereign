import { Color3, MeshBuilder, StandardMaterial, type Mesh, type Scene } from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import { outdoorsOf } from './outdoors';
import { PALETTE, rawImageProcessing } from './palette';
import { buildSettlementStructures } from './settlementBuildings';
import type { KeepLotPayload, LayoutBuilding, MassingBlock, SettlementLayout } from '../net/BackendAPI';

/**
 * THE KEEP AS THE SETTLEMENT TIER DRAWS IT — for the interior tier's roof view.
 *
 * The user (2026-09-23): "It will be a bit odd if you enter a castle that
 * doesn't look like the one you just entered. Plus, the roof and stuff don't
 * look anywhere near as good... I'm just looking for consistency between
 * tiers." The interior tier used to put flat untextured gables and 24 cm stone
 * caps over its storeys; the settlement tier draws the same keep with textured
 * battered masonry in the castle's own stone, slate and tile roofs with eaves
 * and ridges, corbelled parapets, flared cones with finials and the realm's
 * banners (render/settlementBuildings.ts, styled by backend db/castle_style.py).
 *
 * THE EXTERIOR IS THE REFERENCE, so the roof view is built BY the settlement
 * tier's own builder from the very lot the settlement payload serves: the
 * building payload's `keep_lot` (backend world_api._keep_lot_for) is the Keep
 * lot with its style and its keep_dims massing, its index in the grounds
 * layout (every piece's shade and every window's roll is keyed on it — the
 * lots before it are passed as gardens, which the builder skips) and its door.
 * The keep's heights are backend db/keep_dims.py's, the same numbers the
 * settlement tier draws: grown only where the rooms needed more.
 *
 * THE PLAN IS THE CASTLE: the lot also carries every block's real outline
 * (polygon towers, turned ranges, faces grown to the storeys' outward wall
 * faces — keep_dims shell_massing) and the plan's own windows (`windows`,
 * backend db/castle_windows.py: the list the storeys cut), and the builder
 * draws both — so the roof view stands exactly over the storeys under it,
 * and its windows are theirs, a crowded run of them as one composed piece
 * (their `group`) as the settlement tier draws it. The lot's facade fill
 * (`facade_windows`, keep_dims: lights where no room behind a face decided)
 * is drawn with them, and never reaches the storey views. They ride in on
 * the lot itself; nothing here reads them.
 *
 * Nothing here is pickable (the builder's one pickable body is switched off):
 * the roof view has nothing to click under a roof, and no shell mesh may steal
 * a click from a door, a station, a floor or a stair.
 *
 * After dark its windows are lit as the settlement tier lights them (the same
 * glow instances, the same ember and the same dusk ramp — SettlementTier's
 * `windowglow`), so the keep you left at night is the keep you look down on.
 *
 * IT STANDS OUT OF DOORS, and is handed to the scene's outdoor rig as it is
 * built (render/outdoors.ts): lit by the bailey's sun and sky — whichever
 * rig stands, whenever it arrives — and by nothing of the rooms'. With no
 * rig (the grounds setting off) the rooms' light is all there is.
 *
 * AND IT THROWS THE CASTLE'S SHADOW IN EVERY VIEW. When the rig has a sun
 * shadow map, the whole keep's silhouettes are its casters (the settlement
 * builder's own list) and go on casting while the storeys stand in its place:
 * a hidden caster keeps its mesh ENABLED on a layer the camera does not
 * draw. Babylon's own source is what makes that clean: the main pass admits
 * a mesh only if `(mesh.layerMask & activeCamera.layerMask) !== 0`
 * (scene.pure.js `_evaluateActiveMeshes`), while a render target with an
 * explicit render list — a shadow map's caster list — skips the layer test
 * (objectRenderer.js `_prepareRenderingManager`: `checkLayerMask =
 * !this.renderList || this.forceLayerMaskCheck`, and neither shadow generator
 * sets `forceLayerMaskCheck`) and admits it on `isEnabled() && isVisible`
 * alone. SettlementDressing's shadow-only tree crowns ride the same layer. So
 * the court keeps the ranges' shadow at every storey, as the settlement tier
 * shows it, and a standalone block (`only`) never casts at all: the whole
 * keep's shadow holds it already, and a porch the cutaway takes away must not
 * take its shadow with it (light that moves when the camera moves reads as a
 * bug — 3059c69).
 */

export interface KeepShell {
  /** Every source the builder drew into, the window glow among them. */
  readonly meshes: Mesh[];
  /** The big silhouettes, for a shadow caster list. */
  readonly casters: Mesh[];
  /** What the sun's shadows land on (the builder's own receiver list). */
  readonly receivers: Mesh[];
  /** Show it (the roof view) or not. It starts hidden. */
  setShown(on: boolean): void;
}

/** Babylon's default mesh layer — and the camera's (0x0FFFFFFF). */
const LAYER_DRAWN = 0x0fffffff;
/** A layer no camera draws: a shadow map's explicit caster list still does
 *  (settlementDressing's crown shadows use it too). */
const LAYER_SHADOW_ONLY = 0x10000000;

/** A massing block's footprint in the building frame — its corners, edge
 *  midpoints and centre (a drum: its bounding square's; a block served with
 *  its real outline, a turned box or a polygon tower, that outline's), for a
 *  sight test. */
export function blockFootprint(keep: KeepLotPayload, index: number): [number, number][] {
  const lot = keep.lot;
  const b = lot.massing?.[index];
  if (!b) return [];
  const a = (lot.angle * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  // The frame emit_interior laid the rooms in: rotate, then translate.
  const put = (u: number, v: number): [number, number] => [lot.x + u * c - v * s, lot.z + u * s + v * c];
  const out: [number, number][] = [];
  const outline = servedOutline(b);
  if (outline) {
    const [cx, cy] = b.centre as [number, number];
    out.push(put(cx, cy));
    outline.forEach(([u, v], k) => {
      const [u2, v2] = outline[(k + 1) % outline.length];
      out.push(put(u, v), put((u + u2) / 2, (v + v2) / 2));
    });
    return out;
  }
  for (const u of [b.x1, (b.x1 + b.x2) / 2, b.x2]) {
    for (const v of [b.y1, (b.y1 + b.y2) / 2, b.y2]) {
      out.push(put(u, v));
    }
  }
  return out;
}

/** The corners of a block served with its real outline (backend keep_dims
 *  shell_massing: a polygon tower's `sides`, a turned box's `yaw`), in the
 *  plan frame; null for a block drawn from x1..y2. */
function servedOutline(b: MassingBlock): [number, number][] | null {
  if (!b.centre) return null;
  const [cx, cy] = b.centre;
  if (b.sides && b.sides >= 3 && b.radius) {
    const rot = ((b.rot ?? 0) * Math.PI) / 180;
    const n = b.sides;
    const R = b.radius;
    return Array.from({ length: n }, (_, k): [number, number] => [
      cx + R * Math.cos(rot + (2 * Math.PI * k) / n),
      cy + R * Math.sin(rot + (2 * Math.PI * k) / n),
    ]);
  }
  if (b.yaw !== undefined && b.length && b.depth) {
    const t = (b.yaw * Math.PI) / 180;
    const ux = Math.cos(t);
    const uy = Math.sin(t);
    const hl = b.length / 2;
    const hd = b.depth / 2;
    return ([[-1, -1], [1, -1], [1, 1], [-1, 1]] as const).map(([p, q]): [number, number] => [
      cx + ux * hl * p - uy * hd * q,
      cy + uy * hl * p + ux * hd * q,
    ]);
  }
  return null;
}

/**
 * The keep as the settlement tier draws it. `only`: just these massing
 * blocks (by index) — the interior tier's standalone porches and gates, each
 * drawn exactly as it stands in the whole keep (settlementBuildings'
 * `keepBlocks`) so it can be shown among the storeys and cut away on its own.
 * `cutTop` (Phase S, render/keepCover.ts): those blocks cut at that world
 * height, for what lies under a storey view's floor (settlementBuildings
 * `keepCutTop`); the sources it left empty are disposed, not kept, since a
 * cut shell is built per storey. `beside`: the blocks other shells draw
 * while this one shows (settlementBuildings `keepLedgeMask`): its ledges stop
 * at theirs, as in the whole keep. `pierceGates` (bugs-1124 L4): a gate block
 * built pierced, its passage open through it (settlementBuildings
 * `keepPierceGates`): the interior tier's standing gates, whose solid back
 * face filled the room's own doorway from inside.
 */
export function buildKeepShell(
  scene: Scene, keep: KeepLotPayload, groundY: number, only?: number[], opts?: { cutTop?: number; beside?: number[]; pierceGates?: boolean },
): KeepShell {
  const before = new Set(scene.meshes);
  const pad = (i: number): LayoutBuilding => ({
    x: -1e4 - i, z: -1e4, name: 'pad', district: '', w: 1, l: 1, angle: 0, shape: 'garden', structure_id: '',
  });
  const buildings: LayoutBuilding[] = [];
  for (let i = 0; i < keep.index; i++) buildings.push(pad(i));
  buildings.push(keep.lot);
  const layout: SettlementLayout = {
    name: 'keep',
    kind: 'castle_grounds',
    size: keep.size ?? 200,
    elevation_type: '',
    has_coast: false,
    has_river: false,
    seed: 0,
    buildings,
    roads: [],
  };
  const doors: Record<string, [number, number]> = keep.door ? { [`lot:${keep.index}`]: keep.door } : {};
  const built = buildSettlementStructures({
    scene,
    layout,
    doors,
    // The interior stands on a flat earth slab at grade.
    groundAt: () => groundY,
    settlementType: 'Fortification',
    keepBlocks: only ? (i: number) => only.includes(i) : undefined,
    keepCutTop: opts?.cutTop,
    keepLedgeMask: opts?.beside?.length ? (i: number) => opts.beside!.includes(i) : undefined,
    keepPierceGates: opts?.pierceGates,
  });
  built.bodySource.isPickable = false;
  built.bodySource.thinInstanceEnablePicking = false;
  // What the builder made: every new mesh. A source it left empty it has
  // already disabled, and must stay so (an enabled thin-instance source with
  // no instances draws its unit box at the origin).
  const meshes = scene.meshes.filter((m) => !before.has(m)) as Mesh[];
  const live: Mesh[] = [];
  for (const m of meshes) {
    m.isPickable = false;
    if (m.isEnabled()) live.push(m);
    else if (opts?.cutTop !== undefined && !m.hasThinInstances) {
      m.dispose(); // (the kit's shared materials stay)
      continue;
    }
    m.setEnabled(false);
  }
  let shown = false;
  // MIRROR SettlementTier's `windowglow`: ember, unlit, raw image
  // processing, on from dusk in eight steps.
  let glow: Mesh | null = null;
  let glowOn = false;
  if (built.winGlowMats.length > 0) {
    const g = MeshBuilder.CreateBox('keepshell:windowglow', { size: 1 }, scene);
    const mat = new StandardMaterial('mat:keepshell:windowglow', scene);
    mat.diffuseColor = Color3.Black();
    mat.specularColor = Color3.Black();
    mat.emissiveColor = PALETTE.ember;
    mat.disableLighting = true;
    mat.imageProcessingConfiguration = rawImageProcessing();
    g.material = mat;
    g.isPickable = false;
    g.thinInstanceSetBuffer('matrix', new Float32Array(built.winGlowMats), 16);
    g.setEnabled(false);
    glow = g;
    let lastLit = -1;
    const tick = scene.onBeforeRenderObservable.add(() => {
      const at = atmosphereOf(scene);
      if (!at) return;
      const step = Math.round(Math.min(1, at.state.night / 0.85) * 8);
      if (step === lastLit) return;
      lastLit = step;
      glowOn = step > 1;
      g.setEnabled(shown && glowOn);
      mat.emissiveColor = PALETTE.ember.scale(0.35 + (step / 8) * 0.65);
    });
    scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(tick));
  }
  const casters = built.casters.filter((m) => live.includes(m));
  const receivers = built.receivers.filter((m) => live.includes(m));
  const casting = new Set<Mesh>(only ? [] : casters);
  // Out of doors, lit as the bailey is and by nothing of the rooms': the
  // room's fill, its hearth, its window and courtyard spots stay inside (the
  // registry shuts out the lights made after this one too).
  const outdoorsHere = outdoorsOf(scene);
  outdoorsHere.stand(glow ? [...live, glow] : live);
  outdoorsHere.receive(receivers);
  outdoorsHere.cast([...casting]);
  // Shown, or casting unseen (see the header), or off.
  const apply = () => {
    const unseen = !shown && !!outdoorsHere.rig?.shadows;
    for (const m of live) {
      const casts = unseen && casting.has(m);
      m.layerMask = casts ? LAYER_SHADOW_ONLY : LAYER_DRAWN;
      m.setEnabled(shown || casts);
    }
    glow?.setEnabled(shown && glowOn);
  };
  // The rig — and its map — arrive after the shell, a frame or two after the
  // room has drawn: re-apply when they do.
  outdoorsHere.watch(apply);
  return {
    meshes: glow ? [...live, glow] : live,
    casters,
    receivers,
    setShown(on: boolean) {
      shown = on;
      apply();
    },
  };
}
