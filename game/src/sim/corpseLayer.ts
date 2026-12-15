/**
 * THE DEAD WHERE THEY LIE, ONE SYSTEM (on-foot wave 2, P2.2b; PLAN_ON_FOOT: ONE system). The
 * keep's corpse layer - a soul who fell adopted as her own body, the room's bodies laid on the
 * floor, the carried lifted away, and the body's right-click entries (Search the body / Have the
 * body carried to the chapel) - moved out of InteriorTier VERBATIM so a death on the street
 * lies on the street (S3.2). P2.3's tier-actions controller calls `menuItems`.
 *
 * Placement: the payload's own x/z when the server laid the body on open ground (P2.1a's
 * `spot:`), else the place's floor spot; the surface is `host.floorY` (G#5). A corpse is a
 * FIGURE, and a figure grounds only by a float the street never declares ("Street figures keep
 * FLOATING"), so every corpse opts in to its own (`Wisp.setFigureGround(host.corpseFloat)`,
 * R-W2 #9; the keep's corpseFloat is the kit's own 1.05: nothing indoors moves).
 *
 * THE ADAPTER (CorpseHost) is read when called, never when made. The moved bodies keep their
 * InteriorTier indentation (four spaces inside the factory) for `git diff --color-moved`.
 */
import { Color3, Mesh, MeshBuilder, type Scene, StandardMaterial, Vector3 } from '@babylonjs/core';
import type { Wisp, WispKit } from '../render/wisps';
import { stationColour } from '../render/station';
import { figureParamsFrom } from '../render/ghostFigure';
import { bodyRefOf } from '../render/people/host';
import { BIER_TOP_Y } from '../tiers/interiorProps';
import type { MenuItem } from '../ui/ContextMenu';
import type { TierContext } from '../core/SceneManager';
import type { RoomBody } from '../net/BackendAPI';

type CorpseRow = RoomBody & { body?: unknown; station?: string | null };

/** Where one read's bodies are laid (keep: the room being applied; street: the open ground). */
export interface CorpsePlace {
  /** The storey (the street: 0). */
  level: number;
  /** Drawn now (keep: the room's storey is on show). */
  onShow: boolean;
  /** Points already taken this read (the living, the babes): a body is laid clear of them. */
  taken: Vector3[];
  /** A deterministic clear spot for a body the server gave no x/z (`seed`: the soul's own). */
  floorSpot(taken: Vector3[], seed: number): Vector3;
}

/** What the corpse layer reads of the tier that mounts it. */
export interface CorpseHost {
  readonly api: TierContext['api'];
  readonly ui: TierContext['ui'];
  readonly scene?: Scene;
  /** The tier's wisp kit's `make`. */
  make: WispKit['make'];
  /** The name the place knows her by (an unmet soul by station), else null. */
  nameOf(cid: string): string | null;
  /** The ground's height at (x, z) on storey `level` (keep: markY - G#5; street: groundAt). */
  floorY(x: number, z: number, level: number): number;
  /** How far above its ground a corpse's anchor is parked (keep 1.05, the kit's own; street 1.1). */
  readonly corpseFloat: number;
  /** The fight lets go of a fighter laid as a body (core/fightStaging `forget`). */
  forgetFighter(cid: string): void;
  /** A body lying in `bodies` still drawn among the living: taken out of the living (the street;
   *  the keep adopts in its own roster pass) and handed back to be laid as it fell. */
  takeLive?(cid: string): Wisp | null;
  /** Read the place again (after a carrying). */
  refresh(): Promise<unknown> | void;
}

