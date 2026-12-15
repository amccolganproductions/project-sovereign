/**
 * THE STATION PICKS (on-foot wave 2, P2.2a.2; R-W2 #3): the invisible click target over every
 * furnishing a body can take - a box over the prop AS DRAWN, a bench's three places each their own
 * third of the seat - moved out of InteriorTier VERBATIM so the street's benches are clicked the
 * same way (ONE system: the keep and the street both build their picks here). The keep passes its
 * lookups (the asset by id, its drawn spec key and yaw, the storey tracker, the standing-light
 * key); the street passes its bench template's bounds and level 0. Each pick carries
 * `metadata = { station }`: the tier's own right-click reads it (the station menu is P2.3's).
 *
 * The moved bodies keep their InteriorTier indentation (four spaces inside the factory) so
 * `git diff --color-moved` matches them line for line; a line that changed is in the phase's
 * moved-block map (`scene` -> `host.scene`, `propPickBounds` -> `host.pickBounds`, the keep's
 * lookups -> their host members, `spots.all` -> the `stations` handed to build).
 */
import { MeshBuilder, type Mesh, type Scene } from '@babylonjs/core';
import type { BuildingAsset } from '../net/BackendAPI';
import type { Station } from './SpotManager';
import {
  assetLook, propFootprint, propHeightRange, specKeyFor, type PropPickBounds,
} from '../tiers/interiorProps';

export interface StationPickHost {
  readonly scene: Scene;
  /** The click bounds of a prop by its drawn spec key (keep: propPickBounds; the street: its
   *  bench template's own, which the keep's specs do not draw). */
  pickBounds(key: string): PropPickBounds | null;
  /** The asset a station's prop is (its bare id: a bench's `:a/:b/:c` stripped). */
  assetById(id: string): BuildingAsset | undefined;
  /** The spec key the prop is DRAWN with (keep: its room's design of the family, VARIETY). */
  drawnKeyOf(a: BuildingAsset): string;
  /** The yaw the prop mesh was drawn at, when the tier turned it (keep: propYawByAsset). */
  drawnYaw?(id: string): number | undefined;
  /** A light station's spec key (keep: a wall fitting stood on the floor takes its standing form). */
  lightKeyOf?(st: Station, named: string): string;
  /** The storey the picks answer on now. */
  currentLevel(): number;
  /** The tier's per-storey mesh list (keep: applyLevel's `track`). */
  track?(level: number, mesh: Mesh): void;
}

