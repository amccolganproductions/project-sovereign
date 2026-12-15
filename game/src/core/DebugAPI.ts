import { ArcRotateCamera, Matrix, Ray, Vector3 } from '@babylonjs/core';
import type { MapBaseInfo, SceneManager, TierName, TierParams } from './SceneManager';
import { followMode } from './followMode';
import { atmosphereOf } from '../render/atmosphere';
import type { CameraRig } from './CameraRig';
import type { PerfHUD } from './PerfHUD';
import type { UIOverlay } from '../ui/UIOverlay';
import type { BackendAPI } from '../net/BackendAPI';
import type { MapMode } from '../world/PoliticalOverlay';
import type { MenuManager, MenuScreen } from '../ui/menu/MenuManager';
import { openHireRider, openStableHorses } from '../ui/townServices';

export type TutorialDebugAPI = Record<string, unknown>;

let pendingTutorialDebug: TutorialDebugAPI | null = null;

/** Attach (or clear) `window.__sovereign.tutorial` without re-editing DebugAPI. */
export function registerTutorialDebug(api: TutorialDebugAPI | null): void {
  pendingTutorialDebug = api;
  if (typeof window !== 'undefined' && window.__sovereign) {
    window.__sovereign.tutorial = api ?? undefined;
  }
}

/**
 * Installs `window.__sovereign` — the automation contract the Playwright
 * harness (game/test/) drives. Keep it stable: it is the AI agent's eyes
 * and hands into the running game.
 */