export function createCorpseLayer(host: CorpseHost) {
    // THE DEAD WHERE THEY LIE (Epic B): one still figure per body in the
    // room (/api/room `bodies`), keyed by cid. A soul killed before the
    // lord's eyes keeps the very body that fell (adopted out of liveByCid);
    // one he walks in on is laid on the floor, settled.
    const bodyByCid = new Map<string, { wisp: Wisp; level: number; state: string; bier?: Mesh }>();
    const dissolving = new Set<Wisp>();
    const buildBier = (cid: string, x: number, gy: number, z: number, onShow: boolean): Mesh | undefined => {
      const sc = host.scene; if (!sc || sc.isDisposed) return undefined;
      const mat = (id: string, hex: string): StandardMaterial => { const m = new StandardMaterial(id, sc); m.diffuseColor = Color3.FromHexString(hex); m.specularColor = Color3.Black(); return m; };
      const root = MeshBuilder.CreateBox(`bierBase:${cid}`, { width: 1.92, height: 0.56, depth: 0.86 }, sc);
      root.position.set(x, gy + 0.28, z); root.isPickable = false; root.material = mat(`bierWood:${cid}`, '#3E2B1F');
      const pall = MeshBuilder.CreateBox(`bierPall:${cid}`, { width: 2.0, height: 0.22, depth: 0.92 }, sc);
      pall.position.set(0, 0.34, 0); pall.isPickable = false; pall.material = mat(`bierPallMat:${cid}`, '#4F2320'); pall.parent = root;
      root.setEnabled(onShow); return root;
    };
    // ——— THE DEAD WHERE THEY LIE (Epic B) ———
    //
    // A body is a still figure on the floor: posture 'rest' on the boards,
    // its mood put out, its dye drained a little, pickable as a BODY (the
    // right-click offers the search and the carrying). The name it answers
    // to is the room's own (an unmet soul by station — server-side).
    const bodyGrey = Color3.FromHexString('#8A8478');
    const bodyPick = (wisp: Wisp, cid: string, name: string): void => {
      wisp.setPickMetadata({ body: { cid, name } });
    };
    const syncBody = (wisp: Wisp, b: CorpseRow): void => {
      const ref = bodyRefOf(b);
      if (!ref) return;
      wisp.setUnknown(0);
      wisp.setBody(b.cid, ref, {
        station: b.station ?? (b.is_noble ? 'noble' : 'commoner'),
        is_noble: b.is_noble,
        sex: b.figure?.sex ?? null,
      });
    };
    /** A soul who fell in front of him: the same body, laid still. */
    const adoptBody = (cid: string, wisp: Wisp, level: number, floorY: number): void => {
      const name = host.nameOf(cid) ?? 'someone';
      // (w2+3 review Neon C23) one who fell mid-stride falls where she stood: her walk ends here
      // (the floor under her was read at this very spot), never finished upright to its end
      wisp.endRoute({ inPlace: true });
      wisp.setBlade(null);
      wisp.clearFace();
      wisp.setActivity(null);
      wisp.setCarriedInfant(null);
      wisp.setMood(bodyGrey, 'dead'); // render/mood + person.ts Mood_dead: no breath, no drift
      // (R-W2 #9: a figure grounds only by a float; out of doors the kit has none)
      wisp.setFigureGround(host.corpseFloat);
      wisp.setGroundOffset(host.corpseFloat);
      if (wisp.postureState.kind !== 'rest') wisp.setPosture('rest', { surfaceY: floorY });
      bodyPick(wisp, cid, name);
      host.forgetFighter(cid);
      bodyByCid.set(cid, { wisp, level, state: 'fallen' });
    };
    /** Lay the room's bodies (`r.bodies`) and lift the ones carried away. */
    const placeBodies = (
      bodies: readonly RoomBody[],
      at: CorpsePlace,
    ): void => {
      const { level, taken } = at;
      const here = new Map<string, RoomBody>(bodies.map((b) => [b.cid, b]));
      // Carried away (or another room's): the body goes.
      for (const [cid, e] of [...bodyByCid]) {
        if (here.has(cid)) continue;
        bodyByCid.delete(cid);
        e.bier?.dispose(false, true);
        dissolving.add(e.wisp);
        void e.wisp.dissolve().finally(() => dissolving.delete(e.wisp));
      }
      for (const b of here.values()) {
        const row = b as CorpseRow;
        const isBier = b.state === 'bier';
        const had = bodyByCid.get(b.cid);
        if (had) {
          bodyPick(had.wisp, b.cid, b.name);
          syncBody(had.wisp, row);
          if (isBier && had.state !== 'bier') {
            const p = had.wisp.anchor, gy = host.floorY(p.x, p.z, level), sy = gy + BIER_TOP_Y;
            had.bier?.dispose(false, true); had.bier = buildBier(b.cid, p.x, gy, p.z, at.onShow);
            had.wisp.setAnchor(new Vector3(p.x, sy + host.corpseFloat, p.z)); had.wisp.setPosture('rest', { surfaceY: sy });
            had.wisp.settleNow(); had.state = 'bier';
          }
          continue;
        }
        const station = row.station ?? (b.is_noble ? 'noble' : 'commoner');
        const ref = bodyRefOf(row);
        const wisp = host.make(
          `body:${b.cid}`,
          bodyGrey,
          b.is_noble ? 1.12 : 0.95,
          { form: 'figure', params: figureParamsFrom({ id: b.cid, figure: b.figure ?? null }) },
        );
        if (!at.onShow) wisp.setEnabled(false);
        wisp.setMood(bodyGrey, 'dead'); // render/mood + person.ts Mood_dead: no breath, no drift
        wisp.setStation(stationColour(station));
        wisp.setUnknown(ref ? 0 : 0.35);
        // A deterministic place on open floor, clear of the living (the seed
        // is the soul's own, so a re-read lays it where it lay). Server-saved
        // spots (P2.1a outdoor `spot:`, B2 room `spot:`) come first.
        let seed = 0;
        for (let i = 0; i < b.cid.length; i++) seed = (seed * 31 + b.cid.charCodeAt(i)) >>> 0;
        const pos = typeof b.x === 'number' && typeof b.z === 'number'
          ? new Vector3(b.x, 0, b.z)
          : at.floorSpot(taken, seed % 100000);
        taken.push(pos);
        // A CORPSE LIES ON THE GROUND (R-W2 #9): its anchor parked its own float
        // above the ground under it, and the figure grounded by that float.
        const groundY = host.floorY(pos.x, pos.z, level);
        const surfY = isBier ? groundY + BIER_TOP_Y : groundY;
        const bier = isBier ? buildBier(b.cid, pos.x, groundY, pos.z, at.onShow) : undefined;
        wisp.setFigureGround(host.corpseFloat);
        wisp.setGroundOffset(host.corpseFloat);
        wisp.setAnchor(new Vector3(pos.x, surfY + host.corpseFloat, pos.z));
        wisp.setPosture('rest', { surfaceY: surfY });
        wisp.settleNow();
        bodyPick(wisp, b.cid, b.name);
        if (ref) syncBody(wisp, row);
        bodyByCid.set(b.cid, { wisp, level, state: b.state || 'fallen', bier });
      }
    };

    /** A soul gone from the living who now lies in `bodies` keeps the body that
     *  fell (host.takeLive: the street's read; the keep adopts in its roster pass). */
    const adoptFallen = (bodies: readonly RoomBody[], level: number): void => {
      if (!host.takeLive) return;
      for (const b of bodies) {
        if (bodyByCid.has(b.cid)) continue;
        const w = host.takeLive(b.cid);
        if (w) adoptBody(b.cid, w, level, host.floorY(w.anchor.x, w.anchor.z, level));
      }
    };

    return {
      /** One read's bodies: the fallen adopted, the rest laid, the carried lifted. */
      sync: (bodies: readonly RoomBody[], at: CorpsePlace): void => {
        adoptFallen(bodies, at.level);
        placeBodies(bodies, at);
      },
      adoptBody,
      has: (cid: string): boolean => bodyByCid.has(cid),
      /** Every body laid (the keep shows them by storey). */
      all: (): IterableIterator<{ wisp: Wisp; level: number; state: string; bier?: Mesh }> => bodyByCid.values(),
      /** The place goes: its bodies with it. */
      clear: (): void => {
        for (const { wisp, bier } of bodyByCid.values()) { bier?.dispose(false, true); wisp.dispose(); }
        bodyByCid.clear();
        for (const wisp of dissolving) wisp.dispose();
        dissolving.clear();
      },
      /** A body's right-click entries (the caller offers them only when the lord is here). */
      menuItems: (bd: { cid: string; name: string }): MenuItem[] => {
          const items: MenuItem[] = [];
          items.push({
            label: 'Search the body', icon: 'hand',
            action: () => host.ui.bodySearch.open(bd.cid, bd.name),
          });
          items.push({
            label: 'Have the body carried to the chapel', icon: 'pray',
            action: () =>
              void (async () => {
                try {
                  const r = await host.api.bodyCarry(bd.cid);
                  if (r.ok) {
                    host.ui.pushEvent('(You give word: the body is to be carried to the chapel.)');
                    if (host.ui.bodySearch.isOpen) host.ui.bodySearch.close();
                  } else {
                    host.ui.pushEvent('(No one comes to carry the body.)');
                  }
                } catch {
                  host.ui.pushEvent('(No one comes to carry the body.)');
                }
                void host.refresh();
              })(),
          });
          return items;
      },
    };
}

export type CorpseLayer = ReturnType<typeof createCorpseLayer>;