export function createStationPicks(host: StationPickHost) {
    // stationId -> its invisible pick mesh. The infant pass writes a hover
    // caption onto the cradle's own pick target ("Joan, a babe in arms"),
    // which is the only way her name is ever readable: she has no wisp, so
    // there is no head for a nameplate or a face-pip to hang off.
    const stationPicks = new Map<string, Mesh>();
    // FURNITURE IS CLICKED ON THE FURNITURE (bug 11-15: "my mouse might be
    // far away but it still thinks my mouse is hovering over a bench"; "it's
    // sometimes hard to click the floor or hover the mouse over a room to see
    // the room name because the hitboxes of furniture just get in the way").
    // Every furnishing's invisible pick target is a box over the prop AS
    // DRAWN — its own centre, its drawn yaw, its whole bulk (propPickBounds)
    // — never a fixed sphere at the station's `pos`, which for a hearth, a
    // window or a work table is the standing spot out on the floor in front
    // of it, and for a bench was three 0.9 m balls hung 1.05 m up over a
    // 0.45 m seat. A low thing (a laid pallet) keeps a click-sized minimum.
    const PICK_PAD = 0.04;
    const PICK_MIN_H = 0.3;
    const PICK_MIN_W = 0.3;
    /**
     * An invisible click box over a prop of spec `key` standing at (x, z) on
     * the floor at `floorY`, turned `yaw` (props face +Z; local +X is
     * (cos, -sin) yaw — the bench spread's mapping). `span` trims the box to
     * a stretch of the prop's own X (a bench's thirds); `scale` is Open
     * Country's size. Null when the spec has no bulk to measure.
     */
    const propPickBox = (
      name: string,
      key: string,
      x: number,
      floorY: number,
      z: number,
      yaw: number,
      opts: { span?: [number, number]; scale?: number } = {},
    ): Mesh | null => {
      const b = host.pickBounds(key);
      if (!b) return null;
      const sc = opts.scale ?? 1;
      let lo = b.cx - b.hw;
      let hi = b.cx + b.hw;
      if (opts.span) {
        lo = Math.max(lo, opts.span[0]);
        hi = Math.min(hi, opts.span[1]);
        if (hi - lo < 0.05) return null;
      }
      const height = Math.max(PICK_MIN_H, (b.maxY - b.minY) * sc + PICK_PAD * 2);
      const box = MeshBuilder.CreateBox(
        name,
        {
          // a bench's thirds abut exactly: no pad along the cut
          width: Math.max(PICK_MIN_W, (hi - lo) * sc + (opts.span ? 0 : PICK_PAD * 2)),
          height,
          depth: Math.max(PICK_MIN_W, b.hl * 2 * sc + PICK_PAD * 2),
        },
        host.scene,
      );
      const cx = ((lo + hi) / 2) * sc;
      const cz = b.cz * sc;
      const c = Math.cos(yaw);
      const s = Math.sin(yaw);
      box.position.set(x + cx * c + cz * s, floorY + b.minY * sc - PICK_PAD + height / 2, z - cx * s + cz * c);
      box.rotation.y = yaw;
      box.visibility = 0;
      box.isPickable = true;
      return box;
    };
    /** Build a pick for each of `stations` (each station once: the tier hands each set once). */
    const build = (stations: readonly Station[]): void => {
    for (const st of stations) {
      // Invisible pick targets: click a chair to sit, a hearth to warm.
      // A bed fans into two claimable places (:a/:b), but it stays ONE
      // mattress-sized click target — a second box would nest inside the
      // first and shadow it; the menu offers both places off the one pick.
      if (st.kind === 'rest' && /:[bc]$/.test(st.id)) continue;
      // THE MAP TABLE IS CLICKED ON THE TABLE. A 'stand' station's `pos` is
      // the standing spot a metre OUT IN FRONT of the prop, so the sphere
      // hung there floated over open boards: the solar's map table could not
      // be clicked, right-clicked or hovered at all (playtest 2026-09-20).
      // Every furnishing now takes the map table's cure (propPickBox, below):
      // a box over the furniture itself, off the asset's own centre and
      // drawn yaw. `st.pos` stays untouched, so the walk lanes still put the
      // body in front of the board, not inside it.
      // A LIGHT IS CLICKED ON THE LIGHT, for the map table's reason: its
      // station's `pos` is where the feet go to light it, in front of it,
      // and a candle stand's flame is 1.9 m up. A box over the fitting from
      // its foot to the tip of its flame, in its own drawn frame.
      if (st.kind === 'light' && st.anchor) {
        const named = specKeyFor(st.name ?? '');
        const key = host.lightKeyOf ? host.lightKeyOf(st, named) : named;
        // hung parts IN: the candle bar and the lamp bowl are what is clicked.
        const fp = propFootprint(key, true) ?? { cx: 0, cz: 0, hw: 0.2, hl: 0.2 };
        const { minY, maxY } = propHeightRange(key);
        const box = MeshBuilder.CreateBox(
          `station:${st.id}`,
          { width: Math.max(0.4, fp.hw * 2 + 0.1), height: maxY - minY + 0.1, depth: Math.max(0.4, fp.hl * 2 + 0.1) },
          host.scene,
        );
        const cy = Math.cos(st.anchor.yaw);
        const sy = Math.sin(st.anchor.yaw);
        box.position.set(
          st.anchor.pos.x + fp.cx * cy + fp.cz * sy,
          st.anchor.pos.y - 1.05 + (minY + maxY) / 2,
          st.anchor.pos.z - fp.cx * sy + fp.cz * cy,
        );
        box.rotation.y = st.anchor.yaw;
        box.visibility = 0;
        box.isPickable = true;
        box.metadata = { station: st };
        box.setEnabled(st.level === host.currentLevel());
        stationPicks.set(st.id, box);
        host.track?.(st.level, box);
        continue;
      }
      // The prop this station belongs to: a bench's and a bed's places are
      // `${asset}:a/b/c`. Its floor is the station's own, less the 1.05 m
      // pick height both `pos` and `anchor` ride at (out of doors on a wild
      // host that floor is the hill under the prop: SpotManager lifts both).
      const asset = host.assetById(st.id.replace(/:[a-c]$/, ''));
      const floorY = (st.anchor?.pos.y ?? st.pos.y) - 1.05;
      const yaw = st.anchor?.yaw
        ?? (asset ? host.drawnYaw?.(asset.id) ?? (typeof asset.yaw === 'number' ? asset.yaw : 0) : 0);
      // A BENCH IS CLICKED WHERE YOU WOULD SIT. Its three places (:a/:b/:c,
      // spread along the seat's own X) each keep a box of their own, so the
      // player still chooses which end to take, beside whom — but the boxes
      // are the bench's thirds, abutting and strictly inside the seat, never
      // the three overlapping 1.5 m balls they were.
      const slot = /:([a-c])$/.exec(st.id)?.[1];
      const bench = st.kind === 'seat' && !!slot;
      let span: [number, number] | undefined;
      if (bench && asset) {
        const b = host.pickBounds(host.drawnKeyOf(asset));
        if (b) {
          const third = (b.hw * 2) / 3;
          const i = slot === 'a' ? 0 : slot === 'b' ? 1 : 2;
          span = [b.cx - b.hw + third * i, b.cx - b.hw + third * (i + 1)];
        }
      }
      let pickSphere = asset
        ? propPickBox(`station:${st.id}`, host.drawnKeyOf(asset), asset.local_x, floorY, asset.local_y, yaw, {
            span,
            scale: assetLook(asset).scale,
          })
        : null;
      if (!pickSphere) {
        // No prop to measure (never expected): what it always had, at `pos`.
        pickSphere =
          st.kind === 'rest'
            ? MeshBuilder.CreateBox(`station:${st.id}`, { width: 2.0, height: 1.0, depth: 1.2 }, host.scene)
            : MeshBuilder.CreateSphere(`station:${st.id}`, { diameter: 0.9, segments: 4 }, host.scene);
        pickSphere.position.copyFrom(st.pos);
        pickSphere.visibility = 0;
        pickSphere.isPickable = true;
      }
      pickSphere.metadata = { station: st };
      // Created AFTER the initial applyLevel(): start in the right state, or
      // every floor's stations answer right-clicks at once and a click in the
      // hall lands on a bed a ceiling away.
      pickSphere.setEnabled(st.level === host.currentLevel());
      stationPicks.set(st.id, pickSphere);
      host.track?.(st.level, pickSphere);
    }
    };
    /** Only the picks of storey `level` answer (a tier with no `track` of its own). */
    const enableLevel = (level: number): void => {
      for (const m of stationPicks.values()) {
        const st = (m.metadata as { station?: Station } | null)?.station;
        if (st) m.setEnabled(st.level === level);
      }
    };
    /** Every pick gone (the street's teardown; the keep's go with its scene). */
    const dispose = (): void => {
      for (const m of stationPicks.values()) m.dispose();
      stationPicks.clear();
    };
    return { picks: stationPicks, propPickBox, build, enableLevel, dispose };
}

export type StationPicks = ReturnType<typeof createStationPicks>;
