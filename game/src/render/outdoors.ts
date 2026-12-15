import type {
  AbstractMesh,
  CascadedShadowGenerator,
  DirectionalLight,
  HemisphericLight,
  Light,
  Observer,
  Scene,
} from '@babylonjs/core';
import { installSunShadows } from './sunShadows';

/**
 * OUT OF DOORS, INSIDE AN INTERIOR SCENE — the one door to its daylight.
 *
 * An interior scene holds two kinds of light. The rooms are lit by what gets
 * in: the atmosphere's indoor fill, the hearth, the window and courtyard
 * spots. What stands OUT of doors — the country round the building, the
 * keep's own exterior (keepShell.ts, shellSkin.ts), the courts once they
 * stand under the real sun — is lit by an OUTDOOR RIG: a sun and a sky of its
 * own, scoped with `includedOnlyMeshes`. Two rigs can stand there, and which
 * one does is decided late: the castle's real bailey (castleBackdrop.ts) is
 * not even fetched until the room has drawn, and the procedural stand-in
 * (grounds.ts) is laid in its place when there is no bailey to lay.
 *
 * Every reader used to find the rig by the STAND-IN's light names,
 * 'groundsSun' / 'groundsSky' — and the real bailey named its own
 * 'backdropSun' / 'backdropSky'. So under a real bailey the roof view's keep,
 * the outward stone of the keep's walls and the standalone porches got no sun
 * and no sky at all, only the grey indoor fill, while the grounds round them
 * stood in full daylight. The user (2026-09-24): "It seems like we have two
 * different lighting styles between the views." And the keep shell looked the
 * lights up once, as it was built, before the bailey (and its lights) existed.
 *
 * So there is ONE registry per scene and nothing looks a light up by name.
 * The rig that stands ADOPTS it; everything that stands out of doors is handed
 * to it once, whenever it is made — before the rig or after — and is lit by
 * the rig's sun and sky and by NO OTHER LIGHT in the scene, now or later
 * (the room's fill, its hearth and its window and courtyard spots are made
 * after the keep's exterior, so a light added later is shut out as it comes).
 *
 * ## Shadows
 *
 * The rig may carry a cascaded sun shadow map (sunShadows.ts, tier
 * 'interior' — the real bailey does, the stand-in never). Casters and
 * receivers are handed here the same way: the keep's exterior registers its
 * silhouettes whenever it is built, the bailey its own when it stands, and
 * the map takes both. The rule that kept every interior shadow-free is kept
 * whole: a caster is never a room's wall, prop or figure (the cutaway drops
 * whichever walls face the camera, so a room lit through its own walls would
 * swing its shadows as the camera orbits — atmosphere.ts, 3059c69, 3ae86c8),
 * and a receiver is never a room's floor or wall. Only what stands out of
 * doors takes part — and the keep's exterior, which the cutaway never touches,
 * throws the castle's shadow in every view (keepShell.ts: it goes on casting,
 * unseen, while the storeys stand in its place).
 */

/** The outdoor lights of an interior scene, whichever rig stands. */
export interface OutdoorRig {
  readonly sun: DirectionalLight;
  readonly sky: HemisphericLight;
  /** The sun's cascaded shadow map, or null: the stand-in grounds, low
   *  graphics, or shadows switched off. Everything shadow-free is then
   *  exactly as it was before there were outdoor shadows at all. */
  readonly shadows: CascadedShadowGenerator | null;
}

/** A rig's own shadow setup (the real bailey's): the ortho box and its casters. */
export interface OutdoorShadowOpts {
  /** The country's size in metres — the settlement tier's `extent` for it. */
  extent: number;
  /** Its centre, in the interior's frame. */
  centre: { x: number; z: number };
  casters: AbstractMesh[];
  receivers: AbstractMesh[];
}

export class Outdoors {
  private current: OutdoorRig | null = null;
  /** Lit by the rig and nothing else. */
  private readonly standing = new Set<AbstractMesh>();
  private readonly casters = new Set<AbstractMesh>();
  private readonly receivers = new Set<AbstractMesh>();
  private readonly watchers = new Set<(rig: OutdoorRig | null) => void>();
  private lightObs: Observer<Light> | null = null;

  constructor(private readonly scene: Scene) {}

  /** The rig that stands, or null (none yet, or the grounds setting is off). */
  get rig(): OutdoorRig | null {
    return this.current;
  }