export function installDebugAPI(
  sm: SceneManager,
  perf: PerfHUD,
  ui: UIOverlay,
  menu: MenuManager,
  api?: BackendAPI,
): void {
  window.__sovereign = {
    ready: false,
    version: '0.1.0',
    menu: {
      screen: () => menu.screen,
      open: (s: string, opts?: unknown) => menu.show(s as Exclude<MenuScreen, null>, opts),
      pause: () => menu.openPause(),
      resume: () => menu.resume(),
    },
    tier: () => sm.current,
    goto: (tier: TierName, params?: TierParams) => sm.goto(tier, params ?? {}),
    mapOverlay: {
      active: () => sm.hasMapBase(),
      info: (): MapBaseInfo | null => sm.mapBaseInfo(),
      returnToBase: () => sm.returnFromMapOverlay(),
      commit: () => sm.commitMapBase(),
    },
    ...(pendingTutorialDebug ? { tutorial: pendingTutorialDebug } : {}),
    // Re-aim the intro spotlight lens at a soul ALREADY in the loaded room —
    // returns false (so the caller reloads) when they aren't on screen.
    spotlightFocus: (cid: string): boolean => {
      const meta = sm.scene?.metadata as { spotlight?: { focus(c: string): boolean } } | null;
      return meta?.spotlight?.focus?.(cid) ?? false;
    },
    // THE ACTION WHEEL by script (look bench): open a ring at the screen's
    // centre through the game's own builders. False when the tier has no
    // wheel hook or no such soul / furnishing is on show.
    wheel: (kind: 'person' | 'self' | 'object' | 'body', id?: string,
            stage?: Record<string, unknown>): boolean => {
      const meta = sm.scene?.metadata as { wheel?: { open(k: string, i?: string, s?: Record<string, unknown>): boolean } } | null;
      return meta?.wheel?.open?.(kind, id, stage) ?? false;
    },
    wheelTargets: (): { npcs: { id: string; name: string }[]; stations: { id: string; name: string | null }[] } | null => {
      const meta = sm.scene?.metadata as { wheel?: { list(): { npcs: { id: string; name: string }[]; stations: { id: string; name: string | null }[] } } } | null;
      return meta?.wheel?.list?.() ?? null;
    },
    // Open anyone's card from the console: what the lord knows of them, what
    // they have confided, and what remains sealed.
    dossier: async (cid: string): Promise<void> => {
      if (!api) return;
      const open = async (id: string): Promise<void> => {
        ui.card.showDossier(await api.dossier(id), { onOpen: (k) => void open(k) });
      };
      await open(cid);
    },
    stats: () => perf.sample(),
    // Raw scene handle for harness-side render forensics (probe specs only).
    scene: () => sm.scene,
    // The parley window, raw (look specs only): stage an offer banner or a
    // bind's state strip that a no-LLM harness cannot reach through a turn.
    dialogue: () => ui.dialogue,
    // A dead lord's journal from the satchel (Epic A; look specs only).
    journalItem: (itemId: string) => ui.hud.openJournalItem(itemId),
    // A shop's counter by its structure id (look specs: the clothes counter).
    trade: (structureId: string, title?: string) => ui.trade.open(structureId, title),
    // The post house's "Hire a rider" / the stables' "Stable a horse" window (look specs: town services II).
    townService: (what: 'post' | 'stables'): void => {
      if (!api) return;
      if (what === 'post') openHireRider(api, ui);
      else openStableHorses(api, ui);
    },
    camera: () => {
      const cam = sm.scene?.activeCamera;
      if (cam instanceof ArcRotateCamera) {
        return {
          alpha: cam.alpha,
          beta: cam.beta,
          radius: cam.radius,
          target: [cam.target.x, cam.target.y, cam.target.z] as [number, number, number],
          // The depth range. Precision is dominated by the near plane and by
          // the far/near RATIO, and z-tearing on coplanar surfaces is what a
          // bad one looks like — so it is worth being able to assert on.
          minZ: cam.minZ,
          maxZ: cam.maxZ,
          depthRatio: cam.minZ > 0 ? Math.round(cam.maxZ / cam.minZ) : Infinity,
        };
      }
      return null;
    },
    // What the light is doing, as plain numbers.
    //
    // This accessor exists because of a specific failure mode with precedent
    // here: the world clock is plumbed through ~15 announce sites and, before
    // this epic, NOTHING visual consumed it. A day/night system that quietly
    // stopped tracking the hour would look exactly like the flat world it
    // replaced — so the probe asserts the sun actually MOVED between hours
    // rather than asserting a screenshot is not blank.
    atmos: () => {
      const a = sm.scene ? atmosphereOf(sm.scene) : null;
      if (!a) return null;
      const s = a.state;
      const c = (x: { r: number; g: number; b: number }) =>
        [Math.round(x.r * 1000) / 1000, Math.round(x.g * 1000) / 1000, Math.round(x.b * 1000) / 1000] as
          [number, number, number];
      return {
        minute: s.minute,
        night: Math.round(s.night * 1000) / 1000,
        sunDir: [
          Math.round(s.sunDir.x * 1000) / 1000,
          Math.round(s.sunDir.y * 1000) / 1000,
          Math.round(s.sunDir.z * 1000) / 1000,
        ] as [number, number, number],
        sunColor: c(s.sunColor),
        sunIntensity: Math.round(s.sunIntensity * 1000) / 1000,
        // The FILL, exposed because it is the one number that tells overcast
        // apart from dusk: cloud is a diffuser, so under it the key falls and
        // this RISES. A weather layer that dimmed both would look like a late
        // afternoon and pass every other assertion in the suite.
        skyIntensity: Math.round(s.skyIntensity * 1000) / 1000,
        ambient: c(s.ambient),
        horizon: c(s.horizon),
        clearColor: c(sm.scene!.clearColor),
        exposure: Math.round(sm.scene!.imageProcessingConfiguration.exposure * 1000) / 1000,
        version: a.version,
      };
    },
    meshes: () =>
      sm.scene?.meshes.map((m) => ({
        name: m.name,
        verts: m.getTotalVertices(),
        enabled: m.isEnabled(),
        visible: m.isVisible,
        pickable: m.isPickable,
        material: m.material?.name ?? null,
      })) ?? [],
    textures: () =>
      sm.scene?.textures.map((t) => ({
        name: t.name,
        ready: t.isReady(),
        size: t.getSize(),
      })) ?? [],
    mapMode: (mode?: MapMode) => {
      if (mode) ui.mapModes.set(mode);
      return ui.mapModes.mode;
    },
    tick: (minutes?: number, demoJourney?: boolean) =>
      ui.runTick(sm.api, minutes ?? 60, demoJourney ?? false),
    wait: (minutes: number, activity?: string) => ui.runWait(sm.api, minutes, activity ?? null),
    view: (x: number, z: number, radius?: number, alpha?: number) => {
      const rig = (sm.scene?.metadata as { rig?: CameraRig } | null)?.rig;
      rig?.moveTo(new Vector3(x, 0, z), radius);
      if (alpha !== undefined) rig?.orbitTo(alpha);
    },
    probe: (x: number, z: number) => {
      const scene = sm.scene;
      if (!scene) return null;
      const hit = scene.pickWithRay(new Ray(new Vector3(x, 500, z), Vector3.Down(), 1500));
      if (!hit?.hit) return null;
      return { mesh: hit.pickedMesh?.name ?? null, y: hit.pickedPoint?.y ?? null };
    },
    pickAt: (x: number, y: number) => {
      const scene = sm.scene;
      if (!scene) return null;
      const p = scene.pick(x, y);
      const md = p?.pickedMesh?.metadata as {
        liveNpc?: { id: string };
        lifeNpc?: { id: string };
      } | null;
      return {
        mesh: p?.pickedMesh?.name ?? null,
        cid: md?.liveNpc?.id ?? md?.lifeNpc?.id ?? null,
      };
    },
    meshWorld: (name: string) => {
      const mesh = sm.scene?.getMeshByName(name);
      if (!mesh || !mesh.isEnabled()) return null;
      const p = mesh.getAbsolutePosition();
      return { x: p.x, y: p.y, z: p.z };
    },
    project: (x: number, y: number, z: number) => {
      const scene = sm.scene;
      const cam = scene?.activeCamera;
      if (!scene || !cam) return null;
      const engine = scene.getEngine();
      const p = Vector3.Project(
        new Vector3(x, y, z),
        Matrix.Identity(),
        scene.getTransformMatrix(),
        cam.viewport.toGlobal(engine.getRenderWidth(), engine.getRenderHeight()),
      );
      if (p.z < 0 || p.z > 1) return null; // behind the camera
      return { x: p.x, y: p.y };
    },
    planTrip: () => ui.tripPlanner.open(),
    // The events feed, by the game's own calls (look bench only): a sticky
    // notice (UIOverlay.pushPrompt, with a key) or an ordinary toast (pushEvent).
    notice: (text: string, sticky?: { key: string; labels: string[] }) => {
      if (sticky) ui.pushPrompt(text, sticky.labels.map((label) => ({ label, onPick: () => undefined })), sticky.key);
      else ui.pushEvent(text);
    },
    player: {
      world: () => {
        const mesh = sm.scene?.getMeshByName('wisp:player:core');
        if (!mesh || !mesh.isEnabled()) return null;
        const p = mesh.getAbsolutePosition();
        return { x: p.x, z: p.z };
      },
      screen: () => {
        const scene = sm.scene;
        const cam = scene?.activeCamera;
        const mesh = scene?.getMeshByName('wisp:player:core');
        if (!scene || !cam || !mesh || !mesh.isEnabled()) return null;
        const engine = scene.getEngine();
        const p = Vector3.Project(
          mesh.getAbsolutePosition(),
          Matrix.Identity(),
          scene.getTransformMatrix(),
          cam.viewport.toGlobal(engine.getRenderWidth(), engine.getRenderHeight()),
        );
        return { x: p.x, y: p.y };
      },
    },
    follow: {
      target: () => followMode.target,
      start: (cid: string, name: string) => followMode.start({ cid, name }),
      stop: () => void followMode.stop('probe'),
      screenOf: (cid: string) => {
        const scene = sm.scene;
        const cam = scene?.activeCamera;
        if (!scene || !cam) return null;
        const mesh =
          scene.getMeshByName(`wisp:live:${cid}:core`) ??
          scene.getMeshByName(`wisp:life:${cid}:core`) ??
          scene.getMeshByName(`wisp:${cid}:core`);
        if (!mesh || !mesh.isEnabled()) return null;
        const engine = scene.getEngine();
        const p = Vector3.Project(
          mesh.getAbsolutePosition(),
          Matrix.Identity(),
          scene.getTransformMatrix(),
          cam.viewport.toGlobal(engine.getRenderWidth(), engine.getRenderHeight()),
        );
        return { x: p.x, y: p.y };
      },
      gap: (cid: string) => {
        const scene = sm.scene;
        const me = scene?.getMeshByName('wisp:player:core');
        const them =
          scene?.getMeshByName(`wisp:live:${cid}:core`) ??
          scene?.getMeshByName(`wisp:life:${cid}:core`);
        if (!me || !them) return null;
        return Vector3.Distance(me.getAbsolutePosition(), them.getAbsolutePosition());
      },
      worldOf: (cid: string) => {
        const scene = sm.scene;
        const mesh =
          scene?.getMeshByName(`wisp:live:${cid}:core`) ??
          scene?.getMeshByName(`wisp:life:${cid}:core`) ??
          scene?.getMeshByName(`wisp:${cid}:core`);
        if (!mesh || !mesh.isEnabled()) return null;
        const p = mesh.getAbsolutePosition();
        return { x: p.x, z: p.z };
      },
    },
    help: () =>
      'tier() · goto(name, {id?}) · stats() · camera() · meshes() · textures() · probe(x,z) — tiers: overworld | county | settlement | interior',
  };
}