  /**
   * Stand these meshes out of doors: lit by the rig's sun and sky and by no
   * other light in the scene. With no rig (the grounds setting is off) they
   * keep whatever light they have — the room's is then all there is.
   */
  stand(meshes: readonly AbstractMesh[]): void {
    const fresh: AbstractMesh[] = [];
    for (const m of meshes) {
      if (!m || this.standing.has(m)) continue;
      this.standing.add(m);
      fresh.push(m);
    }
    this.admit(fresh);
  }

  /** Throw the sun's shadow from these, whenever there is a map to throw it into. */
  cast(meshes: readonly AbstractMesh[]): void {
    for (const m of meshes) {
      if (!m || this.casters.has(m)) continue;
      this.casters.add(m);
      this.current?.shadows?.addShadowCaster(m, false);
    }
  }

  /** Let the sun's shadow land on these (receiveShadows defaults to FALSE). */
  receive(meshes: readonly AbstractMesh[]): void {
    for (const m of meshes) {
      if (!m || this.receivers.has(m)) continue;
      this.receivers.add(m);
      if (this.current?.shadows) m.receiveShadows = true;
    }
  }

  /**
   * Called with the rig as it is now, and again whenever it changes. Returns
   * the unsubscribe.
   */
  watch(fn: (rig: OutdoorRig | null) => void): () => void {
    this.watchers.add(fn);
    fn(this.current);
    return () => this.watchers.delete(fn);
  }

  /**
   * A rig takes the scene's out of doors: every mesh standing out there
   * joins its lights and leaves every other; with `shadows`, its sun gets the
   * map (null on low graphics or with shadows off — installSunShadows).
   * Returns the release, for the rig's own dispose.
   */
  adopt(sun: DirectionalLight, sky: HemisphericLight, shadows?: OutdoorShadowOpts): () => void {
    this.dropLightWatch();
    const gen = shadows
      ? installSunShadows(this.scene, sun, {
          tier: 'interior',
          extent: shadows.extent,
          centre: shadows.centre,
          casters: [...shadows.casters, ...this.casters],
          receivers: [...shadows.receivers, ...this.receivers],
        })
      : null;
    const rig: OutdoorRig = { sun, sky, shadows: gen };
    this.current = rig;
    this.admit([...this.standing]);
    // Out of every light made from now on, too.
    this.lightObs = this.scene.onNewLightAddedObservable.add((l) => this.shutOut(l, [...this.standing]));
    this.notify();
    return () => {
      if (this.current !== rig) return;
      this.current = null;
      this.dropLightWatch();
      this.notify();
    };
  }

  private admit(meshes: AbstractMesh[]): void {
    const rig = this.current;
    if (!rig || meshes.length === 0) return;
    // ONE assignment per light, never a push per mesh: a push onto
    // `includedOnlyMeshes` re-syncs the light against EVERY mesh in the scene
    // (light.js `_hookArrayForIncludedOnly` -> `_resyncMeshes`), and a keep
    // scene holds well over a thousand. A fresh array each time also parts
    // two lights that shared one (the stand-in's do).
    for (const l of [rig.sun, rig.sky]) {
      const add = meshes.filter((m) => !l.includedOnlyMeshes.includes(m));
      if (add.length > 0) l.includedOnlyMeshes = [...l.includedOnlyMeshes, ...add];
    }
    for (const l of this.scene.lights) this.shutOut(l, meshes);
  }

  private shutOut(l: Light, meshes: AbstractMesh[]): void {
    const rig = this.current;
    if (!rig || l === rig.sun || l === rig.sky) return;
    // A light aimed at its own meshes already never reaches these.
    if (l.includedOnlyMeshes.length > 0) return;
    const existing = new Set(l.excludedMeshes);
    const add = meshes.filter((m) => !existing.has(m));
    if (add.length > 0) l.excludedMeshes = [...l.excludedMeshes, ...add];
  }

  private dropLightWatch(): void {
    if (this.lightObs) this.scene.onNewLightAddedObservable.remove(this.lightObs);
    this.lightObs = null;
  }

  private notify(): void {
    for (const fn of [...this.watchers]) fn(this.current);
  }
}

const registries = new WeakMap<Scene, Outdoors>();

/** The scene's out of doors — made on first ask. */
export function outdoorsOf(scene: Scene): Outdoors {
  let o = registries.get(scene);
  if (!o) {
    o = new Outdoors(scene);
    registries.set(scene, o);
  }
  return o;
}

/** The rig that stands, without making a registry (a per-frame reader's lookup). */
export function outdoorRigOf(scene: Scene): OutdoorRig | null {
  return registries.get(scene)?.rig ?? null;
}
